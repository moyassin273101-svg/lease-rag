"""P-23: the mover on the real database (docs/design/p23-uploads-design.md, 2.3 and 3).

The mover's login is ``lease_mover``; the scanner here is a double that gives the answer a
test asks for (the protocol itself: ``tests/unit/test_mover_scanner.py``). The last test goes
the whole way: the API takes a file, the mover moves it, the real loader loads it, the
administrator accepts it. Synthetic files only."""

import asyncio
import datetime
import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

import pytest
from dbsupport import ENV, Owner, Sql, user_id
from fastapi.testclient import TestClient
from test_api_uploads import HEAD, as_user, post
from test_ingest_pipeline import TEXT_1, TEXT_2, Pipeline, truth
from test_uploads import (
    JOBS,
    RIYADH,
    TARGET,
    audit_of,
    make_uploader,
    new_upload,
    state,
    submit,
    upload_row,
    versions,
)

from lease_rag.ingestion.mover import Mover, MoverSettings, PassReport, ScannerStatus, ScanResult

NOW: Final = datetime.datetime.now(datetime.UTC)
FRESH: Final = ScannerStatus("ClamAV 1.4.3/27500", NOW - datetime.timedelta(hours=6))
PDF: Final = TEXT_1.read_bytes()


class FakeScanner:
    """Answers what the test set; remembers what it was asked to scan."""

    def __init__(self) -> None:
        self.current: ScannerStatus | None = FRESH
        self.result = ScanResult("clean")
        self.scanned: list[bytes] = []

    async def status(self) -> ScannerStatus | None:
        return self.current

    async def scan(self, path: Path) -> ScanResult:
        self.scanned.append(path.read_bytes())
        return self.result


class Stage:
    """Quarantine, store and a mover of one test."""

    def __init__(self, tmp_path: Path, loop: asyncio.AbstractEventLoop, sql: Sql) -> None:
        self.quarantine = tmp_path / "quarantine"
        self.store = tmp_path / "mover-store"
        self.quarantine.mkdir()
        self.store.mkdir()
        self.scanner = FakeScanner()
        self.ahead = datetime.timedelta(0)
        self.free = 1 << 50
        self._loop = loop
        self._sql = sql

    def settings(self, **changes: Any) -> MoverSettings:
        values: dict[str, Any] = {
            "environment": "development",
            "db_host": ENV["LEASE_DB_HOST"],
            "db_port": int(ENV.get("LEASE_DB_PORT", "5432")),
            "db_name": ENV.get("LEASE_DB_NAME", "lease_rag"),
            "db_sslmode": "disable",
            "db_mover_password": ENV["LEASE_DB_MOVER_PASSWORD"],
            "upload_quarantine_dir": self.quarantine,
            "store_dir": self.store,
            "upload_scan": "clamd",
            "upload_min_free_gb": 1,
        }
        values.update(changes)
        return MoverSettings(**values)

    def run(self, *, scan: bool = True) -> PassReport:
        mover = Mover(
            self._sql._connection,
            self.settings(upload_scan="clamd" if scan else "off"),
            self.scanner if scan else None,
            now=lambda: datetime.datetime.now(datetime.UTC) + self.ahead,
            free_bytes=lambda _path: self.free,
        )
        return self._loop.run_until_complete(mover.run_once())

    def put(self, upload: UUID, content: bytes) -> Path:
        path = self.quarantine / str(upload)
        path.write_bytes(content)
        return path

    def waiting(self) -> list[str]:
        return sorted(entry.name for entry in self.quarantine.iterdir())

    def stored(self) -> list[str]:
        return sorted(entry.name for entry in self.store.iterdir())


@pytest.fixture
def stage(tmp_path: Path, loop: asyncio.AbstractEventLoop, mover_sql: Sql, owner: Owner) -> Stage:
    for username in ("city_a", "city_b", "admin"):
        make_uploader(owner, username)
    return Stage(tmp_path, loop, mover_sql)


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


def received(app_sql: Sql, stage: Stage, content: bytes = PDF, username: str = "city_a") -> UUID:
    """An upload as the API leaves it: the row, and the file under the upload's ID."""
    upload, code = submit(
        app_sql,
        username,
        "new",
        hashlib.sha256(content).digest(),
        city=RIYADH if username != "city_b" else None,
        size=len(content),
    )
    assert code == "ok"
    stage.put(upload, content)
    return upload


def name_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest() + ".pdf"


def test_a_clean_file_is_copied_into_the_store_and_gets_its_one_job(
    stage: Stage, app_sql: Sql, owner: Owner
) -> None:
    upload = received(app_sql, stage)
    marker = owner.audit_marker()
    report = stage.run()
    assert (report.stored, report.anything()) == (1, True)
    assert stage.scanner.scanned == [PDF]
    assert (stage.waiting(), stage.stored()) == ([], [name_of(PDF)])
    assert (stage.store / name_of(PDF)).read_bytes() == PDF
    row = upload_row(owner, upload)
    assert row["status"] == "stored"
    jobs = owner.run(JOBS, "SELECT kind FROM app.ingestion_jobs WHERE id = $1", row["job_id"])
    assert [job["kind"] for job in jobs] == ["upload"]
    (scan,) = audit_of(owner, marker, "upload.scan")
    assert (scan["outcome"], scan["reason_code"], scan["detail"]) == (
        "ok",
        None,
        {"scanner": FRESH.text},
    )
    # A second pass has nothing to do.
    again = stage.run()
    assert (again.stored, again.anything()) == (0, False)


