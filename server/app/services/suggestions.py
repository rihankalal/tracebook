"""Similar past tickets for a ticket, and the auto-suggestion recorded when a ticket is created.

The suggestion is retrieval only, with no LLM call: "Similar to #12 (KeyError: 'region'),
fixed by: ...". It is fast, cannot invent anything, and is stored as a ``suggestion`` event in
the ticket's audit trail, so it shows up in GET /tickets/{id} without another request.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Ticket, TicketEvent
from app.services.embeddings import Embedder
from app.services.indexing import latest_occurrence, occurrence_frames
from app.services.retrieval import RetrievalResult, retrieve
from app.services.text_cleaning import trace_keywords
from app.services.ticket_queries import latest_resolution

SUGGESTION_EVENT = "suggestion"
MAX_SUGGESTIONS = 3
MAX_FIX_CHARS = 200


def ticket_query(db: Session, ticket: Ticket) -> str:
    """What a ticket "asks" when looking for similar ones: its error and where it happened."""
    occurrence = latest_occurrence(db, ticket.id)
    lines = occurrence.message.strip().splitlines() if occurrence else []
    message = lines[0] if lines else ""
    parts = [ticket.title]
    if message and message not in ticket.title:
        parts.append(message)
    trace = trace_keywords(occurrence_frames(occurrence))
    if trace:
        parts.append(trace)
    return "\n".join(parts)


def similar_tickets(
    db: Session,
    embedder: Embedder,
    ticket: Ticket,
    *,
    threshold: float | None = None,
    project_id: int | None = None,
) -> RetrievalResult:
    """Hybrid retrieval with this ticket as the query, excluding the ticket itself."""
    return retrieve(
        db,
        embedder,
        ticket_query(db, ticket),
        threshold=get_settings().retrieval_min_confidence if threshold is None else threshold,
        project_id=project_id,
        exclude=[ticket.id],
    )


def _shorten(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def record_suggestions(db: Session, ticket_id: int, embedder: Embedder) -> TicketEvent | None:
    """Add a ``suggestion`` event naming similar past tickets. The caller commits.

    Resolved matches come first because they carry a fix. Nothing is recorded when no match
    clears the confidence threshold.
    """
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        return None
    matches = similar_tickets(db, embedder, ticket).matches
    matches.sort(key=lambda h: not h.has_resolution)  # stable: keeps rank order otherwise
    matches = matches[:MAX_SUGGESTIONS]
    if not matches:
        return None

    ids = [m.ticket_id for m in matches]
    titles = dict(
        db.execute(select(Ticket.id, Ticket.title).where(Ticket.id.in_(ids))).tuples().all()
    )
    lines = []
    for match in matches:
        line = f"Similar to #{match.ticket_id} ({_shorten(titles.get(match.ticket_id, ''), 80)})"
        resolution = latest_resolution(db, match.ticket_id) if match.has_resolution else None
        if resolution is not None:
            line += f", fixed by: {_shorten(resolution.fix_description, MAX_FIX_CHARS)}"
        lines.append(f"{line} [confidence {match.confidence:.2f}]")
    event = TicketEvent(
        ticket_id=ticket_id,
        event_type=SUGGESTION_EVENT,
        new_value=",".join(str(m.ticket_id) for m in matches),
        note="\n".join(lines),
    )
    db.add(event)
    return event
