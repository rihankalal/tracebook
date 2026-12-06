import pytest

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


def outcome(rank, *, answerable=True, correct=None, best=0.0, query_id="q"):
    return QueryOutcome(query_id, answerable, rank, correct, best, 1.0)


OUTCOMES = [
    outcome(1, correct=0.8, best=0.8),
    outcome(2, correct=0.5, best=0.6),
    outcome(4, correct=0.3, best=0.7),
    outcome(None, best=0.4),
    outcome(None, answerable=False, best=0.2),
    outcome(None, answerable=False, best=0.55),
]


def test_hit_rate_counts_only_answerable_queries():
    assert hit_rate(OUTCOMES, 1) == 0.25
    assert hit_rate(OUTCOMES, 3) == 0.5
    assert hit_rate(OUTCOMES, 5) == 0.75


def test_mrr_counts_a_miss_as_zero():
    assert mrr(OUTCOMES) == pytest.approx((1 + 1 / 2 + 1 / 4 + 0) / 4)


def test_no_match_precision_is_share_of_negatives_declined():
    assert no_match_precision(OUTCOMES, 0.5) == 0.5
    assert no_match_precision(OUTCOMES, 0.6) == 1.0
    assert no_match_precision(OUTCOMES, 0.1) == 0.0


def test_match_recall_needs_the_correct_ticket_above_threshold():
    assert match_recall(OUTCOMES, 0.5) == 0.5
    assert match_recall(OUTCOMES, 0.0) == 0.75


def test_empty_inputs_give_zero():
    assert hit_rate([], 3) == 0.0
    assert mrr([]) == 0.0
    assert no_match_precision([], 0.5) == 0.0
    assert match_recall([], 0.5) == 0.0
    assert percentile([], 50) == 0.0


def test_percentile_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50.0
    assert percentile(values, 95) == 95.0
    assert percentile([3.0], 95) == 3.0


def test_best_threshold_takes_the_middle_of_the_widest_tie():
    points = threshold_sweep(OUTCOMES, 0.0, 1.0, 0.05)
    best = best_threshold(points)
    # Two runs tie at (recall + precision) / 2 = 0.625: 0.25 to 0.30 (recall 75%, precision
    # 50%) and 0.60 to 0.80 (recall 25%, precision 100%). The wider run wins; 0.70 is its middle.
    assert best.balanced == pytest.approx(0.625)
    assert best.threshold == pytest.approx(0.7)
