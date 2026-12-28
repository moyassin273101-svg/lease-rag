"""F-93: the development load generator writes contracts that search finds under RLS."""

from uuid import uuid4

import pytest
from dbsupport import ORIGIN, Owner, login
from fastapi.testclient import TestClient

from lease_rag.dev import loadgen


def generate(owner: Owner, contracts: int, chunks: int) -> int:
    total: int = owner._sql._run(loadgen.generate(owner._sql._connection, contracts, chunks, 1))
    return total


def found(client: TestClient, query: str) -> list[str]:
    """Contract numbers of the results, best first."""
    response = client.post(
        "/search", json={"query": query, "limit": 20}, headers={"Origin": ORIGIN}
    )
    assert response.status_code == 200
    return [result["contract_number"] for result in response.json()["results"]]


def test_generated_contracts_are_current_searchable_and_city_scoped(
    client: TestClient, owner: Owner
) -> None:
    assert generate(owner, 3, 4) == 12
    # A repeated run keeps what exists.
    assert generate(owner, 3, 4) == 12
    login(client, "admin")
    for index in (1, 2, 3):
        # Every generated number shares the prefix; the named contract ranks first.
        assert found(client, loadgen.number_of(index))[0] == loadgen.number_of(index)
    assert loadgen.number_of(2) in found(client, loadgen.lessee_of(2))
    detail = client.get("/contracts", params={"limit": 100}).json()["items"]
    assert {item["contract_number"] for item in detail} >= {"PERF-00001", "PERF-00002"}
    # PERF-00001 is in Jeddah (a city of user A), PERF-00002 in Makkah (not one of them).
    client.cookies.clear()
    login(client, "city_a")
    assert set(found(client, loadgen.number_of(2))) == {loadgen.number_of(1)}


def test_the_generator_refuses_a_database_with_other_contracts(owner: Owner) -> None:
    owner.run(
        ("app.contracts",),
        "INSERT INTO app.contracts (id, contract_number) VALUES ($1, 'DOC-0000000000000001')",
        uuid4(),
    )
    with pytest.raises(loadgen.NotDisposable):
        generate(owner, 1, 2)


def test_the_generator_runs_only_in_development(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "production")
    assert loadgen.main(["--contracts", "1", "--chunks", "2"]) == 2
    assert "refused" in capsys.readouterr().err


def test_f142_the_generator_refreshes_the_statistics_of_every_application_table(
    owner: Owner,
) -> None:
    """A table that was never analysed has ``reltuples`` -1; after a bulk load none is left
    like that, also not the tables the generator did not write (renewal links, uploads)."""
    never = (
        "SELECT count(*) FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relkind = 'r' AND c.reltuples < 0"
    )
    generate(owner, 2, 2)
    assert owner._sql._run(owner._sql._connection.fetchval(never)) == 0
