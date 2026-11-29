# Tracebook

Error tracking with memory: your projects report their exceptions, each unique bug becomes one
ticket, and a retrieval chatbot tells you how you fixed similar bugs before.

[![CI](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml/badge.svg)](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml)

> Status: phase 2 (capture and dedup). The client reports errors, the API fingerprints and
> deduplicates them into tickets, and tickets have a full lifecycle with an audit trail.
> Retrieval, the chatbot and the dashboard follow in later phases.

## The problem

Every project throws errors, and the fixes get lost in terminal scrollback, so the same bug gets
solved twice. Companies use ticketing tools and error trackers for this. Tracebook is a small
version of both, with memory of how each bug was fixed.

## Quick start

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD
docker compose up --build
```

- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/v1/health
- Dashboard: http://localhost:8501

Register a project and get its API key (shown once; only its hash is stored):

```bash
curl -X POST http://localhost:8000/api/v1/projects \
  -H "Content-Type: application/json" -d '{"name": "my-app"}'
```

## Report errors from your project

```bash
pip install -e client/      # from a checkout of this repository
```

```python
import logging
import tracebook_client as tracebook

tracebook.init("http://localhost:8000", "tb_...")  # uncaught exceptions are now reported


@tracebook.track  # report and re-raise
def handle_request(): ...


logging.getLogger().addHandler(tracebook.TracebookHandler())  # ERROR logs too
```

The client sends from a background thread, times out in under two seconds, never raises, and
scrubs secrets before anything leaves the process. See [client/README.md](client/README.md).

To watch it work end to end, run the [demo project](examples/demo_project/README.md): one run
reports 15 errors that become 9 tickets.

## How deduplication works

The server fingerprints each error from the exception type, the last five frames of your own
code (path and function, never line numbers), and the source text of the line that raised.
SHA-256 of those parts, first 16 characters, is the ticket key per project.

| An error arrives and its fingerprint... | Result |
| --- | --- |
| is new | a ticket is created (status New) |
| matches an open ticket | `occurrence_count` and `last_seen` go up and the occurrence is stored |
| matches a Resolved or Closed ticket | the ticket reopens as New, flagged as a regression |

A repeat within one second of the previous one is counted but not stored, and each ticket keeps
only its newest 50 occurrences, so a tight loop cannot fill the database. Ingest p50 was about
4 ms and p95 about 9 ms over 300 requests on a local Postgres.

## API

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/api/v1/ingest` | Receive an error (`X-API-Key` header); create, count or reopen a ticket |
| GET | `/api/v1/tickets` | List with filters: `project_id`, `status`, `severity`, date range, `q`, `regression` |
| GET | `/api/v1/tickets/{id}` | Detail with recent occurrences, audit events and the resolution |
| PATCH | `/api/v1/tickets/{id}` | Change status or severity, or add a note |
| POST | `/api/v1/tickets/{id}/resolution` | Save root cause and fix, mark Resolved |
| POST | `/api/v1/projects` | Register a project and get its API key |
| GET | `/api/v1/health` | Liveness and database check |

Lifecycle: New, Investigating, Resolved (only by writing a resolution), Closed. Close Resolved
tickets that stayed quiet for seven days with a daily `python -m app.cli close-resolved`.
When `ADMIN_TOKEN` is set, the ticket and project routes require it in `X-Admin-Token`.

## Repository layout

| Path | What it is |
| --- | --- |
| `server/` | FastAPI app, SQLAlchemy models, Alembic migrations, tests |
| `client/` | `tracebook-client`, the pip-installable package your projects use |
| `ui/` | Streamlit dashboard |
| `eval/` | Fixed retrieval evaluation set and the script that reproduces every number |
| `docs/` | Architecture notes and the [decision log](docs/decisions.md) |
| `examples/` | A demo project that fails on purpose |

## Development

Tests run against Postgres with pgvector. Start just the database, then run the suite:

```bash
docker compose up -d db
docker compose exec db createdb -U tracebook tracebook_test
pip install -e "server[dev]" -e "client[dev]"
export TEST_DATABASE_URL=postgresql+psycopg://tracebook:<password>@localhost:5432/tracebook_test
(cd server && pytest)
ruff check . && ruff format --check .
```

The test suite drops and recreates the schema in the database at `TEST_DATABASE_URL`, so
never point it at real data.

Schema changes always go through Alembic:

```bash
cd server
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
```

## Backups

```bash
docker compose exec db pg_dump -U tracebook -Fc tracebook > tracebook.dump
```

## Design decisions

See [docs/decisions.md](docs/decisions.md).

## Licence

MIT. See [LICENSE](LICENSE).
