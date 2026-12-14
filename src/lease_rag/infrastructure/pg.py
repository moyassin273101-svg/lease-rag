"""Connection settings and a connect helper for the command-line jobs (migrations, seed, purge).

The API process does not use this module: it has its own pool in ``db.py`` and its settings
class has no field for any of the credentials below. Each job reads only its own credential.
"""

from typing import Any, Literal

import asyncpg
from pydantic import SecretStr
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
