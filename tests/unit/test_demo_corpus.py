"""P-19 C: the demo corpus command refuses a test database and confirms renewals in order."""

from uuid import uuid4

import pytest

from lease_rag.dev import demo_corpus
from lease_rag.dev.synthetic import build_set


def test_a_marked_test_database_is_recognized() -> None:
    assert demo_corpus.is_test_database([{"setconfig": ["lease.test_database=on"]}])
    assert not demo_corpus.is_test_database([{"setconfig": ["work_mem=4MB"]}, {"setconfig": None}])
    assert not demo_corpus.is_test_database([])


def test_refuses_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "production")
    assert demo_corpus.main([]) == 2


def test_each_contract_gets_its_city_and_number_and_renewals_follow() -> None:
    contracts = build_set(8, 19)
    numbers = {c.key: f"DOC-{i:016d}" for i, c in enumerate(contracts)}
    waiting = {number: uuid4() for number in numbers.values()}
    cities = {c.city_code: uuid4() for c in contracts}
    plan = demo_corpus.confirmations(contracts, waiting, numbers, cities)
    assert len(plan) == len(contracts)
    position = {contract_id: i for i, (contract_id, *_) in enumerate(plan)}
    for contract, (contract_id, city_id, number, renews) in zip(contracts, plan, strict=True):
        assert contract_id == waiting[numbers[contract.key]]
        assert city_id == cities[contract.city_code]
        assert number == contract.contract_number
        if contract.previous_contract_number is None:
            assert renews is None
        else:
            assert renews is not None
            assert position[renews] < position[contract_id]  # the renewed one first


def test_a_second_run_confirms_only_what_still_waits() -> None:
    contracts = build_set(4, 19)
    numbers = {c.key: f"DOC-{i:016d}" for i, c in enumerate(contracts)}
    cities = {c.city_code: uuid4() for c in contracts}
    assert demo_corpus.confirmations(contracts, {}, numbers, cities) == []
