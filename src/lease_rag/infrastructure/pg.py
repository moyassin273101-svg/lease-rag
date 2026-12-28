"""Connection settings and a connect helper for the command-line jobs.

Migrations, seed, purge, the maintenance worker, the bootstrap tool, the ingestion loader, and
the development registration tool.

The API process does not use this module: it has its own pool in ``db.py`` and its settings
class has no field for any of the credentials below. Each job reads only its own credential.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import asyncpg
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

SslMode = Literal["disable", "require", "verify-full"]


class DatabaseTarget(BaseSettings):
    """Where the database is. Environment variables with the ``LEASE_`` prefix only."""

    model_config = SettingsConfigDict(env_prefix="LEASE_", extra="ignore", frozen=True)

    db_host: str
    db_port: int = 5432
    db_name: str = "lease_rag"
    # TLS with full verification unless a development environment says otherwise.
    db_sslmode: SslMode = "verify-full"


class MigratorSettings(DatabaseTarget):
    """Credentials of the migration runner. Never present in the API process."""

    db_migrator_user: str = "lease_migrator"
    db_migrator_password: SecretStr


class MaintenanceSettings(DatabaseTarget):
    """Credentials of the maintenance (purge) job."""

    db_maint_user: str = "lease_maint"
    db_maint_password: SecretStr


class WorkerSettings(MaintenanceSettings):
    """The maintenance worker: the purge credentials and its interval."""

    purge_interval_seconds: int = Field(default=300, ge=60, le=3600)


class BootstrapSettings(DatabaseTarget):
    """Credentials of the first-administrator tool. Set only in the operator's shell."""

    db_bootstrap_user: str = "lease_bootstrap"
    db_bootstrap_password: SecretStr


class IngestSettings(DatabaseTarget):
    """The Stage B loader (``lease_ingest``). The Stage A sandboxes get none of this."""

    db_ingest_user: str = "lease_ingest"
    db_ingest_password: SecretStr
    scratch_dir: Path = Path("/scratch")
    store_dir: Path = Path("/store")
    ingest_worker: str = Field(default="loader-1", pattern=r"^[A-Za-z0-9._:-]{1,64}$")
    ingest_lease_seconds: int = Field(default=300, ge=30, le=3600)
    ingest_stage_a_timeout_seconds: int = Field(default=1800, ge=10, le=7200)
    ingest_poll_seconds: float = Field(default=2.0, ge=0.05, le=60)
    # The loader logs a warning while the stored page images take more than this (OPEN-30:
    # 15 GB; the question of where the bytes live goes back to the Architect at 20 GB).
    ingest_page_image_alert_bytes: int = Field(default=15 * 1024**3, ge=1)


class FetchSettings(DatabaseTarget):
    """The development registration tool (``lease_fetch``): EXECUTE on enqueue_document only."""

    db_fetch_user: str = "lease_fetch"
    db_fetch_password: SecretStr
    store_dir: Path = Path("/store")


async def connect(
    target: DatabaseTarget, *, user: str, password: SecretStr, application_name: str
) -> Any:
    """Open one connection. The caller closes it."""
    return await asyncpg.connect(
        host=target.db_host,
        port=target.db_port,
        database=target.db_name,
        user=user,
        password=password.get_secret_value(),
        ssl=target.db_sslmode,
        timeout=10,
        server_settings={"application_name": application_name},
    )


async def refresh_statistics(connection: Any) -> None:
    """``ANALYZE`` of every table the owner role owns, after a bulk load, a backfill or a
    restore (F-142). Without it the planner works from the statistics of the empty tables until
    autovacuum catches up, and a list query can run into the statement timeout meanwhile. The
    connection is one that may ``SET ROLE lease_db_owner`` (the migration login)."""
    async with connection.transaction():
        await connection.execute("SET LOCAL ROLE lease_db_owner")
        await connection.execute("ANALYZE")


@asynccontextmanager
async def principal_transaction(connection: Any, principal: UUID) -> AsyncIterator[None]:
    """One transaction of a command-line job acting as a service principal.

    Sets the transaction-local user context first, as ``Database.user_transaction`` does for the
    API (CLAUDE.md rule 7: ``set_config(..., true)``, never a session-level ``SET``).
    """
    async with connection.transaction():
        await connection.execute("SELECT set_config('app.user_id', $1, true)", str(principal))
        yield
