"""P-22: the showroom name a file name suggests. Synthetic names only."""

import re
import unicodedata
from pathlib import Path

import pytest

from lease_rag.domain.showroom import MAX_LENGTH, showroom_from_file_name


@pytest.mark.parametrize(
    ("file_name", "name"),
    [
        ("معرض العليا.pdf", "معرض العليا"),
        ("معرض العليا.PDF", "معرض العليا"),
        ("Showroom 12.pdf", "Showroom 12"),
        ("no extension", "no extension"),
        # Only one trailing .pdf is dropped, and only at the end.
        ("a.pdf.pdf", "a.pdf"),
        ("a.pdf.txt", "a.pdf.txt"),
        # The last path segment, whichever separator the source uses.
        ("/dev/synthetic/معرض النخيل.pdf", "معرض النخيل"),
        ("C:\\scans\\2025\\معرض النخيل.pdf", "معرض النخيل"),
        ("../../etc/passwd", "passwd"),
        # Tatweel removed, runs of spaces become one, ends trimmed.
        ("  معـــرض   العليا  .pdf", "معرض العليا"),
        ("a\u00a0\u00a0b.pdf", "a b"),
        # Diacritics and letter forms stay as written: this is the name that is shown.
        ("مَعرِض أُحد.pdf", "مَعرِض أُحد"),
        # NFC: a letter and a combining mark become the composed letter.
        ("Cafe\u0301.pdf", "Caf\u00e9"),
        # Also when a tatweel stood between the letter and its mark.
        ("\u0627\u0640\u0654.pdf", "\u0623"),
        ("x" * MAX_LENGTH + ".pdf", "x" * MAX_LENGTH),
    ],
)
def test_a_usable_file_name_gives_the_showroom_name(file_name: str, name: str) -> None:
    assert showroom_from_file_name(file_name) == name


@pytest.mark.parametrize(
    "file_name",
    [
        None,
        "",
        ".pdf",
        "   .pdf",
        "ـــ.pdf",  # tatweel only
        "dir/",
        "x" * (MAX_LENGTH + 1) + ".pdf",
        "a\x00b.pdf",
        "a\nb.pdf",
        "a\tb.pdf",
        "a\x7fb.pdf",
        "a\u202eb.pdf",  # right-to-left override
        "a\u2066b.pdf",  # isolate
        "a\u200fb.pdf",  # right-to-left mark
        "a\u200bb.pdf",  # zero-width space
        "a\ufeffb.pdf",  # byte-order mark
        "a\ue000b.pdf",  # private use
        "a\u0600b.pdf",  # Arabic number sign (a format character)
        "a\U000e0001b.pdf",  # tag character
        "a\u0378b.pdf",  # unassigned
    ],
)
def test_an_unusable_file_name_gives_no_name(file_name: str | None) -> None:
    assert showroom_from_file_name(file_name) is None


def test_the_name_is_stable_when_it_is_normalized_again() -> None:
    name = showroom_from_file_name("  معـرض   العليا 2.pdf")
    assert name is not None
    assert showroom_from_file_name(name + ".pdf") == name


# ------------------------------------------------------------------ the rule of migration 0034
MIGRATION = Path(__file__).parents[2] / "migrations" / "0034_showroom_name.sql"
# Planes 0, 1 and 14 hold every control and format character; the rest is a sample of the
# private-use planes and of the ideographs.
SWEPT = (
    *range(1, 0x20000),
    *range(0x20000, 0x20100),
    *range(0xE0000, 0xE1000),
    *range(0xF0000, 0xF0100),
    0xFFFFD,
    0x100000,
    0x10FFFD,
)


def refused_by_the_tables() -> re.Pattern[str]:
    """The character list of the two checks and the two functions: one text, four times."""
    lists = re.findall(r"!~ '(\[\\u0001[^']*\])'", MIGRATION.read_text(encoding="utf-8"))
    assert len(lists) == 4
    assert len(set(lists)) == 1
    # The escapes of a PostgreSQL bracket expression used there read the same in Python.
    return re.compile(lists[0])


def test_the_tables_accept_a_character_exactly_when_the_function_returns_it() -> None:
    refused = refused_by_the_tables()
    different = []
    for code in SWEPT:
        ch = chr(code)
        # Surrogates cannot be stored; unassigned characters depend on the Unicode version and
        # only the function refuses them (said in the migration).
        if unicodedata.category(ch) in {"Cs", "Cn"}:
            continue
        name = f"a{ch}b"
        stored = refused.search(name) is None and unicodedata.is_normalized("NFC", name)
        if stored != (showroom_from_file_name(name + ".pdf") == name):
            different.append(f"U+{code:04X}")
    assert different == []
