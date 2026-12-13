"""Reading-order repair v2 and reading-order gate (P-07b). Spike code, not production.

``visual_to_logical`` turns a line stored in visual order (glyphs left to right, as pdfminer.six
returns these contracts) into logical order for a right-to-left paragraph:

1. The line is split into left-to-right runs and everything else.
2. Segment order is reversed. Left-to-right runs keep their internal order; the other segments
   (Arabic letters, spaces, punctuation) are reversed character by character, and paired
   punctuation in them is mirrored.

Left-to-right runs, following the Unicode bidirectional rules that matter for contracts:
- Western-digit / Latin tokens: digits and Latin letters joined by ``. , / : - _ @ + #`` (numbers
  with separators, dates, e-mail addresses, reference IDs), with an optional trailing ``%``.
- Arabic-Indic / Persian-digit tokens: digits joined by ``. , / :`` or the Arabic decimal and
  thousands separators. A hyphen does NOT join them (it is a neutral between Arabic numbers, so
  hyphen-separated Arabic-Indic groups are displayed right to left).
- Tokens separated only by spaces form one run when at least one of them contains a Latin letter
  (Latin phrases, "Building 12"). Numbers separated by spaces stay separate runs.

Apply to RAW extracted text, before NFKC: a lam-alef ligature is one code point in visual order.
This is not a full bidi implementation (no explicit embeddings, no nested levels, no tables).
python-bidi was not used: its license is LGPL v3 (P-07b allows permissive licenses only).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from normalize import ARABIC_INDIC_DIGITS, PERSIAN_DIGITS, is_arabic_letter

_AD = ARABIC_INDIC_DIGITS[0] + "-" + ARABIC_INDIC_DIGITS[-1] + PERSIAN_DIGITS[0] + "-" + PERSIAN_DIGITS[-1]
_WESTERN_TOKEN = r"[0-9A-Za-z](?:[0-9A-Za-z.,/:\-_@+#]*[0-9A-Za-z])?%?"
_ARABIC_DIGIT_TOKEN = f"[{_AD}](?:[{_AD}.,/:\u066b\u066c]*[{_AD}])?\u066a?"
_TOKEN_RE = re.compile(f"{_WESTERN_TOKEN}|{_ARABIC_DIGIT_TOKEN}")
_LATIN_RE = re.compile("[A-Za-z]")
_MIRROR = str.maketrans("()[]{}<>\u00ab\u00bb", ")(][}{><\u00bb\u00ab")


def _ltr_runs(line: str) -> list[tuple[int, int]]:
    """(start, end) of each left-to-right run in a visual-order line."""
    runs: list[tuple[int, int]] = []
    for match in _TOKEN_RE.finditer(line):
        start, end = match.span()
        if runs:
            prev_start, prev_end = runs[-1]
            gap = line[prev_end:start]
            has_latin = _LATIN_RE.search(line[prev_start:prev_end]) or _LATIN_RE.search(match.group(0))
            if gap and not gap.strip(" ") and has_latin:
                runs[-1] = (prev_start, end)
                continue
        runs.append((start, end))
    return runs


def repair_line(line: str) -> str:
    """Visual -> logical for one line. Lines without Arabic letters are returned unchanged."""
    if not any(is_arabic_letter(ch) for ch in line):
        return line
    segments: list[str] = []
    position = 0
    for start, end in _ltr_runs(line):
        if start > position:
            segments.append(line[position:start][::-1].translate(_MIRROR))
        segments.append(line[start:end])
        position = end
    if position < len(line):
        segments.append(line[position:][::-1].translate(_MIRROR))
    return "".join(reversed(segments))


def visual_to_logical(text: str) -> str:
    return "\n".join(repair_line(line) for line in text.splitlines())


# --- Reading-order gate ---------------------------------------------------------------------------

GATE_MIN_EVIDENCE = 5
GATE_MAX_MIRRORED_SHARE = 0.05


@dataclass(frozen=True)
class GateResult:
    status: str  # "pass" | "fail" | "insufficient"
    mirrored_share: float | None


def reading_order_gate(logical: int, mirrored: int) -> GateResult:
    """Decide from word-shape counts whether text is in logical order.

    ``logical``: definite article at a word start + final-only letter at a word end.
    ``mirrored``: the same shapes mirrored (article reversed at a word end, final-only letter at a
    word start). A page with too little evidence is "insufficient": it is not failed, and it is
    not used as an OCR reference either.
    """
    total = logical + mirrored
    if total < GATE_MIN_EVIDENCE:
        return GateResult("insufficient", None)
    share = mirrored / total
    return GateResult("pass" if share <= GATE_MAX_MIRRORED_SHARE else "fail", share)
