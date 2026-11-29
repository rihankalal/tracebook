from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Ticket
from tests.factories import BASE_TIME, event, frame

INGEST = "/api/v1/ingest"
TICKETS = "/api/v1/tickets"


def _ingest(client: TestClient, project: dict, **kwargs) -> int:
    return client.post(INGEST, json=event(**kwargs), headers=project["headers"]).json()["ticket_id"]


def _bug(name: str) -> list[dict]:
    return [frame(f"app/{name}.py", name, 1, f"{name}()")]


@pytest.fixture
def seeded(client: TestClient, project: dict, db: Session) -> dict[str, int]:
    """Three tickets with different statuses, severities and times."""
    ids = {
        "config": _ingest(client, project, message="'region' missing in config"),
        "db": _ingest(
            client,
            project,
            exception_type="OperationalError",
            message="could not connect to server",
            frames=_bug("db"),
            seconds=3600,
            handled=False,
        ),
        "math": _ingest(
            client,
            project,
            exception_type="ZeroDivisionError",
            message="division by zero",
            frames=_bug("stats"),
            seconds=7200,
        ),
    }
    for _ in range(3):  # make "math" the most frequent
        _ingest(
            client,
            project,
            exception_type="ZeroDivisionError",
            message="division by zero",
            frames=_bug("stats"),
            seconds=7200 + 10 * (_ + 1),
        )
    client.patch(f"{TICKETS}/{ids['db']}", json={"status": "investigating"})
    client.post(
        f"{TICKETS}/{ids['math']}/resolution",
        json={"root_cause": "empty sample list", "fix_description": "guard with if not values"},
    )
    return ids


def _ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_list_defaults_to_most_recent_activity(client: TestClient, seeded: dict) -> None:
    body = client.get(TICKETS).json()
    assert body["total"] == 3
    assert [i["id"] for i in body["items"]] == [seeded["math"], seeded["db"], seeded["config"]]
    assert body["limit"] == 20 and body["offset"] == 0


def test_filter_by_status_and_severity(client: TestClient, seeded: dict) -> None:
    assert _ids(client.get(TICKETS, params={"status": "investigating"})) == [seeded["db"]]
    both = client.get(TICKETS, params=[("status", "new"), ("status", "resolved")])
    assert sorted(_ids(both)) == sorted([seeded["config"], seeded["math"]])
    assert _ids(client.get(TICKETS, params={"severity": "high"})) == [seeded["db"]]
    assert client.get(TICKETS, params={"status": "bogus"}).status_code == 422


def test_filter_by_project(client: TestClient, project: dict, seeded: dict) -> None:
    other = client.post("/api/v1/projects", json={"name": "other"}).json()
    client.post(INGEST, json=event(), headers={"X-API-Key": other["api_key"]})
    assert len(_ids(client.get(TICKETS, params={"project_id": project["id"]}))) == 3
    assert len(_ids(client.get(TICKETS, params={"project_id": other["id"]}))) == 1


def test_filter_by_date_range(client: TestClient, seeded: dict) -> None:
    params = {
        "date_from": (BASE_TIME + timedelta(minutes=30)).isoformat(),
        "date_to": (BASE_TIME + timedelta(minutes=90)).isoformat(),
    }
    assert _ids(client.get(TICKETS, params=params)) == [seeded["db"]]
    first_seen = {
        "date_field": "first_seen",
        "date_from": (BASE_TIME + timedelta(hours=2)).isoformat(),
    }
    assert _ids(client.get(TICKETS, params=first_seen)) == [seeded["math"]]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("connect server", "db"),  # words from the message
        ("OperationalError", "db"),  # exception type
        ("'region'", "config"),  # exact fragment, matched on the title
        ("guard values", "math"),  # words only present in the resolution
    ],
)
def test_text_search(client: TestClient, seeded: dict, query: str, expected: str) -> None:
    assert _ids(client.get(TICKETS, params={"q": query})) == [seeded[expected]]


def test_search_by_fingerprint(client: TestClient, seeded: dict, db: Session) -> None:
    fingerprint = db.get(Ticket, seeded["db"]).fingerprint
    assert _ids(client.get(TICKETS, params={"q": fingerprint})) == [seeded["db"]]


def test_sort_and_paginate(client: TestClient, seeded: dict) -> None:
    by_count = _ids(client.get(TICKETS, params={"sort": "occurrence_count"}))
    assert by_count[0] == seeded["math"]
    page = client.get(TICKETS, params={"limit": 2, "offset": 2}).json()
    assert page["total"] == 3
    assert [i["id"] for i in page["items"]] == [seeded["config"]]
    assert client.get(TICKETS, params={"limit": 0}).status_code == 422
    assert client.get(TICKETS, params={"limit": 101}).status_code == 422


