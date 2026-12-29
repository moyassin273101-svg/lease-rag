"""The mover of uploaded files (P-23, docs/design/p23-uploads-design.md sections 2.3 and 3).

It takes each uploaded file from the quarantine, has it scanned, copies a clean one into the
store, and tells the database, which then creates the document and its one job. Its database
login (``lease_mover``) can call three functions and read no table; it learns only the ID,
hash, size and time of the uploads it has to move.

Fail closed: a file is copied into the store only after the scanner said it is clean. While the
scanner does not answer or its signatures are too old, files wait where they are.

The log has counts and codes only: no file name of a user, no hash, no signature text.
"""

import asyncio
import datetime
import errno
import hashlib
import logging
import os
import re
import shutil
import signal
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Final, Literal, Protocol, Self
from uuid import UUID

import asyncpg
from pydantic import Field, SecretStr, model_validator

from lease_rag.infrastructure.pg import DatabaseTarget, connect
from lease_rag.ingestion.store_check import check_store
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)

_GIB: Final = 1024**3
_CHUNK: Final = 1 << 16
# Design 2.3 and 3.4.
ABANDONED_AFTER: Final = datetime.timedelta(minutes=15)
GIVE_UP_AFTER: Final = datetime.timedelta(hours=24)
MAX_SIGNATURE_AGE: Final = datetime.timedelta(days=7)
SCAN_TIMEOUT_SECONDS: Final = 120.0
# Tries of one file that fail while the scanner and the store are healthy, before the upload
# is rejected.
MAX_FILE_FAILURES: Final = 3
# The forms the database accepts for what the scanner says about itself and about a match.
_SCANNER_TEXT: Final = re.compile(r"[A-Za-z0-9 .:_/-]{1,120}")
_SIGNATURE_NAME: Final = re.compile(r"[A-Za-z0-9._/-]{1,120}")
_UPLOAD_NAME: Final = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_LIMIT_PREFIX: Final = "Heuristics.Limits.Exceeded"


class MoverSettings(DatabaseTarget):
    """The mover (``lease_mover``): the quarantine, the store, the scanner."""

    environment: Literal["development", "test", "production"] = "production"
    db_mover_user: str = "lease_mover"
    db_mover_password: SecretStr
    upload_quarantine_dir: Path = Path("/quarantine")
    store_dir: Path = Path("/store")
    # "off" copies files without a scan and says so in every audit row. Development only.
    upload_scan: Literal["clamd", "off"] = "clamd"
    clamd_host: str = Field(default="clamd", pattern=r"^[A-Za-z0-9.-]{1,253}$")
    clamd_port: int = Field(default=3310, ge=1, le=65535)
    # Under this much free space on the store's file system the mover waits (design 4.2).
    upload_min_free_gb: int = Field(default=20, ge=0, le=10_000)
    mover_poll_seconds: float = Field(default=5.0, ge=0.05, le=300)

    @model_validator(mode="after")
    def _check_environment_rules(self) -> Self:
        if self.upload_scan == "off" and self.environment != "development":
            msg = "upload_scan 'off' is allowed only when environment is 'development'"
            raise ValueError(msg)
        if self.upload_min_free_gb < 20 and self.environment == "production":
            msg = "upload_min_free_gb must be at least 20 in production"
            raise ValueError(msg)
        return self


# ---------------------------------------------------------------------------- the scanner
@dataclass(frozen=True)
class ScannerStatus:
    """What the scanner says about itself: engine version and signature date, as one text for
    the audit row, and the date of its signatures."""

    text: str
    signatures: datetime.datetime


@dataclass(frozen=True)
class ScanResult:
    # clean: no signature matched. infected: one did (detail: its name). limit: a limit of the
    # scanner was passed. unavailable: no answer that can be trusted; try again later.
    verdict: Literal["clean", "infected", "limit", "unavailable"]
    detail: str | None = None


class Scanner(Protocol):
    async def status(self) -> ScannerStatus | None: ...

    async def scan(self, path: Path) -> ScanResult: ...


