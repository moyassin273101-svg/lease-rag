"""Purge of expired system rows: ``python -m lease_rag.infrastructure.purge``.

Connects as ``lease_maint``, whose only privilege is to execute ``maint.purge_expired()``:
expired sessions, failed-login rows of completed 15-minute windows (aggregated into one audit
row per subject and window first, migration 0018), rate-limit rows older than 24 hours. The
``worker`` service runs it on a schedule (``lease_rag.infrastructure.worker``); this module runs
it once.
"""

import asyncio
import json
import logging
import sys

from lease_rag.infrastructure.pg import MaintenanceSettings, connect
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)


async def run(settings: MaintenanceSettings) -> dict[str, int]:
    connection = await connect(
        settings,
        user=settings.db_maint_user,
        password=settings.db_maint_password,
        application_name="lease-maint",
    )
    try:
        async with connection.transaction():
            result = await connection.fetchval("SELECT maint.purge_expired()")
    finally:
        await connection.close()
    return {str(name): int(count) for name, count in json.loads(result).items()}


def log_counts(counts: dict[str, int]) -> None:
    """Counts only: no identifier, no digest."""
    logger.info(
        "purge done: sessions=%d auth_failures=%d auth_failure_windows=%d rate_limit_state=%d",
        counts.get("sessions", 0),
        counts.get("auth_failures", 0),
        counts.get("auth_failure_windows", 0),
        counts.get("rate_limit_state", 0),
    )


def main() -> int:
    configure_logging("INFO")
    log_counts(asyncio.run(run(MaintenanceSettings())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
