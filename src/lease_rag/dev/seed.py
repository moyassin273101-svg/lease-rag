"""Development seed: ``python -m lease_rag.dev.seed``.

Refuses to run unless ``LEASE_ENVIRONMENT=development``. It writes the synthetic data set of
``lease_rag.dev.data`` and can be repeated (fixed IDs, ``ON CONFLICT DO NOTHING``).

How it writes. Every application table has RLS forced and the owner role has no policy, so
even the owner cannot insert. The seed therefore connects as ``lease_migrator``, and inside
ONE transaction, as ``lease_db_owner``, lifts ``FORCE`` on the tables it fills, inserts, and
sets ``FORCE`` again. The change is transactional: other sessions never see a table without
``FORCE``, and a failure rolls everything back. Production data never enters this way; the
first production administrator needs its own reviewed procedure.
"""

import asyncio
import datetime
import logging
import sys
from typing import Any, Final
from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict

from lease_rag.config import Environment
from lease_rag.dev.data import (
    CITIES,
    CONTRACTS,
    ROLES,
    UNASSIGNED_CITY_ID,
    USERS,
    dev_id,
)
from lease_rag.infrastructure.pg import MigratorSettings, connect
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)

# Constant statements: table names are not built from any input.
_LIFT_FORCE: Final = (
    "ALTER TABLE app.users NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.roles NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.role_permissions NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.user_roles NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.cities NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.user_cities NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contracts NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contract_pages NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.city_suggestions NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.permissions NO FORCE ROW LEVEL SECURITY",
)
_SET_FORCE: Final = tuple(statement.replace(" NO FORCE ", " FORCE ") for statement in _LIFT_FORCE)


class _SeedGuard(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LEASE_", extra="ignore", frozen=True)

    environment: Environment = "production"


async def _seed_reference_data(connection: Any) -> dict[str, UUID]:
    city_ids = {city.code: dev_id("city", city.code) for city in CITIES}
    for city in CITIES:
        await connection.execute(
            "INSERT INTO app.cities (id, code, name, name_ar) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT DO NOTHING",
            city_ids[city.code],
            city.code,
            city.name,
            city.name_ar,
        )
    for role in ROLES:
        await connection.execute(
            "INSERT INTO app.roles (id, name, description, is_system) VALUES ($1, $2, $3, true) "
            "ON CONFLICT DO NOTHING",
            dev_id("role", role.name),
            role.name,
            role.description,
        )
        for permission in role.permissions:
            await connection.execute(
                "INSERT INTO app.role_permissions (role_id, permission_id) "
                "SELECT $1, p.id FROM app.permissions p WHERE p.code = $2 ON CONFLICT DO NOTHING",
                dev_id("role", role.name),
                permission.value,
            )
    return city_ids


async def _seed_users(connection: Any, city_ids: dict[str, UUID]) -> None:
    for user in USERS:
        user_id = dev_id("user", user.username)
        await connection.execute(
            "INSERT INTO app.users (id, external_subject, email, display_name, is_active) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING",
            user_id,
            user.external_subject,
            user.email,
            user.display_name,
            user.is_active,
        )
        for role_name in user.roles:
            await connection.execute(
                "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                user_id,
                dev_id("role", role_name),
            )
        for city_code in user.cities:
            await connection.execute(
                "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                user_id,
                city_ids[city_code],
            )


async def _seed_contracts(connection: Any, city_ids: dict[str, UUID]) -> None:
    for contract in CONTRACTS:
        contract_id = dev_id("contract", contract.number)
        city_id = UNASSIGNED_CITY_ID if contract.city is None else city_ids[contract.city]
        await connection.execute(
            "INSERT INTO app.contracts (id, contract_number, city_id, status, renews_contract_id, "
            "effective_from, effective_to) VALUES ($1, $2, $3, $4, $5, $6, $7) "
            "ON CONFLICT DO NOTHING",
            contract_id,
            contract.number,
            city_id,
            contract.status,
            None if contract.renews is None else dev_id("contract", contract.renews),
            datetime.date.fromisoformat(contract.effective_from),
            datetime.date.fromisoformat(contract.effective_to),
        )
        # Derived rows take the contract's CURRENT city, so a repeated seed stays consistent
        # after a contract was assigned or moved.
        for page_number in range(1, contract.pages + 1):
            is_ocr = page_number in contract.ocr_pages
            await connection.execute(
                "INSERT INTO app.contract_pages (id, contract_id, city_id, page_number, "
                "text_source, ocr_confidence) "
                "SELECT $1, c.id, c.city_id, $3, $4, $5 FROM app.contracts c WHERE c.id = $2 "
                "ON CONFLICT DO NOTHING",
                dev_id("page", f"{contract.number}:{page_number}"),
                contract_id,
                page_number,
                "ocr" if is_ocr else "text_layer_repaired",
                0.9 if is_ocr else None,
            )
        if contract.suggested_city is not None:
            await connection.execute(
                "INSERT INTO app.city_suggestions (id, contract_id, city_id, suggested_city_id, "
                "method, source, confidence) "
                "SELECT $1, c.id, c.city_id, $3, 'label_anchor', 'text_layer_repaired', 0.8 "
                "FROM app.contracts c WHERE c.id = $2 ON CONFLICT DO NOTHING",
                dev_id("suggestion", contract.number),
                contract_id,
                city_ids[contract.suggested_city],
            )


async def seed(connection: Any) -> None:
    async with connection.transaction():
        await connection.execute("SET LOCAL ROLE lease_db_owner")
        for statement in _LIFT_FORCE:
            await connection.execute(statement)
        city_ids = await _seed_reference_data(connection)
        await _seed_users(connection, city_ids)
        await _seed_contracts(connection, city_ids)
        for statement in _SET_FORCE:
            await connection.execute(statement)


async def run(settings: MigratorSettings) -> None:
    connection = await connect(
        settings,
        user=settings.db_migrator_user,
        password=settings.db_migrator_password,
        application_name="lease-seed-dev",
    )
    try:
        await seed(connection)
    finally:
        await connection.close()


def main() -> int:
    configure_logging("INFO")
    if _SeedGuard().environment != "development":
        logger.error("the development seed runs only with LEASE_ENVIRONMENT=development")
        return 1
    asyncio.run(run(MigratorSettings()))
    logger.info(
        "development seed done: cities=%d users=%d contracts=%d",
        len(CITIES),
        len(USERS),
        len(CONTRACTS),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
