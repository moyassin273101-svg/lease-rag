"""Arabic number words as digits, for the grounding rule (P-20, docs/design/p20-plan.md).

``spell_digits`` rewrites a text so every Arabic number written in words («خمسون ألف»,
«مئة وعشرون ألفاً», «عقدان») becomes its value in digits. The result is only used to FIND numbers
(``grounding.numbers_in``); it is never shown. Pure, no I/O.
"""

import re
from typing import Final

_DIACRITICS: Final = re.compile("[ً-ٰٟـ]")
_LETTERS: Final = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"})

_UNIT, _TEN, _TENS, _HUNDRED, _SCALE, _WHOLE, _ONE_OF = range(7)

# Written in the normalized letters (أإآ → ا, ى → ي, ة → ه).
_UNITS: Final = {
    1: ("واحد", "واحده"),
    2: ("اثنان", "اثنين", "اثنتان", "اثنتين", "اثنا", "اثني", "اثنتا", "اثنتي"),
    3: ("ثلاث", "ثلاثه"),
    4: ("اربع", "اربعه"),
    5: ("خمس", "خمسه"),
    6: ("ست", "سته"),
    7: ("سبع", "سبعه"),
    8: ("ثمان", "ثماني", "ثمانيه"),
    9: ("تسع", "تسعه"),
}
_TENS_WORDS: Final = {
    20: "عشر",
    30: "ثلاث",
    40: "اربع",
    50: "خمس",
    60: "ست",
    70: "سبع",
    80: "ثمان",
    90: "تسع",
}
_HUNDRED_STEMS: Final = {
    3: ("ثلاث",),
    4: ("اربع",),
    5: ("خمس",),
    6: ("ست",),
    7: ("سبع",),
    8: ("ثمان", "ثماني"),
    9: ("تسع",),
}
# Duals of counted nouns: "two contracts" is a count of 2.
_DUAL_NOUNS: Final = ("عقد", "سنت", "شهر", "دفعت", "وحدت", "ريال")


def _vocabulary() -> dict[str, tuple[int, int]]:
    words: dict[str, tuple[int, int]] = {}
    for value, forms in _UNITS.items():
        for form in forms:
            words[form] = (_UNIT, value)
    words["عشر"] = words["عشره"] = (_TEN, 10)
    for value, stem in _TENS_WORDS.items():
        words[stem + "ون"] = words[stem + "ين"] = (_TENS, value)
    for hundred in ("مئه", "مائه"):
        words[hundred] = (_HUNDRED, 100)
        for value, stems in _HUNDRED_STEMS.items():
            for stem in stems:
                words[stem + hundred] = (_WHOLE, value * 100)
    for dual in ("مئتان", "مائتان", "مئتين", "مائتين"):
        words[dual] = (_WHOLE, 200)
    for scale, value in (("الف", 1_000), ("الاف", 1_000), ("مليون", 1_000_000)):
        words[scale] = (_SCALE, value)
    words["ملايين"] = (_SCALE, 1_000_000)
    for dual, value in (("الفان", 2_000), ("الفين", 2_000)):
        words[dual] = (_WHOLE, value)
    for dual, value in (("مليونان", 2_000_000), ("مليونين", 2_000_000)):
        words[dual] = (_WHOLE, value)
    for noun in _DUAL_NOUNS:
        words[noun + "ان"] = words[noun + "ين"] = (_WHOLE, 2)
    words["احد"] = words["احدي"] = (_ONE_OF, 1)
    return words


_WORDS: Final = _vocabulary()
_SHORT_AFTER: Final = frozenset({"مئه", "الف"})
_RUN: Final = re.compile(r"[ء-ي]+(?:\s+[ء-ي]+)*")
_AFTER_DIGITS: Final = re.compile(r"\d\s*$")


def normalize(text: str) -> str:
    """Letters as the vocabulary writes them (only used to find numbers)."""
    return _DIACRITICS.sub("", text).translate(_LETTERS)


def _lookup(token: str, first: bool) -> tuple[int, int, bool] | None:
    """(kind, value, joined by و) of a token, or None. Accusative alif and, on the first word
    of a number, the prepositions ب ل ك are read."""
    candidates: list[tuple[str, bool]] = [(token, False)]
    if token.startswith("و") and len(token) > 2:
        candidates.append((token[1:], True))
    # A preposition only before a word of 4+ letters (or مئة/ألف): «لست» is "I am not", not 6.
    rest = token[1:]
    if first and token[:1] in ("ب", "ل", "ك") and (len(rest) >= 4 or rest in _SHORT_AFTER):
        candidates.append((rest, False))
    for word, joined in candidates:
        for form in (word, word[:-1] if word.endswith("ا") else None):
            if form is not None and form in _WORDS:
                kind, value = _WORDS[form]
                return kind, value, joined
    return None


class _Number:
    def __init__(self) -> None:
        self.total = 0
        self.current = 0
        self.last: int | None = None  # kind of the previous word
        self.last_value = 0

    def add(self, kind: int, value: int, joined: bool) -> bool:
        """Take the word if it continues this number; False when it starts a new one."""
        if self.last is not None and not joined and not self._continues(kind):
            return False
        if kind == _TEN and self.last in (_UNIT, _ONE_OF) and not joined:
            self.current += 10  # a teen: ثلاثة عشر, أحد عشر
        elif kind == _HUNDRED and self.last == _UNIT and not joined:
            self.current += self.last_value * 99  # ثلاث مئة: the unit becomes hundreds
        elif kind == _SCALE:
            self.total += (self.current or 1) * value
            self.current = 0
        else:
            self.current += value
        self.last, self.last_value = kind, value
        return True

    def _continues(self, kind: int) -> bool:
        if kind == _SCALE:
            return self.last != _SCALE
        if kind in (_TEN, _HUNDRED):
            return self.last in (_UNIT, _ONE_OF)
        return False

    @property
    def value(self) -> int:
        return self.total + self.current


def _spell_run(words: list[str], after_digits: bool) -> list[str]:
    out: list[str] = []
    number: _Number | None = None
    for i, token in enumerate(words):
        found = _lookup(token, first=number is None)
        if found is not None and found[0] == _SCALE and number is None and i == 0 and after_digits:
            found = None  # "48 ألف": the digit rule of numbers_in reads it
        if found is not None and found[0] == _ONE_OF:
            # أحد/إحدى is a number only before عشر/عشرة ("أحد العقود" is "one of").
            following = _lookup(words[i + 1], first=False) if i + 1 < len(words) else None
            if following is None or following[0] != _TEN or following[2]:
                found = None
        if found is not None and number is not None and number.add(*found):
            continue
        if number is not None:
            out.append(str(number.value))
            number = None
        if found is None:
            out.append(token)
        else:
            number = _Number()
            number.add(*found)
    if number is not None:
        out.append(str(number.value))
    return out


def spell_digits(text: str) -> str:
    """The text, normalized, with every Arabic number word sequence replaced by its digits."""
    plain = normalize(text)

    def run(match: re.Match[str]) -> str:
        after = _AFTER_DIGITS.search(plain, 0, match.start()) is not None
        words: list[str] = []
        for word in match.group(0).split():
            # A spaced «و» ("مائة و عشرون") joins the next word like an attached one.
            if words and words[-1] == "و":
                words[-1] += word
            else:
                words.append(word)
        return " ".join(_spell_run(words, after))

    return _RUN.sub(run, plain)