def test_a_match_is_rejected_as_malware_and_never_reaches_the_store(
    stage: Stage, app_sql: Sql, owner: Owner
) -> None:
    upload = received(app_sql, stage)
    stage.scanner.result = ScanResult("infected", "Eicar-Signature")
    marker = owner.audit_marker()
    assert stage.run().malware == 1
    assert (stage.waiting(), stage.stored()) == ([], [])
    # The uploader is told "malware" and nothing else; the audit row has the scanner's code.
    assert state(app_sql, "city_a", upload) == ("rejected", "malware")
    (scan,) = audit_of(owner, marker, "upload.scan")
    assert (scan["reason_code"], scan["detail"]) == ("malware", {"scanner_code": "Eicar-Signature"})
    assert owner.run(JOBS, "SELECT 1 FROM app.ingestion_jobs WHERE kind = 'upload'") == []


def test_a_limit_of_the_scanner_is_a_damaged_file(stage: Stage, app_sql: Sql, owner: Owner) -> None:
    upload = received(app_sql, stage)
    stage.scanner.result = ScanResult("limit")
    marker = owner.audit_marker()
    assert stage.run().damaged == 1
    assert (stage.waiting(), stage.stored()) == ([], [])
    assert state(app_sql, "city_a", upload) == ("rejected", "damaged")
    (scan,) = audit_of(owner, marker, "upload.scan")
    assert scan["detail"] == {"scanner_code": "scan_limit"}


@pytest.mark.parametrize("cause", ["no_answer", "no_status", "old_signatures", "no_room"])
def test_without_a_clean_answer_nothing_moves_and_after_a_day_the_user_uploads_again(
    stage: Stage, app_sql: Sql, owner: Owner, cause: str
) -> None:
    upload = received(app_sql, stage)
    other = received(app_sql, stage, PDF + b"\n")
    if cause == "no_answer":
        stage.scanner.result = ScanResult("unavailable")
    elif cause == "no_status":
        stage.scanner.current = None
    elif cause == "old_signatures":
        stage.scanner.current = ScannerStatus(FRESH.text, NOW - datetime.timedelta(days=8))
    else:
        stage.free = (1 << 30) - 1
    marker = owner.audit_marker()
    report = stage.run()
    assert (report.waiting, report.stored, report.upload_again) == (2, 0, 0)
    assert report.reasons == {
        {"no_room": "disk_space", "old_signatures": "signatures_too_old"}.get(
            cause, "scanner_unavailable"
        )
    }
    # Fail closed: the files stay where they are, the uploads stay queued, nothing is audited.
    assert (stage.waiting(), stage.stored()) == (sorted([str(upload), str(other)]), [])
    assert state(app_sql, "city_a", upload) == ("queued", None)
    assert owner.audit_since(marker) == []
    # Signatures one day short of the limit would have been accepted.
    stage.ahead = datetime.timedelta(hours=24, minutes=1)
    report = stage.run()
    assert (report.upload_again, report.waiting) == (2, 0)
    assert (stage.waiting(), stage.stored()) == ([], [])
    assert state(app_sql, "city_a", upload) == ("rejected", "upload_again")


def test_signatures_of_six_days_are_accepted(stage: Stage, app_sql: Sql) -> None:
    received(app_sql, stage)
    stage.scanner.current = ScannerStatus(FRESH.text, NOW - datetime.timedelta(days=6, hours=23))
    assert stage.run().stored == 1


def test_a_file_that_is_not_what_its_row_says_is_neither_scanned_nor_stored(
    stage: Stage, app_sql: Sql
) -> None:
    upload = received(app_sql, stage)
    stage.put(upload, PDF + b"changed")
    assert stage.run().upload_again == 1
    assert stage.scanner.scanned == []
    assert (stage.waiting(), stage.stored()) == ([], [])
    assert state(app_sql, "city_a", upload) == ("rejected", "upload_again")


def test_an_upload_whose_file_is_gone_is_told_to_upload_again_after_fifteen_minutes(
    stage: Stage, app_sql: Sql
) -> None:
    """Also the restore case of design 2.5: rows from the backup, an empty quarantine."""
    upload = new_upload(app_sql, hashlib.sha256(PDF).digest())
    report = stage.run()
    assert (report.waiting, report.upload_again) == (1, 0)
    assert state(app_sql, "city_a", upload) == ("queued", None)
    stage.ahead = datetime.timedelta(minutes=16)
    assert stage.run().upload_again == 1
    assert state(app_sql, "city_a", upload) == ("rejected", "upload_again")
    # No upload stays received.
    assert stage.run().anything() is False


