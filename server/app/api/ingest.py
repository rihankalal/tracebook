from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_current_project
from app.db.models import Project
from app.db.session import DbSession
from app.schemas.common import ErrorResponse
from app.schemas.ingest import IngestEvent, IngestResult
from app.services.dedup import ingest_event

router = APIRouter(tags=["ingest"])


@router.post(
    "/ingest",
    response_model=IngestResult,
    status_code=status.HTTP_200_OK,
    responses={
        201: {"model": IngestResult, "description": "A new ticket was created"},
        401: {"model": ErrorResponse},
    },
)
def ingest(
    event: IngestEvent,
    response: Response,
    db: DbSession,
    project: Annotated[Project, Depends(get_current_project)],
) -> IngestResult:
    """Receive an error from the client. Requires the project key in the X-API-Key header.

    The server fingerprints the error and either creates a ticket (201), counts a repeat of an
    open ticket (200, action "updated") or reopens a resolved one as a regression (200,
    action "reopened").
    """
    outcome = ingest_event(db, project.id, event)
    if outcome.action == "created":
        response.status_code = status.HTTP_201_CREATED
    ticket = outcome.ticket
    return IngestResult(
        ticket_id=ticket.id,
        fingerprint=ticket.fingerprint,
        action=outcome.action,
        status=ticket.status,
        occurrence_count=ticket.occurrence_count,
        regression=outcome.regression,
        occurrence_stored=outcome.occurrence_stored,
    )
