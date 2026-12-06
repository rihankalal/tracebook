# Tracebook

**Error tracking with memory: every bug your projects throw becomes one ticket, and Tracebook
tells you how you fixed similar bugs before.**

[![CI](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml/badge.svg)](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

<!-- Demo GIF (30 to 60 seconds): a project crashes, a ticket appears, the chatbot suggests a
past fix. Record it, save it as docs/demo.gif and uncomment the line below.
![Tracebook demo: a crash becomes a ticket and the chatbot suggests a past fix](docs/demo.gif)
-->

## The problem

Every project throws errors, and the fixes end up lost in terminal scrollback, so the same bug
gets debugged from scratch twice. Teams use error trackers to group crashes and ticketing tools
to record fixes, but the two rarely talk, and neither answers "how did we fix this last time?".
Tracebook is a small, self-hosted version of both, with a searchable memory of every fix.

## Features

- **Drop-in Python client.** One `init()` call reports uncaught exceptions, `@track`-decorated
  functions and `ERROR` logs. It sends from a background thread, never raises into your app and
  scrubs secrets before anything leaves the process.
- **Deduplication into tickets.** Each error is fingerprinted from its exception type, the
  frames of your own code and the line that raised, so 15 error events from the demo project
  become 9 tickets. Tickets move New, Investigating, Resolved, Closed, and a fixed bug that
  comes back reopens as a flagged regression.
- **Similar past fixes on every new ticket.** Hybrid retrieval (PostgreSQL full-text plus
  pgvector, merged with reciprocal rank fusion) finds earlier tickets and their resolutions, and
  a confidence threshold lets it say "no good match" instead of guessing.
- **A chatbot grounded in your history.** Answers cite the tickets they come from, general
  advice is labelled as such, and stats questions run fixed read-only queries, never
  model-written SQL. The model runs locally in Ollama, behind redaction and prompt fencing.
- **Measured, not claimed.** `python -m eval.run` reproduces every retrieval and
  deduplication number below, a Streamlit dashboard shows the live data, and CI runs ruff and
  172 tests against real Postgres with pgvector on every push.

## Architecture

```mermaid
flowchart LR
    subgraph apps["Your Python projects"]
        client["tracebook-client<br/>excepthook, @track, logging handler<br/>secret scrubber, background sender"]
    end

    subgraph api["FastAPI server"]
        ingest["POST /ingest<br/>fingerprint and dedup"]
        tickets["Tickets API<br/>lifecycle, resolutions"]
        embed["Background task<br/>embed ticket (MiniLM)"]
        retrieval["Hybrid retrieval<br/>full-text + vector, RRF<br/>confidence threshold"]
        chat["POST /chat<br/>router: history, stats, explain"]
        stats["Stats API"]
    end

    db[("PostgreSQL 16 + pgvector<br/>tickets, occurrences, events,<br/>resolutions, chat_logs")]
    llm["Ollama<br/>llama3.2:3b (optional)"]
    ui["Streamlit dashboard<br/>Overview, Tickets, Ask, Insights"]
    evalrun["eval/run.py<br/>50 queries, 30 dedup pairs"]

    client -- "HTTPS, X-API-Key" --> ingest
    ingest --> db
    ingest -- "new ticket" --> embed
    tickets -- "resolution saved" --> embed
    embed --> db
    retrieval --> db
    ingest -. "suggestion event" .-> retrieval
    chat --> retrieval
    chat -- "fixed read-only queries" --> db
    chat -- "redacted, fenced context" --> llm
    ui --> tickets
    ui --> chat
    ui --> stats
    stats --> db
    evalrun --> retrieval
```

One `docker compose up` starts the database, the API and the dashboard; Ollama is an optional
profile. Without it, chat still answers from history by listing the matched tickets and their
fixes.

## Quick start

You need Docker. A reviewer should be up in a few minutes:

```bash
git clone https://github.com/rihankalal/tracebook.git && cd tracebook
cp .env.example .env        # then set POSTGRES_PASSWORD
docker compose up --build   # add --profile llm to also run Ollama for chat answers
docker compose exec api python -m scripts.seed   # optional: 50 resolved sample tickets
```

- Dashboard: http://localhost:8501
- Interactive API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/v1/health

Then run the [demo project](examples/demo_project/README.md), which fails on purpose in nine
different ways:

```bash
pip install -e client/
curl -s -X POST http://localhost:8000/api/v1/projects \
  -H "Content-Type: application/json" -d '{"name": "demo"}'   # copy the api_key, shown once

export TRACEBOOK_URL=http://localhost:8000
export TRACEBOOK_API_KEY=tb_...
cd examples/demo_project && python run_demo.py   # ends with a deliberate crash
```

Open the dashboard: 15 error events have become 9 tickets. Run it again and the ticket count
stays at 9 while the occurrence counts grow. Write a root cause and fix on a ticket, and any
new ticket that looks like it gets a suggestion pointing to that fix.

To report errors from your own project:

```python
import logging
import tracebook_client as tracebook

tracebook.init("http://localhost:8000", "tb_...")  # uncaught exceptions are now reported


@tracebook.track  # report and re-raise
def handle_request(): ...


logging.getLogger().addHandler(tracebook.TracebookHandler())  # ERROR logs too
```

See [client/README.md](client/README.md) for every option.

## Results

Hybrid search raised hit rate at 3 from 92% (keyword only) to 100% while declining all 10
queries that have no correct answer, and deduplication judged 27 of 30 labelled traceback pairs
correctly.

All retrieval numbers come from `python -m eval.run` (see [eval/README.md](eval/README.md)):
50 fixed queries, 40 with a correct ticket and 10 with none, searched against the 50 seed
tickets. The full table, with every mode, model and cleaning combination, is in
[eval/results/results.md](eval/results/results.md).

| Experiment | Hit@1 | Hit@3 | Hit@5 | MRR | No-match precision |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1. Keyword only (PostgreSQL full-text) | 88% | 92% | 98% | 0.912 | 100% |
| 2. Vector only (MiniLM) | 98% | 100% | 100% | 0.988 | 50% |
| 3. Hybrid, reciprocal rank fusion (MiniLM) | 92% | 100% | 100% | 0.958 | 100% |
| 4. Hybrid with cleaned queries (MiniLM, the default) | 92% | 100% | 100% | 0.958 | 100% |
| 5. Hybrid with cleaned queries (bge-small-en-v1.5) | 92% | 100% | 100% | 0.963 | 10% |
| Floor: hybrid with cleaned queries (hashing, no model) | 85% | 95% | 98% | 0.897 | 100% |

No-match precision is measured at the default confidence threshold of 0.35. What the numbers
say:

- Hybrid search raised hit rate at 3 from 92% (keyword only) to 100%.
- Vector search alone ranks slightly better at 1 (98% against 92%) but cannot say "no good
  match": at the same threshold it accepted half of the no-match queries. Hybrid keeps the
  ranking near the top and declined all 10, because its confidence also needs the query's
  terms to appear in the ticket. 36 of the 40 correct tickets (90%) clear the threshold.
- Query cleaning made no difference with MiniLM on this set. It helped vector search with the
  hashing embedder (hit rate at 1 from 75% to 82%) and slightly hurt keyword search.
- bge-small ranks as well as MiniLM, but its similarities run higher, so its best threshold is
  0.52, not 0.35. MiniLM stays the default because it is about a third faster here and the
  threshold was tuned for it. Changing the model means re-running the evaluation.
- The threshold was lowered from 0.45 to 0.35 by the evaluation's sweep: the highest
  confidence of any no-match query was 0.29, and 0.35 leaves a margin above it
  ([decision 022](docs/decisions.md)).

| Other measure | Result |
| --- | --- |
| Deduplication accuracy, 30 labelled traceback pairs | 90% (27 of 30; the 3 misses are documented limits of fingerprinting by frames) |
| Ingest latency, 300 requests on a local Postgres | p50 about 4 ms, p95 about 9 ms |
| Retrieval latency, one query with MiniLM on a CI runner | p50 18 ms, p95 23 ms |
| Answer groundedness (manual check of 20 answers) | Not yet measured; see [eval/README.md](eval/README.md) |

## Design decisions and trade-offs

Every significant choice is recorded with its reasons and its cost in the
[decision log](docs/decisions.md). The ones that shape the system most:

- **One Postgres for everything.** Tickets, full-text indexes and embeddings live in
  PostgreSQL with pgvector, so hybrid search is one query against one system and there is one
  thing to back up. The cost is that tests need a real Postgres, so CI runs the same
  `pgvector/pgvector:pg16` image as Docker Compose.
  ([001](docs/decisions.md#001-postgresql-with-pgvector-from-day-one))
- **Hybrid search, not vectors alone.** Error text is full of exact tokens (exception names,
  module paths, error codes) that embeddings blur together. Keyword search catches those,
  vectors catch paraphrases, and the evaluation shows the mix is what makes "no good match"
  reliable. ([002](docs/decisions.md#002-hybrid-search-not-vectors-alone),
  [017](docs/decisions.md#017-confidence-is-separate-from-the-fused-ranking))
- **Fingerprints ignore line numbers but include the line that raised.** Adding a line above
  a bug must not create a new ticket, while two different `KeyError`s in one function must.
  The trade-off is that editing the failing line, or renaming the function around it, opens a
  new ticket instead of reopening the old one.
  ([009](docs/decisions.md#009-the-fingerprint-includes-the-source-line-that-raised))
- **Ingest stays fast; embedding happens later.** Tickets are embedded in a background task
  when created and when a resolution is saved, and same-second repeats are counted but not
  stored, so a crash loop cannot fill the database. Ingest p50 is about 4 ms.
  ([010](docs/decisions.md#010-bounding-storage-same-second-repeats-are-counted-not-stored),
  [016](docs/decisions.md#016-one-searchable-document-per-ticket-embedded-in-the-background))
- **The model never writes SQL.** A router maps stats questions to fixed read-only queries,
  and the model only phrases answers from tickets it was given. Secrets are redacted, error
  text is fenced with per-request random markers, and citations of tickets the model was not
  given are removed.
  ([019](docs/decisions.md#019-chat-tools-are-fixed-queries-chosen-by-a-router-not-by-the-model),
  [020](docs/decisions.md#020-prompt-guardrails-redact-trim-fence-and-check-citations))
- **Resolving requires a resolution note.** Retrieval is only as good as the fixes it can find,
  so a ticket cannot be marked Resolved without a root cause and fix.
  ([012](docs/decisions.md#012-resolving-requires-a-resolution-note))

## Limitations and future work

What this does not do yet, stated plainly:

- **The evaluation is small and self-written.** 50 queries against 50 seed tickets, written
  by the same person, and the confidence threshold was tuned on those same queries. The
  absolute numbers flatter the system; the comparisons between experiments are the useful
  part.
- **Answer groundedness is not measured yet.** The manual check of 20 chat answers is
  described in [eval/README.md](eval/README.md) but has not been done.
- **Fingerprinting by frames has known blind spots.** The same helper bug reached from two
  routes, or a bug in a renamed function, becomes two tickets, and two different missing
  settings read by one generic line become one. These are the 3 misses in the dedup set.
- **Python only, single user.** There are no user accounts or roles, only per-project API keys
  and an optional admin token, and the client supports Python only.
- **A small local model.** Answers come from `llama3.2:3b` so nothing leaves your machine, which
  limits how well it explains a fix. The retrieval and citations do the heavy lifting.
- **Measured on seed data so far.** The numbers above come from the seed tickets and the demo
  project, not from months of real traffic.
- **Not deployed.** It runs locally with Docker Compose; there is no hosted demo.

Next, roughly in order:

- Run it against real projects over a few months and report deduplication and retrieval numbers from that data.
- Link a resolution to the commit or pull request that fixed it, through GitHub.
- Draft resolution notes with the LLM from the ticket and the fixing diff, for a person to
  review and save.
- Compare retrieval against a reranker and report the difference.
- A JavaScript client, so web front ends can report errors too.
- A hosted demo instance, and a weekly digest of new, resolved and recurring tickets.

## How it works

### Deduplication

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

### Similar tickets and chat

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

### Dashboard

The Streamlit app at http://localhost:8501 has the four pages from the spec. It only calls the
API, so every number on it is also available from `/api/v1/stats/...`.

| Page | What it shows |
| --- | --- |
| Overview | Open tickets, mean time to resolve, errors per day, open tickets by project, top 10 recurring errors |
| Tickets | Searchable, filterable table; ticket detail with occurrences, history and similar past fixes; status buttons, notes and the resolution form |
| Ask | The chatbot, with the history or general label, clickable source tickets and thumbs up or down |
| Insights | Regressions, busiest hours, error categories, tickets by severity, chat feedback rate |

The sidebar filters every page by project and period. Docker Compose passes `ADMIN_TOKEN` to
the dashboard too, so it works when the API requires the token.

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
| GET | `/api/v1/stats/overview` | Open count, mean time to resolve, top recurring errors and errors per day, per project |
| GET | `/api/v1/stats/insights` | Regressions, busiest hours, error categories, severity counts, chat feedback rate |
| POST | `/api/v1/projects` | Register a project and get its API key |
| GET | `/api/v1/projects` | List projects (names and ids; keys are never shown again) |
| GET | `/api/v1/health` | Liveness and database check |

Lifecycle: New, Investigating, Resolved (only by writing a resolution), Closed. Close Resolved
tickets that stayed quiet for seven days with a daily `python -m app.cli close-resolved`.
When `ADMIN_TOKEN` is set, the ticket, chat, stats and project routes require it in
`X-Admin-Token`.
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

Run the retrieval evaluation against a scratch database (it is wiped):

```bash
docker compose exec db createdb -U tracebook tracebook_eval
export EVAL_DATABASE_URL=postgresql+psycopg://tracebook:<password>@localhost:5432/tracebook_eval
python -m eval.run --models hashing   # fast; drop --models for MiniLM and bge-small too
```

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

## Licence

MIT. See [LICENSE](LICENSE).
