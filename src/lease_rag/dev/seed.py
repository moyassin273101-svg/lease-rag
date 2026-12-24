"""Development seed: ``python -m lease_rag.dev.seed``.

Refuses to run unless ``LEASE_ENVIRONMENT=development``. It writes the synthetic data set of
``lease_rag.dev.data`` and can be repeated (fixed IDs, ``ON CONFLICT DO NOTHING``).

How it writes. Every application table has RLS forced and the owner role has no policy, so
even the owner cannot insert. The seed therefore connects as ``lease_migrator``, and inside
ONE transaction, as ``lease_db_owner``, lifts ``FORCE`` on the tables it fills, inserts, and
sets ``FORCE`` again. The change is transactional: other sessions never see a table without
``FORCE``, and a failure rolls everything back. Production data never enters this way; the
first production administrator is created by the bootstrap tool (``infrastructure.bootstrap``).
Roles come from migration 0013; the seed only grants them.
"""

import asyncio
import datetime
import hashlib
import logging
import struct
import sys
import zlib
from typing import Any, Final
from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict

from lease_rag.config import Environment
from lease_rag.dev.data import (
    CITIES,
    CONTRACTS,
    ROLE_IDS,
    UNASSIGNED_CITY_ID,
    USERS,
    DevContract,
    dev_id,
)
from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC
from lease_rag.infrastructure.pg import MigratorSettings, connect
from lease_rag.log import configure_logging
from lease_rag.search.text import index_text

logger = logging.getLogger(__name__)

# Constant statements: table names are not built from any input.
_LIFT_FORCE: Final = (
    "ALTER TABLE app.users NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.user_roles NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.cities NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.user_cities NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contracts NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contract_pages NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.page_images NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.city_suggestions NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contract_documents NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.ingestion_jobs NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.extraction_runs NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contract_fields NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE app.contract_chunks NO FORCE ROW LEVEL SECURITY",
)
_SET_FORCE: Final = tuple(statement.replace(" NO FORCE ", " FORCE ") for statement in _LIFT_FORCE)


class _SeedGuard(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LEASE_", extra="ignore", frozen=True)

    environment: Environment = "production"


async def _seed_cities(connection: Any) -> dict[str, UUID]:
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
                ROLE_IDS[role_name],
            )
        for city_code in user.cities:
            await connection.execute(
                "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                user_id,
                city_ids[city_code],
            )


_ARCHIVED_AT: Final = datetime.datetime(2025, 1, 15, 9, 0, tzinfo=datetime.UTC)
_MODIFIED_AT: Final = datetime.datetime(2024, 12, 1, 8, 0, tzinfo=datetime.UTC)
_ARCHIVED_BY: Final = "admin"


def _synthetic_sha256(contract: DevContract) -> bytes:
    """Stands in for the SHA-256 of a PDF: the digest of a synthetic string, unique per contract."""
    return hashlib.sha256(f"synthetic:{contract.number}:v1".encode()).digest()


async def _seed_contract_row(
    connection: Any, contract: DevContract, city_ids: dict[str, UUID]
) -> UUID:
    contract_id = dev_id("contract", contract.number)
    city_id = UNASSIGNED_CITY_ID if contract.city is None else city_ids[contract.city]
    await connection.execute(
        "INSERT INTO app.contracts (id, contract_number, city_id, status, renews_contract_id, "
        "effective_from, effective_to, archived, archived_at, archived_by, number_confirmed_at) "
        # A seeded contract with a city stands for one whose number a person confirmed.
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, CASE WHEN $11 THEN now() END) "
        "ON CONFLICT DO NOTHING",
        contract_id,
        contract.number,
        city_id,
        contract.status,
        None if contract.renews is None else dev_id("contract", contract.renews),
        datetime.date.fromisoformat(contract.effective_from),
        datetime.date.fromisoformat(contract.effective_to),
        contract.archived,
        _ARCHIVED_AT if contract.archived else None,
        dev_id("user", _ARCHIVED_BY) if contract.archived else None,
        contract.city is not None,
    )
    return contract_id


