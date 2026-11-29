from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.deps import require_admin_token
from app.db.models import Severity, Ticket, TicketStatus
from app.db.session import DbSession
from app.schemas.common import ErrorResponse
from app.schemas.tickets import (
    ResolutionCreate,
    ResolutionOut,
    TicketDetail,
    TicketPage,
    TicketSummary,
    TicketUpdate,
)
from app.services import lifecycle
from app.services.search_index import refresh_search_vector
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
def post_resolution(ticket_id: int, payload: ResolutionCreate, db: DbSession) -> TicketDetail:
    """Save the root cause and fix, and mark the ticket Resolved."""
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
    return _detail(db, ticket)
