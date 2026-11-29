# Tracebook

Error tracking with memory: your projects report their exceptions, each unique bug becomes one
ticket, and a retrieval chatbot tells you how you fixed similar bugs before.

[![CI](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml/badge.svg)](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml)

> Status: phase 3 (retrieval and chat). The client reports errors, the API deduplicates them
> into tickets with a full lifecycle, new tickets get suggestions from similar past fixes, and a
> chatbot answers from your ticket history with citations. The retrieval evaluation and the
> dashboard follow in phase 4.

## The problem

Every project throws errors, and the fixes get lost in terminal scrollback, so the same bug gets
solved twice. Companies use ticketing tools and error trackers for this. Tracebook is a small
version of both, with memory of how each bug was fixed.

## Quick start

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD
docker compose up --build   # add --profile llm to also run Ollama for chat answers
docker compose exec api python -m scripts.seed   # optional: 50 resolved sample tickets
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

## Similar tickets and chat

Each ticket is indexed as one document: title, exception type, a cleaned call path (function
and module names, no paths or line numbers) and the latest resolution's root cause and fix. It
is embedded with all-MiniLM-L6-v2 in a background task when the ticket is created and again
when a resolution is saved, so ingest stays fast.

Retrieval is hybrid. The query is cleaned (paths, numbers and ids stripped; a pasted
traceback is reduced to its exception line), then the top 20 from PostgreSQL full-text search
and the top 20 from pgvector cosine search are merged with reciprocal rank fusion into the
top 5. Tickets without a resolution rank lower. A confidence score from embedding similarity
and term overlap decides whether anything is a good match; below `RETRIEVAL_MIN_CONFIDENCE`
the answer is "no good match".

- `GET /api/v1/tickets/{id}/similar` returns those matches with their scores.
- A new ticket gets a `suggestion` event in its audit trail, such as "Similar to #12
  (KeyError: 'region'), fixed by: ...".
- `POST /api/v1/chat` answers questions. With a good match the model may use only the
  retrieved tickets and must cite them (`mode: history`); citations of tickets it was not
  given are removed. Otherwise the answer is labelled "General suggestion, not from your
  history". Questions such as "most frequent errors in web-api this month", "open tickets",
  "regressions" or "mean time to resolve" are answered by fixed read-only queries, never
  model-written SQL. "Explain ticket 42" uses the ticket plus its similar past tickets.
- Every exchange is stored in `chat_logs`; `POST /api/v1/chat/{id}/feedback` records a thumbs
  up or down.

The model runs locally in Ollama (`llama3.2:3b` by default) behind a small interface in
`server/app/services/llm.py`. Secrets are redacted before any text reaches it, only the
exception, message and last few frames are sent, and all error text is placed in data blocks
with per-request random markers so it cannot pose as instructions. If the model is down,
history answers fall back to listing the matched tickets and their fixes.

## API

| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/api/v1/ingest` | Receive an error (`X-API-Key` header); create, count or reopen a ticket |
| GET | `/api/v1/tickets` | List with filters: `project_id`, `status`, `severity`, date range, `q`, `regression` |
| GET | `/api/v1/tickets/{id}` | Detail with recent occurrences, audit events and the resolution |
| PATCH | `/api/v1/tickets/{id}` | Change status or severity, or add a note |
| POST | `/api/v1/tickets/{id}/resolution` | Save root cause and fix, mark Resolved |
| GET | `/api/v1/tickets/{id}/similar` | Top similar past tickets with scores |
| POST | `/api/v1/chat` | Ask a question; returns answer, mode label and cited tickets |
| POST | `/api/v1/chat/{id}/feedback` | Thumbs up or down on an answer |
| POST | `/api/v1/projects` | Register a project and get its API key |
| GET | `/api/v1/health` | Liveness and database check |

Lifecycle: New, Investigating, Resolved (only by writing a resolution), Closed. Close Resolved
tickets that stayed quiet for seven days with a daily `python -m app.cli close-resolved`.
When `ADMIN_TOKEN` is set, the ticket, chat and project routes require it in `X-Admin-Token`.
After changing the embedding model, re-embed everything with `python -m app.cli reindex --all`.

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
never point it at real data. Tests use a deterministic hashing embedder and a fake LLM, so they
need neither PyTorch nor Ollama. To run the API locally with the real embedding model, install
`pip install -e "server[embeddings]"`; without it, set `EMBEDDING_BACKEND=hashing`.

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
