"""Arabic text normalization and character statistics for the P-07 spike.

Spike code, not production (see README.md). Every Arabic character is written as a ``\\u`` escape
so the repository check "no Arabic text outside the keyword allow-list and the normalization
tables" stays simple; the comment next to each entry names the letter.

Two outputs, per architecture section 4 step 6:
- ``normalize_display``: NFKC (presentation forms -> base letters), tatweel removed, whitespace
  collapsed. Keeps diacritics, hamza forms, ta marbuta, and the original digits.
- ``normalize_search``: display form plus diacritics removed, alef/hamza variants unified,
  alef maqsura -> ya, ta marbuta -> ha, Persian letter variants -> Arabic, and Arabic-Indic digits
  -> Western digits. Used for matching, the OCR proxy comparison, and the lexicon.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

# --- Character tables --------------------------------------------------------------------------

TATWEEL = "\u0640"  # Arabic tatweel (kashida)
ALEF = "\u0627"  # alef
LAM = "\u0644"  # lam
TA_MARBUTA = "\u0629"  # ta marbuta
HA = "\u0647"  # ha
ALEF_MAQSURA = "\u0649"  # alef maqsura
YA = "\u064a"  # ya
KAF = "\u0643"  # kaf

# Alef with hamza above / below, alef with madda, alef wasla -> bare alef.
ALEF_VARIANTS = {"\u0623": ALEF, "\u0625": ALEF, "\u0622": ALEF, "\u0671": ALEF}
# Persian/Urdu code points that Arabic PDFs often use for ya and kaf.
PERSIAN_VARIANTS = {"\u06cc": YA, "\u06a9": KAF, "\u06c1": HA}

ARABIC_INDIC_DIGITS = "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
PERSIAN_DIGITS = "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9"
WESTERN_DIGITS = "0123456789"

_TO_WESTERN = str.maketrans(ARABIC_INDIC_DIGITS + PERSIAN_DIGITS, WESTERN_DIGITS * 2)
_TO_ARABIC_INDIC = str.maketrans(WESTERN_DIGITS, ARABIC_INDIC_DIGITS)
_SEARCH_LETTERS = str.maketrans(
    {**ALEF_VARIANTS, **PERSIAN_VARIANTS, ALEF_MAQSURA: YA, TA_MARBUTA: HA}
)

# Harakat, shadda, sukun, superscript alef, and Quranic annotation marks.
_DIACRITICS_RE = re.compile("[\u064b-\u065f\u0670\u06d6-\u06ed]")
# Zero-width characters and bidi controls (often left in PDF text layers).
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_WHITESPACE_RE = re.compile(r"\s+")

# Code point ranges treated as "Arabic script" (same ranges as the summary guard).
ARABIC_RANGES: tuple[tuple[int, int], ...] = (
    (0x0600, 0x06FF),
    (0x0750, 0x077F),
    (0x08A0, 0x08FF),
    (0xFB50, 0xFDFF),
    (0xFE70, 0xFEFF),
)
PRESENTATION_RANGES: tuple[tuple[int, int], ...] = ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF))


def _in_ranges(ch: str, ranges: tuple[tuple[int, int], ...]) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in ranges)


def is_arabic_letter(ch: str) -> bool:
    """Arabic-script code point whose Unicode category is a letter (excludes digits, marks)."""
    return _in_ranges(ch, ARABIC_RANGES) and unicodedata.category(ch).startswith("L")


def is_presentation_form(ch: str) -> bool:
    return _in_ranges(ch, PRESENTATION_RANGES)


def is_private_use(ch: str) -> bool:
    return unicodedata.category(ch) == "Co"


# --- Normalization steps -----------------------------------------------------------------------


def nfkc(text: str) -> str:
    """NFKC; this also maps Arabic presentation forms (incl. lam-alef ligatures) to base letters."""
    return unicodedata.normalize("NFKC", text)


def remove_tatweel(text: str) -> str:
    return text.replace(TATWEEL, "")


def remove_diacritics(text: str) -> str:
    return _DIACRITICS_RE.sub("", text)


def remove_invisible(text: str) -> str:
    return _INVISIBLE_RE.sub("", text)


def unify_letters(text: str) -> str:
    """Alef/hamza variants -> alef, alef maqsura -> ya, ta marbuta -> ha, Persian -> Arabic."""
    return text.translate(_SEARCH_LETTERS)


def to_western_digits(text: str) -> str:
    return text.translate(_TO_WESTERN)


def to_arabic_indic_digits(text: str) -> str:
    return text.translate(_TO_ARABIC_INDIC)


def collapse_whitespace(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _pipeline(text: str, steps: tuple[Callable[[str], str], ...]) -> str:
    for step in steps:
        text = step(text)
    return text


_DISPLAY_STEPS: tuple[Callable[[str], str], ...] = (
    nfkc,
    remove_invisible,
    remove_tatweel,
    collapse_whitespace,
)
_SEARCH_STEPS: tuple[Callable[[str], str], ...] = (
    *_DISPLAY_STEPS[:-1],
    remove_diacritics,
    unify_letters,
    to_western_digits,
    collapse_whitespace,
)


def normalize_display(text: str) -> str:
    return _pipeline(text, _DISPLAY_STEPS)


def normalize_search(text: str) -> str:
    return _pipeline(text, _SEARCH_STEPS)


# --- Visual order -> logical order ----------------------------------------------------------------

_LTR_CHAR = "0-9A-Za-z" + ARABIC_INDIC_DIGITS[0] + "-" + ARABIC_INDIC_DIGITS[-1] \
    + PERSIAN_DIGITS[0] + "-" + PERSIAN_DIGITS[-1]
# A left-to-right run: digits / Latin letters, possibly joined by date and number punctuation.
_LTR_RUN_RE = re.compile(f"[{_LTR_CHAR}](?:[{_LTR_CHAR}/.,:\\-]*[{_LTR_CHAR}])?")


def visual_to_logical(text: str) -> str:
    """Approximate inverse bidi for text stored in visual (left-to-right glyph) order.

    Each line that contains Arabic letters is reversed, then every left-to-right run (numbers,
    dates, Latin words) is reversed back. Apply to the RAW extracted text, before NFKC: a lam-alef
    ligature is one code point in visual order and must be reversed as one unit.
    Limits: the word order of multi-word Latin phrases inside an Arabic line is reversed, and
    brackets are not mirrored. A measurement aid for the spike, not a full bidi implementation.
    """
    lines: list[str] = []
    for line in text.splitlines():
        if not any(is_arabic_letter(ch) for ch in line):
            lines.append(line)
            continue
        lines.append(_LTR_RUN_RE.sub(lambda m: m.group(0)[::-1], line[::-1]))
    return "\n".join(lines)


# --- Statistics (counts only; never text) --------------------------------------------------------


def char_issue_counts(text: str) -> dict[str, int]:
    """Counts of the normalization issues the spike reports. Input is the raw extracted text."""
    counts = {
        "chars": len(text),
        "arabic_letters": 0,
        "latin_letters": 0,
        "presentation_forms": 0,
        "tatweel": 0,
        "diacritics": 0,
        "alef_variants": 0,
        "alef_maqsura": 0,
        "ta_marbuta": 0,
        "persian_letter_variants": 0,
        "arabic_indic_digits": 0,
        "persian_digits": 0,
        "western_digits": 0,
        "replacement_chars": 0,
        "private_use_chars": 0,
        "invisible_controls": 0,
    }
    for ch in text:
        if is_presentation_form(ch):
            counts["presentation_forms"] += 1
        if is_arabic_letter(ch):
            counts["arabic_letters"] += 1
        elif ch.isascii() and ch.isalpha():
            counts["latin_letters"] += 1
        if ch == TATWEEL:
            counts["tatweel"] += 1
        elif _DIACRITICS_RE.match(ch):
            counts["diacritics"] += 1
        elif ch in ALEF_VARIANTS:
            counts["alef_variants"] += 1
        elif ch == ALEF_MAQSURA:
            counts["alef_maqsura"] += 1
        elif ch == TA_MARBUTA:
            counts["ta_marbuta"] += 1
        elif ch in PERSIAN_VARIANTS:
            counts["persian_letter_variants"] += 1
        elif ch in ARABIC_INDIC_DIGITS:
            counts["arabic_indic_digits"] += 1
        elif ch in PERSIAN_DIGITS:
            counts["persian_digits"] += 1
        elif ch in WESTERN_DIGITS:
            counts["western_digits"] += 1
        elif ch == "\ufffd":
            counts["replacement_chars"] += 1
        elif is_private_use(ch):
            counts["private_use_chars"] += 1
        elif _INVISIBLE_RE.match(ch):
            counts["invisible_controls"] += 1
    return counts


def arabic_letter_count(text: str) -> int:
    return sum(1 for ch in text if is_arabic_letter(ch))


def arabic_words(text: str, min_len: int = 1) -> list[str]:
    """Maximal runs of Arabic letters with at least ``min_len`` letters."""
    words: list[str] = []
    current: list[str] = []
    for ch in text:
        if is_arabic_letter(ch):
            current.append(ch)
            continue
        if len(current) >= min_len:
            words.append("".join(current))
        current = []
    if len(current) >= min_len:
        words.append("".join(current))
    return words
