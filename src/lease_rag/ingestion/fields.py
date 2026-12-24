"""Rule-based field extraction, the city suggestion, and clause-aware chunking (Stage B).

All rules run on a **folded** copy of the display text (diacritics and tatweel removed, alef
variants, alef maqsura, ta marbuta, and digits unified) that keeps a map back to the original
characters, so every value carries offsets into the stored page text (lineage, ADR-0009). Labels
tolerate the small OCR errors seen on the synthetic scans (a stray shadda, alef maqsura for ya).

No value is trusted: OCR-derived fields are stored unverified (T32), and text-layer fields are
unverified too until a person confirms them.
"""

import itertools
import re
from dataclasses import dataclass
from datetime import date
from typing import Final

from lease_rag.ingestion.normalize import (
    ALEF_MAQSURA,
    ALEF_VARIANTS,
    HA,
    TA_MARBUTA,
    TATWEEL,
    YA,
    to_western_digits,
)

_DIACRITIC_RE = re.compile("[ً-ٰٟۖ-ۭ]")
_FOLD_LETTERS: Final = {**ALEF_VARIANTS, ALEF_MAQSURA: YA, TA_MARBUTA: HA}


@dataclass(frozen=True)
class Folded:
    text: str
    origin: list[int]  # origin[i] = index in the source of folded character i

    def span(self, start: int, end: int) -> tuple[int, int]:
        """Source offsets of the non-empty folded range [start, end)."""
        return self.origin[start], self.origin[end - 1] + 1


def fold(text: str) -> Folded:
    chars: list[str] = []
    origin: list[int] = []
    for index, ch in enumerate(text):
        if ch == TATWEEL or _DIACRITIC_RE.match(ch):
            continue
        ch = to_western_digits(_FOLD_LETTERS.get(ch, ch))
        chars.append(ch)
        origin.append(index)
    return Folded("".join(chars), origin)


def _f(label: str) -> str:
    """A label as a folded regular expression."""
    return re.escape(fold(label).text)


@dataclass(frozen=True)
class Field:
    name: str
    value: str
    page: int
    char_start: int
    char_end: int


_NUMBER = r"([A-Za-z]{1,4}-?\d{3,12}|\d{3,12})"
_DATE = r"(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})"
_LINE_REST = r"([^\n:]{2,120}?)\s*$"
# The rest of a date line, up to the next date label: the date of another label later on the
# line is never taken for this one (review of #68).
_NOT_A_LABEL = r"(?:(?!" + _f("تاريخ") + r")[^\n])"
_DATE_LINE = "(" + _NOT_A_LABEL + "{0,120})"
# The same, and the line after it when that line starts with «الموافق»: a scan may break the
# line between the Gregorian date and the Hijri one.
_DATE_LINE_AND_EQUIVALENT = (
    "(" + _NOT_A_LABEL + r"{0,120}(?:\n[ \t]*" + _f("الموافق") + _NOT_A_LABEL + "{0,60})?)"
)
_DATE_RE: Final = re.compile(_DATE)
# After a date label: one word and the colon (the colon may be on the next line), or, when a
# scan lost the colon, at most a few non-digit characters and then the date itself, so the date
# of another label later on the line is never taken for this one.
_DATE_LABEL_REST = r"(?:\s*\S*\s*:|[^\n:\d]{0,20}(?=\d{4}\s*[/\-.]))"
_PARTY = r"\s*[()]?\s*{role}\s*[()]?\s*:\s*"

