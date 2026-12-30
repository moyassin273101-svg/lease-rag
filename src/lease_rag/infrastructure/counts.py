"""Counts for the monitoring: ``python -m lease_rag.infrastructure.counts``.

Prints one JSON object with the four numbers of ``maint.ingestion_counts()`` (migration 0039), as
``lease_maint``. Numbers only: no identifier, no name, no text. The host's monitoring script runs
it in the worker's container, which holds the maintenance credential already.
"""

import asyncio
import json
import sys

from lease_rag.infrastructure.pg import MaintenanceSettings, connect


async def run(settings: MaintenanceSettings) -> dict[str, int]:
    connection = await connect(
        settings,
        user=settings.db_maint_user,
        password=settings.db_maint_password,
        application_name="lease-counts",
    )
    try:
        counts = json.loads(await connection.fetchval("SELECT maint.ingestion_counts()"))
    finally:
        await connection.close()
    return {str(name): int(value) for name, value in counts.items()}


def main() -> int:
    try:
        print(json.dumps(asyncio.run(run(MaintenanceSettings()))))  # noqa: T201 (its output)
    except Exception as error:  # the class only: a message can carry connection details
        print(f"counts failed: {type(error).__name__}", file=sys.stderr)  # noqa: T201
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
