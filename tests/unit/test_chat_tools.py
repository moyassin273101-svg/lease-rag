"""P-19 PR-B: the tool schemas, argument validation and value normalization (no database)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from lease_rag.chat.grounding import Source, numbers_in, passages_block, ungrounded_numbers
from lease_rag.chat.tools import (
    TOOL_SPECS,
    AggregateArgs,
    CountArgs,
    Filters,
    ListArgs,
    SearchArgs,
    ToolInputError,
    ToolSession,
    _applied,
    _exact,
    applied_filters,
    match_cities,
    parse_date,
)
from lease_rag.domain.hijri import from_hijri, to_hijri
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.repositories import CityRow, FactRow, Principal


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


def test_search_takes_an_optional_city_and_status_and_nothing_else() -> None:
    plain = SearchArgs.model_validate({"query": "x"})
    assert (plain.city, plain.status) == (None, "active")
    for status in ("active", "expired", "renewed", "not_started", "any"):
        assert SearchArgs.model_validate({"query": "x", "status": status}).status == status
    assert SearchArgs.model_validate({"query": "x", "city": " جدة "}).city == "جدة"
    for bad in (
        {"city": ""},
        {"city": "x" * 61},
        {"city_id": "x"},
        {"city": ["x"]},
        {"status": "archived"},
    ):
        with pytest.raises(ValidationError):
            SearchArgs.model_validate({"query": "x", **bad})
    (spec,) = [s["function"] for s in TOOL_SPECS if s["function"]["name"] == "search_passages"]
    assert spec["parameters"]["required"] == ["query"]
    assert set(spec["parameters"]["properties"]) == {"query", "city", "status"}


def test_a_count_takes_a_closed_list_of_statuses() -> None:
    assert CountArgs.model_validate({}).statuses is None
    assert CountArgs.model_validate({"statuses": ["active", "expired"]}).statuses == [
        "active",
        "expired",
    ]
    for bad in ([], ["any"], ["deleted"], "active", ["active"] * 5, [1]):
        with pytest.raises(ValidationError):
            CountArgs.model_validate({"statuses": bad})
    (spec,) = [s["function"] for s in TOOL_SPECS if s["function"]["name"] == "count_contracts"]
    assert spec["parameters"]["properties"]["statuses"]["items"]["enum"] == [
        "active",
        "expired",
        "renewed",
        "not_started",
    ]
    # Only the count takes the list: the other tools keep one status.
    # Each with an input that is valid without the list, so the list alone is refused.
    assert ListArgs.model_validate({}) is not None
    assert AggregateArgs.model_validate({"op": "avg"}) is not None
    for model, valid in ((ListArgs, {}), (AggregateArgs, {"op": "avg"})):
        with pytest.raises(ValidationError):
            model.model_validate({**valid, "statuses": ["active"]})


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


def test_currency_glued_to_grouped_digits_is_normalized() -> None:
    # CodeRabbit #41: the glued form read as 48 and 0 before the currency moved first.
    glued = "48,000ريال"  # noqa: RUF001 (Arabic text is the input under test)
    assert numbers_in(glued) == numbers_in("48,000 ريال") == numbers_in("48000") == {"48000"}
    assert ungrounded_numbers(f"الإيجار {glued} [1]", ["الإيجار السنوي: 48000"]) == set()


def test_a_page_passage_shows_its_ref_for_get_contract() -> None:
    page = Source(3, uuid4(), "SYN-0001", "الرياض", 2, "نص")
    assert "المرجع c3" in passages_block([page])


@pytest.mark.parametrize(
    ("value", "shown"),
    [(1234.567, "1234.567"), (0.004, "0.004"), (1234.5, "1234.5"), (50000.0, "50000")],
)
def test_a_rent_filter_is_echoed_as_applied(value: float, shown: str) -> None:
    assert _exact(value) == shown


class _CommitFails:
    """A database whose COMMIT fails after the reads ran (audit rows lost with it)."""

    @asynccontextmanager
    async def user_transaction(self, _user_id: object) -> AsyncIterator[object]:
        yield object()
        raise ConnectionError("commit failed")


def test_a_failed_commit_sends_nothing_of_that_call() -> None:
    session = ToolSession(
        database=_CommitFails(),  # type: ignore[arg-type]
        principal=Principal(uuid4(), "مستخدم", frozenset({Permission.CONTRACT_READ_ALL})),
        embedder_query=None,
        tuning=None,  # type: ignore[arg-type]
        passages=5,
    )
    contract = uuid4()

    async def dispatch(_tx: object, _args: object) -> str:
        # What a list call does before its transaction ends: sources, refs, a results row.
        source = session._source(contract, "SYN-0001", "الرياض", None, "الإيجار السنوي: 48000")
        session.results.append({"tool": "list_contracts", "rows": [{"ref": "c1"}]})
        return passages_block([source])

    session._dispatch = dispatch  # type: ignore[method-assign]
    output = asyncio.run(session.run("list_contracts", "{}"))
    assert output == "خطأ: تعذر تنفيذ الأداة الآن."
    assert "48000" not in output
    assert (session.sources, session.results, session.refs, session.outputs) == ([], [], {}, [])
    assert session._by_contract == {}


@pytest.mark.parametrize(("asked", "applied"), [(0.0, None), (0.5, 0.5), (48000.0, 48000.0)])
def test_a_minimum_rent_of_zero_is_no_filter(asked: float, applied: float | None) -> None:
    # "rent >= 0" would leave out every contract whose rent was not read (#63).
    session = ToolSession(
        database=None,  # type: ignore[arg-type]
        principal=Principal(uuid4(), "مستخدم", frozenset()),
        embedder_query=None,
        tuning=None,  # type: ignore[arg-type]
        passages=5,
    )
    filters, cities = asyncio.run(
        session._filters(None, Filters(rent_min=asked, rent_max=0.0))  # type: ignore[arg-type]
    )
    assert filters.rent_min == applied
    assert filters.rent_max == 0.0  # a maximum of 0 stays a filter
    assert cities is None


def test_a_showroom_filter_is_passed_as_typed_and_never_echoed() -> None:
    """P-22: the statement folds and escapes the text; the results event names no free text."""
    session = ToolSession(
        database=None,  # type: ignore[arg-type]
        principal=Principal(uuid4(), "مستخدم", frozenset()),
        embedder_query=None,
        tuning=None,  # type: ignore[arg-type]
        passages=5,
    )
    asked = Filters(showroom="  معرض 100%_العليا ")
    filters, _ = asyncio.run(session._filters(None, asked))  # type: ignore[arg-type]
    assert filters.showroom == "معرض 100%_العليا"
    assert "معرض" not in str(applied_filters(filters, None))
    # The model is told which filter was applied, as for the tenant.
    assert "المعرض: معرض 100%_العليا" in _applied(filters, asked)


@pytest.mark.parametrize("showroom", ["", "   ", "x" * 81, 5])
def test_a_malformed_showroom_filter_is_refused(showroom: object) -> None:
    with pytest.raises(ValidationError):
        Filters(showroom=showroom)  # type: ignore[arg-type]


def test_a_row_names_its_showroom_when_it_has_one() -> None:
    session = ToolSession(
        database=None,  # type: ignore[arg-type]
        principal=Principal(uuid4(), "مستخدم", frozenset()),
        embedder_query=None,
        tuning=None,  # type: ignore[arg-type]
        passages=5,
    )
    row = FactRow(uuid4(), "SYN-0001", "الرياض", "active", None, None, None, None, None, True)
    assert "المعرض" not in session._row_text(row)
    named = FactRow(
        uuid4(), "SYN-0001", "الرياض", "active", None, None, None, None, None, True, "معرض العليا"
    )
    assert session._row_text(named).endswith("المعرض: معرض العليا")
