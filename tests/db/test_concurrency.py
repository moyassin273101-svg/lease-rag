"""P-16 item G (F-110): races run on two connections with the harness of ``concurrency.py``.
Each test checks that the second transaction really waited for the first, then the outcome."""

import asyncio
import contextlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from concurrency import Call, begin, blocked_on_lock, connections, interleave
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
from lease_rag.ingestion import loader as loader_module
from lease_rag.ingestion.loader import Loader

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


CONFIRM_RENEWAL = "SELECT authz.confirm_renewal($1, $2, 'SYN-9009', $3)"


ADVISORY = "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('contract.link_renewal'))"
PROBE = "SELECT authz.confirm_contract($1, $2, 'SYN-9008')"


async def _confirmation_waits_on_the_advisory_lock(holder: Call, old: Any) -> tuple[Any, Any]:
    """``holder`` keeps the links' advisory lock; a confirmation with a renewal then waits.
    While it waits, a third connection asks for the pending row (``authz.confirm_contract``
    takes no advisory lock) with a short lock timeout: the row must be free, because every path
    takes the advisory lock before any row (review of #26). With the old order (row, then
    advisory lock) the waiting confirmation already holds the row and the probe times out.
    Returns the holder's answer and the confirmation's answer."""
    admin = user_id("admin")
    async with contextlib.AsyncExitStack() as stack:
        h, c, probe, observer = await connections(stack, "app", 4)
        th = await begin(h, holder.user)
        held = await h.fetchval(holder.statement, *holder.arguments)
        tc = await begin(c, admin)
        pending = asyncio.ensure_future(
            c.fetchval(CONFIRM_RENEWAL, PENDING, city_id("JEDDAH"), old)
        )
        assert await blocked_on_lock(observer, c.get_server_pid(), pending)
        tp = await begin(probe, admin)
        await probe.execute("SELECT set_config('lock_timeout', '500ms', true)")
        try:
            row_free = await probe.fetchval(PROBE, PENDING, city_id("JEDDAH")) == "ok"
        except asyncpg.exceptions.LockNotAvailableError:
            row_free = False
        await tp.rollback()
        await th.commit()
        answer = await pending
        await tc.commit()
        assert row_free, "the waiting confirmation held the contract row: old lock order"
        return held, answer


def test_a_confirmation_with_a_renewal_waits_for_the_advisory_lock_before_any_row(
    loop: asyncio.AbstractEventLoop, owner: Owner
) -> None:
    old = contract_id("SYN-0005")
    _, answer = run_on(loop)(
        _confirmation_waits_on_the_advisory_lock(Call(user_id("admin"), ADVISORY), old)
    )
    assert answer == "ok"
    assert contract(owner, "SYN-0009")["renews_contract_id"] == old


def test_a_link_and_then_a_confirmation_with_a_renewal_of_the_same_old_contract(
    loop: asyncio.AbstractEventLoop, owner: Owner
) -> None:
    """The confirmation waits for the link without holding its row, is refused, and confirms
    nothing."""
    old = contract_id("SYN-0005")
    held, answer = run_on(loop)(
        _confirmation_waits_on_the_advisory_lock(
            Call(user_id("admin"), LINK, (contract_id("SYN-0004"), old)), old
        )
    )
    assert (held, answer) == ("ok", "rejected:already_renewed")
    row = contract(owner, "SYN-0009")
    assert (row["city_id"], row["number_confirmed_at"]) == (UNASSIGNED_CITY_ID, None)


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


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


def test_two_loaders_promoting_two_versions_of_one_contract_together(
    pipeline: Pipeline, owner: Owner, loop: asyncio.AbstractEventLoop, tmp_path: Path
) -> None:
    """Version 2 loads while version 1 is re-processed, by two loaders on two connections that
    both wait at the promotion lock. Whatever the order, version 2 ends current and version 1
    is not (F-110: "two loaders finishing together")."""
    first, second = _two_versions(pipeline, tmp_path)
    assert pipeline.register_version(second, item=ITEM, replaces=first) == "new_version"
    version_1 = documents(owner)[0]["id"]
    _queue_reprocess(owner, version_1)

    contract = str(documents(owner)[0]["contract_id"])

    async def race() -> tuple[list[Any], bool]:
        async with contextlib.AsyncExitStack() as stack:
            loader_a, loader_b, holder, observer_a, observer_b = await connections(
                stack, "ingest", 5
            )

            async def no_sleep(_: float) -> None:
                await asyncio.sleep(0)

            loaders = [
                Loader(
                    connection,
                    pipeline.ingest_settings,
                    embedder=pipeline.embedder,
                    between_polls=pipeline._stage_a,
                    sleep=no_sleep,
                )
                for connection in (loader_a, loader_b)
            ]
            # The test holds this contract's promotion lock until it has seen BOTH loaders wait
            # for it: they then reach the promotion together, and the wait cannot fall between
            # two polls of the observer (review of #26).
            hold = holder.transaction()
            await hold.start()
            await holder.execute(loader_module._PROMOTION_LOCK, contract)
            tasks = [asyncio.ensure_future(loader.run_once()) for loader in loaders]
            try:
                both = asyncio.gather(*tasks)
                waits = [
                    await blocked_on_lock(observer, connection.get_server_pid(), both)
                    for observer, connection in ((observer_a, loader_a), (observer_b, loader_b))
                ]
                await hold.commit()
                outcomes = await asyncio.wait_for(both, timeout=120)
                return list(outcomes), all(waits)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    outcomes, waited = loop.run_until_complete(race())
    assert waited
    assert sorted(outcomes) == ["succeeded", "succeeded"]
    current = [(v, is_current) for v, is_current, _, _ in _versions(owner)]
    assert current == [(1, False), (2, True)]


def test_two_uploads_at_the_same_moment_cannot_both_take_the_last_free_place(
    loop: asyncio.AbstractEventLoop, owner: Owner
) -> None:
    """Review of #88: 29 unfinished uploads, the limit is 30. Each of two submissions would
    pass alone; with the limits lock the second waits, counts again and is refused."""
    from test_uploads import RIYADH, SUBMIT, UPLOADS, _rows, content, make_uploader

    for username in ("city_a", "city_b"):
        make_uploader(owner, username)
    owner.run(
        ("app.user_cities",),
        "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
        user_id("city_b"),
        RIYADH,
    )
    _rows(owner, "admin", 29)

    def call(username: str) -> Call:
        arguments = (uuid4(), "new", RIYADH, None, content(username), 1000, None)
        return Call(user_id(username), SUBMIT, arguments)

    result = interleave(run_on(loop), call("city_a"), call("city_b"))
    assert result.second_waited
    assert (result.first, result.second) == ("ok", "rejected:upload_limit")
    (count,) = owner.run(UPLOADS, "SELECT count(*) AS n FROM app.uploads WHERE status = 'received'")
    assert count["n"] == 30