def test_regression_filter(client: TestClient, project: dict, seeded: dict) -> None:
    assert _ids(client.get(TICKETS, params={"regression": True})) == []
    _ingest(
        client,
        project,
        exception_type="ZeroDivisionError",
        message="division by zero",
        frames=_bug("stats"),
        seconds=99_999,
    )
    assert _ids(client.get(TICKETS, params={"regression": True})) == [seeded["math"]]


def test_ticket_detail(client: TestClient, seeded: dict) -> None:
    body = client.get(f"{TICKETS}/{seeded['math']}").json()
    assert body["project_name"] == "test-project"
    assert body["status"] == "resolved"
    assert body["occurrence_count"] == 4
    assert body["resolution"]["root_cause"] == "empty sample list"
    assert body["time_to_resolve_seconds"] >= 0
    assert [e["event_type"] for e in body["events"]] == ["created", "status_changed"]
    times = [o["occurred_at"] for o in body["occurrences"]]
    assert times == sorted(times, reverse=True)
    assert body["occurrences"][0]["context"]["tracebook"]["kind"] == "exception"


def test_unknown_ticket_is_404(client: TestClient) -> None:
    response = client.get(f"{TICKETS}/999999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert client.patch(f"{TICKETS}/999999", json={"note": "x"}).status_code == 404
    resolution = {"root_cause": "a", "fix_description": "b"}
    assert client.post(f"{TICKETS}/999999/resolution", json=resolution).status_code == 404


def test_patch_records_every_change(client: TestClient, seeded: dict) -> None:
    url = f"{TICKETS}/{seeded['config']}"
    client.patch(url, json={"status": "investigating", "note": "looking at the loader"})
    client.patch(url, json={"severity": "critical"})
    client.patch(url, json={"note": "it is the env file"})
    client.patch(url, json={"status": "investigating"})  # no-op: no event
    events = client.get(url).json()["events"]
    assert [(e["event_type"], e["old_value"], e["new_value"], e["note"]) for e in events] == [
        ("created", None, "new", None),
        ("status_changed", "new", "investigating", "looking at the loader"),
        ("severity_changed", "medium", "critical", None),
        ("comment", None, None, "it is the env file"),
    ]


def test_patch_cannot_resolve_without_a_note(client: TestClient, seeded: dict) -> None:
    response = client.patch(f"{TICKETS}/{seeded['config']}", json={"status": "resolved"})
    assert response.status_code == 422
    assert client.patch(f"{TICKETS}/{seeded['config']}", json={}).status_code == 422


def test_manual_reopen_clears_resolved_at(client: TestClient, seeded: dict) -> None:
    url = f"{TICKETS}/{seeded['math']}"
    assert client.get(url).json()["resolved_at"] is not None
    body = client.patch(url, json={"status": "investigating", "note": "fix did not hold"}).json()
    assert body["status"] == "investigating"
    assert body["resolved_at"] is None
    assert body["events"][-1]["event_type"] == "reopened"


def test_resolution_marks_resolved_and_a_second_note_keeps_the_date(
    client: TestClient, seeded: dict
) -> None:
    url = f"{TICKETS}/{seeded['config']}/resolution"
    first = client.post(
        url,
        json={"root_cause": "no default", "fix_description": "add default", "commit_ref": "abc123"},
    )
    assert first.status_code == 201
    body = first.json()
    assert body["status"] == "resolved"
    resolved_at = body["resolved_at"]
    assert body["resolution"]["commit_ref"] == "abc123"

    second = client.post(url, json={"root_cause": "really: env", "fix_description": "load .env"})
    body = second.json()
    assert body["resolved_at"] == resolved_at
    assert body["resolution"]["root_cause"] == "really: env"
    assert body["events"][-1]["event_type"] == "resolution_updated"


def test_resolution_requires_text(client: TestClient, seeded: dict) -> None:
    url = f"{TICKETS}/{seeded['config']}/resolution"
    assert client.post(url, json={"root_cause": "", "fix_description": "x"}).status_code == 422


def test_ticket_routes_respect_the_admin_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    get_settings.cache_clear()
    assert client.get(TICKETS).status_code == 401
    assert client.get(TICKETS, headers={"X-Admin-Token": "s3cret"}).status_code == 200