# (field name, pattern with ONE value group or a date, kind)
_RULES: Final = (
    ("previous_contract_number", _f("تجديد للعقد رقم") + r"\s*:?\s*" + _NUMBER, "text"),
    ("contract_number", _f("رقم العقد") + r"\s*:?\s*" + _NUMBER, "text"),
    ("unit_number", _f("رقم الوحدة") + r"\s*:?\s*([A-Za-z0-9][A-Za-z0-9/\-]{0,15})", "text"),
    ("lessor_name", _f("الطرف الأول") + _PARTY.format(role=_f("المؤجر")) + _LINE_REST, "text"),
    ("lessee_name", _f("الطرف الثاني") + _PARTY.format(role=_f("المستأجر")) + _LINE_REST, "text"),
    # P-19 C: a date line may give the Hijri date first ("... 1446/09/01 هـ الموافق 2025/03/03
    # م"): the whole line is read and the first date of the right calendar is taken.
    ("start_date_gregorian", _f("تاريخ بداية") + _DATE_LABEL_REST + _DATE_LINE, "gregorian"),
    ("end_date_gregorian", _f("تاريخ نهاية") + _DATE_LABEL_REST + _DATE_LINE, "gregorian"),
    ("start_date_hijri", _f("تاريخ بداية") + _DATE_LABEL_REST + _DATE_LINE, "hijri"),
    ("start_date_hijri", _f("الموافق") + r"\s*" + _DATE, "hijri"),
    # P-21: the Hijri end date is confirmed with the other terms when the document has it.
    (
        "end_date_hijri",
        _f("تاريخ نهاية") + _DATE_LABEL_REST + _DATE_LINE_AND_EQUIVALENT,
        "hijri",
    ),
    (
        "annual_rent",
        _f("قيمة الإيجار") + r"[^:\n]{0,20}:\s*(\d{1,3}(?:[,٬]\d{3})+|\d{3,9})",
        "amount",
    ),
)
_COMPILED: Final = tuple(
    (name, re.compile(pattern, re.MULTILINE), kind) for name, pattern, kind in _RULES
)


def _date_value(kind: str, year: str, month: str, day: str) -> str | None:
    y, m, d = int(year), int(month), int(day)
    if kind == "gregorian":
        if not 1950 <= y <= 2100:
            return None
        try:
            return date(y, m, d).isoformat()
        except ValueError:
            return None
    if not (1350 <= y <= 1500 and 1 <= m <= 12 and 1 <= d <= 30):
        return None
    return f"{y:04d}-{m:02d}-{d:02d}"


def extract_fields(pages: list[tuple[int, str]]) -> list[Field]:
    """First match of each rule, in page order. ``pages``: (page number, display text)."""
    found: dict[str, Field] = {}
    for number, text in pages:
        folded = fold(text)
        for name, pattern, kind in _COMPILED:
            if name in found:
                continue
            match = pattern.search(folded.text)
            if match is None:
                continue
            if kind in ("gregorian", "hijri") and match.re.groups == 1:
                # A date line: the first date in it that is valid for this calendar.
                value, start, end = None, 0, 0
                for date_match in _DATE_RE.finditer(folded.text, match.start(1), match.end(1)):
                    value = _date_value(kind, *date_match.groups())
                    if value:
                        start, end = folded.span(date_match.start(1), date_match.end(3))
                        break
            elif kind in ("gregorian", "hijri"):
                value = _date_value(kind, match.group(1), match.group(2), match.group(3))
                start, end = folded.span(match.start(1), match.end(3))
            else:
                start, end = folded.span(match.start(1), match.end(1))
                value = text[start:end].strip()
                if kind == "amount":
                    value = to_western_digits(value).replace(",", "").replace("٬", "")
            if value:
                found[name] = Field(name, value, number, start, end)
    return sorted(found.values(), key=lambda f: (f.page, f.char_start))


# --- City suggestion (ADR-0008 M5: suggestion only) --------------------------------------------

_LOCATION_RE: Final = re.compile(_f("موقع") + r"\s+\S+\s*:\s*([^\n]{1,120})")
_CITY_WORD: Final = fold("مدينة").text


@dataclass(frozen=True)
class CitySuggestion:
    city_id: str
    page: int


def suggest_city(
    pages: list[tuple[int, str]], cities: dict[str, list[str]]
) -> CitySuggestion | None:
    """The one known city named after the property-location label, else ``None``.

    ``cities``: city ID -> Arabic names and spelling variants. The first location label wins; a
    value naming no city or more than one gives no suggestion.
    """
    names = [
        (city_id, words)
        for city_id, spellings in cities.items()
        for spelling in spellings
        if (words := _words(fold(spelling).text))
    ]
    for number, text in pages:
        match = _LOCATION_RE.search(fold(text).text)
        if match is None:
            continue
        # What follows a dash or an equals sign is the district or the street, not the city.
        words = _words(match.group(1).split(" - ")[0].split(" = ")[0])
        if words[:1] == [_CITY_WORD]:
            words = words[1:]
        leading = {city_id for city_id, name in names if words[: len(name)] == name}
        mentioned = {city_id for city_id, name in names if _names(words, name)}
        if len(leading) == 1 and mentioned == leading:
            return CitySuggestion(leading.pop(), number)
        return None
    return None


