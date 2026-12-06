import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Ticket, TicketEvent
from app.services.embeddings import HashingEmbedder, get_embedder
from app.services.indexing import build_document, reindex, ticket_text
from app.services.retrieval import UNRESOLVED_WEIGHT, retrieve
from tests.factories import event, frame

INGEST = "/api/v1/ingest"
TICKETS = "/api/v1/tickets"


def _ingest(client: TestClient, project: dict, **kwargs) -> int:
    response = client.post(INGEST, json=event(**kwargs), headers=project["headers"])
    assert response.status_code in (200, 201), response.text
    return response.json()["ticket_id"]


def _resolve(client: TestClient, ticket_id: int, root_cause: str, fix: str) -> None:
    response = client.post(
        f"{TICKETS}/{ticket_id}/resolution",
        json={"root_cause": root_cause, "fix_description": fix},
    )
    assert response.status_code == 201, response.text


def _region_bug(client: TestClient, project: dict, function: str = "get_setting") -> int:
    return _ingest(
        client,
        project,
        exception_type="KeyError",
        message="'region'",
        frames=[
            frame("app/main.py", "main", 3, "run()"),
            frame("app/config.py", function, 9, "return SETTINGS[name]"),
        ],
    )


def _cuda_bug(client: TestClient, project: dict) -> int:
    return _ingest(
        client,
        project,
        exception_type="torch.cuda.OutOfMemoryError",
        message="CUDA out of memory. Tried to allocate 2.00 GiB",
        frames=[frame("train/loop.py", "train_step", 40, "loss = model(batch)")],
    )


def _zero_bug(client: TestClient, project: dict) -> int:
    return _ingest(
        client,
        project,
        exception_type="ZeroDivisionError",
        message="division by zero",
        frames=[frame("app/stats.py", "mean", 2, "return sum(xs) / len(xs)")],
    )


@pytest.fixture
def history(client: TestClient, project: dict) -> dict[str, int]:
    ids = {"region": _region_bug(client, project), "cuda": _cuda_bug(client, project)}
    _resolve(
        client,
        ids["region"],
        "REGION env var not set in the staging deploy",
        "Added REGION to the deploy env and a default in settings",
    )
    _resolve(
        client,
        ids["cuda"],
        "Batch size too large for the 8 GB GPU",
        "Lowered batch size to 16 and enabled gradient accumulation",
    )
    return ids


def test_ingest_embeds_new_tickets_in_the_background(
    client: TestClient, project: dict, db: Session
) -> None:
    ticket_id = _region_bug(client, project)
    ticket = db.get(Ticket, ticket_id, populate_existing=True)
    assert ticket is not None and ticket.embedding is not None
    assert len(ticket.embedding) == 384


def test_resolution_is_embedded_into_the_document(
    client: TestClient, project: dict, db: Session
) -> None:
    ticket_id = _region_bug(client, project)
    before = list(db.get(Ticket, ticket_id).embedding)
    _resolve(client, ticket_id, "missing env var", "set REGION in the deploy")
    ticket = db.get(Ticket, ticket_id, populate_existing=True)
    assert list(ticket.embedding) != before

    document = build_document(ticket_text(db, ticket))
    assert "Exception: KeyError" in document
    assert "Call path: main (main) > get_setting (config)" in document
    assert "Root cause: missing env var" in document
    assert "Fix: set REGION in the deploy" in document
    assert "app/config.py" not in document


def test_similar_finds_the_past_fix(client: TestClient, project: dict, history: dict) -> None:
    _zero_bug(client, project)
    new = _region_bug(client, project, function="load_region")  # same error, other function

    body = client.get(f"{TICKETS}/{new}/similar").json()
    assert body["match"] is True
    assert body["query"].startswith("KeyError: 'region'")
    top = body["items"][0]
    assert top["id"] == history["region"]
    assert top["has_resolution"] is True
    assert top["resolution"]["fix_description"].startswith("Added REGION")
    assert top["keyword_rank"] == 1 and top["vector_rank"] == 1
    assert 0 < top["confidence"] <= 1
    assert new not in [item["id"] for item in body["items"]]
    assert len(body["items"]) <= 5