class ClamdScanner:
    """clamd over TCP. The bytes are sent to it (``INSTREAM``); it mounts no volume of ours.
    No client library: two commands of its protocol, a few lines."""

    def __init__(
        self, host: str, port: int, *, timeout_seconds: float = SCAN_TIMEOUT_SECONDS
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout_seconds

    async def _command(self, command: bytes, path: Path | None = None) -> str | None:
        """Send one command (and a file as a stream); the one-line answer, or None when the
        scanner did not give one in time."""
        try:
            async with asyncio.timeout(self._timeout):
                reader, writer = await asyncio.open_connection(self._host, self._port)
                try:
                    writer.write(b"z" + command + b"\0")
                    if path is not None:
                        with path.open("rb") as source:
                            while chunk := await asyncio.to_thread(source.read, _CHUNK):
                                writer.write(len(chunk).to_bytes(4, "big") + chunk)
                                await writer.drain()
                        writer.write((0).to_bytes(4, "big"))
                    await writer.drain()
                    answer = await reader.readuntil(b"\0")
                finally:
                    writer.close()
        except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            return None
        return answer[:-1].decode("ascii", errors="replace").strip()

    async def status(self) -> ScannerStatus | None:
        # "ClamAV 1.4.3/27500/Sat Dec 26 09:41:02 2026": engine, signature version, their date.
        answer = await self._command(b"VERSION")
        if answer is None:
            return None
        engine, _, rest = answer.partition("/")
        version, _, built = rest.partition("/")
        try:
            signatures = datetime.datetime.strptime(built, "%a %b %d %H:%M:%S %Y").replace(
                tzinfo=datetime.UTC
            )
        except ValueError:
            return None  # no signatures loaded, or an answer of another form
        # Engine, signature version and the date of the signatures (design 3.2: the audit row).
        text = f"{engine}/{version}/{signatures:%Y-%m-%d}"
        if not _SCANNER_TEXT.fullmatch(text):
            return None
        return ScannerStatus(text, signatures)

    async def scan(self, path: Path) -> ScanResult:
        answer = await self._command(b"INSTREAM", path)
        if answer is None:
            return ScanResult("unavailable")
        if answer == "stream: OK":
            return ScanResult("clean")
        if answer.startswith("stream: ") and answer.endswith(" FOUND"):
            name = answer.removeprefix("stream: ").removesuffix(" FOUND")
            if name.startswith(_LIMIT_PREFIX):
                return ScanResult("limit")
            # A code of the scanner, never text of the file; a name of another form is dropped.
            return ScanResult("infected", name if _SIGNATURE_NAME.fullmatch(name) else None)
        if "size limit exceeded" in answer:
            return ScanResult("limit")
        # An error, a reload in progress, an answer of another form: never "clean".
        return ScanResult("unavailable")


# ---------------------------------------------------------------------------- one pass
@dataclass
class PassReport:
    """What one pass did, as counts (the log line of the pass)."""

    stored: int = 0
    duplicate: int = 0
    malware: int = 0
    damaged: int = 0
    upload_again: int = 0
    waiting: int = 0
    # Files skipped in this pass because their own handling failed.
    failed: int = 0
    removed_files: int = 0
    reasons: set[str] = field(default_factory=set)

    def anything(self) -> bool:
        return bool(
            self.stored
            + self.duplicate
            + self.malware
            + self.damaged
            + self.upload_again
            + self.failed
            + self.removed_files
            or self.reasons
        )


# SQLSTATE classes of an error that is not about one upload (design 3.4): the login, a missing
# privilege or object (a migration that was not applied), the server's resources, an
# operator's stop or a timeout, a system error. They block the pass and count against no file.
_BLOCKING_SQLSTATE_CLASSES: Final = frozenset(
    {"25", "28", "3D", "3F", "42", "53", "54", "57", "58", "F0"}
)
# Classes that are about the values of one call: a data exception, a constraint.
_DATA_SQLSTATE_CLASSES: Final = frozenset({"22", "23"})
# The same for the quarantine: no permission, no room, no handles, no memory.
_BLOCKING_ERRNOS: Final = frozenset(
    {
        errno.EACCES,
        errno.EPERM,
        errno.EROFS,
        errno.ENOSPC,
        errno.EDQUOT,
        errno.EMFILE,
        errno.ENFILE,
        errno.ENOMEM,
    }
)
# A pass blocked for one of these keeps every file and rejects nothing, however long it lasts:
# the rejection itself needs the database, and the files are not at fault.
_HOLD: Final = frozenset({"database_error", "quarantine_error"})


def _database_error_kind(error: asyncpg.PostgresError) -> str:
    """'blocking', 'data' or 'other', from the class of the SQLSTATE (its first two
    characters). An error without a code is 'other'."""
    state = getattr(error, "sqlstate", None) or ""
    if state[:2] in _BLOCKING_SQLSTATE_CLASSES:
        return "blocking"
    if state[:2] in _DATA_SQLSTATE_CLASSES:
        return "data"
    return "other"


def _digest_of(path: Path) -> tuple[bytes, int]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as source:
        while chunk := source.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.digest(), size


class _SourceError(OSError):
    """The quarantine file could not be opened or read: a matter of this one file, not of the
    store."""


def _read_source(source: BinaryIO) -> bytes:
    try:
        return source.read(_CHUNK)
    except OSError as error:
        raise _SourceError(error.errno, "the quarantine file cannot be read") from error


def _copy_into_store(path: Path, store_dir: Path, sha256: bytes) -> bool:
    """Copy the file into the store under its hash, through a temporary name and a rename.
    False when the bytes copied are not the content the upload row names (nothing is kept
    then). A file that is already there under that name has that content: it is left.
    ``_SourceError`` when the quarantine file cannot be read; any other ``OSError`` is the
    store's."""
    target = store_dir / f"{sha256.hex()}.pdf"
    if target.exists():
        return True
    try:
        source = path.open("rb")
    except OSError as error:
        raise _SourceError(error.errno, "the quarantine file cannot be opened") from error
    with source:
        handle, name = tempfile.mkstemp(dir=store_dir, prefix=".incoming-", suffix=".tmp")
        temporary = Path(name)
        try:
            digest = hashlib.sha256()
            with os.fdopen(handle, "wb") as out:
                while chunk := _read_source(source):
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            if digest.digest() != sha256:
                return False
            temporary.replace(target)
            return True
        finally:
            temporary.unlink(missing_ok=True)


class Mover:
    """One mover on one database connection. ``now`` and ``free_bytes`` are replaceable for
    the tests."""

    def __init__(
        self,
        connection: Any,
        settings: MoverSettings,
        scanner: Scanner | None,
        *,
        now: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.UTC),
        free_bytes: Callable[[Path], int] = lambda path: shutil.disk_usage(path).free,
    ) -> None:
        if (scanner is None) != (settings.upload_scan == "off"):
            msg = "a scanner is given exactly when upload_scan is 'clamd'"
            raise ValueError(msg)
        self._connection = connection
        self._settings = settings
        self._scanner = scanner
        self._now = now
        self._free_bytes = free_bytes
        # Failed tries of an upload that is still waiting, while the services were healthy.
        self._failures: dict[UUID, int] = {}
        # Calls for one upload that the database answered in the current pass.
        self._answered = 0

    # -- the three functions the login may call, each in its own short transaction
    async def _received(self) -> list[Any]:
        async with self._connection.transaction():
            return list(
                await self._connection.fetch(
                    "SELECT id, content_sha256, byte_size, created_at "
                    "FROM ingest.received_uploads()"
                )
            )

    async def _reject(self, upload: UUID, reason: str, detail: str | None = None) -> None:
        async with self._connection.transaction():
            await self._connection.fetchval(
                "SELECT ingest.reject_upload($1, $2, $3)", upload, reason, detail
            )
        self._answered += 1

    async def _store(self, upload: UUID, scan: str, scanner: str | None) -> str:
        async with self._connection.transaction():
            code = str(
                await self._connection.fetchval(
                    "SELECT ingest.store_upload($1, $2, $3)", upload, scan, scanner
                )
            )
        self._answered += 1
        return code

    # -- the quarantine
    def _age(self, path: Path) -> datetime.timedelta:
        modified = datetime.datetime.fromtimestamp(path.stat().st_mtime, tz=datetime.UTC)
        return self._now() - modified

    def _clean(self, expected: set[str]) -> int:
        """Remove what a dead request or a failed second transaction left behind: a part file,
        and a complete file that no received upload names, each older than 15 minutes."""
        removed = 0
        for entry in self._settings.upload_quarantine_dir.iterdir():
            try:
                if entry.is_symlink() or not entry.is_file() or entry.name in expected:
                    continue
                known = entry.name.endswith(".part") or _UPLOAD_NAME.fullmatch(entry.name)
                if known and self._age(entry) > ABANDONED_AFTER:
                    entry.unlink(missing_ok=True)
                    removed += 1
            except FileNotFoundError:
                continue  # removed meanwhile (a request finished)
        return removed

    def _enough_room(self) -> bool:
        try:
            free = self._free_bytes(self._settings.store_dir)
        except OSError:
            return False
        return free >= self._settings.upload_min_free_gb * _GIB

    async def run_once(self) -> PassReport:
        """One pass over the received uploads, oldest first. One file that cannot be handled
        never stops the files after it: only a scanner that does not answer, signatures that
        are too old, a full disk or a store that cannot be written block the pass."""
        report = PassReport()
        try:
            rows = await self._received()
        except (asyncpg.PostgresConnectionError, asyncpg.InterfaceError):
            raise
        except asyncpg.PostgresError as error:
            # Not even the list can be read (a missing privilege, a migration not applied).
            logger.warning("mover: the uploads cannot be listed (%s)", type(error).__name__)
            report.reasons.add("database_error")
            return report
        quarantine = self._settings.upload_quarantine_dir
        names = {str(r["id"]) for r in rows}
        report.removed_files = await asyncio.to_thread(self._clean, names)
        # Failures are remembered only for uploads that are still waiting.
        self._failures = {k: v for k, v in self._failures.items() if str(k) in names}
        state = _PassState()
        self._answered = 0
        for row in rows:
            upload: UUID = row["id"]
            path = quarantine / str(upload)
            try:
                await self._one(row, path, report, state)
            except (ConnectionError, asyncpg.PostgresConnectionError, asyncpg.InterfaceError):
                raise  # the database is gone: not a matter of this file
            except asyncpg.PostgresError as error:
                # The class of the error only: its text may carry a path or a value.
                kind = _database_error_kind(error)
                logger.warning(
                    "mover: upload %s: database error (%s, %s)", upload, type(error).__name__, kind
                )
                if kind == "blocking":
                    state.blocked = "database_error"
                    report.waiting += 1
                elif kind == "data":
                    await self._failed(upload, path, report, "upload_again", None)
                else:
                    state.undecided.append((upload, path))
            except OSError as error:
                logger.warning("mover: upload %s failed (%s)", upload, type(error).__name__)
                if error.errno in _BLOCKING_ERRNOS:
                    state.blocked = "quarantine_error"
                    report.waiting += 1
                else:
                    await self._failed(upload, path, report, "upload_again", None)
        # A database error of no known class is this file's failure only when the database
        # answered for another file in the same pass and the pass was not blocked by the
        # database or the quarantine. When it answered for none, the fault is taken to be the
        # database's; when the pass was blocked, the error may be part of the same fault
        # (CodeRabbit #90). In both cases the file waits and nothing is counted.
        for upload, path in state.undecided:
            if self._answered and state.blocked not in _HOLD:
                await self._failed(upload, path, report, "upload_again", None)
            else:
                state.blocked = state.blocked or "database_error"
                report.waiting += 1
        if state.blocked is not None:
            report.reasons.add(state.blocked)
        return report

    async def _give_up_or_wait(
        self, upload: UUID, path: Path, waited: datetime.timedelta, report: PassReport
    ) -> None:
        """No scan, no move. After a day the user is told to upload again."""
        if waited > GIVE_UP_AFTER:
            await self._reject(upload, "upload_again")
            path.unlink(missing_ok=True)
            report.upload_again += 1
        else:
            report.waiting += 1

    async def _failed(
        self, upload: UUID, path: Path, report: PassReport, reason: str, detail: str | None
    ) -> None:
        """This file failed and the cause is not a service that is down. It is skipped for
        this pass; the third time the upload is rejected, so that it cannot stay the oldest
        waiting file and close admission (design 3.4)."""
        count = self._failures.get(upload, 0) + 1
        self._failures[upload] = count
        report.failed += 1
        if count < MAX_FILE_FAILURES:
            report.waiting += 1
            return
        try:
            await self._reject(upload, reason, detail)
            path.unlink(missing_ok=True)
        except (ConnectionError, asyncpg.PostgresConnectionError, asyncpg.InterfaceError):
            raise
        except (OSError, asyncpg.PostgresError) as error:
            # Not even the rejection works for this one: it is tried again on the next pass.
            logger.warning("mover: upload %s not rejected (%s)", upload, type(error).__name__)
            report.waiting += 1
            return
        del self._failures[upload]
        if reason == "damaged":
            report.damaged += 1
        else:
            report.upload_again += 1

    async def _scanner_ready(self, state: "_PassState") -> ScannerStatus | None:
        """The scanner's status, asked once a pass and again after a scan that failed. None
        (and the pass blocked) when it does not answer or its signatures are too old."""
        assert self._scanner is not None  # noqa: S101 - narrowing for the type checker
        if state.status is None:
            state.status = await self._scanner.status()
        if state.status is None:
            state.blocked = "scanner_unavailable"
        elif self._now() - state.status.signatures > MAX_SIGNATURE_AGE:
            state.blocked = "signatures_too_old"
        else:
            return state.status
        return None

    async def _one(self, row: Any, path: Path, report: PassReport, state: "_PassState") -> None:
        upload: UUID = row["id"]
        waited = self._now() - row["created_at"]
        if state.blocked in _HOLD:
            report.waiting += 1  # nothing is rejected and no file is touched
            return
        if not path.is_file() or path.is_symlink():
            # The file is gone (a restore, a cleaned volume): the user uploads it again.
            if waited > ABANDONED_AFTER:
                await self._reject(upload, "upload_again")
                report.upload_again += 1
            else:
                report.waiting += 1
            return
        if state.blocked is not None:
            await self._give_up_or_wait(upload, path, waited, report)
            return
        digest, size = await asyncio.to_thread(_digest_of, path)
        if digest != bytes(row["content_sha256"]) or size != row["byte_size"]:
            # Our copy is wrong, not the user's file: neither scanned nor stored.
            await self._reject(upload, "upload_again")
            path.unlink(missing_ok=True)
            report.upload_again += 1
            return
        status: ScannerStatus | None = None
        if self._scanner is not None:
            status = await self._scanner_ready(state)
            if status is not None:
                result = await self._scanner.scan(path)
                if result.verdict == "infected":
                    await self._reject(upload, "malware", result.detail)
                    path.unlink(missing_ok=True)
                    report.malware += 1
                    return
                if result.verdict == "limit":
                    await self._reject(upload, "damaged", "scan_limit")
                    path.unlink(missing_ok=True)
                    report.damaged += 1
                    return
                if result.verdict != "clean":
                    # A timeout, a dropped connection, an answer of another form. Is it the
                    # scanner or this file? Ask the scanner again.
                    state.status = None
                    if await self._scanner_ready(state) is not None:
                        await self._failed(upload, path, report, "damaged", "scan_failed")
                        return
        if state.blocked is None and not self._enough_room():
            state.blocked = "disk_space"
        copied = False
        if state.blocked is None:
            # Clean (or, in development only, not scanned): into the store.
            try:
                copied = await asyncio.to_thread(
                    _copy_into_store, path, self._settings.store_dir, digest
                )
            except _SourceError:
                raise  # this file only: counted as its failure by run_once
            except OSError as error:
                # Not the quarantine file: it is the store that cannot be written.
                logger.warning("mover: the store cannot be written (%s)", type(error).__name__)
                state.blocked = "store_error"
        if state.blocked is not None:
            report.reasons.add(state.blocked)
            await self._give_up_or_wait(upload, path, waited, report)
            return
        if not copied:
            await self._reject(upload, "upload_again")
            path.unlink(missing_ok=True)
            report.upload_again += 1
            return
        code = await self._store(
            upload,
            "skipped" if self._scanner is None else "ok",
            None if status is None else status.text,
        )
        # The store copy stays in every case: it is named by its content, and a duplicate
        # is, by definition, the content of a document that is already there.
        path.unlink(missing_ok=True)
        self._failures.pop(upload, None)
        if code == "stored":
            report.stored += 1
        elif code == "duplicate":
            report.duplicate += 1
        else:
            report.upload_again += 1


