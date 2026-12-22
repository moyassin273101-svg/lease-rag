"""Migration runner: plain, versioned SQL files, forward only.

Run with ``python -m lease_rag.infrastructure.migrate``. It connects as ``lease_migrator`` and
does all work under ``SET LOCAL ROLE lease_db_owner``, so every object is owned by the NOLOGIN
owner role. Rules (docs/design/phase3a-plan.md section 5):

- one transaction per file, including its bookkeeping row;
- the SHA-256 of every applied file is stored; if an applied file changed, or an applied
  version is missing from the folder, nothing runs;
- a destructive statement is refused unless the file name ends in ``.destructive.sql``.
"""

import asyncio
import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from lease_rag.infrastructure.pg import MigratorSettings, connect
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)

_FILE_NAME: Final = re.compile(r"([0-9]{4})_([a-z0-9_]+?)(\.destructive)?\.sql")
# One runner at a time. An arbitrary constant, used with a transaction-level advisory lock.
_ADVISORY_LOCK_KEY: Final = 7_203_114_001

_LINE_COMMENT: Final = re.compile(r"--[^\n]*")
_BLOCK_COMMENT: Final = re.compile(r"/\*.*?\*/", re.DOTALL)
_STRING_LITERAL: Final = re.compile(r"'(?:[^']|'')*'")
_DROP: Final = re.compile(r"\bDROP\s+\w+", re.IGNORECASE)
_TRUNCATE: Final = re.compile(r"\bTRUNCATE\b", re.IGNORECASE)
_DELETE: Final = re.compile(r"\bDELETE\s+FROM\b[^;]*", re.IGNORECASE)
_WHERE: Final = re.compile(r"\bWHERE\b", re.IGNORECASE)


class MigrationError(Exception):
    """The migration folder or the database state does not allow a run."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str
    checksum: str
    destructive_allowed: bool


def find_destructive_statements(sql: str) -> list[str]:
    """Return the kinds of destructive statements in the text: DROP, TRUNCATE, DELETE without WHERE.

    Comments and string literals are ignored; function bodies are checked like everything else.
    """
    text = _STRING_LITERAL.sub("''", _BLOCK_COMMENT.sub(" ", _LINE_COMMENT.sub(" ", sql)))
    found: list[str] = []
    if _DROP.search(text):
        found.append("DROP")
    if _TRUNCATE.search(text):
        found.append("TRUNCATE")
    if any(not _WHERE.search(match.group()) for match in _DELETE.finditer(text)):
        found.append("DELETE without WHERE")
    return found


def load_migrations(directory: Path) -> list[Migration]:
    """Read and validate the migration folder: names, gapless numbering, destructive content."""
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILE_NAME.fullmatch(path.name)
        if match is None:
            msg = f"unexpected migration file name: {path.name}"
            raise MigrationError(msg)
        # Line endings are normalized so the checksum is the same on every platform.
        sql = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        destructive_allowed = match.group(3) is not None
        destructive = find_destructive_statements(sql)
        if destructive and not destructive_allowed:
            msg = (
                f"{path.name} contains {', '.join(destructive)}; a destructive migration must be "
                "named *.destructive.sql and approved in review"
            )
            raise MigrationError(msg)
        migrations.append(
            Migration(
                version=int(match.group(1)),
                name=path.name,
                sql=sql,
                checksum=hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                destructive_allowed=destructive_allowed,
            )
        )
    versions = [migration.version for migration in migrations]
    if versions != list(range(1, len(versions) + 1)):
        msg = "migration versions must be 0001, 0002, ... without gaps or duplicates"
        raise MigrationError(msg)
    return migrations


async def _applied(connection: Any) -> dict[int, str]:
    """Version -> checksum of what the database says was applied. Call inside a transaction."""
    await connection.execute("SET LOCAL ROLE lease_db_owner")
    exists = await connection.fetchval(
        "SELECT pg_catalog.to_regclass('migrate.schema_migrations') IS NOT NULL"
    )
    if not exists:
        return {}
    rows = await connection.fetch("SELECT version, checksum FROM migrate.schema_migrations")
    return {int(row["version"]): str(row["checksum"]) for row in rows}


def check_history(migrations: list[Migration], applied: dict[int, str]) -> list[Migration]:
    """Refuse a changed or missing applied file; return the migrations still to apply."""
    by_version = {migration.version: migration for migration in migrations}
    for version, checksum in sorted(applied.items()):
        known = by_version.get(version)
        if known is None:
            msg = f"migration {version:04d} is applied in the database but missing from the folder"
            raise MigrationError(msg)
        if known.checksum != checksum:
            msg = f"{known.name} changed after it was applied; write a new migration instead"
            raise MigrationError(msg)
    pending = [migration for migration in migrations if migration.version not in applied]
    if pending and applied and pending[0].version < max(applied):
        msg = f"{pending[0].name} is older than an applied migration"
        raise MigrationError(msg)
    return pending


async def apply_migrations(connection: Any, migrations: list[Migration]) -> list[str]:
    """Apply what is pending, one transaction per file. Returns the names applied."""
    async with connection.transaction():
        pending = check_history(migrations, await _applied(connection))
    done: list[str] = []
    for migration in pending:
        async with connection.transaction():
            await connection.execute(
                "SELECT pg_catalog.pg_advisory_xact_lock($1)", _ADVISORY_LOCK_KEY
            )
            if migration.version in await _applied(connection):
                continue  # another runner applied it while this one waited for the lock
            await connection.execute(migration.sql)
            await connection.execute(
                "INSERT INTO migrate.schema_migrations (version, name, checksum) "
                "VALUES ($1, $2, $3)",
                migration.version,
                migration.name,
                migration.checksum,
            )
        logger.info("migration applied: %s", migration.name)
        done.append(migration.name)
    return done


async def run(settings: MigratorSettings, directory: Path) -> list[str]:
    migrations = load_migrations(directory)
    connection = await connect(
        settings,
        user=settings.db_migrator_user,
        password=settings.db_migrator_password,
        application_name="lease-migrate",
    )
    try:
        return await apply_migrations(connection, migrations)
    finally:
        await connection.close()


def main() -> int:
    configure_logging("INFO")
    directory = Path(os.environ.get("LEASE_MIGRATIONS_DIR", "migrations"))
    try:
        applied = asyncio.run(run(MigratorSettings(), directory))
    except MigrationError as error:
        # The message names files and versions only; it is written by this module.
        logger.error("migration refused: %s", error)
        return 1
    logger.info("migrations up to date; applied now: %d", len(applied))
    return 0


if __name__ == "__main__":
    sys.exit(main())
