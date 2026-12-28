"""The body of ``POST /uploads`` is read as a stream into the quarantine (P-23, design 2.2).

No database: the reader is given a request whose body arrives in pieces. The bytes are
synthetic; none of them is a real document."""

import asyncio
import hashlib
import os
import stat
from http import HTTPStatus
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from starlette.requests import Request

from lease_rag.api.upload_body import (
    MAX_FILE_BYTES,
    ReceivedUpload,
    UploadRefused,
    final_path,
    part_path,
    receive_upload,
)
from lease_rag.api.uploads import FreeSpace, UploadSlots

BOUNDARY = "synthetic-boundary-0123456789"
PDF = b"%PDF-1.7\nsynthetic bytes, not a document\n%%EOF\n"
FILE = ("file", PDF, "application/pdf", "معرض النخيل.pdf")
KIND = ("kind", b"new", None, None)
CITY = ("city_id", b"00000000-0000-0000-0000-00000000000a", None, None)


def multipart(*parts: tuple[str, bytes, str | None, str | None], close: bool = True) -> bytes:
    body = bytearray()
    for name, value, content_type, file_name in parts:
        body += f"--{BOUNDARY}\r\n".encode()
        disposition = f'Content-Disposition: form-data; name="{name}"'
        if file_name is not None:
            disposition += f'; filename="{file_name}"'
        body += disposition.encode() + b"\r\n"
        if content_type is not None:
            body += f"Content-Type: {content_type}\r\n".encode()
        body += b"\r\n" + value + b"\r\n"
    if close:
        body += f"--{BOUNDARY}--\r\n".encode()
    return bytes(body)


def request_of(
    body: bytes,
    *,
    content_type: str = f"multipart/form-data; boundary={BOUNDARY}",
    chunk: int = 7,
    pause: float = 0.0,
    declared: int | None = None,
) -> Request:
    """A request whose body arrives ``chunk`` bytes at a time, ``pause`` seconds apart."""
    pieces = [body[start : start + chunk] for start in range(0, len(body), chunk)] or [b""]

    async def receive() -> dict[str, object]:
        if pause:
            await asyncio.sleep(pause)
        piece = pieces.pop(0)
        return {"type": "http.request", "body": piece, "more_body": bool(pieces)}

    headers = [(b"content-type", content_type.encode())]
    if declared is not None:
        headers.append((b"content-length", str(declared).encode()))
    return Request(
        {"type": "http", "method": "POST", "path": "/uploads", "headers": headers}, receive
    )


def read(
    tmp_path: Path, request: Request, upload: UUID | None = None, timeout: float = 5.0
) -> ReceivedUpload:
    return asyncio.run(receive_upload(request, tmp_path, upload or uuid4(), timeout))


def refused(tmp_path: Path, request: Request, timeout: float = 5.0) -> UploadRefused:
    with pytest.raises(UploadRefused) as caught:
        read(tmp_path, request, timeout=timeout)
    # Whatever was refused, nothing of it stays in the quarantine.
    assert list(tmp_path.iterdir()) == []
    return caught.value


def test_a_complete_body_is_written_as_a_part_file_with_its_hash(tmp_path: Path) -> None:
    upload = uuid4()
    body = read(tmp_path, request_of(multipart(KIND, FILE, CITY)), upload)
    assert body.part_path == part_path(tmp_path, upload) == tmp_path / f"{upload}.part"
    assert final_path(tmp_path, upload) == tmp_path / str(upload)
    assert [entry.name for entry in tmp_path.iterdir()] == [f"{upload}.part"]
    assert body.part_path.read_bytes() == PDF
    assert (body.sha256, body.size) == (hashlib.sha256(PDF).digest(), len(PDF))
    assert (body.kind, body.city_id, body.contract_id) == ("new", CITY[1].decode(), None)
    # The client's file name is data only: kept for the showroom suggestion, never a path.
    assert body.file_name == "معرض النخيل.pdf"
    if os.name == "posix":
        assert stat.S_IMODE(body.part_path.stat().st_mode) == 0o600


@pytest.mark.parametrize("chunk", [1, 3, 64, 100_000])
def test_the_result_does_not_depend_on_how_the_body_is_cut(tmp_path: Path, chunk: int) -> None:
    body = read(tmp_path, request_of(multipart(FILE, KIND, CITY), chunk=chunk))
    assert body.part_path.read_bytes() == PDF


def test_a_file_name_that_tries_to_leave_the_quarantine_changes_no_path(tmp_path: Path) -> None:
    upload = uuid4()
    evil = ("file", PDF, "application/pdf", "../../etc/cron.d/x.pdf")
    body = read(tmp_path, request_of(multipart(evil, KIND, CITY)), upload)
    assert [entry.name for entry in tmp_path.iterdir()] == [f"{upload}.part"]
    assert body.file_name == "../../etc/cron.d/x.pdf"


