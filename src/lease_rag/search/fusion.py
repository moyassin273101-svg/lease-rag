"""Reciprocal Rank Fusion of ranked candidate lists (P-16, docs/design/phase6-plan.md 5).

Each list is ordered best first. An item's fused score is the sum over the lists that hold it of
``weight / (k + rank)``, with ranks counted from 1. Ties keep the order of first appearance
(the keyword list is passed first), so the result is deterministic for the same inputs.
"""

from collections.abc import Hashable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Ranking[T: Hashable]:
    items: Sequence[T]
    weight: float


def fuse[T: Hashable](rankings: Sequence[Ranking[T]], k: int, limit: int) -> list[T]:
    """The ``limit`` best items of all rankings by weighted reciprocal rank."""
    if k < 1:
        msg = "k must be at least 1"
        raise ValueError(msg)
    scores: dict[T, float] = {}
    for ranking in rankings:
        if ranking.weight < 0:
            msg = "weights must not be negative"
            raise ValueError(msg)
        for rank, item in enumerate(dict.fromkeys(ranking.items), start=1):
            scores[item] = scores.get(item, 0.0) + ranking.weight / (k + rank)
    # sorted() is stable: equal scores keep the order in which items were first seen.
    ordered = sorted(scores.items(), key=lambda entry: entry[1], reverse=True)
    return [item for item, _ in ordered[: max(0, limit)]]
