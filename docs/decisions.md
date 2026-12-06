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


## 016. One searchable document per ticket, embedded in the background

**Decision.** Supersedes 015. Each ticket is indexed as one document: title, exception type, a
cleaned call path (the last four in-app frames as function and module names, plus the failing
line of code) and the latest resolution's root cause and fix. The embedding (all-MiniLM-L6-v2,
384 dimensions, HNSW cosine index) is computed by a FastAPI background task when a ticket is
created and when a resolution is saved. The keyword index gains the call path at weight C.

**Why.** Embedding takes tens of milliseconds on a CPU, too slow for the < 100 ms ingest target,
so it runs after the response is sent. Paths and line numbers are dropped from the document for
the same reason they are dropped from queries: they differ between machines and between
occurrences of one bug. A failed job only logs; `python -m app.cli reindex` fills gaps.

**Cost.** A ticket is not searchable by vector for a moment after it is created. Background
tasks run in the API process, so a crash between response and job loses that embedding until
the next reindex.

## 017. Confidence is separate from the fused ranking

**Decision.** Reciprocal rank fusion (k = 60) orders the top 5, with the fused score of tickets
that have no resolution multiplied by 0.7. Whether a result counts as a match is decided by a
separate confidence: the mean of the cosine similarity between query and ticket embeddings and
the share of the query's search terms (lexemes) that the ticket contains. The default threshold
was 0.45 (`RETRIEVAL_MIN_CONFIDENCE`) and is 0.35 since phase 4 (entry 022). The keyword query
ORs the terms together.

**Why.** RRF scores depend only on ranks, so the best of five unrelated tickets still gets the
top score; it cannot say "no good match". Cosine similarity and term coverage are absolute, and
each covers the other's blind spot (paraphrases, exact tokens). ANDed terms would make a long
pasted error match nothing.

**Cost.** The threshold was first checked against the seed data with the hashing embedder only.
Phase 4's evaluation tuned it for MiniLM (entry 022).

## 018. A hashing embedder stands in for the model in tests

**Decision.** `EMBEDDING_BACKEND=hashing` selects a deterministic feature-hashing embedder
(words and character trigrams, 384 dimensions). Tests always use it. sentence-transformers is
an optional extra (`server[embeddings]`), installed in the Docker image with CPU-only PyTorch
and the model downloaded at build time.

**Why.** PyTorch would add minutes and gigabytes to every CI run, and tests should not depend
on a model download. The hashing embedder exercises the same code paths and the pgvector
queries with stable results.

## 019. Chat tools are fixed queries chosen by a router, not by the model

**Decision.** Counting questions (top errors, open tickets, regressions, time to resolve) are
matched by regular expressions and answered by fixed SQLAlchemy SELECTs. The router extracts
only typed arguments: a project id (by matching project names from the database), a period from
a fixed list, or a ticket number. The rows are formatted into the answer directly, with no LLM
call.

**Why.** The spec rules out model-written SQL. Letting a 3B local model choose the tool would
add a slow, unreliable call to every question, and an LLM restating numbers can misquote them.
A deterministic router is testable and cannot be talked into anything by the question text.

**Cost.** Phrasings the patterns do not cover fall through to retrieval. Adding a pattern is a
one-line change with a test.

## 020. Prompt guardrails: redact, trim, fence and check citations

**Decision.** Before any LLM call, every field is passed through the server scrubber and
clipped, and only the exception, message, call path and resolution are sent. Untrusted text
sits in data blocks whose markers include a random nonce generated per request; any `<<<` or
`>>>` runs inside the text are defused. After the call, ticket citations that were not in the
evidence are replaced with "[unverified reference removed]". If the model fails, history
answers fall back to a list of the matched tickets and their fixes.

**Why.** Error text is attacker-controllable (any message an app logs). A nonce marker cannot
be guessed, so text cannot close its own block. The model has no tools and its output is only
displayed, so even a successful injection cannot trigger an action. Checking citations enforces
"the model never invents ticket history" after the fact, not only by instruction.

**Note.** `chat_logs` gains `mode`, `tool`, `cited_ticket_ids` and `feedback_at` (migration
0003), and the question is stored redacted.

## 021. The evaluation runs the real pipeline against the seed tickets

**Decision.** `python -m eval.run` wipes a scratch database, loads the 50 seed tickets through
the normal ingest, resolution and indexing code, and calls `retrieve()` for each of 50 fixed
queries (40 with a correct ticket, 10 without) under every mode, cleaning and model
combination. Queries name their target by fingerprint, not by id. Deduplication is measured on
30 labelled traceback pairs through the ingest fingerprinting path. The real models run in a
separate `Eval` workflow; the normal CI runs a hashing-only smoke run.

**Why.** Measuring the code the API runs, on data anyone can rebuild, means the README numbers
can be checked with one command. Fingerprints are stable across runs and databases; ids are
not. PyTorch and two model downloads would add minutes to every push, so they run only when
retrieval or the evaluation set changes.

**Cost.** The first draft of the queries mostly repeated each ticket's error message, and every
experiment scored near 100 percent, so the set could not tell the methods apart. It was
rewritten before it was first committed, so that most queries describe the symptom in other
words. The set is small and written by the same person as the tickets, so absolute numbers
flatter the system; the comparisons between experiments are the useful part. Three dedup pairs
are known failures (the same helper bug reached from two callers, a renamed caller, and two
missing settings on one generic line) and stay in the set.

## 022. Confidence threshold 0.35, tuned for MiniLM

**Decision.** `RETRIEVAL_MIN_CONFIDENCE` defaults to 0.35 instead of 0.45.

**Why.** With all-MiniLM-L6-v2, hybrid search and cleaned queries, the evaluation's best balance
of match recall and no-match precision is 0.30 to 0.34 (95 percent and 100 percent). The
highest confidence any no-match query reached was 0.29, and 0.30 sits right on that edge. 0.35
leaves a margin above it for queries the set does not contain, at a cost of two answerable
queries (match recall 90 percent). At 0.45, match recall was 82 percent.

**Cost.** The threshold is model-specific. With bge-small-en-v1.5, similarities run higher and
the best balance is at 0.52, so 0.35 would accept most no-match queries. Changing
`EMBEDDING_MODEL` means re-running the evaluation and re-tuning. The threshold was tuned on the
same queries it is reported on.

## 023. Dashboard statistics are computed by the API

**Decision.** `GET /stats/overview` returns status counts, mean and median time to resolve,
per-project rows, the top 10 recurring tickets and errors per day. `GET /stats/insights`
returns regressions, busiest hours, error categories (the exception class name without its
module), severity counts and the chat feedback rate. `GET /projects` lists projects without
keys. The Streamlit app only calls these routes and draws the result.

**Why.** The spec puts the logic in the API. The same numbers are then available to scripts and
to the API docs, the queries are tested with the rest of the server, and the UI has no database
credentials.

**Cost.** Per-day and per-hour charts count stored occurrences, and ingest keeps only the
newest 50 per ticket and skips repeats within a second, so very noisy bugs are undercounted
there. Totals use `occurrence_count`, which counts everything. Chat logs have no project, so
the feedback rate is always across all projects. Days and hours are in UTC.

