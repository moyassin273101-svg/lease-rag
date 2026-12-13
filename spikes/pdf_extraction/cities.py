"""City signal for ADR-0008 / OPEN-21 (P-07b, W5). Spike code, not production.

Counts, per contract, how many distinct Saudi cities are named anywhere in the text and how many
are named near a property-location cue word. Returns counts only: no city name leaves this module.

The city list is public knowledge, written as escapes (P-07 convention); the comment on each row is
the transliterated name. It is a starting list for measurement, not a reference gazetteer.
Matching is on search-normalized text (alef/hamza unified, ta marbuta -> ha, alef maqsura -> ya),
on whole words, allowing one attached one-letter prefix (wa, fa, bi, ka, li).
Left out on purpose because they are also common words or personal names: Badr, Afif, Turaif, Al-Lith,
Al-Wajh, and the bare
word for "the city" (Madinah is matched only in its two-word form).
"""

from __future__ import annotations

import re

from normalize import normalize_search

# (canonical key, spelling variants)
_CITIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("riyadh", ("\u0627\u0644\u0631\u064a\u0627\u0636",)),
    ("jeddah", ("\u062c\u062f\u0629", "\u062c\u062f\u0647")),
    ("makkah", ("\u0645\u0643\u0629 \u0627\u0644\u0645\u0643\u0631\u0645\u0629", "\u0645\u0643\u0629")),
    ("madinah", ("\u0627\u0644\u0645\u062f\u064a\u0646\u0629 \u0627\u0644\u0645\u0646\u0648\u0631\u0629",)),
    ("dammam", ("\u0627\u0644\u062f\u0645\u0627\u0645",)),
    ("khobar", ("\u0627\u0644\u062e\u0628\u0631",)),
    ("dhahran", ("\u0627\u0644\u0638\u0647\u0631\u0627\u0646",)),
    ("taif", ("\u0627\u0644\u0637\u0627\u0626\u0641", "\u0627\u0644\u0637\u0627\u064a\u0641")),
    ("tabuk", ("\u062a\u0628\u0648\u0643",)),
    ("buraidah", ("\u0628\u0631\u064a\u062f\u0629",)),
    ("unaizah", ("\u0639\u0646\u064a\u0632\u0629",)),
    ("hail", ("\u062d\u0627\u0626\u0644", "\u062d\u0627\u064a\u0644")),
    ("abha", ("\u0623\u0628\u0647\u0627",)),
    ("khamis_mushait", ("\u062e\u0645\u064a\u0633 \u0645\u0634\u064a\u0637",)),
    ("jazan", ("\u062c\u0627\u0632\u0627\u0646", "\u062c\u064a\u0632\u0627\u0646")),
    ("najran", ("\u0646\u062c\u0631\u0627\u0646",)),
    ("ahsa", ("\u0627\u0644\u0623\u062d\u0633\u0627\u0621", "\u0627\u0644\u0627\u062d\u0633\u0627\u0621", "\u0627\u0644\u0623\u062d\u0633\u0627")),
    ("hofuf", ("\u0627\u0644\u0647\u0641\u0648\u0641",)),
    ("mubarraz", ("\u0627\u0644\u0645\u0628\u0631\u0632",)),
    ("jubail", ("\u0627\u0644\u062c\u0628\u064a\u0644",)),
    ("yanbu", ("\u064a\u0646\u0628\u0639",)),
    ("kharj", ("\u0627\u0644\u062e\u0631\u062c",)),
    ("qatif", ("\u0627\u0644\u0642\u0637\u064a\u0641",)),
    ("hafar_al_batin", ("\u062d\u0641\u0631 \u0627\u0644\u0628\u0627\u0637\u0646",)),
    ("arar", ("\u0639\u0631\u0639\u0631",)),
    ("sakaka", ("\u0633\u0643\u0627\u0643\u0627",)),
    ("baha", ("\u0627\u0644\u0628\u0627\u062d\u0629",)),
    ("bisha", ("\u0628\u064a\u0634\u0629",)),
    ("qunfudhah", ("\u0627\u0644\u0642\u0646\u0641\u0630\u0629",)),
    ("rass", ("\u0627\u0644\u0631\u0633",)),
    ("majmaah", ("\u0627\u0644\u0645\u062c\u0645\u0639\u0629",)),
    ("dawadmi", ("\u0627\u0644\u062f\u0648\u0627\u062f\u0645\u064a",)),
    ("zulfi", ("\u0627\u0644\u0632\u0644\u0641\u064a",)),
    ("wadi_ad_dawasir", ("\u0648\u0627\u062f\u064a \u0627\u0644\u062f\u0648\u0627\u0633\u0631",)),
    ("rabigh", ("\u0631\u0627\u0628\u063a",)),
    ("khafji", ("\u0627\u0644\u062e\u0641\u062c\u064a",)),
    ("ras_tanura", ("\u0631\u0623\u0633 \u062a\u0646\u0648\u0631\u0629",)),
    ("ula", ("\u0627\u0644\u0639\u0644\u0627",)),
    ("diriyah", ("\u0627\u0644\u062f\u0631\u0639\u064a\u0629",)),
    ("qurayyat", ("\u0627\u0644\u0642\u0631\u064a\u0627\u062a",)),
    ("rafha", ("\u0631\u0641\u062d\u0627\u0621", "\u0631\u0641\u062d\u0627")),
    ("sharurah", ("\u0634\u0631\u0648\u0631\u0629",)),
    ("muhayil", ("\u0645\u062d\u0627\u064a\u0644 \u0639\u0633\u064a\u0631", "\u0645\u062d\u0627\u064a\u0644")),
    ("sabya", ("\u0635\u0628\u064a\u0627",)),
    ("abu_arish", ("\u0623\u0628\u0648 \u0639\u0631\u064a\u0634",)),
    ("duba", ("\u0636\u0628\u0627\u0621", "\u0636\u0628\u0627")),
    ("tayma", ("\u062a\u064a\u0645\u0627\u0621",)),
    ("shaqra", ("\u0634\u0642\u0631\u0627\u0621",)),
    ("hotat_bani_tamim", ("\u062d\u0648\u0637\u0629 \u0628\u0646\u064a \u062a\u0645\u064a\u0645",)),
    ("muzahmiyah", ("\u0627\u0644\u0645\u0632\u0627\u062d\u0645\u064a\u0629",)),
    ("quwayiyah", ("\u0627\u0644\u0642\u0648\u064a\u0639\u064a\u0629",)),
    ("bukayriyah", ("\u0627\u0644\u0628\u0643\u064a\u0631\u064a\u0629",)),
    ("midhnab", ("\u0627\u0644\u0645\u0630\u0646\u0628",)),
    ("nairyah", ("\u0627\u0644\u0646\u0639\u064a\u0631\u064a\u0629",)),
    ("abqaiq", ("\u0628\u0642\u064a\u0642",)),
    ("safwa", ("\u0635\u0641\u0648\u0649",)),
    ("sayhat", ("\u0633\u064a\u0647\u0627\u062a",)),
    ("thuwal", ("\u062b\u0648\u0644",)),
    ("khulais", ("\u062e\u0644\u064a\u0635",)),
    ("umluj", ("\u0623\u0645\u0644\u062c",)),
    ("namas", ("\u0627\u0644\u0646\u0645\u0627\u0635",)),
    ("ahad_rafidah", ("\u0623\u062d\u062f \u0631\u0641\u064a\u062f\u0629",)),
    ("samtah", ("\u0635\u0627\u0645\u0637\u0629",)),
    ("dumat_al_jandal", ("\u062f\u0648\u0645\u0629 \u0627\u0644\u062c\u0646\u062f\u0644",)),
    ("tabarjal", ("\u0637\u0628\u0631\u062c\u0644",)),
)

