"""Arabic text normalization (architecture section 4 step 6; ADR-0009 section 7).

Ported from the Phase 1 spike (spikes/pdf_extraction/normalize.py). Two forms:

- ``display``: NFKC (presentation forms and the lam-alef ligature -> base letters), invisible and
  bidi controls removed, tatweel removed, Persian yeh / keheh / heh -> Arabic, whitespace inside a
  line collapsed. Keeps diacritics, hamza forms, ta marbuta, and the original digits.
- ``search``: the display form plus diacritics removed, alef variants unified, alef maqsura -> ya,
  ta marbuta -> ha, and Arabic-Indic / Persian digits -> Western digits.

Letters are written as ``\\u`` escapes; the comment names each one.
"""

import re
import unicodedata
from typing import Final

TATWEEL: Final = "ـ"  # tatweel (kashida)
ALEF: Final = "ا"  # alef
LAM: Final = "ل"  # lam
TA_MARBUTA: Final = "ة"  # ta marbuta
HA: Final = "ه"  # ha
ALEF_MAQSURA: Final = "ى"  # alef maqsura
YA: Final = "ي"  # ya
KAF: Final = "ك"  # kaf

# Alef with hamza above / below, alef with madda, alef wasla -> bare alef (search form only).
ALEF_VARIANTS: Final = {"أ": ALEF, "إ": ALEF, "آ": ALEF, "ٱ": ALEF}
# Persian code points that Arabic PDFs often use for ya, kaf and ha (both forms).
PERSIAN_LETTERS: Final = {"ی": YA, "ک": KAF, "ہ": HA}

ARABIC_INDIC_DIGITS: Final = "٠١٢٣٤٥٦٧٨٩"
PERSIAN_DIGITS: Final = "۰۱۲۳۴۵۶۷۸۹"
WESTERN_DIGITS: Final = "0123456789"

_TO_WESTERN = str.maketrans(ARABIC_INDIC_DIGITS + PERSIAN_DIGITS, WESTERN_DIGITS * 2)
# Display form: Persian digits become Arabic-Indic (same digit, Arabic shape).
_PERSIAN_TO_ARABIC_DIGITS = str.maketrans(PERSIAN_DIGITS, ARABIC_INDIC_DIGITS)
_PERSIAN_LETTERS = str.maketrans(PERSIAN_LETTERS)
_SEARCH_LETTERS = str.maketrans({**ALEF_VARIANTS, ALEF_MAQSURA: YA, TA_MARBUTA: HA})

# Harakat, shadda, sukun, superscript alef, and Quranic annotation marks.
_DIACRITICS_RE = re.compile("[ً-ٰٟۖ-ۭ]")
# Zero-width characters and bidi controls (often left in PDF text layers).
_INVISIBLE_RE = re.compile("[​-‏‪-‮⁦-⁩﻿]")
_SPACES_RE = re.compile(r"[^\S\n]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")

ARABIC_RANGES: Final = (
    (0x0600, 0x06FF),
    (0x0750, 0x077F),
    (0x08A0, 0x08FF),
    (0xFB50, 0xFDFF),
    (0xFE70, 0xFEFF),
)


def is_arabic_letter(ch: str) -> bool:
    """Arabic-script code point whose Unicode category is a letter (not a digit or a mark)."""
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in ARABIC_RANGES) and unicodedata.category(ch).startswith(
        "L"
    )


def to_western_digits(text: str) -> str:
    return text.translate(_TO_WESTERN)


def remove_diacritics(text: str) -> str:
    return _DIACRITICS_RE.sub("", text)


def normalize_display(text: str) -> str:
    """Display form. Keeps line breaks (pages are line-oriented); collapses other whitespace."""
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE_RE.sub("", text).replace(TATWEEL, "")
    text = text.translate(_PERSIAN_LETTERS).translate(_PERSIAN_TO_ARABIC_DIGITS)
    lines = [_SPACES_RE.sub(" ", line).strip() for line in text.split("\n")]
    return _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()


def normalize_search(text: str) -> str:
    """Search form, on one line: for matching, full-text search, and field rules."""
    text = remove_diacritics(normalize_display(text))
    text = to_western_digits(text.translate(_SEARCH_LETTERS))
    return _SPACES_RE.sub(" ", text.replace("\n", " ")).strip()


def letter_count(text: str) -> int:
    """Arabic and Latin letters."""
    return sum(1 for ch in text if is_arabic_letter(ch) or (ch.isascii() and ch.isalpha()))


def arabic_words(text: str, min_len: int = 1) -> list[str]:
    """Maximal runs of Arabic letters with at least ``min_len`` letters."""
    words: list[str] = []
    current: list[str] = []
    for ch in text + " ":
        if is_arabic_letter(ch):
            current.append(ch)
            continue
        if len(current) >= min_len:
            words.append("".join(current))
        current = []
    return words
