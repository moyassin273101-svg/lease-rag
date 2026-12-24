"""Import users from the employee sheet: ``python -m lease_rag.infrastructure.user_import``.

    import-users FILE.csv --as LOGIN_NAME --password-file PATH [--reset-password]
    import-users FILE.csv --as LOGIN_NAME --dry-run

Connects as ``lease_app`` (``LEASE_DB_APP_PASSWORD``) and acts as the administrator whose login
name is given: the database checks that person's ``user:manage`` and ``user:manage_cities``
(``authz.import_users``, migration 0032) and records them as the importer. Every row is
validated before anything changes; one bad row and nothing is applied. Existing users are
updated (name, role, cities); a password is set only for a new user, or for every row with
``--reset-password``.

Temporary passwords are written ONLY to ``--password-file``: a new file (it refuses to
overwrite), mode 600, outside any git repository. The file is created before the database is
touched, written after the database committed, and removed again when nothing was applied. They
never go to standard output, the log, the audit log or the database in plain text. The output
and the log hold counts and row numbers only, never a name or an employee number.
``--dry-run`` validates and rolls back; it needs no password file. Exit code 0 when applied
(or valid in a dry run), 1 for a refusal, 2 for usage.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
from pydantic import SecretStr, ValidationError
from pydantic_settings import SettingsConfigDict

from lease_rag.infrastructure.pg import DatabaseTarget, connect, principal_transaction
from lease_rag.log import configure_logging
from lease_rag.services.passwords import hash_password, temporary_password
from lease_rag.services.user_import import Employee, parse

logger = logging.getLogger(__name__)


class ImportSettings(DatabaseTarget):
    """The runtime role, as the API uses it; no other credential."""

    # A validation error (a missing LEASE_DB_HOST, say) never shows the values that were read:
    # the password of the runtime role is one of them.
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    db_app_user: str = "lease_app"
    db_app_password: SecretStr


@dataclass(frozen=True)
class Outcome:
    result: str
    row: int | None = None
    created: int = 0
    updated: int = 0
    passwords: dict[str, str] | None = None  # employee number -> temporary password; never logged


class _RollBack(Exception):
    """Ends the transaction without a commit (a refusal or a dry run)."""


class PasswordFileRefused(Exception):
    """The password file cannot be used; nothing was changed."""


class PasswordsNotWritten(Exception):
    """Writing the password file failed inside the import's transaction, which is rolled back."""


def inside_git_repository(path: Path) -> bool:
    """True when the path (resolved) lies in a git working tree."""
    return any((folder / ".git").exists() for folder in path.resolve().parents)


def open_password_file(path: Path) -> int:
    """A new file, mode 600, outside any git repository; refuses to overwrite. The descriptor."""
    if inside_git_repository(path):
        msg = "the password file must be outside any git repository"
        raise PasswordFileRefused(msg)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as error:
        msg = "the password file exists; choose a new file (it is never overwritten)"
        raise PasswordFileRefused(msg) from error
    except OSError as error:
        msg = f"the password file cannot be created ({error.strerror})"
        raise PasswordFileRefused(msg) from error
    os.fchmod(descriptor, 0o600)  # whatever the umask
    return descriptor


def write_passwords(descriptor: int, passwords: dict[str, str]) -> None:
    lines = ["employee_number,temporary_password"]
    lines += [f"{number},{password}" for number, password in sorted(passwords.items())]
    data = memoryview(("\n".join(lines) + "\n").encode())
    while data:
        # os.write may write less than it was given, without an error.
        written = os.write(descriptor, data)
        if written <= 0:
            msg = "the password file could not be written"
            raise OSError(msg)
        data = data[written:]
    os.fsync(descriptor)


def rows_for_database(
    employees: Sequence[Employee], hashes: dict[str, str]
) -> list[dict[str, Any]]:
    return [
        {
            "employee_number": e.employee_number,
            "name": e.name,
            "role": e.role,
            "all_cities": e.all_cities,
            "cities": list(e.cities),
            "hash": hashes[e.employee_number],
        }
        for e in employees
    ]


