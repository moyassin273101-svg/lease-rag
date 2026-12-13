"""Number fidelity between two readings of the same page (P-07b, W3). Spike code, not production.

Compares the numeric tokens of two texts (for example the repaired text layer and OCR output).
Everything returned is a count; no token ever leaves this module.
"""

from __future__ import annotations

import re
from collections import Counter

from normalize import nfkc, to_western_digits

# Digits joined by number/date punctuation. Arabic decimal (U+066B) and thousands (U+066C)
# separators are mapped to "." and "," first.
_ARABIC_SEPARATORS = str.maketrans({"\u066b": ".", "\u066c": ","})
_NUMBER_RE = re.compile(r"\d+(?:[.,/:\-]\d+)*")
_DATE_RE = re.compile(r"(?:\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{4})")
_AMOUNT_RE = re.compile(r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{1,2})")
_PARTS_RE = re.compile(r"[.,/:\-]")
LONG_INTEGER_DIGITS = 5

CATEGORIES: tuple[str, ...] = ("all", "date_like", "amount_like", "long_integer")


def numeric_tokens(text: str) -> list[str]:
    """Numeric tokens after NFKC and digit unification (ASCII digits and separators only)."""
    unified = to_western_digits(nfkc(text)).translate(_ARABIC_SEPARATORS)
    return [m.group(0) for m in re.finditer(_NUMBER_RE.pattern, unified, flags=re.ASCII)]


def category(token: str) -> str:
    """"date_like", "amount_like" (grouped or decimal), "long_integer" (5+ digits), or "other"."""
    if _DATE_RE.fullmatch(token):
        return "date_like"
    if _AMOUNT_RE.fullmatch(token):
        return "amount_like"
    if token.isdigit() and len(token) >= LONG_INTEGER_DIGITS:
        return "long_integer"
    return "other"


def _swap_parts(token: str) -> str:
    """Reverse the order of the separator-delimited parts: 1446/05/12 -> 12/05/1446."""
    parts = _PARTS_RE.split(token)
    separators = _PARTS_RE.findall(token)
    out = [parts[-1]]
    for part, separator in zip(reversed(parts[:-1]), reversed(separators)):
        out.extend((separator, part))
    return "".join(out)


def compare(tokens_a: list[str], tokens_b: list[str]) -> dict[str, int]:
    """Multiset comparison of two token lists; counts per category plus reversal diagnostics.

    Keys: ``<category>_a``, ``<category>_b``, ``<category>_matched`` for each category in
    CATEGORIES; ``exact_match`` (1 if the multisets are equal); ``digit_reversals`` (unmatched
    A tokens whose character-reversed form is an unmatched B token, e.g. 1446 / 6441);
    ``part_order_swaps`` (unmatched A tokens whose parts appear in the opposite order in an
    unmatched B token, e.g. 1446/05/12 / 12/05/1446).
    """
    a, b = Counter(tokens_a), Counter(tokens_b)
    matched = a & b
    out: dict[str, int] = {f"{c}_{side}": 0 for c in CATEGORIES for side in ("a", "b", "matched")}
    for side, counter in (("a", a), ("b", b), ("matched", matched)):
        for token, n in counter.items():
            out[f"all_{side}"] += n
            kind = category(token)
            if kind != "other":
                out[f"{kind}_{side}"] += n
    out["exact_match"] = int(a == b)
    rest_a, rest_b = a - b, b - a
    reversals = swaps = 0
    for token, n in rest_a.items():
        mirrored = token[::-1]
        if mirrored != token and rest_b[mirrored]:
            hit = min(n, rest_b[mirrored])
            reversals += hit
            rest_b[mirrored] -= hit
            continue
        swapped = _swap_parts(token)
        if swapped != token and rest_b[swapped]:
            hit = min(n, rest_b[swapped])
            swaps += hit
            rest_b[swapped] -= hit
    out["digit_reversals"] = reversals
    out["part_order_swaps"] = swaps
    return out
