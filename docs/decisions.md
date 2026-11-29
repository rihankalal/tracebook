# Architecture decision log

Short records of the choices that shape Tracebook: what was decided, why, and what it costs.
Newest entries go at the bottom. When a decision changes, add a new entry that supersedes the
old one rather than editing history.

---

## 001. PostgreSQL with pgvector from day one

**Decision.** One Postgres database holds tickets, occurrences, full-text indexes and
embeddings. No SQLite, and no separate vector database.

**Why.** Retrieval needs keyword search and vector search over the same rows. Postgres does
both (`tsvector` with GIN, `pgvector` with HNSW), so hybrid search is one query against one
system, and there is only one thing to back up. Starting on SQLite would mean a migration later
that costs more than it saves.

**Cost.** Tests need a real Postgres. CI uses the `pgvector/pgvector:pg16` service container,
the same image as Docker Compose, so tests and production run on the same engine.

## 002. Hybrid search, not vectors alone

**Decision.** Retrieval merges PostgreSQL full-text search and pgvector cosine search with
reciprocal rank fusion.

**Why.** Error text is full of exact tokens (exception names, module paths, error codes) that
embeddings blur together. Keyword search catches those; vectors catch paraphrases. The evaluation
in `eval/` will report keyword-only, vector-only and hybrid numbers side by side.

## 003. Separate tickets from occurrences

**Decision.** A `tickets` row is one unique bug, keyed by `(project_id, fingerprint)` with a
unique index. Every report of it is an `occurrences` row.