def _words(text: str) -> list[str]:
    """The words of ``text``; spaces and every punctuation mark separate them."""
    return re.findall(r"\w+", text)


def _names(words: list[str], name: list[str]) -> bool:
    """Whether ``name`` stands in ``words`` as whole words, also after "and" (the letter waw)."""
    size = len(name)
    for start in range(len(words) - size + 1):
        window = words[start : start + size]
        if window == name or [window[0].removeprefix("و"), *window[1:]] == name:
            return True
    return False


# --- Chunks -----------------------------------------------------------------------------------

MAX_CHUNK_CHARS: Final = 1500
# "البند الأول", "المادة (1)", and (P-19 C) the ordinal adverbs "أولا:" ... "عاشرا:".
_ADVERBS: Final = (
    "أولا",
    "ثانيا",
    "ثالثا",
    "رابعا",
    "خامسا",
    "سادسا",
    "سابعا",
    "ثامنا",
    "تاسعا",
    "عاشرا",
)
_HEADING_RE: Final = re.compile(
    "^(?:(?:"
    + _f("البند")
    + "|"
    + _f("المادة")
    + r")\s+\S+|(?:"
    + "|".join(_f(a) for a in _ADVERBS)
    + r")\s*:)",
    re.MULTILINE,
)
_SENTENCE_END_RE: Final = re.compile(r"[.!?؟۔]\s|\n")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    page_from: int
    page_to: int
    char_start: int
    char_end: int


def document_text(pages: list[tuple[int, str]]) -> tuple[str, list[tuple[int, int, int]]]:
    """The pages joined by blank lines, and (page, start, end) of each page in that text."""
    parts: list[str] = []
    spans: list[tuple[int, int, int]] = []
    position = 0
    for number, text in pages:
        if parts:
            parts.append("\n\n")
            position += 2
        spans.append((number, position, position + len(text)))
        parts.append(text)
        position += len(text)
    return "".join(parts), spans


def _page_at(spans: list[tuple[int, int, int]], offset: int) -> int:
    for number, start, end in spans:
        if offset < end or offset <= start:
            return number
    return spans[-1][0]


def _split_long(start: int, end: int, text: str) -> list[tuple[int, int]]:
    pieces: list[tuple[int, int]] = []
    while end - start > MAX_CHUNK_CHARS:
        window = text[start : start + MAX_CHUNK_CHARS]
        cut = max((m.end() for m in _SENTENCE_END_RE.finditer(window)), default=0)
        cut = cut if cut > MAX_CHUNK_CHARS // 3 else MAX_CHUNK_CHARS
        pieces.append((start, start + cut))
        start += cut
    pieces.append((start, end))
    return pieces


def chunk_document(pages: list[tuple[int, str]]) -> list[Chunk]:
    """Clause-aware chunks: a new chunk at every clause heading; long clauses split."""
    text, spans = document_text(pages)
    if not text.strip():
        return []
    folded = fold(text)
    boundaries = sorted(
        {0, *(folded.origin[m.start()] for m in _HEADING_RE.finditer(folded.text)), len(text)}
    )
    chunks: list[Chunk] = []
    for left, right in itertools.pairwise(boundaries):
        for start, end in _split_long(left, right, text):
            piece = text[start:end]
            stripped_start = start + (len(piece) - len(piece.lstrip()))
            stripped_end = start + len(piece.rstrip())
            if stripped_end <= stripped_start:
                continue
            chunks.append(
                Chunk(
                    index=len(chunks),
                    text=text[stripped_start:stripped_end],
                    page_from=_page_at(spans, stripped_start),
                    page_to=_page_at(spans, stripped_end - 1),
                    char_start=stripped_start,
                    char_end=stripped_end,
                )
            )
    return chunks


__all__ = [
    "Chunk",
    "CitySuggestion",
    "Field",
    "chunk_document",
    "extract_fields",
    "fold",
    "suggest_city",
]
