"""Ingest: turn one error report into a new ticket, a counted repeat, or a regression.

On each incoming error (spec, "Error capture and deduplication"):

- fingerprint found, ticket open (New or Investigating): count it, update last_seen and store
  the occurrence;
- fingerprint found, ticket Resolved or Closed: reopen it as New, log a 'regression' event and
  bump regression_count;
- fingerprint not found: create the ticket.

Storage is bounded two ways: an occurrence within one second of the ticket's last one is
counted but not stored (so a tight loop cannot fill the database), and only the newest
MAX_OCCURRENCES_PER_TICKET rows are kept per ticket.

Concurrency: the ticket row is locked with SELECT ... FOR UPDATE, and creation uses
INSERT ... ON CONFLICT DO NOTHING on the (project_id, fingerprint) unique index, so two
simultaneous first reports of the same bug still make exactly one ticket.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Occurrence, Severity, Ticket, TicketEvent, TicketStatus
from app.schemas.ingest import IngestEvent
from app.services.fingerprint import Frame, compute_fingerprint, select_frames
from app.services.scrubber import scrub, scrub_text
from app.services.search_index import refresh_search_vector
from app.services.traceback_parser import parse_frames

MAX_OCCURRENCES_PER_TICKET = 50
DUPLICATE_WINDOW = timedelta(seconds=1)
MAX_MESSAGE_CHARS = 10_000
MAX_STACK_TRACE_CHARS = 64_000
MAX_TITLE_CHARS = 200
# Client clocks drift; an event "from the future" is treated as happening now.
MAX_CLOCK_SKEW = timedelta(minutes=5)

OPEN_STATUSES = frozenset({TicketStatus.NEW.value, TicketStatus.INVESTIGATING.value})


@dataclass
class IngestOutcome:
    ticket: Ticket
    action: Literal["created", "updated", "reopened"]
    regression: bool
    occurrence_stored: bool


@dataclass
class _Prepared:
    fingerprint: str
    exception_type: str
    message: str
    stack_trace: str
    occurred_at: datetime
    environment: str | None
    context: dict[str, Any]
    frames: list[Frame]


def _truncate_tail(text: str, limit: int) -> str:
    # Keep the end of a stack trace: that is where the error was raised.
    if len(text) <= limit:
        return text
    return "... [truncated] ...\n" + text[-limit:]


def _occurred_at(value: datetime | None, now: datetime) -> datetime:
    if value is None:
        return now
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return now if value > now + MAX_CLOCK_SKEW else value


def _prepare(event: IngestEvent, now: datetime) -> _Prepared:
    frames = [
        Frame(
            filename=f.filename,
            function=f.function,
            in_app=f.in_app,
            context_line=scrub_text(f.context_line) if f.context_line else None,
        )
        for f in event.frames
    ]
    if not frames and event.stack_trace:
        frames = [
            Frame(f.filename, f.function, f.in_app, scrub_text(f.context_line or "") or None)
            for f in parse_frames(event.stack_trace)
        ]
    message = scrub_text(event.message[:MAX_MESSAGE_CHARS])
    template: str | None = None
    if event.kind == "log":
        template = scrub_text(event.message_template or event.message)
    elif not frames:
        # Nothing to locate the bug by; fall back to the (normalised) message.
        template = message
    fingerprint = compute_fingerprint(event.exception_type, frames, template)

    context = scrub(event.context)
    context["tracebook"] = {
        "kind": event.kind,
        "handled": event.handled,
        "level": event.level,
        # Kept so fingerprints can be recomputed if the algorithm changes.
        "frames": [f.model_dump() for f in event.frames[-MAX_OCCURRENCES_PER_TICKET:]],
    }
    context = scrub(context)
    return _Prepared(
        fingerprint=fingerprint,
        exception_type=event.exception_type.strip(),
        message=message,
        stack_trace=scrub_text(_truncate_tail(event.stack_trace, MAX_STACK_TRACE_CHARS)),
        occurred_at=_occurred_at(event.occurred_at, now),
        environment=event.environment,
        context=context,
        frames=frames,
    )


def _title(prepared: _Prepared) -> str:
    lines = prepared.message.strip().splitlines()
    first_line = lines[0].strip() if lines else ""
    if first_line:
        title = f"{prepared.exception_type}: {first_line}"
    else:
        chosen = select_frames(prepared.frames, limit=1)
        title = (
            f"{prepared.exception_type} in {chosen[0].function}"
            if chosen
            else prepared.exception_type
        )
    if len(title) > MAX_TITLE_CHARS:
        title = title[: MAX_TITLE_CHARS - 3] + "..."
    return title


def _initial_severity(event: IngestEvent) -> str:
    if event.severity is not None:
        return event.severity.value
    if (event.level or "").lower() in ("critical", "fatal"):
        return Severity.CRITICAL.value
    if not event.handled:
        return Severity.HIGH.value  # it crashed the process or thread
    return Severity.MEDIUM.value


def _store_occurrence(db: Session, ticket_id: int, prepared: _Prepared) -> None:
    db.add(
        Occurrence(
            ticket_id=ticket_id,
            occurred_at=prepared.occurred_at,
            message=prepared.message,
            stack_trace=prepared.stack_trace,
            environment=prepared.environment,
            context=prepared.context,
        )
    )


def _prune_occurrences(db: Session, ticket: Ticket) -> None:
    # occurrence_count is an upper bound on stored rows, so most calls skip the DELETE.
    if ticket.occurrence_count <= MAX_OCCURRENCES_PER_TICKET:
        return
    keep = (
        select(Occurrence.id)
        .where(Occurrence.ticket_id == ticket.id)
        .order_by(Occurrence.occurred_at.desc(), Occurrence.id.desc())
        .limit(MAX_OCCURRENCES_PER_TICKET)
    )
    db.execute(
        delete(Occurrence).where(Occurrence.ticket_id == ticket.id, Occurrence.id.not_in(keep))
    )


def _lock_ticket(db: Session, project_id: int, fingerprint: str) -> Ticket | None:
    return db.scalar(
        select(Ticket)
        .where(Ticket.project_id == project_id, Ticket.fingerprint == fingerprint)
        .with_for_update()
    )


def _create(
    db: Session, project_id: int, event: IngestEvent, prepared: _Prepared, now: datetime
) -> int | None:
    """Insert the ticket. Returns None if another request created it first."""
    ticket_id = db.scalar(
        pg_insert(Ticket)
        .values(
            project_id=project_id,
            fingerprint=prepared.fingerprint,
            title=_title(prepared),
            exception_type=prepared.exception_type,
            status=TicketStatus.NEW.value,
            severity=_initial_severity(event),
            opened_at=now,
            first_seen=prepared.occurred_at,
            last_seen=prepared.occurred_at,
            occurrence_count=1,
        )
        .on_conflict_do_nothing(index_elements=["project_id", "fingerprint"])
        .returning(Ticket.id)
    )
    if ticket_id is None:
        return None
    db.add(TicketEvent(ticket_id=ticket_id, event_type="created", new_value="new"))
    _store_occurrence(db, ticket_id, prepared)
    db.flush()
    refresh_search_vector(db, ticket_id)
    return ticket_id


def ingest_event(
    db: Session, project_id: int, event: IngestEvent, now: datetime | None = None
) -> IngestOutcome:
    now = now or datetime.now(UTC)
    prepared = _prepare(event, now)

    ticket = _lock_ticket(db, project_id, prepared.fingerprint)
    if ticket is None:
        ticket_id = _create(db, project_id, event, prepared, now)
        if ticket_id is not None:
            db.commit()
            created = db.get(Ticket, ticket_id, populate_existing=True)
            assert created is not None  # noqa: S101 - just inserted in this transaction
            return IngestOutcome(created, "created", regression=False, occurrence_stored=True)
        # Lost a race with a concurrent first report: fall through and update that ticket.
        ticket = _lock_ticket(db, project_id, prepared.fingerprint)
        assert ticket is not None  # noqa: S101 - the conflicting row exists

    ticket.occurrence_count += 1
    ticket.first_seen = min(ticket.first_seen, prepared.occurred_at)
    previous_last_seen = ticket.last_seen
    ticket.last_seen = max(ticket.last_seen, prepared.occurred_at)

    if ticket.status not in OPEN_STATUSES:
        old_status = ticket.status
        ticket.status = TicketStatus.NEW.value
        ticket.resolved_at = None
        ticket.regression_count += 1
        db.add(
            TicketEvent(
                ticket_id=ticket.id,
                event_type="regression",
                old_value=old_status,
                new_value=TicketStatus.NEW.value,
                note=f"Reopened: the error occurred again after the ticket was {old_status}.",
            )
        )
        _store_occurrence(db, ticket.id, prepared)
        db.flush()
        refresh_search_vector(db, ticket.id)
        _prune_occurrences(db, ticket)
        db.commit()
        return IngestOutcome(ticket, "reopened", regression=True, occurrence_stored=True)

    stored = abs(prepared.occurred_at - previous_last_seen) >= DUPLICATE_WINDOW
    if stored:
        _store_occurrence(db, ticket.id, prepared)
        db.flush()
        _prune_occurrences(db, ticket)
    db.commit()
    return IngestOutcome(ticket, "updated", regression=False, occurrence_stored=stored)
