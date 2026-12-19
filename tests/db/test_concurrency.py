"""P-16 item G (F-110): races run on two connections with the harness of ``concurrency.py``.
Each test checks that the second transaction really waited for the first, then the outcome."""

import asyncio
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from concurrency import Call, blocked_on_lock, connect, interleave
from dbsupport import Owner, Sql, city_id, contract_id, user_id
from test_ingest_pipeline import (
    ITEM,
    Pipeline,
    _queue_reprocess,
    _two_versions,
    _versions,
    documents,
)

from lease_rag.dev.data import UNASSIGNED_CITY_ID
from lease_rag.ingestion.loader import Loader
from lease_rag.ports.llm import EmbeddingProvider

LINK = "SELECT authz.link_renewal($1, $2)"
PENDING = contract_id("SYN-0009")


def run_on(loop: asyncio.AbstractEventLoop) -> Any:
    return loop.run_until_complete


def contract(owner: Owner, number: str) -> dict[str, Any]:
    rows = owner.run(
        ("app.contracts",),
        "SELECT city_id, contract_number, number_confirmed_at, renews_contract_id "
        "FROM app.contracts WHERE id = $1",
        contract_id(number),
    )
    return dict(rows[0])


def test_two_renewals_of_one_old_contract_link_once(
    loop: asyncio.AbstractEventLoop, owner: Owner
) -> None:
    admin = user_id("admin")
    old = contract_id("SYN-0003")
    result = interleave(
        run_on(loop),
        Call(admin, LINK, (contract_id("SYN-0004"), old)),
        Call(admin, LINK, (contract_id("SYN-0005"), old)),
    )
    assert result.second_waited
    assert (result.first, result.second) == ("ok", "rejected:already_renewed")
    assert contract(owner, "SYN-0004")["renews_contract_id"] == old
    assert contract(owner, "SYN-0005")["renews_contract_id"] is None


def test_two_links_that_close_a_cycle_together_cannot_both_commit(
    loop: asyncio.AbstractEventLoop, owner: Owner
) -> None:
    """3 -> 4 and 4 -> 3 at once: each would pass the cycle check alone."""
    admin = user_id("admin")
    three, four = contract_id("SYN-0003"), contract_id("SYN-0004")
    result = interleave(
        run_on(loop), Call(admin, LINK, (three, four)), Call(admin, LINK, (four, three))
    )
    assert result.second_waited
    assert (result.first, result.second) == ("ok", "rejected:cycle")


def test_a_confirmation_and_an_assignment_of_one_contract(
    loop: asyncio.AbstractEventLoop, owner: Owner
) -> None:
    """The assignment waits for the confirmation's row lock, then finds the contract has a
    city: one answer is ok, and the confirmed city holds."""
    admin = user_id("admin")
    result = interleave(
        run_on(loop),
        Call(
            admin,
            "SELECT authz.confirm_contract($1, $2, 'SYN-9009')",
            (PENDING, city_id("JEDDAH")),
        ),
        Call(admin, "SELECT authz.assign_contract_city($1, $2)", (PENDING, city_id("RIYADH"))),
    )
    assert result.second_waited
    assert result.first == "ok"
    assert result.second.startswith("rejected:")
    row = contract(owner, "SYN-0009")
    assert row["city_id"] == city_id("JEDDAH")


def test_two_confirmations_of_one_contract(loop: asyncio.AbstractEventLoop, owner: Owner) -> None:
    admin = user_id("admin")
    confirm = "SELECT authz.confirm_contract($1, $2, $3)"
    result = interleave(
        run_on(loop),
        Call(admin, confirm, (PENDING, city_id("JEDDAH"), "SYN-9009")),
        Call(admin, confirm, (PENDING, city_id("RIYADH"), "SYN-9010")),
    )
    assert result.second_waited
    assert (result.first, result.second) == ("ok", "rejected:not_unassigned")
    rows = owner.run(
        ("app.contracts",),
        "SELECT city_id, contract_number FROM app.contracts WHERE id = $1",
        PENDING,
    )
    assert (rows[0]["city_id"], rows[0]["contract_number"]) == (city_id("JEDDAH"), "SYN-9009")
    assert rows[0]["city_id"] != UNASSIGNED_CITY_ID


class _Together:
    """An embedding provider that lets no loader go on before both have embedded: the two
    loads then open their transactions at the same moment."""

    def __init__(self, inner: EmbeddingProvider, barrier: asyncio.Barrier) -> None:
        self._inner = inner
        self._barrier = barrier
        self.name = inner.name
        self.dimension = inner.dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = await self._inner.embed(texts)
        await self._barrier.wait()
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return await self._inner.embed_query(text)


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


def test_two_loaders_promoting_two_versions_of_one_contract_together(
    pipeline: Pipeline, owner: Owner, loop: asyncio.AbstractEventLoop, tmp_path: Path
) -> None:
    """Version 2 loads while version 1 is re-processed, by two loaders on two connections that
    reach the promotion together. Whatever the order, version 2 ends current and version 1
    is not (F-110: "two loaders finishing together")."""
    first, second = _two_versions(pipeline, tmp_path)
    assert pipeline.register_version(second, item=ITEM, replaces=first) == "new_version"
    version_1 = documents(owner)[0]["id"]
    _queue_reprocess(owner, version_1)

    async def race() -> tuple[list[Any], bool]:
        barrier = asyncio.Barrier(2)
        connections = [await connect("ingest") for _ in range(4)]

        async def no_sleep(_: float) -> None:
            await asyncio.sleep(0)

        loaders = [
            Loader(
                connection,
                pipeline.ingest_settings,
                embedder=_Together(pipeline.embedder, barrier),
                between_polls=pipeline._stage_a,
                sleep=no_sleep,
            )
            for connection in connections[:2]
        ]
        try:
            tasks = [asyncio.ensure_future(loader.run_once()) for loader in loaders]
            pids = [connection.get_server_pid() for connection in connections[:2]]
            # One of the two waits for the other's promotion lock.
            waits = await asyncio.gather(
                *(
                    blocked_on_lock(observer, pid, asyncio.gather(*tasks))
                    for observer, pid in zip(connections[2:], pids, strict=True)
                )
            )
            return list(await asyncio.gather(*tasks)), any(waits)
        finally:
            for connection in connections:
                await connection.close()

    outcomes, waited = loop.run_until_complete(race())
    assert waited
    assert sorted(outcomes) == ["succeeded", "succeeded"]
    current = [(v, is_current) for v, is_current, _, _ in _versions(owner)]
    assert current == [(1, False), (2, True)]
