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
