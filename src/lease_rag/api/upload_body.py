"""Reads the body of ``POST /uploads`` as a stream, straight into the quarantine (P-23).

Design 2.2 (docs/design/p23-uploads-design.md). The framework's form handling is not used: it
writes a temporary file outside the quarantine and has no byte limit of its own. Here:

- the body is read chunk by chunk with the streaming parser of ``python-multipart``; the file
  is never held in memory and no file is written outside the quarantine directory;
- the file is written to ``<upload id>.part`` (mode 0600, created new), and only after its
  first five bytes were seen to be ``%PDF-``;
- reading stops at the size limit plus one byte, and at the time limit;
- the SHA-256 is computed while the file is written;
- the client's file name is never part of a path. It is kept only for the showroom suggestion.

Nothing here touches the database, and the caller holds no database connection meanwhile.
"""

import asyncio
import hashlib
import os
import threading
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Final
from uuid import UUID

from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect, Request

MAX_FILE_BYTES: Final = 20 * 1024 * 1024
PDF_MAGIC: Final = b"%PDF-"
# What the parts other than the file may add to the body: boundaries, headers, three short
# values. A body larger than the file limit plus this is refused without being read further.
_OVERHEAD_BYTES: Final = 64 * 1024
_MAX_TEXT_BYTES: Final = 64
_MAX_FILE_NAME_BYTES: Final = 1024
_TEXT_PARTS: Final = frozenset({"kind", "city_id", "contract_id"})
_FILE_PART: Final = "file"


