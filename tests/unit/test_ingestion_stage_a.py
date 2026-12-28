"""Stage A (ADR-0004, ADR-0009): result models, A0/A1/A2 steps, the sandbox poller; T16 (part).

Inputs are the synthetic fixtures (tests/fixtures/synthetic) and PDFs built here with pypdf.
The OCR test needs the Tesseract binary with the ara and eng models; it is skipped without it,
except in CI (``LEASE_REQUIRE_OCR_TESTS=1``), where a missing Tesseract is a failure.
"""

import errno
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)

from lease_rag.ingestion import sandbox, steps
from lease_rag.ingestion.stage_a import (
    INPUT_NAME,
    MAX_PAGES,
    REQUEST_NAME,
    A0Result,
    A1Page,
    A1Result,
    A2Result,
    Request,
    read_result,
    real_directories,
    result_path,
    write_atomic,
)
from lease_rag.ingestion.view_image import (
    MAX_VIEW_BYTES,
    MAX_VIEW_SIDE,
    VIEW_TOO_LARGE,
    ViewRefused,
    check_view,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic"
TEXT_PDF = FIXTURES / "syn-001-text.pdf"
SCANNED_PDF = FIXTURES / "syn-003-scanned.pdf"
JOB = "00000000-0000-0000-0000-00000000abcd"


def job_dir(tmp_path: Path, pdf: bytes | Path) -> Path:
    directory = tmp_path / JOB
    directory.mkdir()
    data = pdf.read_bytes() if isinstance(pdf, Path) else pdf
    (directory / INPUT_NAME).write_bytes(data)
    write_atomic(directory / REQUEST_NAME, Request(job_id=JOB))
    return directory


def pdf_bytes(writer: PdfWriter) -> bytes:
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def blank_pdf(pages: int = 1) -> PdfWriter:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    return writer


# --- models ----------------------------------------------------------------------------------


def test_models_are_strict() -> None:
    with pytest.raises(ValidationError):
        A0Result.model_validate({"ok": True, "extra": 1})
    with pytest.raises(ValidationError):
        A0Result.model_validate({"ok": True, "page_count": MAX_PAGES + 1})
    with pytest.raises(ValidationError):
        A1Page.model_validate(
            {
                "number": 1,
                "source": "ocr",
                "image": "../etc/passwd",
                "view": "view-001.png",
                "reason": "x_y",
            }
        )
    with pytest.raises(ValidationError):
        Request.model_validate({"job_id": "not a uuid; rm -rf /"})


def test_read_result_validates_and_limits(tmp_path: Path) -> None:
    assert read_result(tmp_path, "a0") is None
    result_path(tmp_path, "a0").write_text(json.dumps({"ok": True, "unknown": 1}), encoding="utf-8")
    with pytest.raises(ValidationError):
        read_result(tmp_path, "a0")
    write_atomic(result_path(tmp_path, "a0"), A0Result(ok=False, reason="encrypted"))
    assert read_result(tmp_path, "a0") == A0Result(ok=False, reason="encrypted")
    assert not list(tmp_path.glob(".*.tmp"))  # the temporary file was renamed


# --- A0 --------------------------------------------------------------------------------------


def test_a0_accepts_a_synthetic_contract(tmp_path: Path) -> None:
    result = steps.run_a0(job_dir(tmp_path, TEXT_PDF))
    assert result.ok
    assert result.page_count == 3
    assert len(result.sha256 or "") == 64
    assert not (result.javascript or result.embedded_files or result.encrypted)


def test_a0_rejects_javascript(tmp_path: Path) -> None:
    writer = blank_pdf()
    action = DictionaryObject(
        {
            NameObject("/S"): NameObject("/JavaScript"),
            NameObject("/JS"): TextStringObject("app.alert(1);"),
        }
    )
    writer.root_object[NameObject("/OpenAction")] = action
    result = steps.run_a0(job_dir(tmp_path, pdf_bytes(writer)))
    assert (result.ok, result.reason, result.javascript) == (False, "javascript", True)


def test_a0_rejects_embedded_files(tmp_path: Path) -> None:
    writer = blank_pdf()
    writer.add_attachment("note.txt", b"synthetic")
    result = steps.run_a0(job_dir(tmp_path, pdf_bytes(writer)))
    assert (result.ok, result.reason) == (False, "embedded_files")


def test_a0_rejects_a_file_attachment_annotation(tmp_path: Path) -> None:
    """An embedded file needs no /EmbeddedFiles name tree: an annotation can carry it."""
    writer = blank_pdf()
    stream = StreamObject()
    stream.set_data(b"synthetic")
    spec = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Filespec"),
            NameObject("/F"): TextStringObject("note.txt"),
            NameObject("/EF"): DictionaryObject({NameObject("/F"): writer._add_object(stream)}),
        }
    )
    annotation = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/FileAttachment"),
            NameObject("/Rect"): ArrayObject([NumberObject(0)] * 4),
            NameObject("/FS"): writer._add_object(spec),
        }
    )
    writer.pages[0][NameObject("/Annots")] = ArrayObject([writer._add_object(annotation)])
    data = pdf_bytes(writer)
    assert b"/EmbeddedFiles" not in data
    result = steps.run_a0(job_dir(tmp_path, data))
    assert (result.ok, result.reason, result.embedded_files) == (False, "embedded_files", True)