def test_cleaning_removes_only_old_leftovers_of_uploads(stage: Stage, app_sql: Sql) -> None:
    expected = received(app_sql, stage)
    part, orphan, other = f"{uuid4()}.part", str(uuid4()), "notes.txt"
    for name in (part, orphan, other):
        (stage.quarantine / name).write_bytes(b"x")
    outside = stage.quarantine.parent / "outside"
    outside.write_bytes(b"keep")
    link = stage.quarantine / str(uuid4())
    try:
        link.symlink_to(outside)
    except OSError:
        link = None  # type: ignore[assignment]
    stage.scanner.current = None  # nothing is moved in this test
    assert stage.run().removed_files == 0  # all young
    assert {part, orphan, other, str(expected)} <= set(stage.waiting())
    stage.ahead = datetime.timedelta(minutes=16)
    assert stage.run().removed_files == 2
    left = set(stage.waiting())
    # The part file and the file without a row are gone; a file of another name, a link and
    # the file of a received upload are not touched.
    assert {part, orphan}.isdisjoint(left)
    assert {other, str(expected)} <= left
    assert outside.read_bytes() == b"keep"
    if link is not None:
        assert link.is_symlink()


def test_a_duplicate_keeps_the_store_copy_of_the_document_it_duplicates(
    stage: Stage, app_sql: Sql, owner: Owner
) -> None:
    first = received(app_sql, stage)
    assert stage.run().stored == 1
    second = received(app_sql, stage, username="admin")
    report = stage.run()
    assert (report.duplicate, report.stored) == (1, 0)
    assert state(app_sql, "admin", second) == ("rejected", "duplicate")
    assert state(app_sql, "city_a", first) == ("queued", None)
    # The loader still finds the first document's file.
    assert (stage.waiting(), stage.stored()) == ([], [name_of(PDF)])


def test_without_a_scan_every_audit_row_says_skipped(
    stage: Stage, app_sql: Sql, owner: Owner
) -> None:
    received(app_sql, stage)
    marker = owner.audit_marker()
    assert stage.run(scan=False).stored == 1
    (scan,) = audit_of(owner, marker, "upload.scan")
    assert (scan["outcome"], scan["reason_code"], scan["detail"]) == ("ok", "skipped", None)
    assert stage.scanner.scanned == []


def test_the_files_the_mover_writes_are_not_left_half_done(stage: Stage, app_sql: Sql) -> None:
    received(app_sql, stage)
    stage.run()
    assert [name for name in stage.stored() if name.startswith(".incoming-")] == []


# ------------------------------------------------------------------ the whole way
def test_from_the_request_to_the_current_version(
    make_client: Any, stage: Stage, pipeline: Pipeline, app_sql: Sql, owner: Owner
) -> None:
    """POST /uploads -> mover (scanned) -> loader (real Stage A) -> the administrator accepts."""
    stage.store = pipeline.store  # the loader reads the store the mover writes
    content = TEXT_2.read_bytes()
    with make_client(upload_quarantine_dir=stage.quarantine, upload_min_free_gb=0) as api:
        client: TestClient = api
        sent = post(as_user(client, "city_a"), content, kind="version", city=None, contract=TARGET)
        assert sent.status_code == 202, sent.text
        upload = sent.json()["id"]
        assert stage.waiting() == [upload]
        assert client.get(f"/uploads/{upload}").json()["state"] == "queued"

        assert stage.run().stored == 1
        assert (stage.waiting(), stage.scanner.scanned) == ([], [content])
        assert pipeline.run() == ["succeeded"]
        assert client.get(f"/uploads/{upload}").json()["state"] == "awaiting_confirmation"
        # Nothing of it is visible to a reader yet.
        before = client.get(f"/contracts/{TARGET}").json()
        assert before["newer_version_pending"] is True
        assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]

        as_user(client, "admin")
        item = client.get(f"/admin/uploads/{upload}").json()
        assert item["document"] == {
            "version": 2,
            "page_count": truth(TEXT_2)["page_count"],
            "has_page_images": True,
        }
        assert client.get(f"/admin/uploads/{upload}/pages/1/image").status_code == 200
        accepted = client.post(
            f"/admin/uploads/{upload}/accept",
            json={"current_version": item["current_version"]},
            headers=HEAD,
        )
        assert accepted.status_code == 204
        assert versions(owner, TARGET) == [(1, False, False, False), (2, True, False, False)]

        mine = as_user(client, "city_a").get(f"/uploads/{upload}").json()
        assert (mine["state"], mine["contract_id"]) == ("confirmed", str(TARGET))
        after = client.get(f"/contracts/{TARGET}").json()
        assert after["newer_version_pending"] is False
        # The contract's own image route now serves the accepted version.
        (stored,) = owner.run(
            ("app.page_images",),
            "SELECT image FROM app.page_images WHERE document_id = $1 AND page_number = 1",
            upload_row(owner, UUID(upload))["document_id"],
        )
        assert client.get(f"/contracts/{TARGET}/pages/1/image").content == bytes(stored["image"])
    assert user_id("city_a") == upload_row(owner, UUID(upload))["uploaded_by"]