async def run(
    settings: ImportSettings,
    employees: Sequence[Employee],
    actor_login: str,
    *,
    reset_password: bool,
    dry_run: bool,
    store_passwords: Callable[[dict[str, str]], None] | None = None,
) -> Outcome:
    """Apply the rows in one transaction (rolled back for a dry run). ``store_passwords``
    receives the temporary passwords that were set, inside the transaction and before its
    commit: when it fails, nothing is committed, so no password exists only in the database."""
    temporary = {e.employee_number: temporary_password() for e in employees}
    hashes = {number: hash_password(password) for number, password in temporary.items()}
    connection = await connect(
        settings,
        user=settings.db_app_user,
        password=settings.db_app_password,
        application_name="lease-user-import",
    )
    try:
        # Pre-login lookup (no user context): the administrator's id, from an active person's
        # password login only.
        actor = await connection.fetchval(
            "SELECT user_id FROM authz.password_credentials($1)", actor_login.strip().lower()
        )
        if actor is None:
            return Outcome("rejected:unknown_actor")
        try:
            async with principal_transaction(connection, actor):
                raw = await connection.fetchval(
                    "SELECT authz.import_users($1::jsonb, $2)",
                    json.dumps(rows_for_database(employees, hashes)),
                    reset_password,
                )
                answer = json.loads(raw) if isinstance(raw, str) else raw
                # A refusal changed nothing but wrote its audit row: that row is committed, as
                # for every authz function. Only a dry run is rolled back.
                if dry_run:
                    raise _RollBack
                if answer["result"] == "ok" and store_passwords is not None:
                    store_passwords({n: temporary[n] for n in answer["passwords"]})
        except _RollBack:
            pass
    finally:
        try:
            await connection.close()
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError):
            # The transaction has already ended; a failed close must not hide its result.
            logger.warning("user import: the database connection did not close cleanly")
    if answer["result"] != "ok":
        return Outcome(answer["result"], row=answer.get("row"))
    return Outcome(
        "ok",
        created=answer["created"],
        updated=answer["updated"],
        passwords={n: temporary[n] for n in answer["passwords"]},
    )


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m lease_rag.infrastructure.user_import",
        description="Create or update users from the employee sheet (CSV UTF-8).",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("import-users", help="import the employee sheet")
    command.add_argument("file", type=Path)
    command.add_argument("--as", dest="actor", required=True, help="the administrator's login")
    command.add_argument("--password-file", type=Path, help="a NEW file outside the repository")
    command.add_argument("--reset-password", action="store_true")
    command.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args(argv)
    if arguments.dry_run and arguments.password_file is not None:
        parser.error("--dry-run sets no password; leave out --password-file")
    if not arguments.dry_run and arguments.password_file is None:
        parser.error("--password-file is required (temporary passwords go only there)")
    return arguments


def main(argv: Sequence[str] | None = None, settings: ImportSettings | None = None) -> int:
    configure_logging("INFO")
    arguments = parse_arguments(sys.argv[1:] if argv is None else argv)
    try:
        content = arguments.file.read_bytes()
    except OSError as unreadable:
        sys.stderr.write(f"the employee file cannot be read ({unreadable.strerror})\n")
        return 2
    employees, errors = parse(content)
    if errors:
        for error in errors:
            sys.stdout.write(f"{error}\n")
        sys.stdout.write(f"refused: {len(errors)} row error(s); nothing was applied\n")
        logger.info("user import refused: %d row errors", len(errors))
        return 1
    descriptor: int | None = None
    if not arguments.dry_run:
        try:
            descriptor = open_password_file(arguments.password_file)
        except PasswordFileRefused as refusal:
            sys.stderr.write(f"{refusal}; nothing was applied\n")
            return 2
    applied = False
    stored = False

    def store(passwords: dict[str, str]) -> None:
        nonlocal stored
        if descriptor is not None and passwords:
            try:
                write_passwords(descriptor, passwords)
            except OSError as failure:
                raise PasswordsNotWritten(failure.strerror or "write failed") from failure
            stored = True

    try:
        try:
            target = settings or ImportSettings()
        except ValidationError as invalid:
            # Names of the settings only: no value is printed (hide_input_in_errors).
            names = sorted({str(error["loc"][0]) for error in invalid.errors() if error["loc"]})
            sys.stderr.write(f"database settings are missing or invalid: {', '.join(names)}\n")
            return 2
        try:
            outcome = asyncio.run(
                run(
                    target,
                    employees,
                    arguments.actor,
                    reset_password=arguments.reset_password,
                    dry_run=arguments.dry_run,
                    store_passwords=store,
                )
            )
        except PasswordsNotWritten as failure:
            # The transaction was not committed: no password exists only in the database.
            sys.stderr.write(
                f"the password file could not be written ({failure}); nothing was applied\n"
            )
            logger.info("user import refused: password file not written")
            return 2
        if outcome.result != "ok":
            # The database counts the rows it was given; the file row is the employee's.
            where = (
                f" at row {employees[outcome.row - 1].row}"
                if outcome.row is not None and 1 <= outcome.row <= len(employees)
                else ""
            )
            sys.stdout.write(f"refused: {outcome.result}{where}; nothing was applied\n")
            logger.info("user import refused: %s", outcome.result)
            return 1
        applied = not arguments.dry_run
        verb = "valid (dry run, nothing applied)" if arguments.dry_run else "applied"
        count = len(outcome.passwords or {})
        sys.stdout.write(
            f"{verb}: {outcome.created} created, {outcome.updated} updated, "
            f"{count} temporary password(s)"
            + ("" if arguments.dry_run else " written to the password file")
            + "\n"
        )
        logger.info(
            "user import %s: created %d, updated %d, passwords %d",
            "dry run" if arguments.dry_run else "applied",
            outcome.created,
            outcome.updated,
            count,
        )
    finally:
        if descriptor is not None:
            os.close(descriptor)
            if not applied and not stored:
                # Nothing was applied: the new, empty password file is removed again.
                arguments.password_file.unlink(missing_ok=True)
            elif not applied:
                # The passwords were written and the transaction then ended in an error (a lost
                # connection, an interrupt): whether it committed is not known. The file is the
                # only copy of the passwords if it did, so it stays.
                sys.stderr.write(
                    "the result of the import is unknown; the password file was kept: check "
                    "the users, then delete the file or run again with --reset-password\n"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
