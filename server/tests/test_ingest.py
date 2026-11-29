import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session

from app.core.security import generate_api_key
from app.db.models import Occurrence, Project, Ticket, TicketEvent
from app.schemas.ingest import IngestEvent
from app.services.dedup import MAX_OCCURRENCES_PER_TICKET, ingest_event
from tests.factories import BASE_TIME, event, frame

URL = "/api/v1/ingest"


def _occurrences(db: Session, ticket_id: int) -> int:
    return db.scalar(select(func.count()).where(Occurrence.ticket_id == ticket_id))


def _events(db: Session, ticket_id: int) -> list[str]:
    return list(
        db.scalars(
            select(TicketEvent.event_type)
            .where(TicketEvent.ticket_id == ticket_id)
            .order_by(TicketEvent.id)
        )
    )


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "tb_00000000_nope"}, {"X-API-Key": ""}])
def test_ingest_requires_a_valid_key(client: TestClient, headers: dict) -> None:
    response = client.post(URL, json=event(), headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_first_occurrence_creates_a_ticket(client: TestClient, project: dict, db: Session) -> None:
    response = client.post(URL, json=event(), headers=project["headers"])
    assert response.status_code == 201
    body = response.json()
    assert body["action"] == "created"
    assert body["status"] == "new"
    assert body["occurrence_count"] == 1
    assert len(body["fingerprint"]) == 16

    ticket = db.get(Ticket, body["ticket_id"])
    assert ticket.project_id == project["id"]
    assert ticket.title == "KeyError: 'region'"
    assert ticket.exception_type == "KeyError"
    assert ticket.severity == "medium"
    assert ticket.first_seen == ticket.last_seen
    assert ticket.search_vector is not None
    assert _occurrences(db, ticket.id) == 1
    assert _events(db, ticket.id) == ["created"]


def test_repeat_of_an_open_ticket_is_counted(
    client: TestClient, project: dict, db: Session
) -> None:
    first = client.post(URL, json=event(seconds=0), headers=project["headers"]).json()
    second = client.post(
        URL,
        json=event(
            message="'timeout'",
            seconds=30,
            frames=[
                frame("app/main.py", "main", 99, "run()"),
                frame("app/config.py", "get_setting", 77, "return SETTINGS[name]"),
            ],
        ),
        headers=project["headers"],
    )
    assert second.status_code == 200
    body = second.json()
    assert body["ticket_id"] == first["ticket_id"]
    assert body["action"] == "updated"
    assert body["occurrence_count"] == 2
    assert body["occurrence_stored"] is True

    ticket = db.get(Ticket, first["ticket_id"])
    assert ticket.last_seen - ticket.first_seen == timedelta(seconds=30)
    assert _occurrences(db, ticket.id) == 2


def test_duplicates_within_one_second_are_counted_not_stored(
    client: TestClient, project: dict, db: Session
) -> None:
    results = [
        client.post(URL, json=event(seconds=0.1 * i), headers=project["headers"]).json()
        for i in range(5)
    ]
    assert [r["occurrence_stored"] for r in results] == [True, False, False, False, False]
    assert results[-1]["occurrence_count"] == 5
    assert _occurrences(db, results[0]["ticket_id"]) == 1


def test_occurrences_are_capped_per_ticket(client: TestClient, project: dict, db: Session) -> None:
    total = MAX_OCCURRENCES_PER_TICKET + 10
    for i in range(total):
        last = client.post(URL, json=event(seconds=2 * i), headers=project["headers"]).json()
    assert last["occurrence_count"] == total
    assert _occurrences(db, last["ticket_id"]) == MAX_OCCURRENCES_PER_TICKET
    oldest = db.scalar(
        select(func.min(Occurrence.occurred_at)).where(Occurrence.ticket_id == last["ticket_id"])
    )
    # The 10 oldest were pruned; the newest 50 remain.
    assert oldest == BASE_TIME + timedelta(seconds=2 * 10)


@pytest.mark.parametrize("final_status", ["resolved", "closed"])
def test_occurrence_after_resolution_reopens_as_regression(
    client: TestClient, project: dict, db: Session, final_status: str
) -> None:
    ticket_id = client.post(URL, json=event(), headers=project["headers"]).json()["ticket_id"]
    client.post(
        f"/api/v1/tickets/{ticket_id}/resolution",
        json={"root_cause": "missing default", "fix_description": "use .get with default"},
    )
    if final_status == "closed":
        client.patch(f"/api/v1/tickets/{ticket_id}", json={"status": "closed"})

    response = client.post(URL, json=event(seconds=60), headers=project["headers"])
    body = response.json()
    assert body["action"] == "reopened"
    assert body["regression"] is True
    assert body["status"] == "new"

    ticket = db.get(Ticket, ticket_id)
    db.refresh(ticket)
    assert ticket.regression_count == 1
    assert ticket.resolved_at is None
    regression = db.scalar(
        select(TicketEvent).where(
            TicketEvent.ticket_id == ticket_id, TicketEvent.event_type == "regression"
        )
    )
    assert regression.old_value == final_status
    assert regression.new_value == "new"

    # Still open afterwards: the next repeat is a plain update, not another regression.
    again = client.post(URL, json=event(seconds=120), headers=project["headers"]).json()
    assert again["action"] == "updated"
    assert again["regression"] is False


def test_same_bug_in_two_projects_makes_two_tickets(client: TestClient, project: dict) -> None:
    other = client.post("/api/v1/projects", json={"name": "other"}).json()
    a = client.post(URL, json=event(), headers=project["headers"]).json()
    b = client.post(URL, json=event(), headers={"X-API-Key": other["api_key"]}).json()
    assert a["fingerprint"] == b["fingerprint"]
    assert a["ticket_id"] != b["ticket_id"]


def test_server_scrubs_secrets_from_unscrubbed_senders(
    client: TestClient, project: dict, db: Session
) -> None:
    payload = event(
        message="login failed password=hunter2",
        context={"api_key": "abc", "user": "ana", "nested": {"token": "xyz"}},
    )
    payload["stack_trace"] += "\nAuthorization: Bearer abcdefghijklmnop"
    ticket_id = client.post(URL, json=payload, headers=project["headers"]).json()["ticket_id"]
    occurrence = db.scalar(select(Occurrence).where(Occurrence.ticket_id == ticket_id))
    stored = f"{occurrence.message} {occurrence.stack_trace} {occurrence.context}"
    for secret in ("hunter2", "abcdefghijklmnop", "'abc'", "xyz"):
        assert secret not in stored
    assert occurrence.context["user"] == "ana"
    assert "hunter2" not in db.get(Ticket, ticket_id).title


def test_future_timestamps_are_clamped(client: TestClient, project: dict, db: Session) -> None:
    future = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    ticket_id = client.post(URL, json=event(occurred_at=future), headers=project["headers"]).json()[
        "ticket_id"
    ]
    assert db.get(Ticket, ticket_id).last_seen < datetime.now(UTC) + timedelta(minutes=1)


def test_log_events_dedup_by_message_template(client: TestClient, project: dict) -> None:
    def log_event(template: str, message: str, seconds: int) -> dict:
        return event(
            kind="log",
            exception_type="log.ERROR",
            message=message,
            message_template=template,
            frames=[frame("app/pay.py", "charge", 12, "log.error(...)")],
            seconds=seconds,
        )

    h = project["headers"]
    a = client.post(URL, json=log_event("timeout for %s", "timeout for 1", 0), headers=h).json()
    b = client.post(URL, json=log_event("timeout for %s", "timeout for 2", 5), headers=h).json()
    c = client.post(URL, json=log_event("declined for %s", "declined for 1", 9), headers=h).json()
    assert a["ticket_id"] == b["ticket_id"] != c["ticket_id"]


def test_stack_trace_without_frames_is_parsed(client: TestClient, project: dict) -> None:
    trace = """Traceback (most recent call last):
  File "/srv/app/users.py", line {line}, in load_user
    name = record["name"]
KeyError: 'name'"""
    h = project["headers"]
    a = client.post(
        URL, json={"exception_type": "KeyError", "stack_trace": trace.format(line=3)}, headers=h
    ).json()
    b = client.post(
        URL, json={"exception_type": "KeyError", "stack_trace": trace.format(line=9)}, headers=h
    ).json()
    c = client.post(URL, json=event(), headers=h).json()
    assert a["ticket_id"] == b["ticket_id"] != c["ticket_id"]


def test_unhandled_and_critical_events_get_higher_severity(
    client: TestClient, project: dict, db: Session
) -> None:
    h = project["headers"]
    crash = client.post(URL, json=event("RuntimeError", "x", handled=False), headers=h).json()
    critical = client.post(URL, json=event("OSError", "y", level="critical"), headers=h).json()
    assert db.get(Ticket, crash["ticket_id"]).severity == "high"
    assert db.get(Ticket, critical["ticket_id"]).severity == "critical"


def test_oversized_text_is_truncated_not_rejected(
    client: TestClient, project: dict, db: Session
) -> None:
    payload = event(message="m" * 50_000)
    payload["stack_trace"] = "s" * 200_000 + "\nKeyError: 'end'"
    response = client.post(URL, json=payload, headers=project["headers"])
    assert response.status_code == 201
    ticket_id = response.json()["ticket_id"]
    occurrence = db.scalar(select(Occurrence).where(Occurrence.ticket_id == ticket_id))
    assert len(occurrence.message) <= 10_000
    assert occurrence.stack_trace.endswith("KeyError: 'end'")
    assert len(db.get(Ticket, ticket_id).title) <= 200


def test_invalid_payload_uses_the_error_format(client: TestClient, project: dict) -> None:
    response = client.post(URL, json={"message": "no type"}, headers=project["headers"])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_concurrent_first_reports_make_one_ticket(engine: Engine) -> None:
    """Real commits from parallel sessions: the unique index plus ON CONFLICT must hold."""
    key = generate_api_key()
    with Session(engine) as setup:
        project = Project(name="race", api_key_prefix=key.prefix, api_key_hash=key.hash)
        setup.add(project)
        setup.commit()
        project_id = project.id

    workers = 8
    barrier = threading.Barrier(workers)
    errors: list[BaseException] = []

    def report(i: int) -> None:
        try:
            with Session(engine) as session:
                barrier.wait()
                ingest_event(session, project_id, IngestEvent(**event(seconds=2 * i)))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=report, args=(i,)) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    try:
        assert errors == []
        with Session(engine) as check:
            tickets = check.scalars(select(Ticket).where(Ticket.project_id == project_id)).all()
            assert len(tickets) == 1
            assert tickets[0].occurrence_count == workers
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Project).where(Project.id == project_id))
            cleanup.commit()