**Why.** This is what makes deduplication work (one ticket, a growing `occurrence_count`) and
lets `opened_at`/`resolved_at` (the ticket's lifecycle) differ from `first_seen`/`last_seen`
(when the error itself fired).

## 004. Status and severity as text with CHECK constraints, not Postgres enums

**Decision.** `tickets.status` and `tickets.severity` are `varchar` columns with `CHECK`
constraints, mirrored by Python `StrEnum`s.

**Why.** Changing a native Postgres enum inside an Alembic migration is awkward (values cannot be
removed, and adding one cannot run in a transaction on older versions). A CHECK constraint is
dropped and recreated in one ordinary migration.

## 005. The full-text search vector is maintained by the application

**Decision.** `tickets.search_vector` is a plain `tsvector` column with a GIN index, written by
the server whenever a ticket's title, latest message or resolution changes.

**Why.** The spec builds the search document from title (tickets), message (occurrences) and
resolution text (resolutions). A Postgres generated column can only read its own row, and
triggers across three tables hide logic in the database. Keeping it in the service layer keeps it
testable and visible.

## 006. Project API keys: prefix lookup, SHA-256 hash, constant-time compare

**Decision.** `POST /projects` issues keys shaped `tb_<prefix>_<secret>`: an 8-hex-character
prefix and 256 bits of randomness. The database stores the prefix (`api_key_prefix`, unique)
and the SHA-256 hash of the whole key (`api_key_hash`), never the key itself. To authenticate,
the server finds the row by prefix and compares hashes with `hmac.compare_digest`.

**Why.**
- *Hash only.* A leaked database does not leak working keys.
- *SHA-256, not bcrypt.* Slow hashes protect low-entropy human passwords. A 256-bit random key
  cannot be brute-forced from its hash, and ingest must stay fast (under 100 ms target).
- *Prefix.* Without it, the server would have to hash-compare against every project. The prefix
  is not secret; it just finds the candidate row.
- *Constant-time compare.* Avoids leaking how much of a hash matched through response timing.

**Note.** `api_key_prefix` is one column beyond the spec's `projects` table, added for the lookup.

## 007. Optional admin token for project registration

**Decision.** If `ADMIN_TOKEN` is set, `POST /projects` requires it in `X-Admin-Token`. If it
is unset, registration is open.

**Why.** The spec has no multi-user auth in v1, which is fine locally. But an exposed instance
with open registration lets anyone create projects and write data. One environment variable closes
that without adding accounts.

## 008. One error format for every route

**Decision.** All errors return `{"error": {"code", "message", "details"}}`, including
FastAPI's validation errors.

**Why.** Clients (the Python client, the Streamlit UI) handle one shape instead of two.

## 009. The fingerprint includes the source line that raised

**Decision.** The fingerprint is the exception type, the last five in-app frames as
`path:function`, and the whitespace-collapsed source text of the innermost in-app frame. Log
events without an exception add their normalised message template (numbers, UUIDs, hex
addresses and timestamps replaced). SHA-256, first 16 hex characters.

**Why.** Type plus `path:function` alone cannot tell apart two different bugs in one function
with the same exception type, such as `record["name"]` and `record["email"]` both raising
`KeyError`. Line numbers would separate them but also split one bug into many tickets every time
code above it moves. The source text of the failing line is stable when lines shift and differs
between the two lookups. This is the same trade-off Sentry makes.

**Cost.** Editing the failing line itself (even a rename) produces a new fingerprint, so a
recurrence after such an edit opens a new ticket instead of reopening the old one as a
regression. Frames are stored with each occurrence (`context.tracebook.frames`) so fingerprints
can be recomputed if this rule changes.

## 010. Bounding storage: same-second repeats are counted, not stored

**Decision.** An occurrence within one second of the ticket's `last_seen` increments
`occurrence_count` and `last_seen` but stores no row. Each ticket keeps its newest 50
occurrences; older rows are pruned at ingest time.

**Why.** The spec asks that a tight loop cannot fill the database. Dropping the row but keeping
the count keeps `occurrence_count` honest for dashboards and dedup metrics. A Resolved or Closed
ticket always stores the occurrence that reopens it, so a regression is never silently counted.

## 011. The server re-scrubs with a copy of the client's scrubber

**Decision.** `server/app/services/scrubber.py` is a copy of `client/tracebook_client/scrubber.py`.
A parity test fails if the two diverge.

**Why.** The spec wants scrubbing on both sides, and the server cannot trust every sender (old
clients, curl). The client has zero dependencies and the server should not depend on the client
package, so a tested copy is simpler than a third shared package.

## 012. Resolving requires a resolution note

**Decision.** `PATCH /tickets/{id}` can move a ticket between New, Investigating and Closed, and
reopen Resolved or Closed tickets (clearing `resolved_at`). Only `POST /tickets/{id}/resolution`
sets Resolved, and it requires a root cause and a fix description.

**Why.** Resolution notes are the knowledge base the chatbot retrieves from. If a ticket could
be resolved without one, most would be. Every status, severity and note change is written to
`ticket_events`.

## 013. Regressions reopen as New and are counted

**Decision.** A new occurrence of a Resolved or Closed ticket sets it back to New, clears
`resolved_at`, increments `tickets.regression_count` (added in migration 0002) and writes a
`regression` event that records the previous status. Closing after seven quiet days is a
command (`python -m app.cli close-resolved`), not a background thread in the API.

**Why.** A count column makes "regressions per project" a cheap query for the Insights page,
while the event keeps the full history. A command is easy to schedule and test, and keeps the
API process stateless.

## 014. Ticket routes share the optional admin token

**Decision.** When `ADMIN_TOKEN` is set, the `/tickets` routes require it, like project
registration. Ingest uses the project API key only.

**Why.** Tickets contain stack traces and error context. An exposed instance should not serve
them to anyone who finds the port. Locally, with the token unset, nothing changes.

## 015. Embeddings and auto-suggestions wait for phase 3

**Decision.** Ingest does not yet compute embeddings or trigger suggestions; `tickets.embedding`
stays empty.

**Why.** Both belong to the retrieval pipeline, which phase 3 builds and measures. Ingest keeps a
clean seam for it: a new ticket is created in exactly one place (`services/dedup.py`).

