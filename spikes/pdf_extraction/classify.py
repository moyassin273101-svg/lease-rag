"""Page classification, visual-order heuristics, and design signals for the P-07 spike.

Spike code, not production. All functions return counts or flags, never text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from guard import ALLOWED_KEYWORDS
from normalize import (
    ALEF,
    ALEF_MAQSURA,
    LAM,
    TA_MARBUTA,
    arabic_words,
    char_issue_counts,
    normalize_display,
    normalize_search,
    remove_diacritics,
    to_western_digits,
)

# --- Page classification -------------------------------------------------------------------------

# A page is "text-layer" when its extracted text, after display normalization, has at least this
# many letters (Arabic + Latin) AND at most this share of broken characters (U+FFFD + private use).
MIN_LETTERS_TEXT_LAYER = 50
MAX_BAD_CHAR_RATIO = 0.05


@dataclass(frozen=True)
class PageClass:
    label: str  # "text" or "ocr"
    reason: str  # "letters" | "too_few_letters" | "broken_chars"


def classify_page(text: str) -> PageClass:
    """Decide text-layer vs needs-OCR for one page from its raw extracted text."""
    raw = char_issue_counts(text)
    norm = char_issue_counts(normalize_display(text))
    letters = norm["arabic_letters"] + norm["latin_letters"]
    if letters < MIN_LETTERS_TEXT_LAYER:
        return PageClass("ocr", "too_few_letters")
    bad = raw["replacement_chars"] + raw["private_use_chars"]
    if raw["chars"] and bad / raw["chars"] > MAX_BAD_CHAR_RATIO:
        return PageClass("ocr", "broken_chars")
    return PageClass("text", "letters")


# --- Visual-order (reversed text) heuristics -----------------------------------------------------


@dataclass(frozen=True)
class ReversalEvidence:
    words: int
    final_letter_at_start: int  # ta marbuta / alef maqsura starting a word: impossible in logical order
    final_letter_at_end: int
    article_at_start: int  # alef+lam at word start (definite article, logical order)
    article_reversed_at_end: int  # lam+alef at word end (what a reversed article looks like)

    @property
    def suspected(self) -> bool:
        """Reversed if word-final letters appear more often at word starts than at word ends."""
        total = self.final_letter_at_start + self.final_letter_at_end
        return total >= 5 and self.final_letter_at_start > self.final_letter_at_end


def positional_evidence(text: str) -> ReversalEvidence:
    words = arabic_words(remove_diacritics(normalize_display(text)), min_len=2)
    finals = (TA_MARBUTA, ALEF_MAQSURA)
    article = ALEF + LAM
    return ReversalEvidence(
        words=len(words),
        final_letter_at_start=sum(1 for w in words if w[0] in finals),
        final_letter_at_end=sum(1 for w in words if w[-1] in finals),
        article_at_start=sum(1 for w in words if len(w) >= 4 and w.startswith(article)),
        article_reversed_at_end=sum(1 for w in words if len(w) >= 4 and w.endswith(article[::-1])),
    )


def search_words(text: str, min_len: int = 3) -> list[str]:
    return arabic_words(normalize_search(text), min_len=min_len)


def lexicon_hit_rates(words: list[str], lexicon: set[str]) -> tuple[float | None, float | None]:
    """(forward hit-rate, reversed-word hit-rate) of ``words`` against ``lexicon``."""
    if not words or not lexicon:
        return None, None
    fwd = sum(1 for w in words if w in lexicon) / len(words)
    rev = sum(1 for w in words if w[::-1] in lexicon) / len(words)
    return fwd, rev


def build_lexicon(word_lists: Iterable[list[str]], min_count: int = 2) -> set[str]:
    counts: dict[str, int] = {}
    for words in word_lists:
        for w in words:
            counts[w] = counts.get(w, 0) + 1
    return {w for w, n in counts.items() if n >= min_count}


# --- Design signals (counts only) ---------------------------------------------------------------

KEYWORD_KEYS: dict[str, str] = {"keyword_clause_al_band": ALLOWED_KEYWORDS[0],
                                "keyword_article_al_madda": ALLOWED_KEYWORDS[1]}
_KEYWORDS_SEARCH = {key: normalize_search(word) for key, word in KEYWORD_KEYS.items()}

_DATE_DMY_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{4})(?!\d)")
_DATE_YMD_RE = re.compile(r"(?<!\d)(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})(?!\d)")
_ARABIC_LETTER_CLASS = "\u0621-\u064a"
# Year followed by the Hijri abbreviation (ha, optional tatweel) or the Gregorian one (mim).
_HIJRI_MARK_RE = re.compile("\\d{4}\\s*\u0647\u0640?(?![" + _ARABIC_LETTER_CLASS + "])")
_GREG_MARK_RE = re.compile("\\d{4}\\s*\u0645(?![" + _ARABIC_LETTER_CLASS + "])")
# Words "hijri" / "miladi" (Gregorian), stem match on search-normalized text.
_HIJRI_WORD = "\u0647\u062c\u0631\u064a"  # ha jeem ra ya
_GREG_WORD = "\u0645\u064a\u0644\u0627\u062f\u064a"  # mim ya lam alef dal ya


def _year_kind(year: int) -> str:
    if 1300 <= year <= 1500:
        return "hijri_range"
    if 1900 <= year <= 2100:
        return "gregorian_range"
    return "other_range"


def page_signals(text: str) -> dict[str, int]:
    """Counts for later design: clause keywords, digit systems, date patterns and markers."""
    search = normalize_search(text)
    display_digits = to_western_digits(normalize_display(text))
    issues = char_issue_counts(text)
    out: dict[str, int] = {
        "arabic_indic_digits": issues["arabic_indic_digits"],
        "persian_digits": issues["persian_digits"],
        "western_digits": issues["western_digits"],
    }
    for key, needle in _KEYWORDS_SEARCH.items():
        out[key] = search.count(needle)
    kinds = {"hijri_range": 0, "gregorian_range": 0, "other_range": 0}
    for m in _DATE_DMY_RE.finditer(search):
        kinds[_year_kind(int(m.group(3)))] += 1
    for m in _DATE_YMD_RE.finditer(search):
        kinds[_year_kind(int(m.group(1)))] += 1
    out.update({f"date_pattern_{k}": v for k, v in kinds.items()})
    out["hijri_marker"] = len(_HIJRI_MARK_RE.findall(display_digits))
    out["gregorian_marker"] = len(_GREG_MARK_RE.findall(display_digits))
    out["hijri_word"] = search.count(_HIJRI_WORD)
    out["gregorian_word"] = search.count(_GREG_WORD)
    return out
