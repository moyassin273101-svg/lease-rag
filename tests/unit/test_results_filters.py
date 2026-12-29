"""F-135: the applied filters of the ``results`` event (pure part)."""

import datetime

from lease_rag.chat.tools import applied_filters
from lease_rag.infrastructure.repositories import FactFilters


def test_only_fixed_keys_with_iso_dates_and_numbers() -> None:
    filters = FactFilters(
        statuses=("active",),
        start_from=datetime.date(2024, 1, 1),
        end_to=datetime.date(2030, 12, 31),
        rent_max=50000.5,
        tenant="x%",
        property="y",
    )
    assert applied_filters(filters, ["جدة", "الرياض"]) == {
        "status": "active",
        "cities": ["الرياض", "جدة"],
        "start_from": "2024-01-01",
        "end_to": "2030-12-31",
        "rent_max": 50000.5,
    }


def test_no_status_means_any_and_no_city_filter_means_no_cities_key() -> None:
    assert applied_filters(FactFilters(), None) == {"status": "any"}


def test_several_statuses_are_a_list_and_never_with_a_single_status() -> None:
    filters = FactFilters(statuses=("active", "expired"))
    assert applied_filters(filters, None) == {"statuses": ["active", "expired"]}


def test_a_city_that_matched_nothing_shows_an_empty_list() -> None:
    assert applied_filters(FactFilters(city_ids=[]), []) == {"status": "any", "cities": []}