def test_a0_rejects_encrypted(tmp_path: Path) -> None:
    writer = blank_pdf()
    writer.encrypt("synthetic-test-value")
    result = steps.run_a0(job_dir(tmp_path, pdf_bytes(writer)))
    assert (result.ok, result.reason) == (False, "encrypted")


def test_a0_rejects_too_many_pages_and_garbage(tmp_path: Path) -> None:
    result = steps.run_a0(job_dir(tmp_path, pdf_bytes(blank_pdf(MAX_PAGES + 1))))
    assert (result.ok, result.reason) == (False, "page_limit")
    other = tmp_path / "other"
    other.mkdir()
    result = steps.run_a0(job_dir(other, b"%PDF-1.7 this is not a pdf"))
    assert (result.ok, result.reason) == (False, "unreadable")


def test_a0_scan_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(steps, "MAX_SCAN_OBJECTS", 3)
    result = steps.run_a0(job_dir(tmp_path, pdf_bytes(blank_pdf(5))))
    assert (result.ok, result.reason) == (False, "javascript")  # too large to scan: refused


def test_a0_rejects_a_file_over_the_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(steps, "MAX_FILE_BYTES", 100)
    result = steps.run_a0(job_dir(tmp_path, TEXT_PDF))
    assert (result.ok, result.reason) == (False, "file_too_large")


# --- A1 --------------------------------------------------------------------------------------


def test_a1_reads_the_text_layer_in_logical_order(tmp_path: Path) -> None:
    truth = json.loads(TEXT_PDF.with_suffix(".json").read_text(encoding="utf-8"))
    result = steps.run_a1(job_dir(tmp_path, TEXT_PDF))
    assert result.ok
    assert result.page_count == 3
    assert [p.source for p in result.pages] == ["text_layer_repaired"] * 3
    assert truth["contract_number"] in result.pages[0].text
    assert not list((tmp_path / JOB).glob("page-*.png"))
    # Every page has a picture for viewing, a text-layer page too (F-141).
    assert [p.view for p in result.pages] == ["view-001.png", "view-002.png", "view-003.png"]
    for number in (1, 2, 3):
        view = check_view(tmp_path / JOB, number)
        assert (view.width, view.height) == (1241, 1754)  # A4 at 150 dpi
        assert len(view.data) < 200_000


def test_a1_sends_a_page_without_text_to_ocr(tmp_path: Path) -> None:
    result = steps.run_a1(job_dir(tmp_path, pdf_bytes(blank_pdf())))
    assert result.ok
    (page,) = result.pages
    assert (page.source, page.image, page.text) == ("ocr", "page-001.png", "")
    image = (tmp_path / JOB / "page-001.png").read_bytes()
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    width, height, depth, colour = struct.unpack(">IIBB", image[16:26])
    assert (width, height, depth, colour) == (834, 834, 8, 0)  # 200 pt at 300 dpi, grayscale
    view = check_view(tmp_path / JOB, 1)
    assert (page.view, view.width, view.height) == ("view-001.png", 417, 417)  # 150 dpi