# Property-location cue words: property, location, district, city, address, located (m/f),
# situated (m/f), region, street, building, land, unit.
_CUES: tuple[str, ...] = (
    "\u0639\u0642\u0627\u0631", "\u0627\u0644\u0639\u0642\u0627\u0631", "\u0645\u0648\u0642\u0639", "\u0627\u0644\u0645\u0648\u0642\u0639", "\u062d\u064a", "\u0627\u0644\u062d\u064a", "\u0645\u062f\u064a\u0646\u0629", "\u0627\u0644\u0645\u062f\u064a\u0646\u0629", "\u0628\u0645\u062f\u064a\u0646\u0629",
    "\u0639\u0646\u0648\u0627\u0646", "\u0627\u0644\u0639\u0646\u0648\u0627\u0646", "\u0627\u0644\u0648\u0627\u0642\u0639", "\u0627\u0644\u0648\u0627\u0642\u0639\u0629", "\u0627\u0644\u0643\u0627\u0626\u0646", "\u0627\u0644\u0643\u0627\u0626\u0646\u0629", "\u0645\u0646\u0637\u0642\u0629", "\u0627\u0644\u0645\u0646\u0637\u0642\u0629",
    "\u0634\u0627\u0631\u0639", "\u0627\u0644\u0634\u0627\u0631\u0639", "\u0645\u0628\u0646\u0649", "\u0627\u0644\u0645\u0628\u0646\u0649", "\u0623\u0631\u0636", "\u0627\u0644\u0623\u0631\u0636", "\u0648\u062d\u062f\u0629", "\u0627\u0644\u0648\u062d\u062f\u0629",
)

