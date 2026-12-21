"""Arabic number words as digits, for the grounding rule (P-20, docs/design/p20-plan.md).

``spell_digits`` rewrites a text so every Arabic number written in words («خمسون ألف»,
«مئة وعشرون ألفاً», «عقدان») becomes its value in digits. The result is only used to FIND numbers
(``grounding.numbers_in``); it is never shown. Pure, no I/O.
"""

import re
from typing import Final

_DIACRITICS: Final = re.compile("[ً-ٰٟـ]")
_LETTERS: Final = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"})

_UNIT, _TEN, _TENS, _HUNDRED, _SCALE, _WHOLE, _ONE_OF, _SCALE_DUAL, _COUNTED = range(9)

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
    # A dual of a scale is a finished part: «مليونان وخمسمائة ألف» is 2500000, not 2000500000.
    for dual, value in (("الفان", 2_000), ("الفين", 2_000)):
        words[dual] = (_SCALE_DUAL, value)
    for dual, value in (("مليونان", 2_000_000), ("مليونين", 2_000_000)):
        words[dual] = (_SCALE_DUAL, value)
    # A dual of a counted noun is a count on its own: «سنتان وشهران» is 2 and 2, not 4.
    for noun in _DUAL_NOUNS:
        words[noun + "ان"] = words[noun + "ين"] = (_COUNTED, 2)
    words["احد"] = words["احدي"] = (_ONE_OF, 1)
    return words


_WORDS: Final = _vocabulary()
_SHORT_AFTER: Final = frozenset({"مئه", "الف"})
# «مئتا/مئتي» (construct state) is 200 only before a scale: «بمئتي ألف» is 200000.
_CONSTRUCT: Final = frozenset({"مئتا", "مائتا", "مئتي", "مائتي"})
# Digits longer than this are not read as the start of a number (int() limits, no meaning).
_MAX_DIGITS: Final = 15
# After «و», a word adds to a number only after these (مئة وعشرون، ألف وخمسمائة) or as tens
# after a unit (خمسة وعشرون); «خمسة وعشرة» is two numbers.
_JOINS_AFTER: Final = frozenset({_HUNDRED, _SCALE, _SCALE_DUAL})  # and hundreds (_WHOLE)
# A run of words, with the integer digits right before it (for «48 ألف وخمسمائة»).
_RUN: Final = re.compile(r"(?:(?<![\d.\u066b])(\d+)\s*)?([ء-ي]+(?:\s+[ء-ي]+)*)")
_AFTER_DIGITS: Final = re.compile(r"\d\s*$")


def normalize(text: str) -> str:
    """Letters as the vocabulary writes them (only used to find numbers)."""
    return _DIACRITICS.sub("", text).translate(_LETTERS)


def _candidates(token: str, first: bool) -> list[tuple[str, bool]]:
    """(word, joined by و) readings of a token: as written, without «و», and on the first word
    of a number without a preposition ب ل ك."""
    candidates: list[tuple[str, bool]] = [(token, False)]
    if token.startswith("و") and len(token) > 2:
        candidates.append((token[1:], True))
    if first:
        # A preposition only before a word of 4+ letters (or مئة/ألف): «لست» is "I am not",
        # not 6. Also after an «و»: «وبخمسين».
        for word, joined in list(candidates):
            rest = word[1:]
            if word[:1] in ("ب", "ل", "ك") and (len(rest) >= 4 or rest in _SHORT_AFTER):
                candidates.append((rest, joined))
    return candidates


