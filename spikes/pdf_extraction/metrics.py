"""CER / WER helpers and small statistics for the P-07 spike. Spike code, not production."""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Sequence

from rapidfuzz.distance import Levenshtein


def cer(reference: str, hypothesis: str) -> float:
    """Character error rate: Levenshtein distance / reference length (1.0 if both empty is 0)."""
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return Levenshtein.distance(reference, hypothesis) / len(reference)


def wer(reference: str, hypothesis: str) -> float:
    """Word error rate on whitespace tokens: word-level Levenshtein / reference word count."""
    ref = reference.split()
    hyp = hypothesis.split()
    if not ref:
        return 0.0 if not hyp else 1.0
    return Levenshtein.distance(ref, hyp) / len(ref)


def bag_recall(reference: str, hypothesis: str) -> float:
    """Share of reference words (multiset) found in the hypothesis; ignores reading order."""
    ref = Counter(reference.split())
    if not ref:
        return 1.0
    hyp = Counter(hypothesis.split())
    found = sum(min(n, hyp[w]) for w, n in ref.items())
    return found / sum(ref.values())


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Nearest-rank percentile; None for an empty sequence."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def describe(values: Sequence[float], digits: int = 4) -> dict[str, float | int | None]:
    """n, mean, median, p25, p75, p90, p95, min, max, rounded. Empty input gives n=0 and None values."""
    if not values:
        return {"n": 0, "mean": None, "median": None, "p25": None, "p75": None, "p90": None,
                "p95": None, "min": None, "max": None}

    def r(x: float | None) -> float | None:
        return None if x is None else round(x, digits)

    return {
        "n": len(values),
        "mean": r(statistics.fmean(values)),
        "median": r(statistics.median(values)),
        "p25": r(percentile(values, 25)),
        "p75": r(percentile(values, 75)),
        "p90": r(percentile(values, 90)),
        "p95": r(percentile(values, 95)),
        "min": r(min(values)),
        "max": r(max(values)),
    }
