"""Search terms for Arabic and Latin text: the ONE normalization of index and query.

The normalization is ``lease_rag.ingestion.normalize.normalize_search``, the function ingestion
defines for the search form: NFKC over the whole word (presentation forms, ligatures, composed
letters), invisible characters and tatweel removed, Persian letters mapped, diacritics removed,
alef variants, alef maqsura and ta marbuta folded, all digits Western. This module adds no folding
of its own: it finds the words, puts them in lower case and splits them into terms. A term is a
run of letters and digits. For an Arabic word with a prefixed article ("ال", also after one of
the one-letter prefixes) the word without it is a second term, so "العقد", "بالعقد" and "عقد"
meet. There is no stemmer (PostgreSQL has none for Arabic; a library was not approved).

``index_text`` is stored with a chunk; ``query_terms`` is applied to the user's question;
``snippet`` cuts the display text around the matches and returns highlight offsets.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

from lease_rag.ingestion.normalize import normalize_search

MAX_TERM_LENGTH: Final = 40
MAX_QUERY_TERMS: Final = 24
SNIPPET_CHARS: Final = 240
_MIN_STEM: Final = 2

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


_TERM_RE: Final = re.compile(r"[^\W_]+")


def _joins(ch: str) -> bool:
    """Marks and format characters belong to the word they stand in; they never start one."""
    return unicodedata.category(ch)[0] == "M" or unicodedata.category(ch) == "Cf"


def _in_word(ch: str) -> bool:
    if ch.isascii():
        return ch.isalnum()
    # A compatibility character counts by what it stands for (a ligature, a full-width letter).
    return ch.isalnum() or any(c.isalnum() for c in unicodedata.normalize("NFKC", ch))


def _terms_of(word: str) -> list[str]:
    """The terms of one word of the source: ingestion's search form, in lower case (Latin, Greek
    and Cyrillic have one case in the index and the query). Marks that the search form keeps (it
    removes the Arabic ones) are dropped, so that they do not cut a word in two."""
    folded = normalize_search(word).lower()
    if not folded.isascii():
        folded = "".join(ch for ch in folded if not _joins(ch))
    return [term[:MAX_TERM_LENGTH] for term in _TERM_RE.findall(folded)]


def tokens(text: str) -> list[Token]:
    """The terms of ``text`` in order, each with its place in ``text``.

    A word is cut out of the source first and normalized as a whole, so a letter followed by a
    combining mark becomes the composed letter, as in the text ingestion stores."""
    found: list[Token] = []
    start: int | None = None
    end = 0
    for index, ch in enumerate(text + " "):
        if _in_word(ch):
            if start is None:
                start = index
            end = index + 1
        elif _joins(ch):
            if start is not None:
                end = index + 1
        elif start is not None:
            word = text[start:end]
            found.extend(Token(term, start, end) for term in _terms_of(word))
            start = None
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


# Fields that identify a contract. Their values are added to the search text of every chunk
# (not to the text that is shown): a clause on page 3 does not repeat the number or the parties.
CONTEXT_FIELDS: Final = frozenset({"contract_number", "lessor_name", "lessee_name", "unit_number"})


def chunk_search_text(text: str, indexed_context: str) -> str:
    """The stored search text of one chunk: its own terms, then those of the contract's
    identifying values, already indexed once per run with ``index_text``. One function for the
    loader and for the backfill of older chunks."""
    return f"{index_text(text)} {indexed_context}".strip()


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
