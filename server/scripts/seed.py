"""Load sample resolved tickets so retrieval and chat have history on a fresh clone.

    python -m scripts.seed               # from server/, or inside the api container
    docker compose exec api python -m scripts.seed

Creates three projects (web-api, ml-pipeline, data-etl) if they do not exist, printing the API
key of each new one, then ingests 50 bugs through the normal ingest path, resolves each with
its root cause and fix at realistic past dates, closes those quiet for 7 days, and embeds
everything. Running it again skips tickets that already exist.
"""

import argparse
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import generate_api_key
from app.db.models import Project, Ticket
from app.db.session import get_sessionmaker
from app.schemas.ingest import FrameIn, IngestEvent
from app.services.dedup import ingest_event
from app.services.embeddings import Embedder, get_embedder
from app.services.fingerprint import Frame, compute_fingerprint
from app.services.indexing import reindex
from app.services.lifecycle import add_resolution, close_stale_resolved
from app.services.search_index import refresh_search_vector
from scripts.seed_data import SEED_TICKETS, SeedTicket


@dataclass
class SeedReport:
    projects_created: dict[str, str]
    tickets_created: int
    tickets_skipped: int
    tickets_closed: int
    embedded: int


def _project(db: Session, name: str, created: dict[str, str]) -> Project:
    project = db.scalar(select(Project).where(Project.name == name))
    if project is None:
        key = generate_api_key()
        project = Project(name=name, api_key_prefix=key.prefix, api_key_hash=key.hash)
        db.add(project)
        db.flush()
        created[name] = key.key
    return project


def _stack_trace(seed: SeedTicket) -> str:
    lines = ["Traceback (most recent call last):"]
    for number, (path, function, code) in enumerate(seed.frames, start=1):
        lines.append(f'  File "/srv/{seed.project}/{path}", line {number * 17}, in {function}')
        lines.append(f"    {code}")
    lines.append(f"{seed.exception_type}: {seed.message}" if seed.message else seed.exception_type)
    return "\n".join(lines)


def _event(seed: SeedTicket, occurred_at: datetime) -> IngestEvent:
    return IngestEvent(
        exception_type=seed.exception_type,
        message=seed.message,
        stack_trace=_stack_trace(seed),
        frames=[
            FrameIn(filename=path, function=function, lineno=(i + 1) * 17, context_line=code)
            for i, (path, function, code) in enumerate(seed.frames)
        ],
        occurred_at=occurred_at,
        environment="production",
        severity=seed.severity,
        context={"seed": True},
    )


def _fingerprint(seed: SeedTicket) -> str:
    frames = [Frame(path, function, True, code) for path, function, code in seed.frames]
    return compute_fingerprint(seed.exception_type, frames)


def seed(
    db: Session,
    embedder: Embedder,
    tickets: list[SeedTicket] = SEED_TICKETS,
    now: datetime | None = None,
) -> SeedReport:
    now = now or datetime.now(UTC)
    created_projects: dict[str, str] = {}
    created = skipped = 0
    for item in tickets:
        project = _project(db, item.project, created_projects)
        db.commit()
        exists = db.scalar(
            select(Ticket.id).where(
                Ticket.project_id == project.id, Ticket.fingerprint == _fingerprint(item)
            )
        )
        if exists is not None:
            skipped += 1
            continue
        opened = now - timedelta(days=item.days_ago)
        outcome = ingest_event(db, project.id, _event(item, opened), now=opened)
        add_resolution(
            db,
            outcome.ticket,
            root_cause=item.root_cause,
            fix_description=item.fix,
            commit_ref=item.commit,
            now=opened + timedelta(hours=item.hours_to_fix),
        )
        db.flush()
        refresh_search_vector(db, outcome.ticket.id)
        db.commit()
        created += 1
    closed = close_stale_resolved(db, now=now)
    embedded = reindex(db, embedder)
    return SeedReport(created_projects, created, skipped, closed, embedded)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.seed", description=__doc__)
    parser.parse_args(argv)
    with get_sessionmaker()() as db:
        report = seed(db, get_embedder())
    for name, key in report.projects_created.items():
        print(f"Created project {name}. API key (shown once): {key}")
    print(
        f"Tickets: {report.tickets_created} created, {report.tickets_skipped} already present, "
        f"{report.tickets_closed} closed after 7 quiet days, {report.embedded} embedded."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
