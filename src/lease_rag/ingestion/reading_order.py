"""Reading-order repair v2, page classification, and the reading-order gate (ADR-0009).

Ported from the Phase 1 spike (spikes/pdf_extraction/order.py and classify.py; P-07b measured it
on 88 text pages). pdfminer.six returns the Arabic text layer of these contracts in visual order
(glyphs left to right). ``visual_to_logical`` turns a visual line into logical order for a
right-to-left paragraph:

1. The line is split into left-to-right runs and everything else.
2. Segment order is reversed. Left-to-right runs keep their internal order; the other segments
   (Arabic letters, spaces, punctuation) are reversed character by character, and paired
   punctuation in them is mirrored.

Left-to-right runs: Western-digit / Latin tokens joined by ``. , / : - _ @ + #`` (optional
trailing ``%``); Arabic-Indic / Persian digit tokens joined by ``. , / :`` or the Arabic decimal
and thousands separators (a hyphen does not join them); tokens separated only by spaces form one
run when one of them contains a Latin letter. Apply to RAW extracted text, before NFKC.

This is an approximation, not a full bidirectional-text implementation (no embeddings, no nested
levels, no tables); the gate catches pages where it fails, and those go to OCR (ADR-0009 §3).
"""

import re
from dataclasses import dataclass
from typing import Final

from lease_rag.ingestion.normalize import (
    ALEF,
    ALEF_MAQSURA,
    ARABIC_INDIC_DIGITS,
    LAM,
    PERSIAN_DIGITS,
    TA_MARBUTA,
    arabic_words,
    is_arabic_letter,
    letter_count,
    normalize_display,
    remove_diacritics,
)

_AD = (
    ARABIC_INDIC_DIGITS[0]
    + "-"
    + ARABIC_INDIC_DIGITS[-1]
    + PERSIAN_DIGITS[0]
    + "-"
    + PERSIAN_DIGITS[-1]
)
_WESTERN_TOKEN = r"[0-9A-Za-z](?:[0-9A-Za-z.,/:\-_@+#]*[0-9A-Za-z])?%?"  # noqa: S105 (a regex, not a secret)
_ARABIC_DIGIT_TOKEN = f"[{_AD}](?:[{_AD}.,/:٫٬]*[{_AD}])?٪?"
_TOKEN_RE = re.compile(f"{_WESTERN_TOKEN}|{_ARABIC_DIGIT_TOKEN}")
_LATIN_RE = re.compile("[A-Za-z]")
_MIRROR = str.maketrans("()[]{}<>«»", ")(][}{><»«")


def _ltr_runs(line: str) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for match in _TOKEN_RE.finditer(line):
        start, end = match.span()
        if runs:
            prev_start, prev_end = runs[-1]
            gap = line[prev_end:start]
            has_latin = _LATIN_RE.search(line[prev_start:prev_end]) or _LATIN_RE.search(
                match.group(0)
            )
            if gap and not gap.strip(" ") and has_latin:
                runs[-1] = (prev_start, end)
                continue
        runs.append((start, end))
    return runs


def repair_line(line: str) -> str:
    """Visual -> logical for one line. A line without Arabic letters is returned unchanged."""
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


# --- Classification (ADR-0009 §3) -----------------------------------------------------------

MIN_LETTERS_TEXT_LAYER: Final = 50
MAX_BAD_CHAR_RATIO: Final = 0.05


def needs_ocr(raw_text: str) -> bool:
    """Fewer than 50 letters after normalization, or more than 5 % broken characters."""
    if letter_count(normalize_display(raw_text)) < MIN_LETTERS_TEXT_LAYER:
        return True
    bad = sum(1 for ch in raw_text if ch == "�" or 0xE000 <= ord(ch) <= 0xF8FF)
    return bool(raw_text) and bad / len(raw_text) > MAX_BAD_CHAR_RATIO


# --- Reading-order gate -----------------------------------------------------------------------

GATE_MIN_EVIDENCE: Final = 5
GATE_MAX_MIRRORED_SHARE: Final = 0.05


@dataclass(frozen=True)
class GateResult:
    status: str  # "pass" | "fail" | "insufficient"
    mirrored_share: float | None


def gate(logical_text: str) -> GateResult:
    """Decide from word shapes whether text is in logical order.

    Logical evidence: the definite article at a word start, a final-only letter (ta marbuta, alef
    maqsura) at a word end. Mirrored evidence: the same shapes reversed. Too little evidence is
    "insufficient", which does not fail the page.
    """
    words = arabic_words(remove_diacritics(normalize_display(logical_text)), min_len=2)
    article = ALEF + LAM
    finals = (TA_MARBUTA, ALEF_MAQSURA)
    logical = sum(1 for w in words if len(w) >= 4 and w.startswith(article))
    logical += sum(1 for w in words if w[-1] in finals)
    mirrored = sum(1 for w in words if len(w) >= 4 and w.endswith(article[::-1]))
    mirrored += sum(1 for w in words if w[0] in finals)
    total = logical + mirrored
    if total < GATE_MIN_EVIDENCE:
        return GateResult("insufficient", None)
    share = mirrored / total
    return GateResult("pass" if share <= GATE_MAX_MIRRORED_SHARE else "fail", share)
