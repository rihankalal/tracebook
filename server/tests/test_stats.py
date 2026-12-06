from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import ChatLog
from app.services.stats import Window, category
from tests.factories import event, frame

INGEST = "/api/v1/ingest"
OVERVIEW = "/api/v1/stats/overview"
INSIGHTS = "/api/v1/stats/insights"


def _at(hours_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()


def _send(client: TestClient, project: dict, name: str, hours_ago: float, **kwargs) -> int:
    payload = event(
        frames=[frame(f"app/{name}.py", name, 1, f"{name}()")],
        occurred_at=_at(hours_ago),
        **kwargs,
    )
    response = client.post(INGEST, json=payload, headers=project["headers"])
    assert response.status_code in (200, 201), response.text
    return response.json()["ticket_id"]


@pytest.fixture
def activity(client: TestClient, project: dict) -> dict[str, int]:
    """Three bugs: one noisy, one resolved, one that regressed."""
    ids = {}
    for i in range(4):
        ids["noisy"] = _send(client, project, "noisy", 2 + i, exception_type="KeyError")
    ids["fixed"] = _send(
        client, project, "fixed", 30, exception_type="requests.exceptions.ConnectionError"
    )
    ids["back"] = _send(client, project, "back", 50, exception_type="ConnectionError")
    for ticket in ("fixed", "back"):
        client.post(
            f"/api/v1/tickets/{ids[ticket]}/resolution",
            json={"root_cause": "cause", "fix_description": "fix"},
        )
    _send(client, project, "back", 1, exception_type="ConnectionError")  # regression
    return ids


def test_overview_counts_open_tickets_and_top_recurring(
    client: TestClient, project: dict, activity: dict[str, int]
):
    body = client.get(OVERVIEW).json()
    assert body["status"] == {
        "new": 2,
        "investigating": 0,
        "resolved": 1,
        "closed": 0,
        "open": 2,
    }
    assert body["top_recurring"][0]["id"] == activity["noisy"]
    assert body["top_recurring"][0]["occurrence_count"] == 4
    [row] = body["projects"]
    assert row["name"] == "test-project"
    assert (row["tickets"], row["open"], row["regressed"], row["occurrences"]) == (3, 2, 1, 7)


def test_overview_mean_time_to_resolve_uses_resolved_tickets_only(
    client: TestClient, activity: dict[str, int]
):
    ttr = client.get(OVERVIEW).json()["time_to_resolve"]
    # Only "fixed" is still resolved; "back" regressed and has no resolved_at any more.
    assert ttr["resolved_tickets"] == 1
    assert ttr["mean_seconds"] == pytest.approx(ttr["median_seconds"])
    assert ttr["mean_seconds"] > 0


def test_errors_per_day_fills_empty_days(client: TestClient, activity: dict[str, int]):
    body = client.get(OVERVIEW, params={"days": 7}).json()
    days = body["errors_per_day"]
    assert len(days) == 7
    assert days[-1]["day"] == datetime.now(UTC).date().isoformat()
    assert sum(d["occurrences"] for d in days) == 7
    assert sum(d["new_tickets"] for d in days) == 3


def test_project_filter_and_unknown_project(client: TestClient, activity: dict[str, int]):
    other = client.post("/api/v1/projects", json={"name": "quiet"}).json()
    body = client.get(OVERVIEW, params={"project_id": other["id"]}).json()
    assert body["status"]["open"] == 0
    assert body["top_recurring"] == []
    assert [p["name"] for p in body["projects"]] == ["quiet"]
    assert client.get(OVERVIEW, params={"project_id": 999_999}).status_code == 404


def test_insights(client: TestClient, db: Session, activity: dict[str, int]):
    db.add_all(
        [
            ChatLog(question="q1", answer="a", mode="history", feedback=1),
            ChatLog(question="q2", answer="a", mode="general", feedback=-1),
            ChatLog(question="q3", answer="a", mode="history"),
            ChatLog(question="q4", answer="a", mode="general"),
        ]
    )
    db.flush()
    body = client.get(INSIGHTS).json()
    assert body["regressions"]["tickets"] == 1
    assert body["regressions"]["top"][0]["id"] == activity["back"]
    assert len(body["busiest_hours"]) == 24
    assert sum(h["occurrences"] for h in body["busiest_hours"]) == 7
    # requests.exceptions.ConnectionError and ConnectionError are one category.
    assert body["categories"][0] == {"category": "ConnectionError", "tickets": 2, "occurrences": 3}
    assert body["chat"] == {
        "questions": 4,
        "with_feedback": 2,
        "thumbs_up": 1,
        "thumbs_down": 1,
        "feedback_rate": 0.5,
        "positive_rate": 0.5,
        "history_answers": 2,
    }


def test_empty_database(client: TestClient):
    overview = client.get(OVERVIEW).json()
    assert overview["status"]["open"] == 0
    assert overview["time_to_resolve"]["mean_seconds"] is None
    insights = client.get(INSIGHTS).json()
    assert insights["chat"]["feedback_rate"] is None


def test_stats_require_admin_token_when_set(client: TestClient, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    get_settings.cache_clear()
    assert client.get(OVERVIEW).status_code == 401
    assert client.get(OVERVIEW, headers={"X-Admin-Token": "s3cret"}).status_code == 200


def test_window_starts_at_midnight_utc():
    window = Window(datetime(2026, 12, 6, 15, 30, tzinfo=UTC), 7)
    assert window.start == datetime(2026, 11, 30, tzinfo=UTC)


def test_category_drops_the_module():
    assert category("requests.exceptions.ConnectionError") == "ConnectionError"
    assert category("KeyError") == "KeyError"
