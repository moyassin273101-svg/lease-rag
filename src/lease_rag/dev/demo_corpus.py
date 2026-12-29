"""Demo corpus (P-19 C, F-132): the realistic synthetic set, ingested and given its cities.

    python -m lease_rag.dev.demo_corpus [--count 40] [--seed 19] [--scanned-every 3]

For a DEMO database only (README, "Run a demo"). It refuses to run unless
``LEASE_ENVIRONMENT=development``, and refuses a database marked as a test database
(``lease.test_database=on``): the database tests wipe data, and their fixed seed must stay what
they assert on. Every name and number is invented (CLAUDE.md rule 15).

What it does:

1. generates the set (``lease_rag.dev.synthetic``: templates, layouts, Hijri and Gregorian
   dates, amounts in words, varied terms with near expiry, linked renewals);
2. registers and ingests it with the real Stage A steps and loader, as the evaluation does
   (``lease_rag.dev.evaluation.ingest_set``: run on a database used for this, with the compose
   loader stopped; Stage A runs as local processes without the containers' isolation);
3. as the development administrator, confirms each waiting contract with its city and its
   contract number, and links each renewal to the contract it renews, through the normal
   administration path (``authz.confirm_contract`` / ``authz.confirm_renewal``: permission
   checked and audited by the database, exactly as ``POST /api/admin/pending/{id}/confirm``).

City users then see the contracts of their cities, with extracted rents and dates, so the
agentic chat can list, count and aggregate them. Nothing is sent outside the internal network.
"""

import argparse
import asyncio
import sys
from collections.abc import Mapping, Sequence
from typing import Any, Final
from uuid import UUID

from lease_rag.dev.synthetic import (
    NotDevelopment,
    SyntheticContract,
    build_set,
    require_development,
)
from lease_rag.ingestion.store_check import WrongStoreUser

DEFAULT_COUNT: Final = 40
DEFAULT_SEED: Final = 19
TEST_DATABASE_ENTRY: Final = "lease.test_database=on"
# Database-level settings of the current database (setrole 0: for every role).
_DATABASE_SETTINGS: Final = (
    "SELECT s.setconfig FROM pg_catalog.pg_db_role_setting AS s "
    "JOIN pg_catalog.pg_database AS d ON d.oid = s.setdatabase "
    "WHERE d.datname = current_database() AND s.setrole = 0"
)
# The waiting contracts among the given provisional numbers (the administrator's view).
_WAITING: Final = (
    "SELECT id, contract_number FROM app.contracts "
    "WHERE contract_number = ANY($1::text[]) AND archived_at IS NULL"
)
# The same query finds contracts an earlier run confirmed, by their final numbers.
_BY_NUMBER: Final = _WAITING


class NotConfirmed(RuntimeError):
    def __init__(self, number: str, result: str) -> None:
        super().__init__(
            f"contract {number} was not confirmed ({result}); nothing after it was confirmed: "
            "rerun to continue"
        )


class RenewedMissing(RuntimeError):
    def __init__(self, number: str, previous: str) -> None:
        super().__init__(
            f"contract {number} renews {previous}, which was not found (archived or not "
            "loaded): it is not confirmed as a standalone contract; nothing was confirmed"
        )


class TestDatabase(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "this database is marked as a test database (lease.test_database=on): the demo "
            "corpus goes to a demo database only (README, 'Run a demo')"
        )


def is_test_database(rows: Sequence[Mapping[str, Any]]) -> bool:
    return any(TEST_DATABASE_ENTRY in (row["setconfig"] or ()) for row in rows)


def check_confirmed(number: str, result: str) -> None:
    """Stop at the first refusal (another administrator changed the contract in between): the
    count reports only what was confirmed."""
    if result != "ok":
        raise NotConfirmed(number, result)


def confirmations(
    contracts: Sequence[SyntheticContract],
    waiting: Mapping[str, UUID],
    numbers: Mapping[str, str],
    city_ids: Mapping[str, UUID],
    confirmed: Mapping[str, UUID] | None = None,
) -> list[tuple[UUID, UUID, str, UUID | None]]:
    """(contract ID, city ID, contract number, ID of the renewed contract or None) in set order,
    so a renewed contract is confirmed before its renewal. Contracts not waiting any more (a
    second run) are left out; a renewed contract confirmed by an earlier run is found in
    ``confirmed`` (final contract number -> ID)."""
    done = confirmed or {}
    ids = {c.key: waiting.get(numbers[c.key]) for c in contracts}
    by_number = {c.contract_number: c.key for c in contracts}
    out = []
    for contract in contracts:
        contract_id = ids[contract.key]
        if contract_id is None:
            continue
        previous = contract.previous_contract_number
        renews = ids.get(by_number[previous]) if previous in by_number else None
        if renews is None and previous is not None:
            renews = done.get(previous)
            if renews is None:
                # Never confirm a renewal as a standalone contract.
                raise RenewedMissing(contract.contract_number, previous)
        out.append((contract_id, city_ids[contract.city_code], contract.contract_number, renews))
    return out


async def _run(count: int, seed: int, scanned_every: int, shared_store: bool) -> int:
    from lease_rag.config import Settings
    from lease_rag.dev.data import dev_id
    from lease_rag.dev.evaluation import ingest_set
    from lease_rag.infrastructure.admin_repository import confirm_contract, list_active_cities
    from lease_rag.infrastructure.db import Database

    administrator = dev_id("user", "admin")
    database = await Database.connect(Settings())
    try:
        async with database.user_transaction(administrator) as tx:
            if is_test_database(await tx.fetch(_DATABASE_SETTINGS)):
                raise TestDatabase
    finally:
        await database.close()

    contracts = build_set(count, seed)
    final = {c.key: c.contract_number for c in contracts}
    numbers, _ = await ingest_set(contracts, seed, scanned_every, shared_store, final)

    database = await Database.connect(Settings())
    confirmed = 0
    try:
        async with database.user_transaction(administrator) as tx:
            cities = {city.code: city.id for city in await list_active_cities(tx)}
            rows = await tx.fetch(_WAITING, sorted(numbers.values()))
            waiting = {row["contract_number"]: row["id"] for row in rows}
            rows = await tx.fetch(_BY_NUMBER, sorted(final.values()))
            earlier = {row["contract_number"]: row["id"] for row in rows}
        for contract_id, city_id, number, renews in confirmations(
            contracts, waiting, numbers, cities, earlier
        ):
            # One transaction each: the database checks the permission and writes the audit.
            async with database.user_transaction(administrator) as tx:
                result = await confirm_contract(tx, contract_id, city_id, number, renews)
            check_confirmed(number, result)
            confirmed += 1
    finally:
        await database.close()
    sys.stdout.write(f"confirmed with their cities: {confirmed} of {len(contracts)}\n")
    return confirmed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lease_rag.dev.demo_corpus")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--scanned-every", type=int, default=3)
    parser.add_argument(
        "--shared-store",
        action="store_true",
        help="LEASE_STORE_DIR is the store of every loader of this database",
    )
    arguments = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        require_development()
        asyncio.run(
            _run(arguments.count, arguments.seed, arguments.scanned_every, arguments.shared_store)
        )
    except (
        NotDevelopment,
        TestDatabase,
        NotConfirmed,
        RenewedMissing,
        WrongStoreUser,
    ) as error:
        sys.stderr.write(f"{error}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
