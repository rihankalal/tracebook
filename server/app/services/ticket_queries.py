"""Read-side queries for the tickets API: filtered, searchable, paginated lists and detail."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Occurrence, Resolution, Ticket, TicketEvent
from app.services.search_index import tsquery

DateField = Literal["last_seen", "first_seen", "opened_at", "resolved_at"]
SortField = Literal["relevance", "last_seen", "opened_at", "occurrence_count"]
MAX_OCCURRENCES_SHOWN = 50


@dataclass
class TicketFilters:
    project_id: int | None = None
    statuses: list[str] | None = None
    severities: list[str] | None = None
    date_field: DateField = "last_seen"
    date_from: datetime | None = None
    date_to: datetime | None = None
    q: str | None = None
    regression: bool | None = None


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _conditions(filters: TicketFilters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if filters.project_id is not None:
        conditions.append(Ticket.project_id == filters.project_id)
    if filters.statuses:
        conditions.append(Ticket.status.in_(filters.statuses))
    if filters.severities:
        conditions.append(Ticket.severity.in_(filters.severities))
    column = getattr(Ticket, filters.date_field)
    if filters.date_from is not None:
        conditions.append(column >= filters.date_from)
    if filters.date_to is not None:
        conditions.append(column <= filters.date_to)
    if filters.regression is True:
        conditions.append(Ticket.regression_count > 0)
    elif filters.regression is False:
        conditions.append(Ticket.regression_count == 0)
    if filters.q:
        # Full-text search for words, plus a substring match on the title for exact error
        # fragments (quoted keys, file names) that the text parser splits or stems.
        conditions.append(
            or_(
                Ticket.search_vector.op("@@")(tsquery(filters.q)),
                Ticket.title.ilike(f"%{_escape_like(filters.q)}%", escape="\\"),
                Ticket.fingerprint == filters.q.strip(),
            )
        )
    return conditions


def list_tickets(
    db: Session,
    filters: TicketFilters,
    *,
    sort: SortField | None,
    limit: int,
    offset: int,
) -> tuple[list[Ticket], int]:
    conditions = _conditions(filters)
    total = db.scalar(select(func.count()).select_from(Ticket).where(*conditions)) or 0

    query: Select[tuple[Ticket]] = select(Ticket).where(*conditions)
    sort = sort or ("relevance" if filters.q else "last_seen")
    if sort == "relevance" and filters.q:
        rank = func.coalesce(func.ts_rank_cd(Ticket.search_vector, tsquery(filters.q)), 0)
        query = query.order_by(rank.desc(), Ticket.last_seen.desc())
    elif sort == "opened_at":
        query = query.order_by(Ticket.opened_at.desc())
    elif sort == "occurrence_count":
        query = query.order_by(Ticket.occurrence_count.desc(), Ticket.last_seen.desc())
    else:
        query = query.order_by(Ticket.last_seen.desc())
    query = query.order_by(Ticket.id.desc()).limit(limit).offset(offset)
    return list(db.scalars(query)), total


def recent_occurrences(db: Session, ticket_id: int) -> list[Occurrence]:
    return list(
        db.scalars(
            select(Occurrence)
            .where(Occurrence.ticket_id == ticket_id)
            .order_by(Occurrence.occurred_at.desc(), Occurrence.id.desc())
            .limit(MAX_OCCURRENCES_SHOWN)
        )
    )


def ticket_events(db: Session, ticket_id: int) -> list[TicketEvent]:
    return list(
        db.scalars(
            select(TicketEvent)
            .where(TicketEvent.ticket_id == ticket_id)
            .order_by(TicketEvent.created_at, TicketEvent.id)
        )
    )


def latest_resolution(db: Session, ticket_id: int) -> Resolution | None:
    return db.scalar(
        select(Resolution)
        .where(Resolution.ticket_id == ticket_id)
        .order_by(Resolution.created_at.desc(), Resolution.id.desc())
        .limit(1)
    )