WINDOW_CHARS = 60  # a city within this many characters of a cue word counts as "property window"

_LETTER = "\u0621-\u064a"
_PREFIX = "[\u0648\u0641\u0628\u0643\u0644]?"  # waw, fa, ba, kaf, lam


def _word_pattern(words: list[str]) -> re.Pattern[str]:
    alternatives = "|".join(
        re.escape(w).replace("\\ ", " +") for w in sorted(set(words), key=len, reverse=True)
    )
    return re.compile(f"(?<![{_LETTER}]){_PREFIX}(?:{alternatives})(?![{_LETTER}])")


_CITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, _word_pattern([normalize_search(v) for v in variants])) for key, variants in _CITIES
)
_CUE_PATTERN = _word_pattern([normalize_search(c) for c in _CUES])


def city_sets(text: str) -> tuple[set[str], set[str]]:
    """(canonical keys of cities anywhere, keys of cities within WINDOW_CHARS of a cue word).

    The keys are for in-process comparison only (P-07c); callers report counts, never keys.
    """
    search = normalize_search(text)
    spans: list[tuple[str, int, int]] = [
        (key, m.start(), m.end()) for key, pattern in _CITY_PATTERNS for m in pattern.finditer(search)
    ]
    if not spans:
        return set(), set()
    # A cue inside a city name (the word "city" in a two-word city name) is not a cue.
    cue_positions = [
        m.start() for m in _CUE_PATTERN.finditer(search)
        if not any(start <= m.start() < end for _, start, end in spans)
    ]
    near = {
        key for key, start, end in spans
        if any(start - WINDOW_CHARS <= cue <= end + WINDOW_CHARS for cue in cue_positions)
    }
    return {key for key, _, _ in spans}, near


def city_counts(text: str) -> tuple[int, int]:
    """(distinct cities anywhere, distinct cities within WINDOW_CHARS of a cue word)."""
    anywhere, near = city_sets(text)
    return len(anywhere), len(near)


def find_cities(normalized_line: str) -> list[tuple[str, int, int]]:
    """(canonical key, start, end) of every city in a line that is already search-normalized."""
    return [(key, m.start(), m.end()) for key, pattern in _CITY_PATTERNS
            for m in pattern.finditer(normalized_line)]


def bucket(count: int) -> str:
    return "0" if count == 0 else "1" if count == 1 else "2_or_more"
