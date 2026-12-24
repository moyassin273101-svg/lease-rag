"""Text steps of ingestion: normalization, reading order, fields, city suggestion, chunks.

All text is synthetic: invented words, or contracts from ``lease_rag.dev.synthetic``.
"""

import random
import re

import pytest

from lease_rag.dev.synthetic import SyntheticContract, build_contract, build_set
from lease_rag.ingestion.fields import (
    MAX_CHUNK_CHARS,
    chunk_document,
    document_text,
    extract_fields,
    fold,
    suggest_city,
)
from lease_rag.ingestion.normalize import (
    arabic_words,
    letter_count,
    normalize_display,
    normalize_search,
    remove_diacritics,
    to_western_digits,
)
from lease_rag.ingestion.reading_order import gate, needs_ocr, repair_line, visual_to_logical


def page_texts(contract: SyntheticContract) -> list[tuple[int, str]]:
    return [(number, "\n".join(lines)) for number, lines in enumerate(contract.pages, start=1)]


# --- normalization ---------------------------------------------------------------------------


def test_digits_arabic_indic_and_persian_become_western() -> None:
    assert to_western_digits("٠١٢٣٤٥٦٧٨٩ ۰۱۲۳۴۵۶۷۸۹") == "0123456789 0123456789"


def test_diacritics_and_tatweel_are_removed() -> None:
    assert remove_diacritics("مُؤَجِّر") == "مؤجر"
    assert normalize_display("عـــقد") == "عقد"


def test_persian_letters_are_folded_for_display() -> None:
    assert normalize_display("کتاب یاسمین") == "كتاب ياسمين"


def test_display_keeps_line_breaks_and_search_folds_letters() -> None:
    assert normalize_display("سطر  أول \n\n\n سطر ثان") == "سطر أول\n\nسطر ثان"
    folded = normalize_search("إيجار مدينة الرياض")
    assert "إ" not in folded
    assert folded.endswith("الرياض")
    assert normalize_search("مدينة") == normalize_search("مدينه")
    assert normalize_search("مبنى") == normalize_search("مبني")


def test_letter_count_and_words() -> None:
    assert letter_count("عقد 12 abc") == 6  # Arabic and Latin letters, not digits
    assert arabic_words("عقد إيجار، رقم 7", min_len=4) == ["إيجار"]


# --- reading order ---------------------------------------------------------------------------


def test_repair_reverses_arabic_and_keeps_latin_and_numbers() -> None:
    logical = "رقم العقد: RC-100123 بتاريخ 2024/01/15"
    visual = repair_line(logical)  # the transform is its own inverse
    assert visual != logical
    assert repair_line(visual) == logical
    assert "RC-100123" in visual
    assert "2024/01/15" in visual


def test_repair_leaves_lines_without_arabic_alone() -> None:
    assert repair_line("Page 1 of 3") == "Page 1 of 3"
    assert visual_to_logical("abc\n123") == "abc\n123"


def test_repair_mirrors_brackets() -> None:
    assert repair_line(repair_line("الطرف الأول (المؤجر)")) == "الطرف الأول (المؤجر)"
    assert "(" in repair_line("(المؤجر)")


def test_gate_passes_logical_text_and_fails_visual_text() -> None:
    contract = build_set(1, seed=3)[0]
    logical = "\n".join(line for lines in contract.pages for line in lines)
    assert gate(logical).status == "pass"
    assert gate(visual_to_logical(logical)).status == "fail"
    assert gate("عقد").status == "insufficient"


def test_needs_ocr_for_empty_short_or_broken_text() -> None:
    assert needs_ocr("")
    assert needs_ocr("عقد إيجار")
    words = "عقد إيجار سكني بين الطرفين " * 5
    assert not needs_ocr(words)
    assert needs_ocr(words + "�" * 20)


# --- fields ----------------------------------------------------------------------------------


def test_fold_maps_offsets_back_to_the_source() -> None:
    source = "رقمُ العقد"
    folded = fold(source)
    assert folded.text == "رقم العقد"
    start, end = folded.span(0, len(folded.text))
    assert source[start:end] == source


@pytest.mark.parametrize("contract", build_set(8, seed=11), ids=lambda c: c.key)
def test_fields_match_the_synthetic_truth(contract: SyntheticContract) -> None:
    pages = page_texts(contract)
    found = {f.name: f for f in extract_fields(pages)}
    for truth in contract.fields:
        assert truth.name in found, truth.name
        field = found[truth.name]
        assert (field.value, field.page) == (truth.value, truth.page), truth.name
        text = dict(pages)[field.page]
        assert to_western_digits(text[field.char_start : field.char_end]).replace(",", "") in (
            field.value,
            field.value.replace("-", "/"),
        ) or field.name.endswith(("gregorian", "hijri"))


