"""Pure metric functions, kept apart from the database so they are easy to test.

Ranks are 1-based positions of the correct ticket in the top 5, or None when it is not there.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class QueryOutcome:
    """What retrieval returned for one evaluation query."""

    query_id: str
    answerable: bool
    rank: int | None  # rank of the correct ticket, None if missing or no correct ticket exists
    correct_confidence: float | None  # confidence of the correct ticket, if it was returned
    best_confidence: float  # highest confidence among all returned tickets
    latency_ms: float


def hit_rate(outcomes: Sequence[QueryOutcome], k: int) -> float:
    answerable = [o for o in outcomes if o.answerable]
    if not answerable:
        return 0.0
    return sum(1 for o in answerable if o.rank is not None and o.rank <= k) / len(answerable)


def mrr(outcomes: Sequence[QueryOutcome]) -> float:
    """Mean reciprocal rank over answerable queries; a miss counts as 0."""
    answerable = [o for o in outcomes if o.answerable]
    if not answerable:
        return 0.0
    return sum(1 / o.rank for o in answerable if o.rank is not None) / len(answerable)


def no_match_precision(outcomes: Sequence[QueryOutcome], threshold: float) -> float:
    """Share of no-match queries where nothing reached the threshold (the system declined)."""
    negatives = [o for o in outcomes if not o.answerable]
    if not negatives:
        return 0.0
    return sum(1 for o in negatives if o.best_confidence < threshold) / len(negatives)


def match_recall(outcomes: Sequence[QueryOutcome], threshold: float) -> float:
    """Share of answerable queries whose correct ticket is returned at or above the threshold.

    This is the other side of no-match precision: a threshold that declines everything scores
    perfectly there and zero here.
    """
    answerable = [o for o in outcomes if o.answerable]
    if not answerable:
        return 0.0
    accepted = sum(
        1
        for o in answerable
        if o.correct_confidence is not None and o.correct_confidence >= threshold
    )
    return accepted / len(answerable)


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(q / 100 * len(ordered)) - 1)
    return ordered[index]


@dataclass(frozen=True)
class ThresholdPoint:
    threshold: float
    match_recall: float
    no_match_precision: float

    @property
    def balanced(self) -> float:
        return (self.match_recall + self.no_match_precision) / 2


def threshold_sweep(
    outcomes: Sequence[QueryOutcome], start: float = 0.0, stop: float = 1.0, step: float = 0.01
) -> list[ThresholdPoint]:
    points = []
    steps = round((stop - start) / step)
    for i in range(steps + 1):
        t = round(start + i * step, 4)
        points.append(ThresholdPoint(t, match_recall(outcomes, t), no_match_precision(outcomes, t)))
    return points


def best_threshold(points: Sequence[ThresholdPoint]) -> ThresholdPoint:
    """The threshold with the best balance of match recall and no-match precision.

    Several neighbouring thresholds usually tie. The middle of the widest run of tied values
    is taken, so the choice sits as far as possible from the edges where scores flip.
    """
    best = max(p.balanced for p in points)
    runs: list[list[ThresholdPoint]] = []
    current: list[ThresholdPoint] = []
    for point in points:
        if math.isclose(point.balanced, best):
            current.append(point)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    widest = max(runs, key=len)
    return widest[(len(widest) - 1) // 2]
