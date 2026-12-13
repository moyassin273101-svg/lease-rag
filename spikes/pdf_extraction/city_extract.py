"""Label-anchored property-city extraction on mixed layouts (P-07c). Spike code, not production.

Three steps on the text of one contract (lines keep the page source they came from):

1. Section detection: a known property-section heading on a short line opens the property
   section; it ends at the next known heading of another section or after SECTION_MAX_LINES.
2. Label-anchored extraction: a city-field label followed, within VALUE_WINDOW characters on the
   same line or else at the start of the next non-empty line, by a city of the P-07b list.
3. Layout signature: which known headings and label classes occur. Used only for clustering.

Headings and labels are generic form vocabulary, written as escapes (P-07 convention); the comment
on each row is its English meaning. Callers report counts only: no city key, label text, or
signature leaves the process except into the confidential work folder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import cities
from normalize import normalize_search

# (id, spelling variants) - headings that open the property section
_PROPERTY_HEADINGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("property_data", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0639\u0642\u0627\u0631", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0639\u0642\u0627\u0631 \u0627\u0644\u0645\u0624\u062c\u0631", "\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0627\u0644\u0639\u0642\u0627\u0631", "\u0648\u0635\u0641 \u0627\u0644\u0639\u0642\u0627\u0631")),
    ("leased_property", ("\u0627\u0644\u0639\u0642\u0627\u0631 \u0627\u0644\u0645\u0624\u062c\u0631", "\u0627\u0644\u0639\u064a\u0646 \u0627\u0644\u0645\u0624\u062c\u0631\u0629", "\u0627\u0644\u0639\u0642\u0627\u0631 \u0627\u0644\u0645\u0633\u062a\u0623\u062c\u0631", "\u0627\u0644\u0639\u064a\u0646 \u0627\u0644\u0645\u0633\u062a\u0623\u062c\u0631\u0629")),
    ("unit_data", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0648\u062d\u062f\u0629", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0648\u062d\u062f\u0627\u062a", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0648\u062d\u062f\u0627\u062a \u0627\u0644\u0625\u064a\u062c\u0627\u0631\u064a\u0629", "\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0627\u0644\u0648\u062d\u062f\u0629",
                   "\u0627\u0644\u0648\u062d\u062f\u0629 \u0627\u0644\u0625\u064a\u062c\u0627\u0631\u064a\u0629", "\u0627\u0644\u0648\u062d\u062f\u0627\u062a \u0627\u0644\u0625\u064a\u062c\u0627\u0631\u064a\u0629")),
    ("property_facility", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u0646\u0634\u0623\u0629 \u0627\u0644\u0639\u0642\u0627\u0631\u064a\u0629", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u0646\u0634\u0627\u0629 \u0627\u0644\u0639\u0642\u0627\u0631\u064a\u0629")),
    ("property_location", ("\u0645\u0648\u0642\u0639 \u0627\u0644\u0639\u0642\u0627\u0631", "\u0639\u0646\u0648\u0627\u0646 \u0627\u0644\u0639\u0642\u0627\u0631")),
)

# Headings of other sections: they close the property section and feed the layout signature.
_OTHER_HEADINGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("lessor_data", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u0624\u062c\u0631", "\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0627\u0644\u0645\u0624\u062c\u0631")),
    ("tenant_data", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u0633\u062a\u0623\u062c\u0631", "\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0627\u0644\u0645\u0633\u062a\u0623\u062c\u0631")),
    ("contract_data", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0639\u0642\u062f", "\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0627\u0644\u0639\u0642\u062f")),
    ("financial_data", ("\u0627\u0644\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u0627\u0644\u064a\u0629", "\u0628\u064a\u0627\u0646\u0627\u062a \u0645\u0627\u0644\u064a\u0629")),
    ("broker_data", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0648\u0633\u064a\u0637", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0648\u0633\u064a\u0637 \u0627\u0644\u0639\u0642\u0627\u0631\u064a", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u0646\u0634\u0623\u0629 \u0627\u0644\u0639\u0642\u0627\u0631\u064a\u0629 \u0648\u0627\u0644\u0648\u0633\u064a\u0637")),
    ("title_deed", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0635\u0643\u0648\u0643 \u0627\u0644\u062a\u0645\u0644\u0643", "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0635\u0643", "\u0635\u0643 \u0627\u0644\u0645\u0644\u0643\u064a\u0629")),
    ("payment_schedule", ("\u062c\u062f\u0648\u0644 \u0633\u062f\u0627\u062f \u0627\u0644\u062f\u0641\u0639\u0627\u062a", "\u062c\u062f\u0648\u0644 \u0627\u0644\u062f\u0641\u0639\u0627\u062a", "\u0637\u0631\u064a\u0642\u0629 \u0627\u0644\u0633\u062f\u0627\u062f", "\u0637\u0631\u064a\u0642\u0629 \u0627\u0644\u062f\u0641\u0639")),
    ("obligations", ("\u0627\u0644\u062a\u0632\u0627\u0645\u0627\u062a \u0627\u0644\u0623\u0637\u0631\u0627\u0641", "\u0627\u0644\u062a\u0632\u0627\u0645\u0627\u062a \u0627\u0644\u0645\u0624\u062c\u0631", "\u0627\u0644\u062a\u0632\u0627\u0645\u0627\u062a \u0627\u0644\u0645\u0633\u062a\u0623\u062c\u0631")),
    ("term", ("\u0645\u062f\u0629 \u0627\u0644\u0639\u0642\u062f", "\u0645\u062f\u0629 \u0627\u0644\u0625\u064a\u062c\u0627\u0631")),
    ("rent", ("\u0642\u064a\u0645\u0629 \u0627\u0644\u0625\u064a\u062c\u0627\u0631", "\u0627\u0644\u0623\u062c\u0631\u0629", "\u0627\u0644\u0642\u064a\u0645\u0629 \u0627\u0644\u0625\u064a\u062c\u0627\u0631\u064a\u0629")),
    ("preamble", ("\u062a\u0645\u0647\u064a\u062f", "\u0645\u0642\u062f\u0645\u0629")),
    ("first_party", ("\u0627\u0644\u0637\u0631\u0641 \u0627\u0644\u0623\u0648\u0644",)),
    ("second_party", ("\u0627\u0644\u0637\u0631\u0641 \u0627\u0644\u062b\u0627\u0646\u064a",)),
    ("representative", ("\u0628\u064a\u0627\u0646\u0627\u062a \u0645\u0645\u062b\u0644 \u0627\u0644\u0645\u0624\u062c\u0631", "\u0628\u064a\u0627\u0646\u0627\u062a \u0645\u0645\u062b\u0644 \u0627\u0644\u0645\u0633\u062a\u0623\u062c\u0631")),
    ("signatures", ("\u0627\u0644\u062a\u0648\u0642\u064a\u0639\u0627\u062a", "\u0627\u0644\u062a\u0648\u0642\u064a\u0639")),
)

# (class, spelling variants) - labels of fields that can hold a city
_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("city", ("\u0627\u0644\u0645\u062f\u064a\u0646\u0629", "\u0645\u062f\u064a\u0646\u0629", "\u0645\u062f\u064a\u0646\u0629 \u0627\u0644\u0639\u0642\u0627\u0631")),
    ("location", ("\u0645\u0648\u0642\u0639 \u0627\u0644\u0639\u0642\u0627\u0631", "\u0627\u0644\u0645\u0648\u0642\u0639", "\u0639\u0646\u0648\u0627\u0646 \u0627\u0644\u0639\u0642\u0627\u0631", "\u0627\u0644\u0639\u0646\u0648\u0627\u0646")),
    ("national_address", ("\u0627\u0644\u0639\u0646\u0648\u0627\u0646 \u0627\u0644\u0648\u0637\u0646\u064a",)),
    ("district", ("\u0627\u0644\u062d\u064a", "\u062d\u064a")),
    ("region", ("\u0627\u0644\u0645\u0646\u0637\u0642\u0629", "\u0645\u0646\u0637\u0642\u0629")),
)
STRICT_LABEL_CLASSES: frozenset[str] = frozenset({"city"})

HEADING_MAX_LINE = 80  # a heading counts only on a line this short (after normalization)
SECTION_MAX_LINES = 40  # the property section ends after this many lines at the latest
TIGHT_HEADING_SLACK = 12  # tight variant: the line is the heading plus at most this many characters
VALUE_WINDOW = 40  # characters after the label in which the city must start and end


def _table(rows: tuple[tuple[str, tuple[str, ...]], ...]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((key, cities._word_pattern([normalize_search(v) for v in variants]))
                 for key, variants in rows)


_PROPERTY_PATTERNS = _table(_PROPERTY_HEADINGS)
_OTHER_PATTERNS = _table(_OTHER_HEADINGS)
_LABEL_PATTERNS = _table(_LABELS)


@dataclass(frozen=True)
class Line:
    text: str  # search-normalized
    source: str  # "text" (repaired text layer) or "ocr"


@dataclass(frozen=True)
class Hit:
    city: str  # canonical key; in-process only
    label_class: str
    in_property_section: bool
    source: str
    lines_since_property_heading: int | None = None  # None: no property heading before the label
    other_heading_between: bool = False  # another section's heading came after that heading
    heading_before: str = "none"  # id of the nearest known heading above the label


@dataclass
class Extraction:
    property_section_found: bool = False
    hits: list[Hit] = field(default_factory=list)
    signature: frozenset[str] = frozenset()
    section_cities: set[str] = field(default_factory=set)  # any mention inside the property section
    section_lengths: list[int] = field(default_factory=list)  # lines per property section


def to_lines(pages: list[tuple[str, str]]) -> list[Line]:
    """pages: (page text, source) in page order -> non-empty normalized lines."""
    lines: list[Line] = []
    for text, source in pages:
        for raw in text.splitlines():
            normalized = normalize_search(raw)
            if normalized:
                lines.append(Line(normalized, source))
    return lines


def _headings(line: str, patterns: tuple[tuple[str, re.Pattern[str]], ...],
              slack: int | None = None) -> list[str]:
    """Ids of headings on the line. With ``slack`` the line must be little more than the heading."""
    if len(line) > HEADING_MAX_LINE:
        return []
    found: list[str] = []
    for key, pattern in patterns:
        match = pattern.search(line)
        if match and (slack is None or len(line) <= match.end() - match.start() + slack):
            found.append(key)
    return found


def _cities_in(window: str) -> list[str]:
    return [key for key, _, _ in cities.find_cities(window)]


def extract(lines: list[Line], heading_slack: int | None = None) -> Extraction:
    out = Extraction()
    signature: set[str] = set()
    remaining = 0  # lines left in the open property section
    last_property: int | None = None
    other_since = False
    heading_before = "none"
    for index, line in enumerate(lines):
        opened = _headings(line.text, _PROPERTY_PATTERNS, heading_slack)
        closed = _headings(line.text, _OTHER_PATTERNS, heading_slack)
        signature.update(f"h:{key}" for key in opened + closed)
        if opened:
            out.property_section_found = True
            remaining = SECTION_MAX_LINES
            last_property, other_since = index, False
            heading_before = opened[0]
            out.section_lengths.append(0)
        elif closed:
            remaining = 0
            other_since = True
            heading_before = closed[0]
        inside = remaining > 0
        city_spans = cities.find_cities(line.text)
        if inside:
            out.section_lengths[-1] += 1
            out.section_cities.update(key for key, _, _ in city_spans)
        for label_class, pattern in _LABEL_PATTERNS:
            for match in pattern.finditer(line.text):
                # The word "city" inside a two-word city name is not a label.
                if any(start <= match.start() < end for _, start, end in city_spans):
                    continue
                signature.add(f"l:{label_class}")
                found = _cities_in(line.text[match.end(): match.end() + VALUE_WINDOW])
                source = line.source
                if not found and index + 1 < len(lines):
                    found = _cities_in(lines[index + 1].text[:VALUE_WINDOW])
                    source = lines[index + 1].source
                distance = None if last_property is None else index - last_property
                out.hits.extend(Hit(city, label_class, inside, source, distance, other_since,
                                    heading_before)
                                for city in found)
        if remaining:
            remaining -= 1
    out.signature = frozenset(signature)
    return out


def hit_position(hit: Hit) -> str:
    """Where a label hit lies relative to the property section (diagnostic, P-07c)."""
    if hit.in_property_section:
        return "inside_property_section"
    if hit.lines_since_property_heading is None:
        return "before_any_property_heading"
    if hit.other_heading_between:
        return "after_another_section_heading"
    return "beyond_section_line_limit"


POSITIONS: tuple[str, ...] = (
    "inside_property_section", "before_any_property_heading", "after_another_section_heading",
    "beyond_section_line_limit")


def method_hits(extraction: Extraction, method: str, strict: bool = False) -> list[Hit]:
    """Hits behind M3 (label anywhere), M4 (label in property section), M5 (M4, else M3)."""
    hits = [h for h in extraction.hits if not strict or h.label_class in STRICT_LABEL_CLASSES]
    inside = [h for h in hits if h.in_property_section]
    if method == "m3":
        return hits
    if method == "m4":
        return inside
    if method == "m5":
        return inside or hits
    raise ValueError("unknown method")


def families(signatures: list[frozenset[str]], min_jaccard: float = 1.0) -> list[int]:
    """Sizes of layout families, largest first. Single linkage on Jaccard similarity."""
    parent = list(range(len(signatures)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(signatures):
        for j in range(i):
            b = signatures[j]
            union = len(a | b)
            if (len(a & b) / union if union else 1.0) >= min_jaccard:
                parent[root(i)] = root(j)
    sizes: dict[int, int] = {}
    for i in range(len(signatures)):
        sizes[root(i)] = sizes.get(root(i), 0) + 1
    return sorted(sizes.values(), reverse=True)