def test_gray_png_rows_ignore_the_stride_padding(tmp_path: Path) -> None:
    pixels = bytes([0, 255, 9, 9, 255, 0, 9, 9])  # two rows of two pixels, stride 4
    steps.write_gray_png(tmp_path / "p.png", pixels, 2, 2, 4)
    data = (tmp_path / "p.png").read_bytes()
    start = data.index(b"IDAT") + 4
    length = struct.unpack(">I", data[start - 8 : start - 4])[0]
    assert zlib.decompress(data[start : start + length]) == bytes([0, 0, 255, 0, 255, 0])


def test_a1_scanned_contract_needs_ocr_on_every_page(tmp_path: Path) -> None:
    result = steps.run_a1(job_dir(tmp_path, SCANNED_PDF))
    assert result.ok
    assert [p.source for p in result.pages] == ["ocr"] * 3


def test_a1_uses_no_text_layer_when_the_parsers_disagree_on_the_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A layout list of another length cannot be matched to page numbers: text would land on
    the wrong page. Every page goes to OCR instead."""
    import pdfminer.high_level

    real = pdfminer.high_level.extract_pages
    monkeypatch.setattr(
        pdfminer.high_level, "extract_pages", lambda *a, **k: list(real(*a, **k))[1:]
    )
    result = steps.run_a1(job_dir(tmp_path, TEXT_PDF))
    assert result.ok and result.page_count == 3
    assert [(page.source, page.text) for page in result.pages] == [("ocr", "")] * 3


def test_a2_refuses_a_page_text_over_the_limit_instead_of_cutting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = job_dir(tmp_path, TEXT_PDF)
    (directory / "page-001.png").write_bytes(b"synthetic")
    page = A1Page(
        number=1,
        source="ocr",
        image="page-001.png",
        view="view-001.png",
        reason="too_few_letters_or_broken",
    )
    write_atomic(result_path(directory, "a1"), A1Result(ok=True, page_count=1, pages=[page]))
    monkeypatch.setattr(steps, "_tesseract", lambda: "tesseract")
    length = {"value": steps.MAX_PAGE_TEXT + 1}

    def fake_ocr(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        base = Path(command[2])
        base.with_suffix(".txt").write_text("x" * length["value"], encoding="utf-8")
        base.with_suffix(".tsv").write_text("header\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(steps.subprocess, "run", fake_ocr)
    result = steps.run_a2(directory)
    assert (result.ok, result.reason, result.pages) == (False, "ocr_text_too_long", [])
    length["value"] = steps.MAX_PAGE_TEXT  # exactly at the limit: unchanged, complete
    result = steps.run_a2(directory)
    assert result.ok and len(result.pages[0].text) == steps.MAX_PAGE_TEXT


def _one_ocr_page() -> A1Result:
    page = A1Page(
        number=1,
        source="ocr",
        image="page-001.png",
        view="view-001.png",
        reason="too_few_letters_or_broken",
    )
    return A1Result(ok=True, page_count=1, pages=[page])


def _failed(returncode: int, stderr: bytes = b"") -> subprocess.CalledProcessError:
    return subprocess.CalledProcessError(returncode, ["tesseract"], stderr=stderr)


_OCR_FAILURES = [
    # The environment, with evidence: the loader tries the job again.
    (steps.OcrUnavailable("tesseract is not installed"), "ocr_unavailable"),
    (FileNotFoundError(2, "tesseract"), "ocr_unavailable"),
    (PermissionError(13, "tesseract"), "ocr_unavailable"),
    (OSError(28, "No space left on device"), "ocr_unavailable"),
    (OSError(12, "Cannot allocate memory"), "ocr_unavailable"),
    (subprocess.TimeoutExpired(["tesseract"], 120), "ocr_unavailable"),
    (_failed(-9), "ocr_unavailable"),  # killed: out of memory, a stop
    (_failed(1, b"Failed loading language 'ara'"), "ocr_unavailable"),
    (_failed(1, b"Error opening data file /usr/share/tessdata/eng.traineddata"), "ocr_unavailable"),
    (_failed(1, b"Tesseract couldn't load any languages!"), "ocr_unavailable"),
    # The cause is not known: never the file's fault without evidence.
    (_failed(1), "ocr_error"),
    (_failed(1, b"Error during processing."), "ocr_error"),
    (_failed(3, b"something new"), "ocr_error"),
]


@pytest.mark.parametrize(("error", "reason"), _OCR_FAILURES)
def test_a_failed_ocr_call_never_blames_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: BaseException, reason: str
) -> None:
    """F-144: no failure of an OCR call ends as ``ocr_failed`` (which an upload reads as "no
    readable text"). A page without readable text is read, with no text."""
    directory = job_dir(tmp_path, SCANNED_PDF)
    write_atomic(result_path(directory, "a1"), _one_ocr_page())

    def fail(_image: Path) -> tuple[str, float]:
        raise error

    monkeypatch.setattr(steps, "ocr_image", fail)
    result = steps.run_a2(directory)
    assert (result.ok, result.reason, result.pages) == (False, reason, [])


def test_a_missing_ocr_binary_is_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the real call: no binary on the path. It used to end the step's process."""
    directory = job_dir(tmp_path, SCANNED_PDF)
    write_atomic(result_path(directory, "a1"), _one_ocr_page())
    (directory / "page-001.png").write_bytes(b"not read")
    monkeypatch.setattr(steps.shutil, "which", lambda _name: None)
    assert steps.run_a2(directory) == A2Result(ok=False, reason="ocr_unavailable")


def test_a_page_without_readable_text_is_read_with_no_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other half of F-144: an empty page is a result of the step, not a failure of it.
    The loader refuses the document later as ``no_searchable_text``."""
    directory = job_dir(tmp_path, SCANNED_PDF)
    write_atomic(result_path(directory, "a1"), _one_ocr_page())
    monkeypatch.setattr(steps, "_tesseract", lambda: "tesseract")

    def empty_page(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        base = Path(command[2])
        base.with_suffix(".txt").write_text("", encoding="utf-8")
        base.with_suffix(".tsv").write_text("header\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(steps.subprocess, "run", empty_page)
    result = steps.run_a2(directory)
    assert result.ok and [(p.number, p.text) for p in result.pages] == [(1, "")]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX")
def test_write_atomic_cannot_be_held_or_redirected_by_a_prepared_name(tmp_path: Path) -> None:
    """A sandbox can create entries in its job directory: neither a FIFO nor a link at a
    temporary name may hold the writer or send the result elsewhere."""
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched", encoding="utf-8")
    directory = tmp_path / "job"
    directory.mkdir()
    os.mkfifo(directory / ".a0.json.tmp")  # the name an earlier version used
    (directory / ".a1.json.tmp").symlink_to(outside)
    write_atomic(result_path(directory, "a0"), A0Result(ok=False, reason="crashed"))  # returns
    write_atomic(result_path(directory, "a1"), A1Result(ok=False, reason="crashed"))
    assert read_result(directory, "a0") == A0Result(ok=False, reason="crashed")
    assert outside.read_text(encoding="utf-8") == "untouched"
    assert sorted(p.name for p in directory.iterdir()) == [
        ".a0.json.tmp",
        ".a1.json.tmp",
        "a0.json",
        "a1.json",
    ]  # no temporary file of ours is left


def test_a1_unreadable(tmp_path: Path) -> None:
    result = steps.run_a1(job_dir(tmp_path, b"not a pdf"))
    assert (result.ok, result.reason) == (False, "unreadable")


# --- A2 --------------------------------------------------------------------------------------


def test_a2_mean_confidence_ignores_non_words() -> None:
    header = "\t".join(["level"] * 12)
    rows = [
        "\t".join(["5", *["0"] * 9, "90", "word"]),
        "\t".join(["5", *["0"] * 9, "70", "word"]),
        "\t".join(["4", *["0"] * 9, "-1", ""]),
    ]
    assert steps._mean_confidence("\n".join([header, *rows])) == 0.8
    assert steps._mean_confidence(header) == 0.0


def test_a2_without_an_a1_result(tmp_path: Path) -> None:
    assert steps.run_a2(job_dir(tmp_path, TEXT_PDF)) == A2Result(ok=False, reason="no_a1_result")


@pytest.fixture
def ocr() -> None:
    if not steps.ocr_available():
        if os.environ.get("LEASE_REQUIRE_OCR_TESTS") == "1":
            pytest.fail("LEASE_REQUIRE_OCR_TESTS=1 but Tesseract with ara+eng is missing")
        pytest.skip("Tesseract with ara and eng is not installed")


@pytest.mark.usefixtures("ocr")
def test_a2_reads_a_scanned_page(tmp_path: Path) -> None:
    truth = json.loads(SCANNED_PDF.with_suffix(".json").read_text(encoding="utf-8"))
    directory = job_dir(tmp_path, SCANNED_PDF)
    a1 = steps.run_a1(directory)
    first = A1Result(ok=True, page_count=a1.page_count, pages=a1.pages[:1])
    write_atomic(result_path(directory, "a1"), first)
    result = steps.run_a2(directory)
    assert result.ok
    (page,) = result.pages
    assert page.number == 1
    assert 0.5 < page.confidence <= 1.0
    assert truth["contract_number"].split("-")[1] in page.text


# --- step entry point ------------------------------------------------------------------------


def test_steps_main(tmp_path: Path) -> None:
    assert steps.main(["a9", str(tmp_path)]) == 2
    directory = job_dir(tmp_path, TEXT_PDF)
    assert steps.main(["a0", str(directory)]) == 0
    result = read_result(directory, "a0")
    assert isinstance(result, A0Result)
    assert result.ok


# --- sandbox poller --------------------------------------------------------------------------


def test_ready_follows_the_step_order(tmp_path: Path) -> None:
    directory = job_dir(tmp_path, TEXT_PDF)
    assert sandbox.ready(directory, "a0")
    assert not sandbox.ready(directory, "a1")  # no A0 result yet
    write_atomic(result_path(directory, "a0"), A0Result(ok=False, reason="javascript"))
    assert not sandbox.ready(directory, "a0")  # done
    assert not sandbox.ready(directory, "a1")  # A0 refused the file
    result_path(directory, "a0").unlink()
    write_atomic(result_path(directory, "a0"), A0Result(ok=True, page_count=1))
    assert sandbox.ready(directory, "a1")
    text_page = A1Page(
        number=1, source="text_layer_repaired", text="نص", view="view-001.png", reason="text_layer"
    )
    write_atomic(result_path(directory, "a1"), A1Result(ok=True, page_count=1, pages=[text_page]))
    assert not sandbox.ready(directory, "a2")  # nothing to OCR


def test_ready_needs_a_request(tmp_path: Path) -> None:
    directory = job_dir(tmp_path, TEXT_PDF)
    (directory / REQUEST_NAME).unlink()
    assert not sandbox.ready(directory, "a0")


def test_poll_once_runs_the_step_in_a_fresh_process(tmp_path: Path) -> None:
    directory = job_dir(tmp_path, TEXT_PDF)
    (tmp_path / "stray-file").write_text("x", encoding="utf-8")
    assert sandbox.poll_once(tmp_path, "a0") == 1
    assert sandbox.poll_once(tmp_path, "a0") == 0  # done once
    result = read_result(directory, "a0")
    assert isinstance(result, A0Result)
    assert result.ok


def test_t16_the_step_process_gets_no_database_or_other_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LEASE_DB_INGEST_PASSWORD", "synthetic-not-a-secret")
    monkeypatch.setenv("LEASE_DB_HOST", "db")
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen["command"], seen["env"] = command, kwargs["env"]
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    directory = job_dir(tmp_path, TEXT_PDF)
    sandbox.run_step(directory, "a0")
    # Fixed values only; the OCR thread limit of the image is among them.
    assert set(seen["env"]) == {"PATH", "PYTHONPATH", "OMP_THREAD_LIMIT"}
    assert seen["env"]["OMP_THREAD_LIMIT"] == "1"
    assert seen["command"][:3] == [sys.executable, "-m", "lease_rag.ingestion.steps"]
    # The fake wrote no result, so the poller records a failed one.
    assert read_result(directory, "a0") == A0Result(ok=False, reason="no_result")


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [("crash", "crashed"), ("timeout", "timeout")],
)
def test_a_crash_or_timeout_becomes_a_failed_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str, reason: str
) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, -9)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    directory = job_dir(tmp_path, TEXT_PDF)
    write_atomic(result_path(directory, "a0"), A0Result(ok=True, page_count=3))
    sandbox.run_step(directory, "a1")
    assert read_result(directory, "a1") == A1Result(ok=False, reason=reason)


def test_sandbox_main_rejects_an_unknown_step() -> None:
    assert sandbox.main(["b1"]) == 2


def test_a_job_removed_by_the_loader_does_not_stop_the_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = job_dir(tmp_path, TEXT_PDF)

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        shutil.rmtree(directory)  # the loader's deadline passed while the step ran
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    sandbox.run_step(directory, "a0")  # no exception
    assert not directory.exists()
    assert not sandbox.ready(directory, "a1")


def test_read_result_reads_a_bounded_number_of_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lease_rag.ingestion import stage_a

    write_atomic(result_path(tmp_path, "a0"), A0Result(ok=True, page_count=1))
    monkeypatch.setattr(stage_a, "MAX_RESULT_BYTES", 10)
    with pytest.raises(ValueError, match="too large"):
        read_result(tmp_path, "a0")


def test_read_result_is_bounded_when_the_file_grows_after_the_size_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lease_rag.ingestion import stage_a

    path = result_path(tmp_path, "a0")
    write_atomic(path, A0Result(ok=True, page_count=1))
    size = path.stat().st_size
    monkeypatch.setattr(stage_a, "MAX_RESULT_BYTES", size)
    assert read_result(tmp_path, "a0") == A0Result(ok=True, page_count=1)  # exactly at the limit

    requested: list[int] = []
    real_fdopen, real_fstat = os.fdopen, os.fstat

    class Counting:
        def __init__(self, handle: Any) -> None:
            self._handle = handle

        def __enter__(self) -> "Counting":
            return self

        def __exit__(self, *_: object) -> None:
            self._handle.close()

        def read(self, count: int) -> bytes:
            requested.append(count)
            return bytes(self._handle.read(count))

    def checked_then_grown(descriptor: int) -> os.stat_result:
        status = real_fstat(descriptor)  # the size check sees the small file ...
        with path.open("ab") as writer:  # ... and the sandbox appends before the read
            writer.write(b" " * 1000)
        return status

    monkeypatch.setattr(stage_a.os, "fdopen", lambda fd, mode: Counting(real_fdopen(fd, mode)))
    monkeypatch.setattr(stage_a.os, "fstat", checked_then_grown)
    with pytest.raises(ValueError, match="too large"):
        read_result(tmp_path, "a0")
    assert requested == [size + 1]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX")
def test_read_result_does_not_wait_on_a_fifo_or_follow_a_link(tmp_path: Path) -> None:
    """A sandbox could replace its result by something that blocks or points elsewhere."""
    os.mkfifo(result_path(tmp_path, "a0"))  # nobody writes: a plain open would block forever
    with pytest.raises(ValueError, match="not a regular file"):
        read_result(tmp_path, "a0")
    outside = tmp_path / "outside.json"
    write_atomic(outside, A1Result(ok=True, page_count=0, pages=[]))
    result_path(tmp_path, "a1").symlink_to(outside)
    with pytest.raises(ValueError, match="not a regular file"):
        read_result(tmp_path, "a1")
    result_path(tmp_path, "a2").mkdir()
    with pytest.raises(ValueError, match="not a regular file"):
        read_result(tmp_path, "a2")
    # Readiness reads the step before: an invalid A0 must mean "not ready", not an error.
    write_atomic(tmp_path / REQUEST_NAME, Request(job_id=str(uuid4())))
    result_path(tmp_path, "a1").unlink()
    result_path(tmp_path, "a0").unlink()
    result_path(tmp_path, "a0").symlink_to(outside)
    assert not sandbox.ready(tmp_path, "a1")


def test_read_result_lets_an_error_of_the_reader_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Out of descriptors is not the sandbox's invalid output: the job must stay retryable."""
    from lease_rag.ingestion import stage_a

    write_atomic(result_path(tmp_path, "a0"), A0Result(ok=True, page_count=1))

    def no_descriptor(*_: object) -> int:
        raise OSError(errno.EMFILE, "too many open files")

    monkeypatch.setattr(stage_a.os, "open", no_descriptor)
    with pytest.raises(OSError, match="too many open files") as raised:
        read_result(tmp_path, "a0")
    assert not isinstance(raised.value, ValueError)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX")
def test_entries_planted_in_the_scratch_root_stop_nobody(tmp_path: Path) -> None:
    """A sandbox shares the scratch root: a link, a dangling link or a FIFO there must not
    stop the poll of the sandboxes or the loader's sweep, and a link is never followed."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "job").mkdir()
    (scratch / "link").symlink_to(elsewhere, target_is_directory=True)
    (scratch / "dangling").symlink_to(tmp_path / "locked" / "child")
    (scratch / "file").write_bytes(b"x")
    os.mkfifo(scratch / "fifo")
    assert [path.name for path, _ in real_directories(scratch)] == ["job"]
    assert sandbox.poll_once(scratch, "a0") == 0


# --- view images (F-141) ---------------------------------------------------------------------


def png(
    width: int = 2, height: int = 2, *, form: tuple[int, ...] = (8, 0, 0, 0, 0), extra: bytes = b""
) -> bytes:
    """A PNG as the A1 writer builds it, with room to break one thing at a time."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + bytes(width) for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, *form))
        + extra
        + chunk(b"IDAT", zlib.compress(rows, 1))
        + chunk(b"IEND", b"")
    )