@dataclass
class _PassState:
    """What one pass knows about the services every file needs."""

    status: ScannerStatus | None = None
    blocked: str | None = None
    # Uploads whose call failed with a database error of no known class.
    undecided: list[tuple[UUID, Path]] = field(default_factory=list)


def _log(report: PassReport) -> None:
    if report.anything():
        # A blocked pass is a warning: the alarm of the monitoring list reads this line.
        logger.log(
            logging.WARNING if report.reasons else logging.INFO,
            "mover pass: stored=%d duplicate=%d malware=%d damaged=%d upload_again=%d "
            "waiting=%d failed=%d removed_files=%d blocked=%s",
            report.stored,
            report.duplicate,
            report.malware,
            report.damaged,
            report.upload_again,
            report.waiting,
            report.failed,
            report.removed_files,
            ",".join(sorted(report.reasons)) or "-",
        )


async def run_forever(settings: MoverSettings, stop: asyncio.Event) -> None:
    scanner = (
        None
        if settings.upload_scan == "off"
        else ClamdScanner(settings.clamd_host, settings.clamd_port)
    )
    connection = await connect(
        settings,
        user=settings.db_mover_user,
        password=settings.db_mover_password,
        application_name="lease-mover",
    )
    try:
        mover = Mover(connection, settings, scanner)
        while not stop.is_set():
            _log(await mover.run_once())
            try:
                await asyncio.wait_for(stop.wait(), settings.mover_poll_seconds)
            except TimeoutError:
                continue
    finally:
        await connection.close()


def main() -> int:
    configure_logging("INFO")
    try:
        settings = MoverSettings()
    except ValueError as error:
        # The message names the setting, never a value of it.
        logger.error("mover not started: invalid settings (%d problems)", _problems(error))
        return 1
    # Before an upload is taken: a store this user cannot write would fail every upload.
    store = check_store(settings.store_dir, write=True)
    if not store.usable:
        logger.error(store.line("mover", "written"))
        return 1
    logger.info(store.line("mover", "written"))
    if settings.upload_scan == "off":
        logger.warning("mover started WITHOUT a scan (development): audit rows say 'skipped'")

    async def serve() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
        logger.info("mover started: scan=%s", settings.upload_scan)
        await run_forever(settings, stop)
        logger.info("mover stopped")

    try:
        asyncio.run(serve())
    except (ConnectionError, asyncpg.PostgresConnectionError, asyncpg.InterfaceError):
        logger.error("mover stopped: database connection lost")
        return 1
    return 0


def _problems(error: ValueError) -> int:
    errors = getattr(error, "errors", None)
    return len(errors()) if callable(errors) else 1


if __name__ == "__main__":
    sys.exit(main())
