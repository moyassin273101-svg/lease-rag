"""Embed the current chunks that have no embedding yet (P-16, docs/design/phase6-plan.md 4).

    python -m lease_rag.infrastructure.backfill_embeddings

A deployment step, run after migration 0025 with the migration login, never by the API. It needs
the embedder (``LEASE_EMBEDDING_PROVIDER=local`` and the ``LEASE_EMBEDDER_*`` settings; ``fake``
in development and tests). Only chunks of a contract's current version and run are embedded;
chunks of other versions stay without vectors and are never searched.

- **Batched and resumable.** Each batch is read in one short transaction, embedded with no
  transaction open (the embedder is a network call), and written in a second short transaction.
  A stopped run leaves complete batches behind; the next run continues with what is missing.
- **Idempotent.** A chunk that has an embedding is never selected again, and the insert does
  nothing for a chunk that got one in the meantime (``ON CONFLICT DO NOTHING``). A second run
  finds nothing to do.
- **Access.** As the owner role, with row level security of the tables it reads or writes not
  forced for the owner inside each transaction (as ``backfill_search_text`` does). The migration
  runner's advisory lock is held for the whole run, so the two never overlap.
- Logs counts only, never text or vectors.
"""

import asyncio
import logging
import sys
from typing import Any, Final

from lease_rag.infrastructure.pg import MigratorSettings, connect, refresh_statistics
from lease_rag.infrastructure.vectors import vector_literal
from lease_rag.log import configure_logging
from lease_rag.ports.llm import EmbeddingProvider
from lease_rag.providers.embedding import EmbeddingSettings, build_embedder
from lease_rag.search.text import CONTEXT_FIELDS

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_KEY: Final = 7_203_114_001  # the migration runner's lock
# Locked (by ALTER TABLE) in the order the loader first writes them: documents, fields, chunks,
# embeddings. A loader that holds one of them then never waits for one this job holds, so the
# two cannot wait for each other in a circle (review of #24).
_READ_TABLES: Final = (
    "app.contract_documents",
    "app.contract_fields",
    "app.contract_chunks",
    "app.chunk_embeddings",
)
_WRITE_TABLES: Final = ("app.contract_chunks", "app.chunk_embeddings")
# Fixed statements built once from the constant table names above (no input reaches them).
_LIFT_READ: Final = tuple(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY" for t in _READ_TABLES)
_FORCE_READ: Final = tuple(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY" for t in _READ_TABLES)
_LIFT_WRITE: Final = tuple(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY" for t in _WRITE_TABLES)
_FORCE_WRITE: Final = tuple(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY" for t in _WRITE_TABLES)
BATCH: Final = 64

# Current chunks without an embedding, with the values that identify their contract (the same
# order as the loader: field name, page, position).
_MISSING: Final = (
    "SELECT ch.id, ch.text, "
    "  coalesce((SELECT string_agg(f.value_text, ' ' "
    '              ORDER BY f.field_name COLLATE "C", f.page_number, f.char_start) '
    "            FROM app.contract_fields f "
    "            WHERE f.extraction_run_id = ch.extraction_run_id "
    "              AND f.field_name = ANY($3::text[])), '') AS context "
    "FROM app.contract_chunks ch "
    "JOIN app.contract_documents d ON d.id = ch.document_id "
    "WHERE d.is_current AND d.current_run_id = ch.extraction_run_id "
    "  AND ch.id > $1 "
    "  AND NOT EXISTS (SELECT 1 FROM app.chunk_embeddings e WHERE e.chunk_id = ch.id) "
    "ORDER BY ch.id LIMIT $2"
)
_INSERT: Final = (
    "INSERT INTO app.chunk_embeddings (chunk_id, contract_id, city_id, archived, document_id, "
    "extraction_run_id, model, embedding) "
    "SELECT ch.id, ch.contract_id, ch.city_id, ch.archived, ch.document_id, "
    "ch.extraction_run_id, $3, v.embedding::ext.vector "
    "FROM unnest($1::uuid[], $2::text[]) AS v(chunk_id, embedding) "
    "JOIN app.contract_chunks ch ON ch.id = v.chunk_id "
    "ON CONFLICT (chunk_id) DO NOTHING"
)


async def _as_owner(connection: Any, lift: tuple[str, ...]) -> None:
    await connection.execute("SET LOCAL ROLE lease_db_owner")
    for statement in lift:
        await connection.execute(statement)


async def _force(connection: Any, force: tuple[str, ...]) -> None:
    for statement in force:
        await connection.execute(statement)


async def backfill(connection: Any, embedder: EmbeddingProvider, batch: int = BATCH) -> int:
    """Returns the number of embeddings written."""
    written = 0
    after = "00000000-0000-0000-0000-000000000000"
    await connection.execute("SELECT pg_catalog.pg_advisory_lock($1)", _ADVISORY_LOCK_KEY)
    try:
        while True:
            async with connection.transaction():
                await _as_owner(connection, _LIFT_READ)
                rows = await connection.fetch(_MISSING, after, batch, sorted(CONTEXT_FIELDS))
                await _force(connection, _FORCE_READ)
            if not rows:
                return written
            after = rows[-1]["id"]
            vectors = await embedder.embed([f"{row['context']}\n{row['text']}" for row in rows])
            if len(vectors) != len(rows):
                msg = "the embedder returned a different number of vectors"
                raise RuntimeError(msg)
            async with connection.transaction():
                await _as_owner(connection, _LIFT_WRITE)
                status = await connection.execute(
                    _INSERT,
                    [row["id"] for row in rows],
                    [vector_literal(vector) for vector in vectors],
                    embedder.name,
                )
                await _force(connection, _FORCE_WRITE)
            written += int(status.rsplit(" ", 1)[-1])
            logger.info("embedding backfill: batch written, total=%d", written)
    finally:
        await connection.execute("SELECT pg_catalog.pg_advisory_unlock($1)", _ADVISORY_LOCK_KEY)


async def run(settings: MigratorSettings, embedder: EmbeddingProvider) -> int:
    connection = await connect(
        settings,
        user=settings.db_migrator_user,
        password=settings.db_migrator_password,
        application_name="lease-backfill-embeddings",
    )
    try:
        written = await backfill(connection, embedder)
        await refresh_statistics(connection)  # F-142: after every bulk write
        return written
    finally:
        await connection.close()


def main() -> int:
    configure_logging("INFO")
    embedder = build_embedder(EmbeddingSettings())
    if embedder is None:
        logger.error("embedding backfill needs LEASE_EMBEDDING_PROVIDER")
        return 2
    written = asyncio.run(run(MigratorSettings(), embedder))
    logger.info("embedding backfill done: embeddings written=%d", written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