@pytest.mark.parametrize(
    ("parts", "field"),
    [
        ((KIND, CITY), "file"),  # no file
        ((FILE, FILE, KIND), "file"),  # one file per request
        ((FILE, KIND, KIND), "kind"),
        ((FILE, KIND, ("note", b"x", None, None)), "file"),  # a part the contract does not know
        ((FILE, ("kind", b"k" * 65, None, None)), "kind"),
        ((("file", b"", "application/pdf", "a.pdf"), KIND), "file"),  # empty
        ((FILE, ("city_id", b"\xff\xfe", None, None)), "city_id"),
    ],
)
def test_a_body_of_the_wrong_form_is_a_validation_error_that_names_the_part(
    tmp_path: Path, parts: tuple[tuple[str, bytes, str | None, str | None], ...], field: str
) -> None:
    error = refused(tmp_path, request_of(multipart(*parts)))
    assert (error.status, error.code, error.field) == (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "validation_error",
        field,
    )


@pytest.mark.parametrize(
    "content_type", ["application/json", "multipart/form-data", "application/x-www-form-urlencoded"]
)
def test_a_body_that_is_not_a_multipart_form_is_refused_unread(
    tmp_path: Path, content_type: str
) -> None:
    error = refused(tmp_path, request_of(multipart(FILE, KIND), content_type=content_type))
    assert (error.status, error.field) == (HTTPStatus.UNPROCESSABLE_ENTITY, "file")


def test_a_body_that_stops_before_its_end_is_not_an_upload(tmp_path: Path) -> None:
    error = refused(tmp_path, request_of(multipart(KIND, FILE, close=False)))
    assert (error.status, error.field) == (HTTPStatus.UNPROCESSABLE_ENTITY, "file")


@pytest.mark.parametrize(
    "part",
    [
        ("file", PDF, "text/plain", "a.pdf"),  # the declared type
        ("file", PDF, None, "a.pdf"),
        ("file", b"PK\x03\x04 not a pdf at all", "application/pdf", "a.pdf"),  # the first bytes
        ("file", b"%PD", "application/pdf", "a.pdf"),
    ],
)
def test_what_is_not_a_pdf_is_refused_before_anything_is_written(
    tmp_path: Path, part: tuple[str, bytes, str | None, str | None]
) -> None:
    error = refused(tmp_path, request_of(multipart(part, KIND, CITY)))
    assert (error.status, error.code, error.field) == (
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        "not_a_pdf",
        None,
    )


def test_reading_stops_one_byte_after_the_limit(tmp_path: Path) -> None:
    exact = ("file", PDF + b"0" * (MAX_FILE_BYTES - len(PDF)), "application/pdf", "a.pdf")
    body = read(tmp_path, request_of(multipart(exact, KIND), chunk=1 << 20))
    assert body.size == MAX_FILE_BYTES
    body.part_path.unlink()
    over = ("file", exact[1] + b"0", "application/pdf", "a.pdf")
    error = refused(tmp_path, request_of(multipart(over, KIND), chunk=1 << 20))
    assert (error.status, error.code) == (HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too_large")


def test_a_declared_length_over_the_limit_is_refused_before_the_first_byte(tmp_path: Path) -> None:
    request = request_of(multipart(FILE, KIND), declared=MAX_FILE_BYTES + 1_000_000)
    error = refused(tmp_path, request)
    assert error.code == "too_large"


def test_a_body_that_does_not_arrive_in_time_is_refused_and_leaves_no_file(tmp_path: Path) -> None:
    request = request_of(multipart(FILE, KIND, CITY), chunk=40, pause=0.05)
    error = refused(tmp_path, request, timeout=0.2)
    assert (error.status, error.code) == (HTTPStatus.REQUEST_TIMEOUT, "upload_timeout")


def test_an_existing_part_file_is_never_written_over(tmp_path: Path) -> None:
    upload = uuid4()
    part_path(tmp_path, upload).write_bytes(b"someone else's")
    with pytest.raises(FileExistsError):
        read(tmp_path, request_of(multipart(FILE, KIND, CITY)), upload)
    # And it is not removed either: the request cleans up only what it wrote itself.
    assert part_path(tmp_path, upload).read_bytes() == b"someone else's"


def test_four_bodies_at_once_and_two_for_one_user() -> None:
    slots = UploadSlots(total=4, per_user=2)
    first, second, third = uuid4(), uuid4(), uuid4()
    assert slots.take(first) and slots.take(first)
    assert not slots.take(first)  # the user's third
    assert slots.take(second) and slots.take(third)
    assert not slots.take(second)  # the fifth in all
    slots.release(first)
    assert slots.take(second)
    for user in (first, second, second, third):
        slots.release(user)
    assert all(slots.take(uuid4()) for _ in range(4))


def test_free_space_is_asked_at_most_every_ten_seconds_and_a_failure_means_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert FreeSpace(tmp_path, 1).enough()
    assert not FreeSpace(tmp_path, 1 << 60).enough()
    assert not FreeSpace(tmp_path / "missing", 0).enough()
    asked: list[Path] = []

    def usage(path: Path) -> object:
        asked.append(path)
        raise OSError

    gauge = FreeSpace(tmp_path, 0)
    monkeypatch.setattr("lease_rag.api.uploads.shutil.disk_usage", usage)
    assert not gauge.enough()
    assert not gauge.enough()
    assert len(asked) == 1