def test_renewal_is_read_as_a_field_only() -> None:
    first, renewal = build_set(4, seed=5)[2:4]
    assert renewal.previous_contract_number == first.contract_number
    found = {f.name: f.value for f in extract_fields(page_texts(renewal))}
    assert found["previous_contract_number"] == first.contract_number
    assert found["contract_number"] == renewal.contract_number


def test_impossible_dates_are_not_fields() -> None:
    pages = [(1, "تاريخ بداية العقد: 2024/02/30\nالموافق 1600/01/01")]
    names = {f.name for f in extract_fields(pages)}
    assert "start_date_gregorian" not in names
    assert "start_date_hijri" not in names


@pytest.mark.parametrize(
    "line",
    [
        "تاريخ بداية العقد: 2026/08/11 م الموافق 1448/02/26 هـ",
        "تاريخ بداية zz 1448/02/26 هـ الموافق 2026/08/11 م",  # OCR lost the word and the colon
        "تاريخ بداية العمّد 2026/08/11 م",
    ],
)
def test_a_date_line_is_read_when_a_scan_lost_the_colon(line: str) -> None:
    pages = [(1, "تسري المدة من تاريخ بداية العقد المبين أدناه.\n" + line)]
    found = {f.name: f.value for f in extract_fields(pages)}
    assert found["start_date_gregorian"] == "2026-08-11"


def test_the_colon_may_be_on_the_next_line() -> None:
    found = {f.name: f.value for f in extract_fields([(1, "تاريخ بداية\n: 2026/08/11 م")])}
    assert found == {"start_date_gregorian": "2026-08-11"}


def test_the_date_of_another_label_is_not_taken_for_this_one() -> None:
    line = "تاريخ بداية العقد غير محدد؛ تاريخ نهاية العقد: 2032/01/31 م"
    found = {f.name: f.value for f in extract_fields([(1, line)])}
    assert found == {"end_date_gregorian": "2032-01-31"}


def test_a_label_without_a_date_is_not_a_field() -> None:
    assert extract_fields([(1, "تاريخ نهاية العقد: غير محدد")]) == []


def test_amounts_with_separators() -> None:
    found = extract_fields([(1, "قيمة الإيجار السنوي: ٤٥٬٠٠٠ ريال")])
    assert [(f.name, f.value) for f in found] == [("annual_rent", "45000")]


def test_no_fields_in_unrelated_text() -> None:
    assert extract_fields([(1, "نص لا يحتوي على بيانات")]) == []


# --- city suggestion -------------------------------------------------------------------------

CITIES = {"c-riyadh": ["الرياض"], "c-jeddah": ["جدة", "جده"], "c-madinah": ["المدينة المنورة"]}


def test_city_from_the_location_label() -> None:
    contract = build_contract(random.Random(1), 1, None)  # noqa: S311
    names = {contract.city_code: [contract.city_name_ar]}
    names["other"] = ["مدينة غير موجودة"]
    suggestion = suggest_city(page_texts(contract), names)
    assert suggestion is not None
    assert suggestion.city_id == contract.city_code


def test_city_variant_and_city_word() -> None:
    suggestion = suggest_city([(2, "موقع العقار: مدينة جده - حي المثال")], CITIES)
    assert suggestion is not None
    assert (suggestion.city_id, suggestion.page) == ("c-jeddah", 2)


def test_no_city_when_none_or_unknown_or_not_labelled() -> None:
    assert suggest_city([(1, "موقع العقار: مدينة مجهولة")], CITIES) is None
    assert suggest_city([(1, "عنوان المؤجر: الرياض")], CITIES) is None
    assert suggest_city([], CITIES) is None


# --- chunks ----------------------------------------------------------------------------------


