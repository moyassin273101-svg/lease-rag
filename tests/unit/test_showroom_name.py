"""P-22: the showroom name a file name suggests. Synthetic names only."""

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
