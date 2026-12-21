"""P-19 PR-B: the tool schemas, argument validation and value normalization (no database)."""

from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from lease_rag.chat.grounding import numbers_in, ungrounded_numbers
from lease_rag.chat.tools import (
    TOOL_SPECS,
    AggregateArgs,
    ListArgs,
    ToolInputError,
    match_cities,
    parse_date,
)
from lease_rag.domain.hijri import from_hijri, to_hijri
from lease_rag.infrastructure.repositories import CityRow


def test_every_tool_schema_is_strict() -> None:
    names = {spec["function"]["name"] for spec in TOOL_SPECS}
    assert names == {
        "search_passages",
        "list_contracts",
        "count_contracts",
        "aggregate_rent",
        "get_contract",
    }
    for spec in TOOL_SPECS:
        assert spec["function"]["parameters"]["additionalProperties"] is False


@pytest.mark.parametrize(
    "raw",
    [
        {"filters": {"city_id": "x"}},
        {"limit": 51},
        {"limit": 0},
        {"sort": "DROP TABLE"},
        {"filters": {"status": "deleted"}},
        {"sql": "SELECT 1"},
        {"limit": "5"},
        {"filters": {"rent_min": "100"}},
    ],
)
def test_arguments_outside_the_schema_are_refused(raw: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ListArgs.model_validate(raw)


def test_an_aggregate_needs_a_known_operation() -> None:
    assert AggregateArgs.model_validate({"op": "avg"}).op == "avg"
    with pytest.raises(ValidationError):
        AggregateArgs.model_validate({"op": "median"})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2025-03-01", date(2025, 3, 1)),
        ("\u0662\u0660\u0662\u0665-\u0660\u0663-\u0660\u0661", date(2025, 3, 1)),
        ("1446/09/01", from_hijri(1446, 9, 1)),
    ],
)
def test_dates_are_gregorian_or_hijri(text: str, expected: date) -> None:
    assert parse_date(text) == expected


@pytest.mark.parametrize("text", ["2025-02-30", "next year", "1446/13/01", "1446/02/30"])
def test_impossible_dates_are_refused(text: str) -> None:
    with pytest.raises(ToolInputError):
        parse_date(text)


def test_hijri_round_trip() -> None:
    for day in (date(2024, 1, 1), date(2025, 3, 1), date(2030, 12, 31)):
        assert from_hijri(*to_hijri(day)) == day


def test_cities_match_only_among_the_cities_given() -> None:
    riyadh = CityRow(uuid4(), "RUH", "Riyadh", "الرياض")
    jeddah = CityRow(uuid4(), "JED", "Jeddah", "جدة")
    assert match_cities("الرياض", [riyadh, jeddah]) == [riyadh.id]
    assert match_cities("رياض", [riyadh, jeddah]) == [riyadh.id]
    assert match_cities("jeddah", [riyadh, jeddah]) == [jeddah.id]
    # A city the user does not hold is not in the list: nothing matches.
    assert match_cities("جدة", [riyadh]) == []


def test_numbers_are_normalized() -> None:
    assert numbers_in(
        "الإيجار \u0664\u0668\u066c\u0660\u0660\u0660\u066b\u0660\u0660 ريال [3]"
    ) == {"48000"}
    assert numbers_in("48,000.50 و 007") == {"48000.5", "7"}


def test_numbers_not_in_the_known_texts_are_flagged() -> None:
    known = ["عدد العقود المطابقة: 5", "الإيجار السنوي: 48000"]
    assert ungrounded_numbers("لديك 5 عقود، بإيجار 48,000 [1]", known) == set()
    assert ungrounded_numbers("لديك 6 عقود [1]", known) == {"6"}


def test_currency_words_and_scales_are_normalized() -> None:
    assert numbers_in("48 ألف ريال") == {"48000"}
    assert numbers_in("1.2 مليون ر.س") == {"1200000"}
    assert numbers_in("48000ريال") == {"48000"}  # noqa: RUF001 (Arabic text is the input under test)
