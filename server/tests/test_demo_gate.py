"""Phase 2 gate: the demo project's errors become correctly deduplicated tickets.

The demo's scenarios run through the real tracebook-client (capture_exception, @track, the
logging handler, threading.excepthook and sys.excepthook). Only the HTTP hop is swapped for the
FastAPI test client, so every event goes through the real /api/v1/ingest route.
"""

import logging
import sys
from collections import Counter
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

tracebook = pytest.importorskip("tracebook_client")

DEMO_DIR = Path(__file__).resolve().parents[2] / "examples" / "demo_project"


@pytest.fixture
def demo(client: TestClient, project: dict):
    sys.path.insert(0, str(DEMO_DIR))
    from demo_app import scenarios

    responses: list[dict] = []

    def send(payload: dict) -> None:
        response = client.post("/api/v1/ingest", json=payload, headers=project["headers"])
        assert response.status_code in (200, 201), response.text
        responses.append(response.json())

    tracebook.init(transport=send, project_root=str(DEMO_DIR), environment="demo")
    handler = tracebook.TracebookHandler()
    logging.getLogger().addHandler(handler)
    try:
        yield scenarios, responses
    finally:
        logging.getLogger().removeHandler(handler)
        tracebook.shutdown()
        sys.path.remove(str(DEMO_DIR))


def _run_once(scenarios) -> None:
    scenarios.run_handled_failures()
    try:
        scenarios.crash()
    except ConnectionError as exc:
        sys.excepthook(type(exc), exc, exc.__traceback__)  # what the interpreter does on a crash
    assert tracebook.flush(5)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_demo_errors_become_deduplicated_tickets(demo, client: TestClient) -> None:
    scenarios, responses = demo
    _run_once(scenarios)

    expected = scenarios.EXPECTED_TICKETS
    assert len(responses) == sum(count for _, _, count in expected) == 15

    tickets = client.get("/api/v1/tickets", params={"limit": 100}).json()["items"]
    assert len(tickets) == len(expected) == 9

    for exception_type, title_prefix, count in expected:
        matches = [t for t in tickets if t["title"].startswith(title_prefix)]
        assert len(matches) == 1, f"expected one ticket starting with {title_prefix!r}"
        assert matches[0]["exception_type"] == exception_type
        assert matches[0]["occurrence_count"] == count, title_prefix

    severities = Counter(t["severity"] for t in tickets)
    assert severities == {"medium": 7, "high": 2}  # the thread crash and the final crash

    # Nothing secret from the demo's config reached the database.
    for ticket in tickets:
        detail = client.get(f"/api/v1/tickets/{ticket['id']}").json()
        assert "hunter2" not in str(detail)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_second_run_adds_occurrences_not_tickets(demo, client: TestClient) -> None:
    scenarios, responses = demo
    _run_once(scenarios)
    _run_once(scenarios)

    assert Counter(r["action"] for r in responses) == {"created": 9, "updated": 21}
    tickets = client.get("/api/v1/tickets", params={"limit": 100}).json()["items"]
    assert len(tickets) == 9
    assert sum(t["occurrence_count"] for t in tickets) == 30
