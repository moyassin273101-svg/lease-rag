"""Tabular (arithmetic) Islamic calendar: Gregorian <-> Hijri.

The arithmetic calendar can differ from Umm al-Qura by a day or two. It is used for synthetic
documents and to read a Hijri date a user types into a chat filter (P-19); a filter range is
coarse enough for that difference.
"""

import math
from datetime import date

_EPOCH_JD = 1948439.5
_ORDINAL_JD = 1721424.5


def _islamic_to_jd(year: int, month: int, day: int) -> float:
    return (
        day
        + math.ceil(29.5 * (month - 1))
        + (year - 1) * 354
        + math.floor((3 + 11 * year) / 30)
        + _EPOCH_JD
        - 1
    )


def to_hijri(day: date) -> tuple[int, int, int]:
    jd = math.floor(day.toordinal() + _ORDINAL_JD) + 0.5
    year = math.floor((30 * (jd - _EPOCH_JD) + 10646) / 10631)
    month = min(12, math.ceil((jd - (29 + _islamic_to_jd(year, 1, 1))) / 29.5) + 1)
    month = max(1, month)
    hday = int(jd - _islamic_to_jd(year, month, 1) + 1)
    return year, month, hday


def from_hijri(year: int, month: int, day: int) -> date:
    """The Gregorian date of a Hijri date. ValueError for an impossible month or day."""
    if not (1 <= month <= 12 and 1 <= day <= 30 and 1 <= year <= 1600):
        msg = "not a Hijri date"
        raise ValueError(msg)
    result = date.fromordinal(int(_islamic_to_jd(year, month, day) - _ORDINAL_JD))
    if to_hijri(result) != (year, month, day):
        # Day 30 of a 29-day month (CodeRabbit #41): not a date, not the next month's first.
        msg = "not a Hijri date"
        raise ValueError(msg)
    return result