def test_a_view_as_a1_writes_it_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "view-007.png").write_bytes(png(3, 5))
    view = check_view(tmp_path, 7)
    assert (view.width, view.height, view.data) == (3, 5, png(3, 5))
    assert view.sha256 == hashlib.sha256(png(3, 5)).digest()


TEXT_CHUNK = struct.pack(">I", 4) + b"tEXt" + b"a\x00bc" + struct.pack(">I", 0)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"%PDF-1.7",
        png()[:-4],  # cut inside the last chunk
        png() + b"\x00",  # something after the end
        png() + png()[8:],  # a second image appended
        png(extra=TEXT_CHUNK),  # a chunk the writer never writes
        png(form=(8, 2, 0, 0, 0)),  # colour
        png(form=(16, 0, 0, 0, 0)),  # 16 bits
        png(form=(8, 0, 0, 0, 1)),  # interlaced
        png(0, 2),
        png(MAX_VIEW_SIDE + 1, 1),
        png(1, MAX_VIEW_SIDE + 1),
        png()[: 8 + 25] + png()[-12:],  # no pixel data
    ],
)
def test_a_file_that_is_not_such_a_view_is_refused(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "view-001.png").write_bytes(data)
    with pytest.raises(ViewRefused):
        check_view(tmp_path, 1)


