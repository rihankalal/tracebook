"""Ticket lifecycle: New -> Investigating -> Resolved -> Closed, with an audit trail.

Every change writes a ticket_events row. Resolving needs a resolution note (root cause and
fix), so it happens through add_resolution, not a plain status change. A Resolved ticket with
no recurrence for 7 days is closed by close_stale_resolved (``python -m app.cli
close-resolved``). A new occurrence of a Resolved or Closed ticket reopens it as a regression;
that path lives in services/dedup.py.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Resolution, Ticket, TicketEvent, TicketStatus

QUIET_PERIOD = timedelta(days=7)

NEW = TicketStatus.NEW.value
INVESTIGATING = TicketStatus.INVESTIGATING.value
RESOLVED = TicketStatus.RESOLVED.value
CLOSED = TicketStatus.CLOSED.value

# Status changes allowed through PATCH. Resolved is reached only by adding a resolution.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    NEW: frozenset({INVESTIGATING, CLOSED}),
    INVESTIGATING: frozenset({NEW, CLOSED}),
    RESOLVED: frozenset({NEW, INVESTIGATING, CLOSED}),
    CLOSED: frozenset({NEW, INVESTIGATING}),
}


class LifecycleError(ValueError):
    """A requested change is not allowed from the ticket's current state."""


def _event(
    db: Session,
    ticket: Ticket,
    event_type: str,
    old: str | None = None,
    new: str | None = None,
    note: str | None = None,
) -> None:
    db.add(
        TicketEvent(
            ticket_id=ticket.id, event_type=event_type, old_value=old, new_value=new, note=note
        )
    )


def update_ticket(
    db: Session,
    ticket: Ticket,
    *,
    status: str | None = None,
    severity: str | None = None,
    note: str | None = None,
) -> None:
    """Apply a PATCH. The caller commits."""
    note_recorded = False

    if status is not None and status != ticket.status:
        if status == RESOLVED:
            raise LifecycleError("Resolve a ticket with POST /tickets/{id}/resolution")
        if status not in ALLOWED_TRANSITIONS[ticket.status]:
            raise LifecycleError(f"Cannot move a ticket from {ticket.status} to {status}")
        old = ticket.status
        reopening = old in (RESOLVED, CLOSED) and status in (NEW, INVESTIGATING)
        ticket.status = status
        if reopening:
            ticket.resolved_at = None
        _event(db, ticket, "reopened" if reopening else "status_changed", old, status, note)
        note_recorded = note is not None

    if severity is not None and severity != ticket.severity:
        old = ticket.severity
        ticket.severity = severity
        _event(db, ticket, "severity_changed", old, severity, None if note_recorded else note)
        note_recorded = note_recorded or note is not None

    if note is not None and not note_recorded:
        _event(db, ticket, "comment", note=note)


def add_resolution(
    db: Session,
    ticket: Ticket,
    *,
    root_cause: str,
    fix_description: str,
    commit_ref: str | None,
    now: datetime | None = None,
) -> Resolution:
    """Save a resolution note and mark the ticket Resolved. The caller commits.

    On a ticket that is already Resolved or Closed, the note is added as the newest
    resolution and the status and resolved_at stay as they are.
    """
    now = now or datetime.now(UTC)
    resolution = Resolution(
        ticket_id=ticket.id,
        root_cause=root_cause.strip(),
        fix_description=fix_description.strip(),
        commit_ref=commit_ref.strip() if commit_ref else None,
    )
    db.add(resolution)
    if ticket.status in (NEW, INVESTIGATING):
        old = ticket.status
        ticket.status = RESOLVED
        ticket.resolved_at = now
        _event(db, ticket, "status_changed", old, RESOLVED, "Resolution recorded")
    else:
        _event(db, ticket, "resolution_updated", note="New resolution note added")
    return resolution


def close_stale_resolved(
    db: Session, now: datetime | None = None, quiet: timedelta = QUIET_PERIOD
) -> int:
    """Close Resolved tickets with no occurrence for ``quiet`` since they were resolved."""
    now = now or datetime.now(UTC)
    cutoff = now - quiet
    stale = db.scalars(
        select(Ticket)
        .where(
            Ticket.status == RESOLVED,
            func.greatest(Ticket.resolved_at, Ticket.last_seen) <= cutoff,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for ticket in stale:
        ticket.status = CLOSED
        _event(
            db,
            ticket,
            "status_changed",
            RESOLVED,
            CLOSED,
            f"Auto-closed: no recurrence for {quiet.days} days",
        )
    db.commit()
    return len(stale)
