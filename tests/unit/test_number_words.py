"""P-20: Arabic number words in the grounding rule (docs/design/p20-plan.md, F-133).

All text is synthetic. Arabic letters are the input under test.
"""

from uuid import uuid4

import pytest

from lease_rag.chat.grounding import NO_INFORMATION, CitationStream, Source, numbers_in


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("خمسون ألف ريال", {"50000"}),
        ("خمسين ألفاً", {"50000"}),
        ("مئة وعشرون ألفاً", {"120000"}),
        ("مائة و عشرون ألف", {"120000"}),
        ("ثلاثة آلاف وخمسمائة", {"3500"}),
        ("واحد وعشرون", {"21"}),
        ("أحد عشر عقدا", {"11"}),
        ("إحدى عشرة سنة", {"11"}),
        ("اثنا عشر شهرا", {"12"}),
        ("اثنتي عشرة دفعة", {"12"}),
        ("ثلاثة عشر", {"13"}),
        ("ثلاثمائة", {"300"}),
        ("ثلاثمئة", {"300"}),
        ("ثلاث مئة", {"300"}),
        ("مئتا", set()),  # construct state without a noun is not read
        ("مائتين", {"200"}),
        ("ألفان", {"2000"}),
        ("مليون ريال", {"1000000"}),
        ("مليونان", {"2000000"}),
        ("ثلاثة ملايين", {"3000000"}),
        ("عقدان", {"2"}),
        ("عقدين", {"2"}),
        ("سنتين", {"2"}),
        ("ثلاثة", {"3"}),
        ("ثلاث", {"3"}),
        ("عشرة", {"10"}),
        ("عشرون", {"20"}),
        ("تسعين", {"90"}),
        ("بخمسين ألف ريال", {"50000"}),
        ("خَمْسُونَ أَلْفًا", {"50000"}),
        ("48 ألف", {"48000"}),
        ("٤٨ ألف ريال", {"48000"}),
        ("1.2 مليون", {"1200000"}),
        ("48,000 ريال وخمسون ألفاً", {"48000", "50000"}),
        # CodeRabbit round 1 (#46)
        ("ريالان", {"2"}),
        ("ريالين", {"2"}),
        ("48,000ريال", {"48000"}),
        ("مئتا ألف ريال", {"200000"}),
        ("مائتا الف", {"200000"}),
        ("مليونان وخمسمائة ألف", {"2500000"}),
        ("ألفان وخمسمائة", {"2500"}),
        ("العقد بالرياض وبخمسين ريالاً", {"50"}),
        ("مدة العقد سنتان وشهران", {"2"}),
        ("عقدان بثلاثين ريالاً", {"2", "30"}),
        ("48 ألف وخمسمائة", {"48500"}),
        ("48 ألف ريال", {"48000"}),
        ("2025 عقدان", {"2025", "2"}),
        # CodeRabbit round 2 (#46)
        ("المطلوب مئة ريال وعشرون يوما", {"100", "20"}),
        ("بين خمسة وعشرة عقود", {"5", "10"}),
        ("خمسة وعشرون", {"25"}),
        ("خمسة عشر", {"15"}),
        ("مئة وخمسة وعشرون", {"125"}),
        ("0 ألف", {"0"}),
        ("ألف", {"1000"}),
        ("ألف مليون ريال", {"1000000000"}),
        ("ثلاثة آلاف مليون", {"3000000000"}),
        ("ألف ألف", {"1000"}),
        ("الإيجار بمئتي ألف ريال", {"200000"}),
        ("مئتي", set()),
    ],
)
def test_number_words_are_read(text: str, expected: set[str]) -> None:
    assert numbers_in(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "أحد العقود ساري",  # "one of", not a number
        "إحدى الوحدات",
        "لست متأكدا",  # "I am not", not six
        "العقد ساري المفعول",
    ],
)
def test_words_that_are_not_numbers(text: str) -> None:
    assert numbers_in(text) == set()


def _source(index: int, text: str) -> Source:
    return Source(index, uuid4(), f"SYN-{index:04d}", "الرياض", None, text)


def _answer(sentence: str, known: list[str]) -> str:
    stream = CitationStream([_source(1, known[0])], known=known)
    sent = stream.feed(sentence)
    rest, _ = stream.finish()
    return sent + rest


def test_an_invented_amount_in_words_is_dropped() -> None:
    known = ["الإيجار السنوي: 48000"]
    assert _answer("الإيجار خمسون ألف ريال [1].", known) == NO_INFORMATION
    assert _answer("الإيجار ثمانية وأربعون ألف ريال [1].", known) != NO_INFORMATION


def test_a_count_in_words_is_grounded_by_the_count() -> None:
    assert _answer("لديك عقدان [1].", ["عدد العقود المطابقة: 2"]) != NO_INFORMATION
    assert _answer("لديك عقدان [1].", ["عدد العقود المطابقة: 3"]) == NO_INFORMATION


def test_compound_words_match_the_tool_value() -> None:
    known = ["مجموع قيمة إيجار سنوية: 120000 ريال"]
    assert _answer("المجموع مئة وعشرون ألفاً [1].", known) != NO_INFORMATION


def test_a_very_long_number_before_a_scale_does_not_fail() -> None:
    # CodeRabbit round 2: int() refuses more than 4300 digits; the answer stream must go on.
    assert numbers_in("1" * 5000 + " ألف ريال")  # read (not dropped), and no ValueError
    # Round 3: a long number before a scale is still found, so an invented one is dropped.
    assert numbers_in("1234567890123456 ألف ريال")
    known = ["الإيجار السنوي: 48000"]
    assert _answer("الإيجار 1234567890123456 ألف ريال [1].", known) == NO_INFORMATION