def test_a_view_over_the_size_cap_is_refused_before_it_is_read_whole(tmp_path: Path) -> None:
    with (tmp_path / "view-001.png").open("wb") as handle:
        handle.write(png())
        handle.truncate(MAX_VIEW_BYTES + 1)
    with pytest.raises(ViewRefused, match="too large"):
        check_view(tmp_path, 1)


def test_a_missing_view_a_directory_and_a_link_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ViewRefused):
        check_view(tmp_path, 1)
    (tmp_path / "view-002.png").mkdir()
    with pytest.raises(ViewRefused):
        check_view(tmp_path, 2)
    (tmp_path / "elsewhere.png").write_bytes(png())
    try:
        (tmp_path / "view-003.png").symlink_to(tmp_path / "elsewhere.png")
    except OSError:  # no links on this file system
        return
    with pytest.raises(ViewRefused):
        check_view(tmp_path, 3)
    # A second name for a file elsewhere is not "directly inside this attempt's directory".
    os.link(tmp_path / "elsewhere.png", tmp_path / "view-004.png")
    with pytest.raises(ViewRefused):
        check_view(tmp_path, 4)


def test_a_large_page_is_rendered_smaller_to_fit_the_bound(tmp_path: Path) -> None:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument.new()
    document.new_page(3000, 1000)  # points: 6250 pixels wide at 150 dpi
    target = tmp_path / "wide.pdf"
    document.save(target)
    document.close()
    result = steps.run_a1(job_dir(tmp_path, target))
    assert result.ok
    view = check_view(tmp_path / JOB, 1)
    assert view.width <= MAX_VIEW_SIDE and view.width > MAX_VIEW_SIDE - 10
    assert view.height == pytest.approx(view.width / 3, abs=2)