def _lookup(token: str, first: bool) -> tuple[int, int, bool] | None:
    """(kind, value, joined by و) of a token, or None. Accusative alif is read."""
    for word, joined in _candidates(token, first):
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
        self.has_part = False  # a multiplier was given (0 is one: «0 ألف» is 0)

    def add(self, kind: int, value: int, joined: bool) -> bool:
        """Take the word if it continues this number; False when it starts a new one."""
        if self.last is not None and _COUNTED in (kind, self.last):
            return False
        if self.last is not None and not self._continues(kind, value, joined):
            return False
        if kind == _TEN and self.last in (_UNIT, _ONE_OF) and not joined:
            self.current += 10  # a teen: ثلاثة عشر, أحد عشر
        elif kind == _HUNDRED and self.last == _UNIT and not joined:
            self.current += self.last_value * 99  # ثلاث مئة: the unit becomes hundreds
        elif kind == _SCALE and self.last == _SCALE and not joined:
            self.total *= value  # ألف مليون: a larger scale multiplies what came before
        elif kind == _SCALE:
            self.total += (self.current if self.has_part else 1) * value
            self.current, self.has_part = 0, False
        elif kind == _SCALE_DUAL:
            self.total += self.current + value
            self.current, self.has_part = 0, False
        else:
            self.current += value
            self.has_part = True
        self.last, self.last_value = kind, value
        return True

    def start(self, value: int) -> None:
        """Digits begin the number («48 ألف»)."""
        self.current, self.has_part, self.last = value, True, _WHOLE

    def _continues(self, kind: int, value: int, joined: bool) -> bool:
        if joined:
            if self.last in _JOINS_AFTER or (self.last == _WHOLE and self.last_value >= 100):
                return True
            return self.last == _UNIT and kind == _TENS
        if kind == _SCALE:
            if self.last == _SCALE:
                return value > self.last_value  # ألف مليون; not ألف ألف
            return self.last != _SCALE_DUAL
        if kind in (_TEN, _HUNDRED):
            return self.last in (_UNIT, _ONE_OF)
        return False

    @property
    def value(self) -> int:
        return self.total + self.current


def _classify(words: list[str], i: int, first: bool) -> tuple[int, int, bool] | None:
    found = _lookup(words[i], first)
    following = _lookup(words[i + 1], first=False) if i + 1 < len(words) else None
    before_scale = following is not None and following[0] == _SCALE and not following[2]
    if found is None and before_scale:
        for word, joined in _candidates(words[i], first):
            if word in _CONSTRUCT:
                return _WHOLE, 200, joined
    # أحد/إحدى is a number only before عشر/عشرة ("أحد العقود" is "one of").
    before_ten = following is not None and following[0] == _TEN and not following[2]
    if found is not None and found[0] == _ONE_OF and not before_ten:
        return None
    return found


def _spell_run(words: list[str], after_digits: bool, digits: str | None) -> list[str]:
    out: list[str] = []
    number: _Number | None = None
    for i, token in enumerate(words):
        found = _classify(words, i, first=number is None)
        if found is not None and found[0] == _SCALE and number is None and i == 0:
            if digits is not None:
                # «48 ألف وخمسمائة»: the digits start the number, the words go on with it.
                number = _Number()
                number.start(int(digits))
                digits = None
            elif after_digits:
                found = None  # "1.2 مليون": the digit rule of numbers_in reads it
        if found is not None and number is not None and number.add(*found):
            continue
        if number is not None:
            out.append(str(number.value))
            number = None
            # The word starts a new number: read it again as a first word («عقدان بثلاثين»).
            found = _classify(words, i, first=True)
        if found is None:
            out.append(token)
        else:
            number = _Number()
            number.add(*found)
    if number is not None:
        out.append(str(number.value))
    if digits is not None:
        out.insert(0, digits)  # the digits did not start a number: keep them
    return out


def spell_digits(text: str) -> str:
    """The text, normalized, with every Arabic number word sequence replaced by its digits."""
    plain = normalize(text)

    def run(match: re.Match[str]) -> str:
        digits: str | None = match.group(1)
        kept = ""
        if digits is not None and len(digits) > _MAX_DIGITS:
            # Not converted (int() limits); kept in the text for the digit rule of numbers_in.
            kept = digits + " "
            digits = None
        after = _AFTER_DIGITS.search(plain, 0, match.start(2)) is not None
        words: list[str] = []
        for word in match.group(2).split():
            # A spaced «و» ("مائة و عشرون") joins the next word like an attached one.
            if words and words[-1] == "و":
                words[-1] += word
            else:
                words.append(word)
        return kept + " ".join(_spell_run(words, after, digits))

    return _RUN.sub(run, plain)