class UploadRefused(Exception):
    """The body is refused. ``code`` is the ``error.code`` of the answer; ``field`` names the
    part a 422 is about. Nothing of the body is repeated."""

    def __init__(self, status: HTTPStatus, code: str, field: str | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.field = field


def _invalid(field: str) -> UploadRefused:
    return UploadRefused(HTTPStatus.UNPROCESSABLE_ENTITY, "validation_error", field)


_TOO_LARGE: Final = (HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too_large")
_NOT_A_PDF: Final = (HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "not_a_pdf")


@dataclass(frozen=True)
class ReceivedUpload:
    """A complete body: the file is in ``part_path``; the values are raw text, not checked."""

    part_path: Path
    sha256: bytes
    size: int
    file_name: str | None
    kind: str | None
    city_id: str | None
    contract_id: str | None


def part_path(quarantine: Path, upload_id: UUID) -> Path:
    return quarantine / f"{upload_id}.part"


def final_path(quarantine: Path, upload_id: UUID) -> Path:
    return quarantine / str(upload_id)


def discard(path: Path) -> None:
    """Remove a file of the quarantine, if it is there."""
    path.unlink(missing_ok=True)


class _Collector:
    """The parser's callbacks. They only collect; the file bytes are written by the reader."""

    def __init__(self) -> None:
        self.values: dict[str, bytearray] = {}
        self.file_name: str | None = None
        self.file_seen = False
        self.file_done = False
        self.ended = False
        self.file_type: bytes | None = None
        self.pending: list[bytes] = []
        self.refused: UploadRefused | None = None
        self._header_field = bytearray()
        self._header_value = bytearray()
        self._headers: dict[bytes, bytes] = {}
        self._part: str | None = None

    def _refuse(self, refusal: UploadRefused) -> None:
        if self.refused is None:
            self.refused = refusal

    # -- headers of one part
    def on_part_begin(self) -> None:
        self._headers = {}
        self._part = None

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_field += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def on_header_end(self) -> None:
        self._headers[bytes(self._header_field).lower()] = bytes(self._header_value)
        self._header_field.clear()
        self._header_value.clear()

    def on_headers_finished(self) -> None:
        disposition, options = parse_options_header(self._headers.get(b"content-disposition"))
        try:
            name = options.get(b"name", b"").decode("ascii")
        except UnicodeDecodeError:
            name = ""
        if disposition != b"form-data" or name not in _TEXT_PARTS | {_FILE_PART}:
            # A part the contract does not know; which one is not repeated.
            self._refuse(_invalid(_FILE_PART))
            return
        if name == _FILE_PART:
            if self.file_seen:
                self._refuse(_invalid(_FILE_PART))  # one file per request
                return
            self.file_seen = True
            self.file_type, _ = parse_options_header(self._headers.get(b"content-type"))
            raw_name = options.get(b"filename")
            if raw_name is not None and len(raw_name) <= _MAX_FILE_NAME_BYTES:
                try:
                    self.file_name = raw_name.decode("utf-8")
                except UnicodeDecodeError:
                    self.file_name = None
        elif name in self.values:
            self._refuse(_invalid(name))
            return
        else:
            self.values[name] = bytearray()
        self._part = name

    # -- data of one part
    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._part is None or self.refused is not None:
            return
        if self._part == _FILE_PART:
            self.pending.append(data[start:end])
            return
        value = self.values[self._part]
        value += data[start:end]
        if len(value) > _MAX_TEXT_BYTES:
            self._refuse(_invalid(self._part))

    def on_part_end(self) -> None:
        if self._part == _FILE_PART:
            self.file_done = True
        self._part = None

    def on_end(self) -> None:
        self.ended = True

    def text(self, name: str) -> str | None:
        value = self.values.get(name)
        if value is None:
            return None
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            raise _invalid(name) from None


class _FileWriter:
    """Writes the file part: nothing before the first five bytes say PDF, never past the limit."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._descriptor: int | None = None
        self._head = bytearray()
        self._digest = hashlib.sha256()
        # A write runs in a worker thread and cannot be interrupted there. The lock makes a
        # close (after a timeout or a disconnect) wait for it, so the descriptor is never
        # closed, and its number never given to another file, under a running write.
        self._lock = threading.Lock()
        self._closed = False
        # True once THIS writer created the file: a file that was there before is not ours to
        # remove when the request ends badly.
        self.created = False
        self.size = 0

    def write(self, chunks: list[bytes]) -> None:
        """Blocking: called in a worker thread."""
        with self._lock:
            if not self._closed:
                self._write(chunks)

    def _write(self, chunks: list[bytes]) -> None:
        for chunk in chunks:
            self.size += len(chunk)
            if self.size > MAX_FILE_BYTES:
                raise UploadRefused(*_TOO_LARGE)
            if self._descriptor is None:
                self._head += chunk
                if len(self._head) < len(PDF_MAGIC):
                    continue
                if not self._head.startswith(PDF_MAGIC):
                    raise UploadRefused(*_NOT_A_PDF)
                # Created new, for the owner only; a name that exists already is an error.
                self._descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                self.created = True
                chunk = bytes(self._head)
            self._digest.update(chunk)
            view = memoryview(chunk)
            while view:
                view = view[os.write(self._descriptor, view) :]

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._descriptor is not None:
                os.close(self._descriptor)
                self._descriptor = None

    def finish(self) -> bytes:
        """The hash of the complete file, flushed to the disk. Blocking."""
        with self._lock:
            if self._descriptor is None:
                # Shorter than five bytes: empty, or no PDF.
                raise _invalid(_FILE_PART) if self.size == 0 else UploadRefused(*_NOT_A_PDF)
            os.fsync(self._descriptor)
        self.close()
        return self._digest.digest()


async def receive_upload(
    request: Request, quarantine: Path, upload_id: UUID, timeout_seconds: float
) -> ReceivedUpload:
    """Read the request body into ``<upload id>.part``. Raises ``UploadRefused``; then, and on
    any other error, no file of this upload is left in the quarantine."""
    content_type, options = parse_options_header(request.headers.get("content-type"))
    boundary = options.get(b"boundary")
    if content_type != b"multipart/form-data" or not boundary:
        raise _invalid(_FILE_PART)
    declared = request.headers.get("content-length", "")
    if (
        declared.isascii()
        and declared.isdigit()
        and int(declared) > MAX_FILE_BYTES + _OVERHEAD_BYTES
    ):
        raise UploadRefused(*_TOO_LARGE)

    collector = _Collector()
    parser = MultipartParser(
        boundary,
        {
            "on_part_begin": collector.on_part_begin,
            "on_header_field": collector.on_header_field,
            "on_header_value": collector.on_header_value,
            "on_header_end": collector.on_header_end,
            "on_headers_finished": collector.on_headers_finished,
            "on_part_data": collector.on_part_data,
            "on_part_end": collector.on_part_end,
            "on_end": collector.on_end,
        },
    )
    path = part_path(quarantine, upload_id)
    writer = _FileWriter(path)
    received = 0
    try:
        async with asyncio.timeout(timeout_seconds):
            async for chunk in request.stream():
                received += len(chunk)
                if received > MAX_FILE_BYTES + _OVERHEAD_BYTES:
                    raise UploadRefused(*_TOO_LARGE)
                parser.write(chunk)
                if collector.refused is not None:
                    raise collector.refused
                if collector.file_type not in (None, b"application/pdf"):
                    raise UploadRefused(*_NOT_A_PDF)
                if collector.pending:
                    chunks, collector.pending = collector.pending, []
                    await asyncio.to_thread(writer.write, chunks)
            parser.finalize()
        # A body that stops before its closing boundary is not a complete upload.
        if not collector.ended or not collector.file_seen or not collector.file_done:
            raise _invalid(_FILE_PART)
        if collector.file_type != b"application/pdf":
            raise UploadRefused(*_NOT_A_PDF)
        digest = await asyncio.to_thread(writer.finish)
        return ReceivedUpload(
            part_path=path,
            sha256=digest,
            size=writer.size,
            file_name=collector.file_name,
            kind=collector.text("kind"),
            city_id=collector.text("city_id"),
            contract_id=collector.text("contract_id"),
        )
    except TimeoutError:
        await _clean(writer, path)
        raise UploadRefused(HTTPStatus.REQUEST_TIMEOUT, "upload_timeout") from None
    except FormParserError:
        await _clean(writer, path)
        raise _invalid(_FILE_PART) from None
    except (UploadRefused, ClientDisconnect, OSError, asyncio.CancelledError):
        await _clean(writer, path)
        raise


def _clean_blocking(writer: _FileWriter, path: Path) -> None:
    writer.close()  # waits for a write that is still running
    if writer.created:
        discard(path)


async def _clean(writer: _FileWriter, path: Path) -> None:
    """Close, then remove what this request wrote, in a worker thread: closing waits for a
    write that is still running, and the event loop must not wait with it. Shielded, so a
    request that is cancelled again while this runs still gets its file removed."""
    await asyncio.shield(asyncio.to_thread(_clean_blocking, writer, path))
