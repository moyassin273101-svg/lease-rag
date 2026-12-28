"""Fill the search text of chunks that have none, and record the current run (F-95).

    python -m lease_rag.infrastructure.backfill_search_text

A deployment step, run after the migrations with the same login (``lease_migrator``), never by
the API. Chunks written before migration 0020 have an empty ``search_text``; the normalization
lives in Python (``lease_rag.search.text``), so a SQL migration cannot fill it. For each such
chunk the text is computed as the loader does today, including the values that identify the
contract. Then documents that have no current run yet get the newest succeeded run that wrote
searchable text, and contracts that have no current version yet get the highest version that
has such a run: the rows that existed before migration 0022
(docs/design/phase5b-plan.md section 3.1).

Idempotent: a second run finds nothing to do. It never changes a chunk that has search text, a
document that has a current run, or a contract that has a current version. It works as the
owner role inside one transaction, with row level security of the four tables it touches not
forced for the owner during that transaction, as the reference-data migration 0013 does. Logs
counts only, never text.
"""

import asyncio
import logging
import sys
from typing import Any, Final

from lease_rag.infrastructure.pg import MigratorSettings, connect, refresh_statistics
from lease_rag.log import configure_logging
from lease_rag.search.text import CONTEXT_FIELDS, chunk_search_text, index_text

logger = logging.getLogger(__name__)

# The same lock as the migration runner: the two never run at the same time.
_ADVISORY_LOCK_KEY: Final = 7_203_114_001
_TABLES: Final = (
    "app.contract_chunks",
    "app.contract_fields",
    "app.contract_documents",
    "app.extraction_runs",
)
_LIFT: Final = tuple(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY" for table in _TABLES)
_FORCE: Final = tuple(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" for table in _TABLES)
_BATCH: Final = 500

_EMPTY_CHUNKS: Final = (
    "SELECT ch.id, ch.text, ch.extraction_run_id FROM app.contract_chunks ch "
    "WHERE ch.search_text = '' AND ch.id > $1 ORDER BY ch.id LIMIT $2"
)
_CONTEXT: Final = (
    "SELECT f.extraction_run_id, "
    "  string_agg(f.value_text, ' ' "
    '             ORDER BY f.field_name COLLATE "C", f.page_number, f.char_start) '
    "  AS context_values "
    "FROM app.contract_fields f "
    "WHERE f.extraction_run_id = ANY($1::uuid[]) AND f.field_name = ANY($2::text[]) "
    "GROUP BY f.extraction_run_id"
)
_FILL: Final = "UPDATE app.contract_chunks SET search_text = $2 WHERE id = $1 AND search_text = ''"
# Documents without a current run only: the newest succeeded run that wrote searchable text.
_CURRENT_RUNS: Final = (
    "UPDATE app.contract_documents d SET current_run_id = newest.extraction_run_id "
    "FROM (SELECT DISTINCT ON (ch.document_id) ch.document_id, ch.extraction_run_id "
    "      FROM app.contract_chunks ch "
    "      JOIN app.extraction_runs r ON r.id = ch.extraction_run_id AND r.status = 'succeeded' "
    "      WHERE ch.search_text <> '' "
    "      ORDER BY ch.document_id, ch.created_at DESC, ch.extraction_run_id) AS newest "
    "WHERE d.id = newest.document_id AND d.current_run_id IS NULL"
)
# Contracts without a current version only: the highest version that has a current run.
_CURRENT_VERSIONS: Final = (
    "UPDATE app.contract_documents d SET is_current = true "
    "WHERE d.current_run_id IS NOT NULL "
    "  AND NOT EXISTS (SELECT 1 FROM app.contract_documents c "
    "                  WHERE c.contract_id = d.contract_id AND c.is_current) "
    "  AND d.version = (SELECT max(o.version) FROM app.contract_documents o "
    "                   WHERE o.contract_id = d.contract_id AND o.current_run_id IS NOT NULL)"
)


def _count(status: str) -> int:
    """Rows of an ``UPDATE n`` command tag."""
    return int(status.rsplit(" ", 1)[-1])


async def backfill(connection: Any) -> tuple[int, int, int]:
    """Returns (chunks filled, documents given a current run, contracts given a current
    version)."""
    filled = 0
    async with connection.transaction():
        await connection.execute("SELECT pg_catalog.pg_advisory_xact_lock($1)", _ADVISORY_LOCK_KEY)
        await connection.execute("SET LOCAL ROLE lease_db_owner")
        for statement in _LIFT:
            await connection.execute(statement)
        after = "00000000-0000-0000-0000-000000000000"
        while True:
            rows = await connection.fetch(_EMPTY_CHUNKS, after, _BATCH)
            if not rows:
                break
            after = rows[-1]["id"]
            runs = sorted({row["extraction_run_id"] for row in rows})
            # Indexed once per run of the batch, not once per chunk.
            context = {
                row["extraction_run_id"]: index_text(row["context_values"])
                for row in await connection.fetch(_CONTEXT, runs, sorted(CONTEXT_FIELDS))
            }
            updates = [
                (
                    row["id"],
                    chunk_search_text(row["text"], context.get(row["extraction_run_id"], "")),
                )
                for row in rows
            ]
            # A chunk without a single term keeps an empty search text and is not counted.
            updates = [update for update in updates if update[1]]
            await connection.executemany(_FILL, updates)
            filled += len(updates)
        runs_set = _count(await connection.execute(_CURRENT_RUNS))
        versions_set = _count(await connection.execute(_CURRENT_VERSIONS))
        for statement in _FORCE:
            await connection.execute(statement)
    return filled, runs_set, versions_set


async def run(settings: MigratorSettings) -> tuple[int, int, int]:
    connection = await connect(
        settings,
        user=settings.db_migrator_user,
        password=settings.db_migrator_password,
        application_name="lease-backfill",
    )
    try:
        counts = await backfill(connection)
        await refresh_statistics(connection)  # F-142: after every bulk write
        return counts
    finally:
        await connection.close()


def main() -> int:
    configure_logging("INFO")
    filled, runs_set, versions_set = asyncio.run(run(MigratorSettings()))
    logger.info(
        "search text backfill: chunks filled=%d, current runs set=%d, current versions set=%d",
        filled,
        runs_set,
        versions_set,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