def noise_pdf(width: int, height: int) -> bytes:
    """One page of ``width`` x ``height`` points covered by a picture of random gray pixels,
    one pixel a point: the worst case for the size of a page picture."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=width, height=height)
    image = StreamObject()
    image._data = hashlib.shake_256(b"noise").digest(width * height)
    for key, value in (
        ("/Type", NameObject("/XObject")),
        ("/Subtype", NameObject("/Image")),
        ("/Width", NumberObject(width)),
        ("/Height", NumberObject(height)),
        ("/ColorSpace", NameObject("/DeviceGray")),
        ("/BitsPerComponent", NumberObject(8)),
    ):
        image[NameObject(key)] = value
    content = StreamObject()
    content._data = f"q {width} 0 0 {height} 0 0 cm /Im0 Do Q".encode()
    page[NameObject("/Contents")] = writer._add_object(content)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(image)})}
    )
    return pdf_bytes(writer)


def test_a_page_over_the_size_cap_is_rendered_at_a_lower_resolution(tmp_path: Path) -> None:
    # A noisy page larger than A3: 2083 x 2917 pixels at 150 dpi, about 6 MB of pixels that
    # hardly compress. At 120 dpi it fits, so the contract is not refused for it.
    result = steps.run_a1(job_dir(tmp_path, noise_pdf(1000, 1400)))
    assert result.ok and result.pages[0].view == "view-001.png"
    view = check_view(tmp_path / JOB, 1)
    assert len(view.data) <= MAX_VIEW_BYTES
    assert view.width == pytest.approx(1000 * 120 / 72, abs=2)
    assert view.height == pytest.approx(1400 * 120 / 72, abs=2)


def test_a_page_within_the_size_cap_keeps_the_viewing_resolution(tmp_path: Path) -> None:
    # The same noise on an A4 page is under the cap at 150 dpi: nothing is made smaller.
    assert steps.run_a1(job_dir(tmp_path, noise_pdf(595, 842))).ok
    assert check_view(tmp_path / JOB, 1).width == pytest.approx(595 * 150 / 72, abs=2)


def test_a_page_over_the_size_cap_at_every_resolution_stops_the_job_with_its_own_reason(
    tmp_path: Path,
) -> None:
    # Made smaller to fit the side bound first (3999 pixels), then in the same proportion:
    # about 2666 pixels a side at the last step, still over the cap.
    result = steps.run_a1(job_dir(tmp_path, noise_pdf(2000, 2000)))
    assert (result.ok, result.reason, result.page_count) == (False, VIEW_TOO_LARGE, 1)
    assert result.pages == []
    assert not (tmp_path / JOB / "view-001.png").exists()


def test_the_lower_resolutions_are_tried_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(TEXT_PDF)
    try:
        page = document[0]
        sizes = {dpi: len(steps.gray_png(*_rendered(page, dpi / 72))) for dpi in (150, 120, 100)}
        assert sizes[150] > sizes[120] > sizes[100]
        for cap, expected in ((sizes[150], 150), (sizes[120], 120), (sizes[100], 100)):
            monkeypatch.setattr(steps, "MAX_VIEW_BYTES", cap)
            picture = steps.view_png(page)
            assert picture is not None and len(picture) == sizes[expected]
        monkeypatch.setattr(steps, "MAX_VIEW_BYTES", sizes[100] - 1)
        assert steps.view_png(page) is None
    finally:
        document.close()


def _rendered(page: Any, scale: float) -> tuple[bytes, int, int, int]:
    bitmap = page.render(scale=scale, grayscale=True)
    return bytes(bitmap.buffer), bitmap.width, bitmap.height, bitmap.stride


@pytest.mark.parametrize("name", ["page-001.png", "view-1.png", "../view-001.png", "view-001.PNG"])
def test_the_model_refuses_another_view_name(name: str) -> None:
    with pytest.raises(ValidationError):
        A1Page(number=1, source="ocr", image="page-001.png", view=name, reason="x_y")
