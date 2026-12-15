"""First administrator and contract:read_all: ``python -m lease_rag.infrastructure.bootstrap``.

    administrator   --email ADDRESS --display-name NAME
    grant-read-all  --email ADDRESS
    revoke-read-all --email ADDRESS

Connects as ``lease_bootstrap`` (``LEASE_DB_BOOTSTRAP_PASSWORD``, set only in the operator's
shell), whose only privilege is to execute the three ``authz.bootstrap_*`` functions
(migration 0017). ``administrator`` succeeds only while no active administrator exists;
``grant-read-all`` only for the administrator (OPEN-16). Every call is audited by the database.

Prints and logs the result code only, never the address or the name. Exit code 0 for ``ok``,
1 for any refusal, 2 for a usage error.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence

from lease_rag.infrastructure.pg import BootstrapSettings, connect
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)

_STATEMENTS = {
    "administrator": "SELECT authz.bootstrap_administrator($1, $2)",
    "grant-read-all": "SELECT authz.bootstrap_grant_read_all($1)",
    "revoke-read-all": "SELECT authz.bootstrap_revoke_read_all($1)",
}


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m lease_rag.infrastructure.bootstrap",
        description="Create the first administrator, or grant/revoke contract:read_all.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    administrator = commands.add_parser("administrator", help="create or activate the first one")
    administrator.add_argument("--email", required=True)
    administrator.add_argument("--display-name", required=True)
    for name in ("grant-read-all", "revoke-read-all"):
        commands.add_parser(
            name, help=f"{name.replace('-', ' ')} (administrator only)"
        ).add_argument("--email", required=True)
    return parser.parse_args(argv)


async def run(settings: BootstrapSettings, arguments: argparse.Namespace) -> str:
    """The function's result code ('ok', 'rejected:…')."""
    values: tuple[str, ...] = (arguments.email,)
    if arguments.command == "administrator":
        values = (arguments.email, arguments.display_name)
    connection = await connect(
        settings,
        user=settings.db_bootstrap_user,
        password=settings.db_bootstrap_password,
        application_name="lease-bootstrap",
    )
    try:
        async with connection.transaction():
            result = await connection.fetchval(_STATEMENTS[arguments.command], *values)
    finally:
        await connection.close()
    return str(result)


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging("INFO")
    arguments = parse_arguments(sys.argv[1:] if argv is None else argv)
    result = asyncio.run(run(BootstrapSettings(), arguments))
    logger.info("bootstrap %s: %s", arguments.command, result)
    return 0 if result == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
