from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Project, Resolution, Ticket
from app.services.embeddings import HashingEmbedder
from app.services.retrieval import retrieve
from scripts.seed import seed
from scripts.seed_data import SEED_TICKETS

NOW = datetime(2026, 11, 29, 12, tzinfo=UTC)


def test_seed_data_is_the_size_the_spec_asks_for() -> None:
    assert 40 <= len(SEED_TICKETS) <= 60
    assert len({t.project for t in SEED_TICKETS}) >= 2
    assert all(t.root_cause and t.fix for t in SEED_TICKETS)


def test_seed_loads_resolved_tickets_once(db: Session) -> None:
    embedder = HashingEmbedder()
    report = seed(db, embedder, now=NOW)
    assert report.tickets_created == len(SEED_TICKETS)
    assert set(report.projects_created) == {"web-api", "ml-pipeline", "data-etl"}
    assert all(key.startswith("tb_") for key in report.projects_created.values())

    tickets = db.scalars(select(Ticket)).all()
    assert len(tickets) == len(SEED_TICKETS), "every seed ticket is a distinct fingerprint"
    assert all(t.status in ("resolved", "closed") for t in tickets)
    assert all(t.resolved_at is not None and t.resolved_at > t.opened_at for t in tickets)
    assert all(t.embedding is not None for t in tickets)
    assert db.scalar(select(func.count()).select_from(Resolution)) == len(SEED_TICKETS)
    assert report.tickets_closed == len(SEED_TICKETS)  # all were resolved over 7 days ago

    again = seed(db, embedder, now=NOW)
    assert again.tickets_created == 0
    assert again.tickets_skipped == len(SEED_TICKETS)
    assert again.projects_created == {}
    assert db.scalar(select(func.count()).select_from(Project)) == 3


def test_seeded_history_answers_a_paraphrased_question(db: Session) -> None:
    embedder = HashingEmbedder()
    seed(db, embedder, now=NOW)
    result = retrieve(
        db, embedder, "GPU ran out of memory (CUDA OutOfMemoryError) while training", threshold=0
    )
    top = db.get(Ticket, result.hits[0].ticket_id)
    assert top.exception_type == "torch.cuda.OutOfMemoryError"
