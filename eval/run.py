"""Reproduce every evaluation number in the README with one command.

    python -m eval.run                       # all models: hashing, minilm, bge-small
    python -m eval.run --models hashing      # no model download (what CI runs)

It needs an empty scratch Postgres with pgvector. The database is wiped, migrated, and loaded
with the 50 seed tickets (``server/scripts/seed_data.py``) as the history to search. Then:

- Retrieval: each query in ``eval/pairs.jsonl`` is run through ``app.services.retrieval`` with
  every combination of search mode (keyword, vector, hybrid), query cleaning (off, on) and
  embedding model. Reported: hit rate at 1, 3 and 5, MRR, no-match precision and match recall
  at the confidence threshold, and p50/p95 latency.
- Threshold: the confidence threshold is swept from 0 to 1 for hybrid search with cleaning, and
  the value that best balances match recall against no-match precision is reported.
- Deduplication: each labelled traceback pair in ``eval/dedup_pairs.jsonl`` goes through the
  ingest fingerprinting path, and the verdict (same ticket or not) is compared with the label.

Results are written to ``eval/results/`` as JSON and Markdown.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Ticket
from app.schemas.ingest import IngestEvent
from app.services.dedup import _prepare
from app.services.embeddings import Embedder, HashingEmbedder, SentenceTransformerEmbedder
from app.services.indexing import reindex
from app.services.retrieval import Mode, retrieve
from eval import SERVER_DIR
from eval.metrics import (
    QueryOutcome,
    best_threshold,
    hit_rate,
    match_recall,
    mrr,
    no_match_precision,
    percentile,
    threshold_sweep,
)
from scripts.seed import _fingerprint, seed
from scripts.seed_data import SEED_TICKETS

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/tracebook_eval"
# Fixed so the seeded dates, and therefore every number, are the same on every run.
SEED_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

MODELS: dict[str, str | None] = {
    "hashing": None,  # HashingEmbedder: no model, a floor to compare against
    "minilm": "sentence-transformers/all-MiniLM-L6-v2",  # the default in production
    "bge-small": "BAAI/bge-small-en-v1.5",
}
MODES: tuple[Mode, ...] = ("keyword", "vector", "hybrid")


@dataclass(frozen=True)
class Pair:
    id: str
    kind: str  # "error" (pasted error text) or "question" (a chat question)
    query: str
    target: str | None  # fingerprint of the seed ticket that should be found
    about: str


@dataclass
class ExperimentResult:
    name: str
    mode: str
    clean: bool
    model: str | None
    threshold: float
    hit_at_1: float
    hit_at_3: float
    hit_at_5: float
    mrr: float
    no_match_precision: float
    match_recall: float
    latency_p50_ms: float
    latency_p95_ms: float
    misses_at_3: list[str] = field(default_factory=list)
    false_matches: list[str] = field(default_factory=list)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def load_pairs(path: Path) -> list[Pair]:
    return [Pair(**row) for row in load_jsonl(path)]


def make_embedder(name: str) -> Embedder:
    model = MODELS[name]
    return HashingEmbedder() if model is None else SentenceTransformerEmbedder(model)


def check_scratch_database(url: str, force: bool) -> None:
    """The run wipes the database, so refuse anything that does not look like a scratch one."""
    database = make_url(url).database or ""
    if not force and not database.endswith(("_eval", "_test")):
        raise SystemExit(
            f"Refusing to wipe database {database!r}: its name must end in _eval or _test "
            "(or pass --force)."
        )


def reset_database(url: str) -> None:
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    config = Config(str(SERVER_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(SERVER_DIR / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")


def check_targets(pairs: Sequence[Pair]) -> None:
    known = {_fingerprint(t) for t in SEED_TICKETS}
    unknown = [p.id for p in pairs if p.target is not None and p.target not in known]
    if unknown:
        raise SystemExit(f"Pairs point at tickets that are not in the seed data: {unknown}")


def evaluate_retrieval(
    db: Session,
    embedder: Embedder,
    pairs: Sequence[Pair],
    *,
    mode: Mode,
    clean: bool,
    threshold: float,
    ids_by_fingerprint: dict[str, int],
) -> list[QueryOutcome]:
    outcomes = []
    for pair in pairs:
        started = time.perf_counter()
        result = retrieve(
            db,
            embedder,
            pair.query,
            threshold=threshold,
            mode=mode,
            clean=clean,
            # Chat strips "how did I fix..." from questions; that is part of cleaning.
            question=clean and pair.kind == "question",
        )
        latency_ms = (time.perf_counter() - started) * 1000
        target_id = ids_by_fingerprint.get(pair.target) if pair.target else None
        rank = correct_confidence = None
        for position, hit in enumerate(result.hits, start=1):
            if hit.ticket_id == target_id:
                rank, correct_confidence = position, hit.confidence
                break
        outcomes.append(
            QueryOutcome(
                query_id=pair.id,
                answerable=pair.target is not None,
                rank=rank,
                correct_confidence=correct_confidence,
                best_confidence=result.best_confidence,
                latency_ms=latency_ms,
            )
        )
    return outcomes


def summarise(
    name: str,
    mode: str,
    clean: bool,
    model: str | None,
    threshold: float,
    outcomes: Sequence[QueryOutcome],
) -> ExperimentResult:
    latencies = [o.latency_ms for o in outcomes]
    return ExperimentResult(
        name=name,
        mode=mode,
        clean=clean,
        model=model,
        threshold=threshold,
        hit_at_1=hit_rate(outcomes, 1),
        hit_at_3=hit_rate(outcomes, 3),
        hit_at_5=hit_rate(outcomes, 5),
        mrr=mrr(outcomes),
        no_match_precision=no_match_precision(outcomes, threshold),
        match_recall=match_recall(outcomes, threshold),
        latency_p50_ms=percentile(latencies, 50),
        latency_p95_ms=percentile(latencies, 95),
        misses_at_3=[o.query_id for o in outcomes if o.answerable and (o.rank or 99) > 3],
        false_matches=[
            o.query_id for o in outcomes if not o.answerable and o.best_confidence >= threshold
        ],
    )


def experiment_name(mode: str, clean: bool, model: str | None) -> str:
    parts = [mode, "cleaned" if clean else "raw"]
    if model is not None:
        parts.append(model)
    return " / ".join(parts)


def dedup_fingerprint(traceback_text: str) -> str:
    """Fingerprint a plain-text traceback exactly as POST /ingest would."""
    last_line = traceback_text.strip().splitlines()[-1]
    exception_type, _, message = last_line.partition(":")
    event = IngestEvent(
        exception_type=exception_type.strip(),
        message=message.strip(),
        stack_trace=traceback_text,
    )
    return _prepare(event, SEED_NOW).fingerprint


def evaluate_dedup(path: Path) -> dict[str, Any]:
    rows = load_jsonl(path)
    wrong: list[dict[str, Any]] = []
    counts = {"same_merged": 0, "same_split": 0, "different_split": 0, "different_merged": 0}
    for row in rows:
        merged = dedup_fingerprint(row["a"]) == dedup_fingerprint(row["b"])
        if row["same"]:
            counts["same_merged" if merged else "same_split"] += 1
        else:
            counts["different_merged" if merged else "different_split"] += 1
        if merged != row["same"]:
            wrong.append({"id": row["id"], "same": row["same"], "about": row["about"]})
    correct = len(rows) - len(wrong)
    return {
        "pairs": len(rows),
        "correct": correct,
        "accuracy": correct / len(rows) if rows else 0.0,
        **counts,
        "wrong": wrong,
    }


def run(
    database_url: str, models: Sequence[str], threshold: float, pairs: Sequence[Pair]
) -> dict[str, Any]:
    reset_database(database_url)
    engine = create_engine(database_url)
    experiments: list[ExperimentResult] = []
    tuning: dict[str, Any] = {}
    with Session(engine) as db:
        first = make_embedder(models[0])
        seed(db, first, now=SEED_NOW)
        ids_by_fingerprint = dict(db.execute(select(Ticket.fingerprint, Ticket.id)).tuples().all())

        def measure(embedder: Embedder, mode: Mode, clean: bool, model: str | None) -> None:
            outcomes = evaluate_retrieval(
                db,
                embedder,
                pairs,
                mode=mode,
                clean=clean,
                threshold=threshold,
                ids_by_fingerprint=ids_by_fingerprint,
            )
            name = experiment_name(mode, clean, model)
            experiments.append(summarise(name, mode, clean, model, threshold, outcomes))
            if mode == "hybrid" and clean and model is not None:
                sweep = threshold_sweep(outcomes)
                best = best_threshold(sweep)
                negatives = [o.best_confidence for o in outcomes if not o.answerable]
                found = [o.correct_confidence for o in outcomes if o.correct_confidence is not None]
                tuning[model] = {
                    "best": asdict(best) | {"balanced": best.balanced},
                    "highest_no_match_confidence": max(negatives, default=None),
                    "lowest_correct_confidence": min(found, default=None),
                    "sweep": [
                        asdict(p) | {"balanced": p.balanced}
                        for p in sweep
                        if round(p.threshold * 100) % 5 == 0
                    ],
                }

        # Keyword search does not use embeddings, so it is measured once.
        for clean in (False, True):
            measure(first, "keyword", clean, None)
        for index, model in enumerate(models):
            embedder = first if index == 0 else make_embedder(model)
            if index > 0:
                reindex(db, embedder, only_missing=False)
            embedder.embed(["warm up"])  # load the model before timing anything
            for mode in ("vector", "hybrid"):
                for clean in (False, True):
                    measure(embedder, mode, clean, model)
    engine.dispose()
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "threshold": threshold,
        "queries": len(pairs),
        "answerable": sum(1 for p in pairs if p.target is not None),
        "no_match": sum(1 for p in pairs if p.target is None),
        "tickets": len(SEED_TICKETS),
        "models": {m: MODELS[m] or "hashing (no model)" for m in models},
        "experiments": [asdict(e) for e in experiments],
        "threshold_tuning": tuning,
        "dedup": evaluate_dedup(EVAL_DIR / "dedup_pairs.jsonl"),
    }


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def to_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Evaluation results",
        "",
        f"Generated by `python -m eval.run` at {report['generated_at']}. "
        f"{report['queries']} queries ({report['answerable']} with a correct ticket, "
        f"{report['no_match']} with none) against {report['tickets']} seed tickets. "
        f"Confidence threshold {report['threshold']:.2f}.",
        "",
        "## Retrieval",
        "",
        "| Experiment | Hit@1 | Hit@3 | Hit@5 | MRR | No-match precision | Match recall "
        "| p50 ms | p95 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for e in report["experiments"]:
        lines.append(
            f"| {e['name']} | {_pct(e['hit_at_1'])} | {_pct(e['hit_at_3'])} | "
            f"{_pct(e['hit_at_5'])} | {e['mrr']:.3f} | {_pct(e['no_match_precision'])} | "
            f"{_pct(e['match_recall'])} | {e['latency_p50_ms']:.1f} | {e['latency_p95_ms']:.1f} |"
        )
    lines += [
        "",
        "Hit rates and MRR are over the queries that have a correct ticket. No-match precision "
        "is the share of no-match queries where nothing reached the threshold; match recall is "
        "the share of answerable queries whose correct ticket was returned at or above it.",
        "",
        "## Threshold tuning (hybrid, cleaned queries)",
        "",
    ]
    for model, tuning in report["threshold_tuning"].items():
        best = tuning["best"]
        lines += [
            f"**{model}**: best balance at {best['threshold']:.2f} "
            f"(match recall {_pct(best['match_recall'])}, "
            f"no-match precision {_pct(best['no_match_precision'])}). "
            f"Highest confidence on a no-match query: "
            f"{_num(tuning['highest_no_match_confidence'])}; lowest confidence of a correct "
            f"ticket that was found: {_num(tuning['lowest_correct_confidence'])}.",
            "",
            "| Threshold | Match recall | No-match precision |",
            "| ---: | ---: | ---: |",
        ]
        lines += [
            f"| {p['threshold']:.2f} | {_pct(p['match_recall'])} | "
            f"{_pct(p['no_match_precision'])} |"
            for p in tuning["sweep"]
            if 0.2 <= p["threshold"] <= 0.8
        ]
        lines.append("")
    dedup = report["dedup"]
    lines += [
        "## Deduplication",
        "",
        f"{dedup['correct']} of {dedup['pairs']} labelled traceback pairs judged correctly "
        f"({_pct(dedup['accuracy'])}).",
        "",
        "| | Same ticket | Separate tickets |",
        "| --- | ---: | ---: |",
        f"| Labelled same bug | {dedup['same_merged']} | {dedup['same_split']} |",
        f"| Labelled different bugs | {dedup['different_merged']} | {dedup['different_split']} |",
        "",
    ]
    if dedup["wrong"]:
        lines.append("Judged wrongly:")
        lines += [f"- {w['id']}: {w['about']}" for w in dedup["wrong"]]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.run", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--database-url",
        default=os.environ.get("EVAL_DATABASE_URL", DEFAULT_DATABASE_URL),
        help="Scratch database to wipe and load (default: EVAL_DATABASE_URL or %(default)s)",
    )
    parser.add_argument(
        "--models",
        default=",".join(MODELS),
        help="Comma-separated embedding models to compare: " + ", ".join(MODELS),
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=get_settings().retrieval_min_confidence,
        help="Confidence threshold for no-match precision (default: RETRIEVAL_MIN_CONFIDENCE)",
    )
    parser.add_argument("--pairs", type=Path, default=EVAL_DIR / "pairs.jsonl")
    parser.add_argument("--out", type=Path, default=EVAL_DIR / "results")
    parser.add_argument("--force", action="store_true", help="Allow any database name")
    args = parser.parse_args(argv)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    unknown = [m for m in models if m not in MODELS]
    if not models or unknown:
        parser.error(f"unknown model(s) {unknown}; choose from {', '.join(MODELS)}")
    check_scratch_database(args.database_url, args.force)
    pairs = load_pairs(args.pairs)
    check_targets(pairs)

    report = run(args.database_url, models, args.threshold, pairs)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    markdown = to_markdown(report)
    (args.out / "results.md").write_text(markdown + "\n")
    print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
