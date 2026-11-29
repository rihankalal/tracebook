# Retrieval evaluation

Placeholder for phase 3.

- `pairs.jsonl`: 30 to 50 fixed pairs of a new error text (worded differently from the original
  ticket) and the ticket that should be found, plus 5 to 10 queries with no correct match.
  Never edit it to improve a score.
- `run.py`: `python -m eval.run` reproduces every number reported in the main README
  (hit rate at 1, 3 and 5, MRR, no-match precision) for each experiment.
