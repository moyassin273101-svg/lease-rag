"""Search terms for Arabic and Latin text: the ONE normalization of index and query.

A term is a run of letters and digits after folding: diacritics and tatweel removed, alef
variants, alef maqsura and ta marbuta folded, Persian letters and all digits mapped, Latin in
lower case. For an Arabic word with a prefixed article ("ال", also after one of the one-letter
prefixes) the word without it is a second term, so "العقد", "بالعقد" and "عقد" meet. There is no
stemmer (PostgreSQL has none for Arabic; a library was not approved).

``index_text`` is stored with a chunk; ``query_terms`` is applied to the user's question;
``snippet`` cuts the display text around the matches and returns highlight offsets.
"""

import unicodedata
from dataclasses import dataclass
from typing import Final

from lease_rag.ingestion.normalize import (
    ALEF_MAQSURA,
    ALEF_VARIANTS,
    ARABIC_INDIC_DIGITS,
    HA,
    PERSIAN_DIGITS,
    PERSIAN_LETTERS,
    TA_MARBUTA,
    TATWEEL,
    WESTERN_DIGITS,
    YA,
    is_arabic_letter,
)

MAX_TERM_LENGTH: Final = 40
MAX_QUERY_TERMS: Final = 24
SNIPPET_CHARS: Final = 240
_MIN_STEM: Final = 2

_FOLD: Final = {
    **ALEF_VARIANTS,
    **PERSIAN_LETTERS,
    ALEF_MAQSURA: YA,
    TA_MARBUTA: HA,
    **dict(zip(ARABIC_INDIC_DIGITS, WESTERN_DIGITS, strict=True)),
    **dict(zip(PERSIAN_DIGITS, WESTERN_DIGITS, strict=True)),
}
_ARTICLE: Final = "ال"
# Article after a one-letter prefix (and, with/by, like, so), and "لل" (for + article).
_ARTICLE_FORMS: Final = ("وال", "بال", "كال", "فال", "لل", _ARTICLE)

# Words of a question that say nothing about the content (already folded).
_STOPWORDS_AR: Final = (
    "ما ماذا من في علي عن الي هل كم متي اين كيف هو هي هذا هذه ذلك التي الذي او و ان انه "
    "لدي عند مع بين كل اي هناك تم قد لا لم لن ثم اذا حسب وفق"
)
_STOPWORDS_EN: Final = "the a an of in on for to is are what which who when where how and or"
STOPWORDS: Final = frozenset((_STOPWORDS_AR + " " + _STOPWORDS_EN).split())


@dataclass(frozen=True)
class Token:
    term: str
    start: int  # offsets in the source text
    end: int


def _fold_one(ch: str) -> str:
    if ch == TATWEEL or unicodedata.category(ch) in ("Mn", "Cf"):
        return ""
    ch = _FOLD.get(ch, ch)
    if ch.isascii():
        return ch.lower() if ch.isalnum() else " "
    if is_arabic_letter(ch):
        return ch
    if not ch.isalnum():
        return " "
    lower = ch.lower()  # Latin, Greek, Cyrillic: one case for the index and the query
    return lower if len(lower) == 1 else ch


def _fold_char(ch: str) -> str:
    """The search form of one character of the source: '' when it is dropped, ' ' when it
    separates terms, otherwise one or more term characters. Compatibility forms are resolved
    first (NFKC, as ingestion does for the stored text): a presentation form of an Arabic
    letter is that letter, and a lam-alef ligature is two letters."""
    if ch.isascii():
        return _fold_one(ch)
    pieces = [_fold_one(part) for part in unicodedata.normalize("NFKC", ch)]
    letters = "".join(piece for piece in pieces if piece != " ")
    return letters if letters or not any(pieces) else " "


def tokens(text: str) -> list[Token]:
    """The terms of ``text`` in order, each with its place in ``text``."""
    found: list[Token] = []
    current: list[str] = []
    start = 0
    for index, ch in enumerate(text + " "):
        folded = _fold_char(ch)
        if folded == "":
            continue
        if folded != " ":
            if not current:
                start = index
            current.append(folded)
            end = index + 1
            continue
        if current:
            found.append(Token("".join(current)[:MAX_TERM_LENGTH], start, end))
            current = []
    return found


def without_article(term: str) -> str | None:
    """The word behind a prefixed article, if there is one and enough of a word is left."""
    for form in _ARTICLE_FORMS:
        if term.startswith(form) and len(term) - len(form) >= _MIN_STEM:
            return term[len(form) :]
    return None


def variants(term: str) -> list[str]:
    bare = without_article(term)
    return [term] if bare is None else [term, bare]


def index_text(text: str) -> str:
    """What is stored as ``search_text``: every term and its variant, space-separated."""
    return " ".join(variant for token in tokens(text) for variant in variants(token.term))


def query_terms(query: str) -> list[str]:
    """The distinct terms to search for, without question words; at most ``MAX_QUERY_TERMS``."""
    terms: list[str] = []
    for token in tokens(query):
        if token.term in STOPWORDS:
            continue
        bare = without_article(token.term)
        # Search the bare word: it is stored for both spellings.
        term = token.term if bare is None else bare
        if term not in STOPWORDS and term not in terms:
            terms.append(term)
    return terms[:MAX_QUERY_TERMS]


@dataclass(frozen=True)
class Snippet:
    text: str
    highlights: list[tuple[int, int]]  # UTF-16 code units in ``text``, end exclusive


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def snippet(text: str, terms: list[str]) -> Snippet:
    """Plain text of at most ``SNIPPET_CHARS`` characters around the densest matches."""
    wanted = set(terms)
    all_tokens = tokens(text)
    hits = [t for t in all_tokens if not wanted.isdisjoint(variants(t.term))]
    start = 0
    if hits and len(text) > SNIPPET_CHARS:
        # The window that holds the most matches; ties go to the earliest.
        best = max(
            hits,
            key=lambda first: (
                sum(
                    1
                    for h in hits
                    if first.start <= h.start and h.end <= first.start + SNIPPET_CHARS
                ),
                -first.start,
            ),
        )
        start = max(0, min(best.start - 20, len(text) - SNIPPET_CHARS))
        # Begin at a word, not inside one.
        starts = [t.start for t in all_tokens if t.start >= start]
        start = starts[0] if starts else start
    end = min(len(text), start + SNIPPET_CHARS)
    if end < len(text):
        ends = [t.end for t in all_tokens if start < t.end <= end]
        end = ends[-1] if ends else end
    # Line breaks become spaces; the matches are located in the text that is returned.
    cleaned = " ".join(text[start:end].split())
    highlights = [
        (_utf16(cleaned[: token.start]), _utf16(cleaned[: token.end]))
        for token in tokens(cleaned)
        if not wanted.isdisjoint(variants(token.term))
    ]
    return Snippet(cleaned, highlights)
