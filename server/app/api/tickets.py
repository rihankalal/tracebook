from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.deps import require_admin_token
from app.db.models import Severity, Ticket, TicketStatus
from app.db.session import DbSession, SessionFactoryDep
from app.schemas.common import ErrorResponse
from app.schemas.tickets import (
    ResolutionCreate,
    ResolutionOut,
    SimilarTicket,
    SimilarTickets,
    TicketDetail,
    TicketPage,
    TicketSummary,
    TicketUpdate,
)
from app.services import lifecycle
from app.services.embeddings import EmbedderDep
from app.services.indexing import run_embedding_job
from app.services.retrieval import RetrievalResult
from app.services.search_index import refresh_search_vector
from app.services.suggestions import similar_tickets
from app.services.ticket_queries import (
    DateField,
    SortField,
    TicketFilters,
    latest_resolution,
    list_tickets,
    recent_occurrences,
    ticket_events,
)

router = APIRouter(
    prefix="/tickets",
    tags=["tickets"],
    dependencies=[Depends(require_admin_token)],
    responses={401: {"model": ErrorResponse}},
)


def _get_ticket(db: DbSession, ticket_id: int, *, lock: bool = False) -> Ticket:
    query = select(Ticket).where(Ticket.id == ticket_id)
    if lock:
        query = query.with_for_update()
    ticket = db.scalar(query)
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Ticket {ticket_id} not found")
    return ticket


def _detail(db: DbSession, ticket: Ticket) -> TicketDetail:
    resolution = latest_resolution(db, ticket.id)
    time_to_resolve = (
        (ticket.resolved_at - ticket.opened_at).total_seconds()
        if ticket.resolved_at is not None
        else None
    )
    return TicketDetail(
        **TicketSummary.model_validate(ticket).model_dump(),
        project_name=ticket.project.name,
        time_to_resolve_seconds=time_to_resolve,
        resolution=ResolutionOut.model_validate(resolution) if resolution else None,
        occurrences=recent_occurrences(db, ticket.id),
        events=ticket_events(db, ticket.id),
    )


@router.get("", response_model=TicketPage)
def get_tickets(
    db: DbSession,
    project_id: int | None = None,
    status_: Annotated[
        list[TicketStatus] | None, Query(alias="status", description="Repeat to match several")
    ] = None,
    severity: Annotated[list[Severity] | None, Query(description="Repeat to match several")] = None,
    date_field: DateField = "last_seen",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    q: Annotated[
        str | None,
        Query(max_length=500, description="Text search over title, message and resolution"),
    ] = None,
    regression: Annotated[
        bool | None, Query(description="Only tickets that have (or have never) regressed")
    ] = None,
    sort: Annotated[
        SortField | None, Query(description="Defaults to relevance with q, else last_seen")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TicketPage:
    """List tickets, newest activity first, with filters and text search."""
    filters = TicketFilters(
        project_id=project_id,
        statuses=[s.value for s in status_] if status_ else None,
        severities=[s.value for s in severity] if severity else None,
        date_field=date_field,
        date_from=date_from,
        date_to=date_to,
        q=q.strip() if q and q.strip() else None,
        regression=regression,
    )
    items, total = list_tickets(db, filters, sort=sort, limit=limit, offset=offset)
    return TicketPage(
        items=[TicketSummary.model_validate(t) for t in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{ticket_id}", response_model=TicketDetail, responses={404: {"model": ErrorResponse}})
def get_ticket(ticket_id: int, db: DbSession) -> TicketDetail:
    """Ticket detail with its latest occurrences, audit events and resolution."""
    return _detail(db, _get_ticket(db, ticket_id))


@router.patch(
    "/{ticket_id}",
    response_model=TicketDetail,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def patch_ticket(ticket_id: int, payload: TicketUpdate, db: DbSession) -> TicketDetail:
    """Change status or severity, or add a note. Every change is recorded in the audit trail."""
    ticket = _get_ticket(db, ticket_id, lock=True)
    try:
        lifecycle.update_ticket(
            db,
            ticket,
            status=payload.status,
            severity=payload.severity.value if payload.severity else None,
            note=payload.note,
        )
    except lifecycle.LifecycleError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    db.commit()
    return _detail(db, ticket)


@router.post(
    "/{ticket_id}/resolution",
    response_model=TicketDetail,
    status_code=status.HTTP_201_CREATED,
    responses={404: {"model": ErrorResponse}},
)
def post_resolution(
    ticket_id: int,
    payload: ResolutionCreate,
    db: DbSession,
    background: BackgroundTasks,
    session_factory: SessionFactoryDep,
    embedder: EmbedderDep,
) -> TicketDetail:
    """Save the root cause and fix, and mark the ticket Resolved.

    The ticket is re-embedded in the background so the fix becomes searchable.
    """
    ticket = _get_ticket(db, ticket_id, lock=True)
    lifecycle.add_resolution(
        db,
        ticket,
        root_cause=payload.root_cause,
        fix_description=payload.fix_description,
        commit_ref=payload.commit_ref,
    )
    db.flush()
    refresh_search_vector(db, ticket.id)
    db.commit()
    background.add_task(run_embedding_job, ticket.id, session_factory, embedder)
    return _detail(db, ticket)


def _similar_items(db: DbSession, result: RetrievalResult, include_weak: bool) -> list:
    hits = result.hits if include_weak else result.matches
    if not hits:
        return []
    ids = [h.ticket_id for h in hits]
    tickets = {t.id: t for t in db.scalars(select(Ticket).where(Ticket.id.in_(ids)))}
    items = []
    for hit in hits:
        ticket = tickets[hit.ticket_id]
        resolution = latest_resolution(db, ticket.id) if hit.has_resolution else None
        items.append(
            SimilarTicket(
                id=ticket.id,
                project_id=ticket.project_id,
                title=ticket.title,
                exception_type=ticket.exception_type,
                status=ticket.status,
                score=round(hit.score, 6),
                confidence=hit.confidence,
                has_resolution=hit.has_resolution,
                resolution=ResolutionOut.model_validate(resolution) if resolution else None,
                keyword_rank=hit.keyword_rank,
                vector_rank=hit.vector_rank,
                similarity=hit.similarity,
                keyword_coverage=hit.keyword_coverage,
            )
        )
    return items


@router.get(
    "/{ticket_id}/similar",
    response_model=SimilarTickets,
    responses={404: {"model": ErrorResponse}},
)
def get_similar(
    ticket_id: int,
    db: DbSession,
    embedder: EmbedderDep,
    project_id: Annotated[
        int | None, Query(description="Only search this project (default: all projects)")
    ] = None,
    include_weak: Annotated[
        bool, Query(description="Also return the top results below the confidence threshold")
    ] = False,
) -> SimilarTickets:
    """Top similar past tickets (at most 5) with scores, by hybrid keyword and vector search."""
    ticket = _get_ticket(db, ticket_id)
    result = similar_tickets(db, embedder, ticket, project_id=project_id)
    match = bool(result.matches)
    return SimilarTickets(
        ticket_id=ticket.id,
        query=result.cleaned_query,
        threshold=result.threshold,
        match=match,
        message=None if match else "No good match among past tickets.",
        items=_similar_items(db, result, include_weak),
    )