def test_no_good_match_is_reported(client: TestClient, project: dict, history: dict) -> None:
    lonely = _ingest(
        client,
        project,
        exception_type="UnicodeDecodeError",
        message="'utf-8' codec can't decode byte in position: invalid start byte",
        frames=[frame("etl/read.py", "read_csv_file", 5, "open(path).read()")],
    )
    body = client.get(f"{TICKETS}/{lonely}/similar").json()
    assert body["match"] is False
    assert body["items"] == []
    assert body["message"] == "No good match among past tickets."

    weak = client.get(f"{TICKETS}/{lonely}/similar", params={"include_weak": True}).json()
    assert weak["items"], "the weak candidates are still available for inspection"
    assert all(item["confidence"] < weak["threshold"] for item in weak["items"])


def test_similar_unknown_ticket_is_404(client: TestClient) -> None:
    assert client.get(f"{TICKETS}/999999/similar").status_code == 404


def test_unresolved_tickets_rank_lower(
    client: TestClient, project: dict, db: Session, embedder: HashingEmbedder
) -> None:
    unresolved = _region_bug(client, project, function="read_region")
    resolved = _region_bug(client, project, function="get_setting")
    _resolve(client, resolved, "env var missing", "set it")

    result = retrieve(db, embedder, "KeyError: 'region'", threshold=0.0)
    by_id = {h.ticket_id: h for h in result.hits}
    assert result.hits[0].ticket_id == resolved
    assert by_id[unresolved].has_resolution is False
    assert by_id[unresolved].score < by_id[resolved].score
    assert UNRESOLVED_WEIGHT < 1


def test_project_filter(client: TestClient, project: dict, history: dict, db: Session) -> None:
    other = client.post("/api/v1/projects", json={"name": "other"}).json()
    result = retrieve(
        db, HashingEmbedder(), "KeyError: 'region'", threshold=0.0, project_id=other["id"]
    )
    assert result.hits == []


@pytest.mark.parametrize("mode", ["keyword", "vector", "hybrid"])
def test_each_mode_finds_an_exact_repeat(
    mode: str, client: TestClient, history: dict, db: Session, embedder: HashingEmbedder
) -> None:
    result = retrieve(
        db, embedder, "torch.cuda.OutOfMemoryError: CUDA out of memory", threshold=0.0, mode=mode
    )
    assert result.hits[0].ticket_id == history["cuda"]
    if mode == "keyword":
        assert result.hits[0].vector_rank is None and result.hits[0].similarity is None
    if mode == "vector":
        assert result.hits[0].keyword_rank is None and result.hits[0].keyword_coverage is None


def test_new_ticket_gets_an_auto_suggestion(
    client: TestClient, project: dict, history: dict, db: Session
) -> None:
    new = _region_bug(client, project, function="load_region")
    suggestion = db.scalar(
        select(TicketEvent).where(
            TicketEvent.ticket_id == new, TicketEvent.event_type == "suggestion"
        )
    )
    assert suggestion is not None
    assert suggestion.new_value.split(",")[0] == str(history["region"])
    assert f"Similar to #{history['region']} (KeyError: 'region')" in suggestion.note
    assert "fixed by: Added REGION to the deploy env" in suggestion.note

    detail = client.get(f"{TICKETS}/{new}").json()
    assert "suggestion" in [e["event_type"] for e in detail["events"]]


def test_no_suggestion_without_a_match(client: TestClient, project: dict, db: Session) -> None:
    first = _zero_bug(client, project)
    assert db.scalar(select(TicketEvent).where(TicketEvent.event_type == "suggestion")) is None
    assert first


def test_a_failing_embedder_does_not_break_ingest(
    client: TestClient, project: dict, db: Session
) -> None:
    class Broken:
        dimension = 384

        def embed(self, texts):
            raise RuntimeError("model missing")

    client.app.dependency_overrides[get_embedder] = lambda: Broken()
    response = client.post(INGEST, json=event(), headers=project["headers"])
    assert response.status_code == 201
    ticket = db.get(Ticket, response.json()["ticket_id"], populate_existing=True)
    assert ticket.embedding is None


def test_reindex_fills_missing_embeddings(
    client: TestClient, project: dict, db: Session, embedder: HashingEmbedder
) -> None:
    ticket_id = _region_bug(client, project)
    db.get(Ticket, ticket_id).embedding = None
    db.flush()
    assert reindex(db, embedder) == 1
    assert db.get(Ticket, ticket_id).embedding is not None
    assert reindex(db, embedder) == 0
    assert reindex(db, embedder, only_missing=False) == 1
