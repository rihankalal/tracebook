"""The searchable document for each ticket, and the jobs that keep its embedding current.

Each ticket becomes one document (spec, "What gets indexed"): title, exception type, a cleaned
stack trace summary and the latest resolution's root cause and fix. The same document is
embedded for vector search; the keyword index (services/search_index.py) is built from the
same parts.

Embedding is slow next to the < 100 ms ingest target, so it runs as a FastAPI background task
after the response is sent: when a ticket is created (followed by auto-suggestions) and when a
resolution is saved. A failed job is logged and leaves the embedding empty; ``python -m
app.cli reindex`` fills in anything that was missed.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Occurrence, Ticket
from app.services.embeddings import Embedder, embed_one
from app.services.fingerprint import Frame
from app.services.text_cleaning import strip_noise, trace_summary
from app.services.ticket_queries import latest_resolution
from app.services.traceback_parser import parse_frames

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]
MAX_DOCUMENT_MESSAGE_CHARS = 500


@dataclass
class TicketText:
    """What retrieval and the chat prompt know about a ticket."""

    title: str
    exception_type: str
    message: str
    trace: str
    root_cause: str | None
    fix: str | None


def latest_occurrence(db: Session, ticket_id: int) -> Occurrence | None:
    return db.scalar(
        select(Occurrence)
        .where(Occurrence.ticket_id == ticket_id)
        .order_by(Occurrence.occurred_at.desc(), Occurrence.id.desc())
        .limit(1)
    )


def occurrence_frames(occurrence: Occurrence | None) -> list[Frame]:
    """Structured frames stored with the occurrence, else parsed from its stack trace text."""
    if occurrence is None:
        return []
    stored = (occurrence.context or {}).get("tracebook", {}).get("frames") or []
    frames = [
        Frame(
            filename=str(f.get("filename", "")),
            function=str(f.get("function", "")),
            in_app=bool(f.get("in_app", True)),
            context_line=f.get("context_line"),
        )
        for f in stored
        if isinstance(f, dict)
    ]
    return frames or parse_frames(occurrence.stack_trace or "")


def ticket_text(db: Session, ticket: Ticket) -> TicketText:
    occurrence = latest_occurrence(db, ticket.id)
    resolution = latest_resolution(db, ticket.id)
    return TicketText(
        title=ticket.title,
        exception_type=ticket.exception_type,
        message=(occurrence.message if occurrence else "")[:MAX_DOCUMENT_MESSAGE_CHARS],
        trace=trace_summary(occurrence_frames(occurrence)),
        root_cause=resolution.root_cause if resolution else None,
        fix=resolution.fix_description if resolution else None,
    )


def build_document(text: TicketText) -> str:
    """The text that is embedded. Paths and numbers are stripped like queries are."""
    parts = [strip_noise(text.title), f"Exception: {text.exception_type}"]
    if text.trace:
        parts.append(text.trace)
    if text.root_cause:
        parts.append(f"Root cause: {text.root_cause}")
    if text.fix:
        parts.append(f"Fix: {text.fix}")
    return "\n".join(parts)


def embed_ticket(db: Session, ticket_id: int, embedder: Embedder) -> bool:
    """Compute and store the ticket's embedding. The caller commits. False if it is gone."""
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        return False
    ticket.embedding = embed_one(embedder, build_document(ticket_text(db, ticket)))
    return True


def run_embedding_job(
    ticket_id: int,
    session_factory: SessionFactory,
    embedder: Embedder,
    *,
    suggest: bool = False,
) -> None:
    """Background task: embed one ticket, then (for new tickets) record suggestions.

    Never raises: it runs after the response, where an exception would only be noise in the
    server log. Failures are logged with the ticket id.
    """
    # Imported here: retrieval imports this module for ticket_text.
    from app.services.suggestions import record_suggestions

    try:
        with session_factory() as db:
            if not embed_ticket(db, ticket_id, embedder):
                return
            db.commit()
            if suggest:
                record_suggestions(db, ticket_id, embedder)
                db.commit()
    except Exception:
        logger.exception("Embedding job failed", extra={"ticket_id": ticket_id})


def reindex(db: Session, embedder: Embedder, *, only_missing: bool = True) -> int:
    """Embed tickets in batches (all of them, or only those without an embedding)."""
    query = select(Ticket.id).order_by(Ticket.id)
    if only_missing:
        query = query.where(Ticket.embedding.is_(None))
    ids = list(db.scalars(query))
    batch_size = 32
    for start in range(0, len(ids), batch_size):
        tickets = [db.get(Ticket, i) for i in ids[start : start + batch_size]]
        present = [t for t in tickets if t is not None]
        vectors = embedder.embed([build_document(ticket_text(db, t)) for t in present])
        for ticket, vector in zip(present, vectors, strict=True):
            ticket.embedding = vector
        db.commit()
    return len(ids)
