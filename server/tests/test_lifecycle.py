from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Ticket, TicketEvent
from app.services.lifecycle import (
    ALLOWED_TRANSITIONS,
    LifecycleError,
    close_stale_resolved,
    update_ticket,
)
from tests.factories import event


def _ticket(client: TestClient, project: dict, db: Session) -> Ticket:
    body = client.post("/api/v1/ingest", json=event(), headers=project["headers"]).json()
    return db.get(Ticket, body["ticket_id"])


def test_resolved_is_never_a_plain_transition() -> None:
    assert all("resolved" not in targets for targets in ALLOWED_TRANSITIONS.values())


def test_service_rejects_resolving_without_a_note(
    client: TestClient, project: dict, db: Session
) -> None:
    ticket = _ticket(client, project, db)
    with pytest.raises(LifecycleError):
        update_ticket(db, ticket, status="resolved")


def test_service_rejects_unknown_transitions(
    client: TestClient, project: dict, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _ticket(client, project, db)
    monkeypatch.setitem(ALLOWED_TRANSITIONS, "new", frozenset())
    with pytest.raises(LifecycleError):
        update_ticket(db, ticket, status="closed")


def test_resolved_tickets_close_after_seven_quiet_days(
    client: TestClient, project: dict, db: Session
) -> None:
    ticket = _ticket(client, project, db)
    client.post(
        f"/api/v1/tickets/{ticket.id}/resolution",
        json={"root_cause": "x", "fix_description": "y"},
    )
    db.refresh(ticket)
    resolved_at = ticket.resolved_at

    assert close_stale_resolved(db, now=resolved_at + timedelta(days=6)) == 0
    assert close_stale_resolved(db, now=resolved_at + timedelta(days=7, minutes=1)) == 1
    db.refresh(ticket)
    assert ticket.status == "closed"
    assert ticket.resolved_at == resolved_at  # time to resolve is preserved
    last = db.scalars(
        select(TicketEvent).where(TicketEvent.ticket_id == ticket.id).order_by(TicketEvent.id)
    ).all()[-1]
    assert (last.old_value, last.new_value) == ("resolved", "closed")
    assert "7 days" in last.note


def test_open_tickets_are_not_auto_closed(client: TestClient, project: dict, db: Session) -> None:
    _ticket(client, project, db)
    assert close_stale_resolved(db, now=datetime.now(UTC) + timedelta(days=30)) == 0
