"""First administrator and contract:read_all: ``python -m lease_rag.infrastructure.bootstrap``.

    administrator   --email ADDRESS --display-name NAME
    grant-read-all  --email ADDRESS
    revoke-read-all --email ADDRESS
    set-password    --email ADDRESS --login-name NAME   (P-18: administrator only)

Connects as ``lease_bootstrap`` (``LEASE_DB_BOOTSTRAP_PASSWORD``, set only in the operator's
shell), whose only privilege is to execute the three ``authz.bootstrap_*`` functions
(migration 0017). ``administrator`` succeeds only while no active administrator exists;
``grant-read-all`` only for the administrator (OPEN-16). Every call is audited by the database.

Prints and logs the result code only, never the address or the name. ``set-password`` makes a
temporary password, hashes it here (argon2id), and writes it once to the controlling terminal
(``/dev/tty``; never standard output, a file or the log) after the database accepted it; it must
be changed at the first login. Without an interactive terminal it refuses before any change.
Exit code 0 for ``ok``, 1 for any refusal, 2 for a usage error.
"""

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Sequence

from lease_rag.infrastructure.pg import BootstrapSettings, connect
from lease_rag.log import configure_logging
from lease_rag.services.passwords import hash_password, temporary_password

logger = logging.getLogger(__name__)

_STATEMENTS = {
    "administrator": "SELECT authz.bootstrap_administrator($1, $2)",
    "grant-read-all": "SELECT authz.bootstrap_grant_read_all($1)",
    "revoke-read-all": "SELECT authz.bootstrap_revoke_read_all($1)",
    "set-password": "SELECT authz.bootstrap_set_password($1, $2, $3)",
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
    set_password = commands.add_parser(
        "set-password", help="temporary password for the administrator (P-18)"
    )
    set_password.add_argument("--email", required=True)
    set_password.add_argument("--login-name", required=True)
    for name in ("grant-read-all", "revoke-read-all"):
        commands.add_parser(
            name, help=f"{name.replace('-', ' ')} (administrator only)"
        ).add_argument("--email", required=True)
    return parser.parse_args(argv)


async def run(
    settings: BootstrapSettings, arguments: argparse.Namespace, temporary: str | None = None
) -> str:
    """The function's result code ('ok', 'rejected:…'). ``temporary`` is the password of
    ``set-password``; only its hash reaches the database."""
    values: tuple[str, ...] = (arguments.email,)
    if arguments.command == "administrator":
        values = (arguments.email, arguments.display_name)
    if arguments.command == "set-password":
        if temporary is None:
            msg = "set-password needs the temporary password"
            raise ValueError(msg)
        values = (arguments.email, arguments.login_name.strip().lower(), hash_password(temporary))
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


def _open_terminal() -> int | None:
    """The controlling terminal, write-only, when standard output is an interactive terminal;
    else None. The temporary password goes there, not to standard output."""
    if not sys.stdout.isatty():
        return None
    try:
        return os.open("/dev/tty", os.O_WRONLY | os.O_NOCTTY)
    except OSError:
        return None


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging("INFO")
    arguments = parse_arguments(sys.argv[1:] if argv is None else argv)
    terminal: int | None = None
    if arguments.command == "set-password":
        terminal = _open_terminal()
        if terminal is None:
            # The temporary password is shown once, to a person at a terminal: never to a pipe,
            # a file or a CI log. Refuse before anything changes in the database.
            sys.stderr.write(
                "set-password shows the temporary password only on an interactive terminal; "
                "run it in a terminal (docker compose run with a TTY), "
                "not with its output redirected\n"
            )
            return 2
    try:
        temporary = temporary_password() if terminal is not None else None
        result = asyncio.run(run(BootstrapSettings(), arguments, temporary))
        logger.info("bootstrap %s: %s", arguments.command, result)
        if result == "ok" and terminal is not None and temporary is not None:
            notice = f"temporary password (shown once; change it at login): {temporary}\n"
            os.write(terminal, notice.encode())
    finally:
        if terminal is not None:
            os.close(terminal)
    return 0 if result == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
