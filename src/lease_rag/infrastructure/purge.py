"""Purge of expired system rows: ``python -m lease_rag.infrastructure.purge``.

Connects as ``lease_maint``, whose only privilege is to execute ``maint.purge_expired()``:
expired sessions, failed-login rows older than 15 minutes, rate-limit rows older than 24 hours.
Scheduling this job belongs to the deployment (OPEN-12).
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


def main() -> int:
    configure_logging("INFO")
    counts = asyncio.run(run(MaintenanceSettings()))
    logger.info(
        "purge done: sessions=%d auth_failures=%d rate_limit_state=%d",
        counts["sessions"],
        counts["auth_failures"],
        counts["rate_limit_state"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
