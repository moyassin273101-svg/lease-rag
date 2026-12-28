"""The mover's side of the clamd protocol (P-23, design 3.2), against a fake clamd: a local
socket that answers the cases of the design. No real scanner and no real malware here."""

import asyncio
import datetime
from collections.abc import Callable
from pathlib import Path

import pytest

from lease_rag.ingestion.mover import ClamdScanner, MoverSettings, ScanResult

VERSION = "ClamAV 1.4.3/27500/Sat Dec 26 09:41:02 2026"
DATABASE = {"db_host": "db.internal.example", "db_mover_password": "synthetic-not-real"}


async def _talk(
    answer: Callable[[bytes, bytes], bytes | None], run: Callable[[ClamdScanner], object]
) -> tuple[object, list[tuple[bytes, bytes]]]:
    """Run ``run`` against a server that answers ``answer(command, stream)``; None: it closes
    the connection without a word. Returns the result and what the server was sent."""
    seen: list[tuple[bytes, bytes]] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        command = (await reader.readuntil(b"\0"))[:-1]
        stream = bytearray()
        if command == b"zINSTREAM":
            while size := int.from_bytes(await reader.readexactly(4), "big"):
                stream += await reader.readexactly(size)
        seen.append((command, bytes(stream)))
        reply = answer(command, bytes(stream))
        if reply is not None:
            writer.write(reply + b"\0")
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        result = await run(ClamdScanner("127.0.0.1", port, timeout_seconds=2))  # type: ignore[misc]
    finally:
        server.close()
        await server.wait_closed()
    return result, seen


def scan(tmp_path: Path, reply: bytes | None, content: bytes = b"%PDF-1.7 synthetic") -> ScanResult:
    path = tmp_path / "file"
    path.write_bytes(content)
    result, seen = asyncio.run(_talk(lambda _c, _s: reply, lambda scanner: scanner.scan(path)))
    # The whole file was sent as a stream, and nothing else.
    assert seen == [(b"zINSTREAM", content)]
    assert isinstance(result, ScanResult)
    return result


def test_a_clean_answer_is_clean(tmp_path: Path) -> None:
    assert scan(tmp_path, b"stream: OK") == ScanResult("clean")
    # A file of several chunks arrives whole.
    assert scan(tmp_path, b"stream: OK", b"%PDF-" + b"x" * 200_000).verdict == "clean"


def test_a_match_is_infected_with_the_name_of_the_signature(tmp_path: Path) -> None:
    assert scan(tmp_path, b"stream: Eicar-Signature FOUND") == ScanResult(
        "infected", "Eicar-Signature"
    )
    # A name that is not a code of the scanner's form is dropped, the verdict stays.
    assert scan(tmp_path, b"stream: bad name; DROP TABLE FOUND") == ScanResult("infected", None)


@pytest.mark.parametrize(
    "reply",
    [
        b"stream: Heuristics.Limits.Exceeded.MaxFileSize FOUND",
        b"stream: Heuristics.Limits.Exceeded.MaxRecursion FOUND",
        b"INSTREAM size limit exceeded. ERROR",
    ],
)
def test_a_limit_of_the_scanner_is_told_apart_from_a_match(tmp_path: Path, reply: bytes) -> None:
    assert scan(tmp_path, reply) == ScanResult("limit")


@pytest.mark.parametrize(
    "reply",
    [
        b"stream: Can't allocate memory ERROR",
        b"COMMAND READ TIMED OUT",
        b"",
        b"stream: OK and something more",
        None,  # the connection is closed without an answer (a reload, a crash)
    ],
)
def test_anything_else_is_never_clean(tmp_path: Path, reply: bytes | None) -> None:
    assert scan(tmp_path, reply) == ScanResult("unavailable")


def test_no_scanner_at_all_is_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"%PDF-")
    scanner = ClamdScanner("127.0.0.1", 9, timeout_seconds=1)
    assert asyncio.run(scanner.scan(path)) == ScanResult("unavailable")
    assert asyncio.run(scanner.status()) is None


def test_a_scanner_that_does_not_answer_in_time_is_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"%PDF-")

    async def run() -> ScanResult:
        async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await asyncio.sleep(5)
            writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            return await ClamdScanner("127.0.0.1", port, timeout_seconds=0.2).scan(path)
        finally:
            server.close()

    assert asyncio.run(run()) == ScanResult("unavailable")


def test_the_status_is_the_engine_and_the_date_of_the_signatures() -> None:
    status, seen = asyncio.run(
        _talk(lambda _c, _s: VERSION.encode(), lambda scanner: scanner.status())
    )
    assert seen == [(b"zVERSION", b"")]
    assert status is not None
    assert status.text == "ClamAV 1.4.3/27500/2026-12-26"  # type: ignore[attr-defined]
    assert status.signatures == datetime.datetime(  # type: ignore[attr-defined]
        2026, 12, 26, 9, 41, 2, tzinfo=datetime.UTC
    )


@pytest.mark.parametrize("reply", [b"ClamAV 1.4.3", b"", b"ClamAV 1.4.3/27500/yesterday", None])
def test_a_scanner_without_dated_signatures_has_no_status(reply: bytes | None) -> None:
    status, _ = asyncio.run(_talk(lambda _c, _s: reply, lambda scanner: scanner.status()))
    assert status is None


def test_without_a_scan_the_mover_starts_in_development_only() -> None:
    assert MoverSettings(environment="development", upload_scan="off", **DATABASE)  # type: ignore[arg-type]
    for environment in ("production", "test"):
        with pytest.raises(ValueError, match="upload_scan"):
            MoverSettings(environment=environment, upload_scan="off", **DATABASE)  # type: ignore[arg-type]
    assert MoverSettings(environment="production", upload_scan="clamd", **DATABASE)  # type: ignore[arg-type]
    # The default is to scan (the class default, whatever the environment of this run sets).
    assert MoverSettings.model_fields["upload_scan"].default == "clamd"
    assert MoverSettings.model_fields["environment"].default == "production"
    with pytest.raises(ValueError, match="upload_min_free_gb"):
        MoverSettings(environment="production", upload_min_free_gb=5, **DATABASE)  # type: ignore[arg-type]