def test_chunks_follow_clauses_and_carry_lineage() -> None:
    contract = build_set(1, seed=9)[0]
    pages = page_texts(contract)
    text, _ = document_text(pages)
    chunks = chunk_document(pages)
    assert len(chunks) > 3
    assert [c.index for c in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert 1 <= chunk.page_from <= chunk.page_to <= len(pages)
        assert len(chunk.text) <= MAX_CHUNK_CHARS
    # Every heading style of the templates starts a chunk (P-19 C: "أولا:" too).
    heading = re.compile("^(?:البند|المادة|أولا|ثانيا|ثالثا|رابعا|خامسا|سادسا|سابعا|ثامنا)")
    clause_starts = [c for c in chunks if heading.match(c.text)]
    assert len(clause_starts) >= 4


def test_long_text_is_split_below_the_limit() -> None:
    sentence = "هذا نص تجريبي طويل لاختبار التقسيم. "
    chunks = chunk_document([(1, sentence * 200)])
    assert len(chunks) > 1
    assert all(len(c.text) <= MAX_CHUNK_CHARS for c in chunks)


def test_empty_document_has_no_chunks() -> None:
    assert chunk_document([(1, "")]) == []


def test_no_city_when_the_location_names_two_cities() -> None:
    assert suggest_city([(1, "موقع العقار: الرياض وجدة")], CITIES) is None
    assert suggest_city([(1, "موقع العقار: الرياض او جده")], CITIES) is None
    one = suggest_city([(1, "موقع العقار: الرياض - طريق جدة القديم")], CITIES)
    assert one is not None  # what follows the separator is the street, not the city
    assert one.city_id == "c-riyadh"


@pytest.mark.parametrize(
    "location",
    [
        "الرياض وجدة",
        "الرياض وجدة، حي المثال",
        "الرياض، جدة",
        "الرياض/جدة",
        "الرياض (جدة)",
        "مدينة الرياض وجده.",
        "جدة والمدينة المنورة",
    ],
)
def test_no_city_when_two_cities_are_joined_or_punctuated(location: str) -> None:
    assert suggest_city([(1, f"موقع العقار: {location}")], CITIES) is None


@pytest.mark.parametrize(
    ("location", "city_id"),
    [
        ("الرياض", "c-riyadh"),
        ("الرياض، حي المثال", "c-riyadh"),
        ("مدينة جدة.", "c-jeddah"),
        ("المدينة المنورة، حي المثال", "c-madinah"),
    ],
)
def test_one_city_gives_that_city(location: str, city_id: str) -> None:
    suggestion = suggest_city([(3, f"موقع العقار: {location}")], CITIES)
    assert suggestion is not None
    assert (suggestion.city_id, suggestion.page) == (city_id, 3)


@pytest.mark.parametrize("location", ["الرياضية", "جدةالقديمة", "الرياضي، حي المثال"])
def test_a_city_name_that_only_starts_another_word_is_not_matched(location: str) -> None:
    assert suggest_city([(1, f"موقع العقار: {location}")], CITIES) is None


def test_a_longer_word_does_not_count_as_a_second_city() -> None:
    one = suggest_city([(1, "موقع العقار: جدة، شارع الرياضيين")], CITIES)
    assert one is not None
    assert one.city_id == "c-jeddah"


def test_the_hijri_end_date_is_read_beside_the_gregorian_one() -> None:
    """P-21: the administrator confirms the Hijri end date when the document has it."""
    pages = [(1, "تاريخ نهاية العقد: 2027/08/10 م الموافق 1449/03/07 هـ")]
    found = {f.name: f.value for f in extract_fields(pages)}
    assert found["end_date_gregorian"] == "2027-08-10"
    assert found["end_date_hijri"] == "1449-03-07"
    only_gregorian = extract_fields([(1, "تاريخ نهاية العقد: 2027/08/10 م")])
    assert {f.name for f in only_gregorian} == {"end_date_gregorian"}


def test_the_hijri_end_date_is_read_from_the_line_after_the_gregorian_one() -> None:
    """A scan may break the line before «الموافق» (review of #68)."""
    pages = [(1, "تاريخ نهاية العقد: 2027/08/10 م\nالموافق 1449/03/07 هـ\nقيمة الإيجار")]
    found = {f.name: f.value for f in extract_fields(pages)}
    assert found["end_date_gregorian"] == "2027-08-10"
    assert found["end_date_hijri"] == "1449-03-07"
    # Only a line that starts with «الموافق» continues the end date.
    other = [(1, "تاريخ نهاية العقد: 2027/08/10 م\nحرر في 1449/03/07 هـ")]
    assert "end_date_hijri" not in {f.name for f in extract_fields(other)}


def test_a_date_line_stops_at_the_next_date_label() -> None:
    """The start date on the same line is never taken for an end date that is not stated."""
    line = "تاريخ نهاية العقد: غير محدد؛ تاريخ بداية العقد: 1445/08/20 هـ الموافق 2024/03/01 م"
    found = {f.name: f.value for f in extract_fields([(1, line)])}
    assert "end_date_hijri" not in found
    assert "end_date_gregorian" not in found
    assert found["start_date_gregorian"] == "2024-03-01"
    assert found["start_date_hijri"] == "1445-08-20"


def test_the_hijri_start_date_is_read_from_the_line_after_the_gregorian_one() -> None:
    """The same line break at the start date; an «الموافق» line elsewhere is not the start."""
    pages = [(1, "تاريخ بداية العقد: 2024/03/01 م\nالموافق 1445/08/20 هـ")]
    found = {f.name: f.value for f in extract_fields(pages)}
    assert found["start_date_hijri"] == "1445-08-20"
    end_only = (
        "تاريخ بداية العقد: 2024/03/01 م\nتاريخ نهاية العقد: 2027/08/10 م\nالموافق 1449/03/07 هـ"
    )
    found = {f.name: f.value for f in extract_fields([(1, end_only)])}
    assert "start_date_hijri" not in found
    assert found["end_date_hijri"] == "1449-03-07"
