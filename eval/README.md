# Evaluation

`python -m eval.run` reproduces every retrieval and deduplication number in the main README.

```bash
pip install -e "server[embeddings]"     # sentence-transformers, for the real models
createdb tracebook_eval                 # a scratch database; it is wiped on every run
export EVAL_DATABASE_URL=postgresql+psycopg://tracebook:<password>@localhost:5432/tracebook_eval
python -m eval.run                      # hashing, minilm and bge-small
python -m eval.run --models hashing     # no model download, about 10 seconds
```

The run refuses any database whose name does not end in `_eval` or `_test`. Results go to
`eval/results/results.md` and `results.json`. The `Eval` GitHub Actions workflow runs the full
comparison whenever retrieval or these files change, and on demand from the Actions tab. The
numbers are in the job summary.

## What is measured

The history to search is the 50 resolved seed tickets from `server/scripts/seed_data.py`,
loaded through the normal ingest, resolution and indexing code with fixed dates.

**`pairs.jsonl`** holds 50 queries. 40 have a correct ticket and 10 have none. Each line has:

- `query`: new error text, worded differently from the ticket. There are 7 pasted
  tracebacks or error lines with different paths, numbers and values, and 33 descriptions or
  chat questions that do not repeat the ticket's message.
- `kind`: `error` or `question`. Questions get the chat path's filler-word removal when
  queries are cleaned.
- `target`: the fingerprint of the seed ticket that should be found, or `null`.
- `about`: a short human note.

The set is fixed. Never edit it to improve a score. If a query turns out to be wrong (it names
a ticket that is not the right answer), fix it in its own commit and say why.

**Experiments.** Every combination of search mode (keyword, vector, hybrid with reciprocal rank
fusion), query cleaning (off: the raw text; on: paths, numbers and filler stripped, tracebacks
reduced to their exception line) and embedding model:

| Name | Model |
| --- | --- |
| `hashing` | Feature hashing of words and character trigrams. No semantics; a floor. |
| `minilm` | `sentence-transformers/all-MiniLM-L6-v2`, the default in production |
| `bge-small` | `BAAI/bge-small-en-v1.5` (same 384 dimensions, no query prefix) |

**Metrics.** Hit rate at 1, 3 and 5 and MRR, over the 40 answerable queries. No-match
precision, the share of the 10 no-match queries where nothing reached the confidence
threshold. Match recall, the share of answerable queries whose correct ticket was returned at
or above the threshold. p50 and p95 latency of one `retrieve()` call, including the query
embedding, on the machine that ran it.

**Threshold tuning.** For hybrid search with cleaning, the threshold is swept from 0 to 1. The
report gives the value that best balances match recall and no-match precision, and the highest
confidence any no-match query reached. The threshold is tuned on the same 50 queries it is
reported on, so treat it as a calibrated default, not a held-out result.

**`dedup_pairs.jsonl`** holds 30 labelled traceback pairs: 15 of the same bug (moved line
numbers, different values in the message, library upgrades, chained exceptions, Windows paths)
and 15 of different bugs (same function different line, same message different file, and so
on). Each traceback goes through the ingest fingerprinting path, and the verdict is compared
with the label. Three pairs are known limitations of fingerprinting by frames and are expected
to fail. They stay in the set so the number stays honest.

## Answer groundedness

The spec's fourth metric is a manual check of 20 chat answers: does every claim come from a
cited ticket? It needs the local LLM and a person, so it is not part of `eval.run`. To do it,
ask 20 of the answerable questions on the dashboard's Ask page with the `llm` profile running,
then mark each answer grounded or not and record the count in the main README.