def _placeholder_page() -> bytes:
    """An empty light-gray page (A4 at 75 dpi) in the format A1 writes. The seeded documents
    have no PDF, so there is no page to render: the picture says nothing, and the seeded
    contracts can still be confirmed in development (migration 0035 asks for an image of
    every page). Never a substitute for a rendered page outside this seed."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    width, height = 620, 877
    rows = (b"\x00" + b"\xeb" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


_PLACEHOLDER_PAGE: Final = _placeholder_page()


async def _seed_document_and_pages(connection: Any, contract: DevContract) -> UUID:
    """Document version 1 and its pages. Provenance values are synthetic."""
    contract_id = dev_id("contract", contract.number)
    document_id = dev_id("document", f"{contract.number}:1")
    # Derived rows take the contract's CURRENT city and archived flag, so a repeated seed stays
    # consistent after a contract was assigned, moved, or archived.
    await connection.execute(
        "INSERT INTO app.contract_documents (id, contract_id, city_id, archived, version, "
        "source_item_id, source_etag, source_path, source_modified_at, source_modified_by, "
        "content_sha256, page_count) "
        "SELECT $1, c.id, c.city_id, c.archived, 1, $3, 'dev-etag-1', $4, $5, "
        "'uploader@dev.invalid', $6, $7 FROM app.contracts c WHERE c.id = $2 "
        "ON CONFLICT DO NOTHING",
        document_id,
        contract_id,
        f"dev-item-{contract.number}",
        f"/dev/synthetic/{contract.number}.pdf",
        _MODIFIED_AT,
        _synthetic_sha256(contract),
        contract.pages,
    )
    for page_number in range(1, contract.pages + 1):
        is_ocr = page_number in contract.ocr_pages
        await connection.execute(
            "INSERT INTO app.contract_pages (id, contract_id, city_id, archived, document_id, "
            "page_number, text_source, ocr_confidence) "
            "SELECT $1, c.id, c.city_id, c.archived, $3, $4, $5, $6 "
            "FROM app.contracts c WHERE c.id = $2 ON CONFLICT DO NOTHING",
            dev_id("page", f"{contract.number}:{page_number}"),
            contract_id,
            document_id,
            page_number,
            "ocr" if is_ocr else "text_layer_repaired",
            0.9 if is_ocr else None,
        )
        await connection.execute(
            "INSERT INTO app.page_images (contract_id, city_id, archived, document_id, "
            "page_number, sha256, byte_size, width, height, image) "
            "SELECT c.id, c.city_id, c.archived, $2, $3, $4, $5, 620, 877, $6 "
            "FROM app.contracts c WHERE c.id = $1 ON CONFLICT DO NOTHING",
            contract_id,
            document_id,
            page_number,
            hashlib.sha256(_PLACEHOLDER_PAGE).digest(),
            len(_PLACEHOLDER_PAGE),
            _PLACEHOLDER_PAGE,
        )
    return document_id


async def _seed_extraction(connection: Any, contract: DevContract, document_id: UUID) -> None:
    """One finished sync job (submitted by the service principal), one run, one field, one chunk
    (two for a contract with a known search phrase)."""
    contract_id = dev_id("contract", contract.number)
    job_id = dev_id("job", f"{contract.number}:1")
    run_id = dev_id("run", f"{contract.number}:1")
    await connection.execute(
        "INSERT INTO app.ingestion_jobs (id, contract_id, city_id, archived, document_id, "
        "content_sha256, kind, status, attempts, submitted_by) "
        "SELECT $1, c.id, c.city_id, c.archived, $3, $4, 'sync', 'succeeded', 1, $5 "
        "FROM app.contracts c WHERE c.id = $2 ON CONFLICT DO NOTHING",
        job_id,
        contract_id,
        document_id,
        _synthetic_sha256(contract),
        SERVICE_FOLDER_SYNC,
    )
    await connection.execute(
        "INSERT INTO app.extraction_runs (id, contract_id, city_id, archived, job_id, document_id, "
        "stage, status, started_at, finished_at) "
        "SELECT $1, c.id, c.city_id, c.archived, $3, $4, 'stage_a', 'succeeded', $5, $5 "
        "FROM app.contracts c WHERE c.id = $2 ON CONFLICT DO NOTHING",
        run_id,
        contract_id,
        job_id,
        document_id,
        _MODIFIED_AT,
    )
    first_page_source = "ocr" if 1 in contract.ocr_pages else "text_layer_repaired"
    await connection.execute(
        "INSERT INTO app.contract_fields (id, contract_id, city_id, archived, document_id, "
        "extraction_run_id, field_name, value_text, page_number, char_start, char_end, "
        "confidence, source) "
        "SELECT $1, c.id, c.city_id, c.archived, $3, $4, 'contract_number', $5, 1, 0, $6, "
        "0.950, $7 FROM app.contracts c WHERE c.id = $2 ON CONFLICT DO NOTHING",
        dev_id("field", f"{contract.number}:contract_number"),
        contract_id,
        document_id,
        run_id,
        contract.number,
        len(contract.number),
        first_page_source,
    )
    chunk_text = f"Synthetic chunk of {contract.number} (dev)."
    await connection.execute(
        "INSERT INTO app.contract_chunks (id, contract_id, city_id, archived, document_id, "
        "extraction_run_id, chunk_index, text, page_from, page_to, char_start, char_end, "
        "search_text) "
        "SELECT $1, c.id, c.city_id, c.archived, $3, $4, 0, $5, 1, $6, 0, $7, $8 "
        "FROM app.contracts c WHERE c.id = $2 "
        "ON CONFLICT (id) DO UPDATE SET search_text = EXCLUDED.search_text",
        dev_id("chunk", f"{contract.number}:0"),
        contract_id,
        document_id,
        run_id,
        chunk_text,
        contract.pages,
        len(chunk_text),
        index_text(chunk_text),
    )
    if contract.phrase is not None:
        await connection.execute(
            "INSERT INTO app.contract_chunks (id, contract_id, city_id, archived, document_id, "
            "extraction_run_id, chunk_index, text, page_from, page_to, char_start, char_end, "
            "search_text) "
            "SELECT $1, c.id, c.city_id, c.archived, $3, $4, 1, $5, 2, 2, 0, $6, $7 "
            "FROM app.contracts c WHERE c.id = $2 "
            "ON CONFLICT (id) DO UPDATE SET search_text = EXCLUDED.search_text",
            dev_id("chunk", f"{contract.number}:1"),
            contract_id,
            document_id,
            run_id,
            contract.phrase,
            len(contract.phrase),
            index_text(contract.phrase),
        )
    # The seeded version is the contract's current one, with this run (phase5b-plan.md 3) —
    # unless something was loaded since: a repeated seed takes nothing back from a later run or
    # a later version.
    await connection.execute(
        "UPDATE app.contract_documents SET current_run_id = $2 "
        "WHERE id = $1 AND current_run_id IS NULL",
        document_id,
        run_id,
    )
    await connection.execute(
        "UPDATE app.contract_documents d SET is_current = true "
        "WHERE d.id = $1 AND NOT d.is_current AND d.current_run_id IS NOT NULL AND NOT EXISTS "
        "  (SELECT 1 FROM app.contract_documents o "
        "   WHERE o.contract_id = d.contract_id AND o.is_current)",
        document_id,
    )


async def _seed_contracts(connection: Any, city_ids: dict[str, UUID]) -> None:
    for contract in CONTRACTS:
        contract_id = await _seed_contract_row(connection, contract, city_ids)
        document_id = await _seed_document_and_pages(connection, contract)
        await _seed_extraction(connection, contract, document_id)
        if contract.suggested_city is not None:
            await connection.execute(
                "INSERT INTO app.city_suggestions (id, contract_id, city_id, archived, "
                "suggested_city_id, method, source, confidence) "
                "SELECT $1, c.id, c.city_id, c.archived, $3, 'label_anchor', "
                "'text_layer_repaired', 0.8 FROM app.contracts c WHERE c.id = $2 "
                "ON CONFLICT DO NOTHING",
                dev_id("suggestion", contract.number),
                contract_id,
                city_ids[contract.suggested_city],
            )


async def seed(connection: Any) -> None:
    async with connection.transaction():
        await connection.execute("SET LOCAL ROLE lease_db_owner")
        for statement in _LIFT_FORCE:
            await connection.execute(statement)
        city_ids = await _seed_cities(connection)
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
