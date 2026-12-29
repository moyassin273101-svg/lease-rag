"""The three Stage A steps (ADR-0004, ADR-0009). Run in a sandbox, one fresh process per job:

    python -m lease_rag.ingestion.steps a0|a1|a2 JOB_DIR

No database credential, no network (compose ``network_mode: none``). Each step reads the job's
read-only input and writes one result file (``stage_a``); nothing is logged about the content.

- A0 (pypdf): size and page limits, encryption / JavaScript / embedded-file flags, page count,
  SHA-256. A different library from A1, so one fooled parser cannot pass the page-count check.
- A1 (pypdfium2 + pdfminer.six): page count by pypdfium2; per page the pdfminer text layer, its
  lines sorted top to bottom, repaired to logical order (repair v2); the classification rule and
  the reading-order gate decide whether the page needs OCR; such a page is rendered at 300 dpi.
- A2 (Tesseract, fast models, ``ara+eng``, ``--psm 4``, 300 dpi): text and mean word confidence of
  each rendered page.
"""

import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any, Final

from lease_rag.ingestion.normalize import normalize_display
from lease_rag.ingestion.reading_order import gate, needs_ocr, visual_to_logical
from lease_rag.ingestion.stage_a import (
    INPUT_NAME,
    MAX_FILE_BYTES,
    MAX_PAGE_TEXT,
    MAX_PAGES,
    A0Result,
    A1Page,
    A1Result,
    A2Page,
    A2Result,
    result_path,
    write_atomic,
)
from lease_rag.ingestion.view_image import (
    MAX_VIEW_BYTES,
    MAX_VIEW_SIDE,
    VIEW_DPI,
    VIEW_DPI_FALLBACK,
    VIEW_TOO_LARGE,
    view_name,
)

RENDER_DPI: Final = 300
OCR_TIMEOUT_SECONDS: Final = 120
MAX_SCAN_OBJECTS: Final = 200_000


# --- A0 -------------------------------------------------------------------------------------


def _has_key(root: Any, key: str) -> bool:
    """True if the PDF object graph under ``root`` holds ``key`` (no stream is decoded).

    Every indirect object is visited once, so back-references (``/Parent``) cost nothing, and the
    walk is bounded by ``MAX_SCAN_OBJECTS``; a larger graph counts as holding the key (rejected).
    """
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

    seen: set[tuple[int, int]] = set()
    stack: list[Any] = [root]
    visited = 0
    while stack:
        node = stack.pop()
        if isinstance(node, IndirectObject):
            reference = (node.idnum, node.generation)
            if reference in seen:
                continue
            seen.add(reference)
            node = node.get_object()
        visited += 1
        if visited > MAX_SCAN_OBJECTS:
            return True
        if isinstance(node, DictionaryObject):
            if key in node:
                return True
            # Raw values: indexing would resolve references and lose their identity.
            stack.extend(node.raw_get(name) for name in node)
        elif isinstance(node, ArrayObject):
            stack.extend(list.__iter__(node))
    return False


def run_a0(job_dir: Path) -> A0Result:
    from pypdf import PdfReader

    path = job_dir / INPUT_NAME
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        return A0Result(ok=False, reason="file_too_large")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    try:
        reader = PdfReader(path, strict=False)
        encrypted = reader.is_encrypted
        if encrypted:
            return A0Result(
                ok=False, reason="encrypted", sha256=digest, size_bytes=size, encrypted=True
            )
        root = reader.trailer["/Root"]
        javascript = _has_key(root, "/JavaScript") or _has_key(root, "/JS")
        # The name tree, or a file specification with an embedded stream anywhere (for example
        # a file-attachment annotation), which needs no name tree.
        embedded = _has_key(root, "/EmbeddedFiles") or _has_key(root, "/EF")
        pages = len(reader.pages)
    except Exception:  # any parser failure: the file is rejected, the reason is a code
        return A0Result(ok=False, reason="unreadable", sha256=digest, size_bytes=size)
    common = {
        "sha256": digest,
        "size_bytes": size,
        "javascript": javascript,
        "embedded_files": embedded,
    }
    if pages < 1 or pages > MAX_PAGES:
        return A0Result(ok=False, reason="page_limit", **common)
    if javascript:
        return A0Result(ok=False, reason="javascript", page_count=pages, **common)
    if embedded:
        return A0Result(ok=False, reason="embedded_files", page_count=pages, **common)
    return A0Result(ok=True, page_count=pages, **common)


# --- A1 -------------------------------------------------------------------------------------


def _page_lines(layout_page: Any) -> str:
    """The page's text lines, top to bottom then right to left (raw, visual order)."""
    from pdfminer.layout import LTTextContainer, LTTextLine

    lines: list[tuple[float, float, str]] = []

    def collect(node: Any) -> None:
        if isinstance(node, LTTextLine):
            lines.append((-round(node.y1, 1), -node.x1, node.get_text().rstrip("\n")))
            return
        if isinstance(node, LTTextContainer):
            for child in node:
                collect(child)

    for element in layout_page:
        collect(element)
    lines.sort()
    return "\n".join(text for _, _, text in lines)


def gray_png(pixels: bytes, width: int, height: int, stride: int) -> bytes:
    """An 8-bit grayscale PNG from raw rows, with the standard library only (no image library
    in the sandbox). ``stride`` is the length of one row in ``pixels``, at least ``width``."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + pixels[row * stride : row * stride + width] for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 1))
        + chunk(b"IEND", b"")
    )


def write_gray_png(path: Path, pixels: bytes, width: int, height: int, stride: int) -> None:
    path.write_bytes(gray_png(pixels, width, height, stride))


def view_png(page: Any) -> bytes | None:
    """The picture of a page for viewing, or None when it cannot be made small enough.

    A page larger than the side bound at the viewing resolution is rendered smaller, to fit.
    A picture over the size cap (a noisy or very large page) is rendered again at each lower
    resolution in turn, in the same proportion for a page already made smaller to fit: one
    such page must not keep the whole contract out.
    """
    longest = max(page.get_size())
    fitted = min(VIEW_DPI / 72, (MAX_VIEW_SIDE - 1) / max(longest, 1.0))
    for dpi in (VIEW_DPI, *VIEW_DPI_FALLBACK):
        shown = page.render(scale=fitted * dpi / VIEW_DPI, grayscale=True)
        data = gray_png(bytes(shown.buffer), shown.width, shown.height, shown.stride)
        if len(data) <= MAX_VIEW_BYTES:
            return data
    return None


def run_a1(job_dir: Path) -> A1Result:
    import pypdfium2 as pdfium
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams

    path = job_dir / INPUT_NAME
    try:
        document = pdfium.PdfDocument(path)
    except Exception:
        return A1Result(ok=False, reason="unreadable")
    try:
        count = len(document)
        if count < 1 or count > MAX_PAGES:
            return A1Result(ok=False, reason="page_limit", page_count=min(count, MAX_PAGES))
        try:
            raw_pages = [_page_lines(page) for page in extract_pages(path, laparams=LAParams())]
        except Exception:
            raw_pages = []
        if len(raw_pages) != count:
            # The two parsers disagree on the pages: a layout cannot be matched to a page
            # number, so no text layer is used and every page goes to OCR.
            raw_pages = []
        pages: list[A1Page] = []
        for index in range(count):
            # Every page is rendered for viewing, text-layer pages too: the administrator
            # compares a value with the page itself, whatever its text came from.
            page = document[index]
            view = view_name(index + 1)
            picture = view_png(page)
            if picture is None:
                # No picture under the cap at any resolution: the loader would refuse the
                # job anyway, so it stops here with a reason of its own.
                return A1Result(ok=False, reason=VIEW_TOO_LARGE, page_count=count)
            (job_dir / view).write_bytes(picture)
            raw = raw_pages[index] if index < len(raw_pages) else ""
            reason = "text_layer"
            text = ""
            if needs_ocr(raw):
                reason = "too_few_letters_or_broken"
            else:
                text = normalize_display(visual_to_logical(raw))
                if gate(text).status == "fail" or len(text) > MAX_PAGE_TEXT:
                    reason, text = "reading_order_gate", ""
            if text:
                pages.append(
                    A1Page(
                        number=index + 1,
                        source="text_layer_repaired",
                        text=text,
                        view=view,
                        reason=reason,
                    )
                )
                continue
            image_name = f"page-{index + 1:03d}.png"
            bitmap = page.render(scale=RENDER_DPI / 72, grayscale=True)
            write_gray_png(
                job_dir / image_name,
                bytes(bitmap.buffer),
                bitmap.width,
                bitmap.height,
                bitmap.stride,
            )
            pages.append(
                A1Page(number=index + 1, source="ocr", image=image_name, view=view, reason=reason)
            )
        return A1Result(ok=True, page_count=count, pages=pages)
    finally:
        document.close()


# --- A2 -------------------------------------------------------------------------------------


def _mean_confidence(tsv: str) -> float:
    values: list[float] = []
    for row in tsv.splitlines()[1:]:
        columns = row.split("\t")
        if len(columns) == 12 and columns[11].strip():
            try:
                confidence = float(columns[10])
            except ValueError:
                continue
            if confidence >= 0:
                values.append(confidence)
    return round(sum(values) / len(values) / 100, 3) if values else 0.0


class OcrUnavailable(RuntimeError):
    """The OCR engine cannot run here: no binary, no language data."""


def _tesseract() -> str:
    path = shutil.which("tesseract")
    if path is None:
        raise OcrUnavailable("tesseract is not installed")
    return path


def ocr_available() -> bool:
    """True when the Tesseract binary and the ara and eng models are installed."""
    path = shutil.which("tesseract")
    if path is None:
        return False
    listed = subprocess.run(  # noqa: S603 (fixed arguments)
        [path, "--list-langs"], capture_output=True, text=True, check=False, timeout=30
    )
    return {"ara", "eng"} <= set(listed.stdout.split())


class OcrTextTooLong(ValueError):
    """The text read from one page is longer than a page may be."""


def ocr_image(image: Path) -> tuple[str, float]:
    with tempfile.TemporaryDirectory(dir=image.parent) as work:
        base = Path(work) / "out"
        # A fixed argument list: the resolved tesseract binary and files of this job.
        subprocess.run(  # noqa: S603
            [
                _tesseract(),
                str(image),
                str(base),
                "-l",
                "ara+eng",
                "--psm",
                "4",
                "--dpi",
                str(RENDER_DPI),
                "txt",
                "tsv",
            ],
            check=True,
            capture_output=True,
            timeout=OCR_TIMEOUT_SECONDS,
        )
        text = base.with_suffix(".txt").read_text(encoding="utf-8")
        tsv = base.with_suffix(".tsv").read_text(encoding="utf-8")
    normalized = normalize_display(text)
    if len(normalized) > MAX_PAGE_TEXT:
        raise OcrTextTooLong  # never a silently shortened page
    return normalized, _mean_confidence(tsv)


# What Tesseract writes when it cannot load its language data (its own messages, in English).
_NO_LANGUAGE_DATA: Final = (
    b"Failed loading language",
    b"Error opening data file",
    b"couldn't load any languages",
    b"Could not initialize tesseract",
)


def ocr_failure_reason(error: BaseException) -> str:
    """Why an OCR call failed, as the reason of the step (F-144). An OCR call that fails says
    nothing about the page: a page without readable text is read, with no text, and is refused
    later as ``no_searchable_text``. So no failure here blames the file.

    ``ocr_unavailable``  the environment, with evidence: no binary or language data, no
                         memory, no disk, a killed process, a timeout. The loader tries again.
    ``ocr_error``        the engine ended with an error and the cause is not known. Not tried
                         again by itself; an administrator runs the document again.

    Both read ``try_again_later`` for an upload (``app.upload_reason``)."""
    if isinstance(error, subprocess.CalledProcessError):
        killed = error.returncode < 0  # ended by a signal (out of memory, a stop)
        stderr = error.stderr if isinstance(error.stderr, bytes) else b""
        if killed or any(text in stderr for text in _NO_LANGUAGE_DATA):
            return "ocr_unavailable"
        return "ocr_error"
    # No binary, a timeout, the process could not be started, a file could not be written.
    return "ocr_unavailable"


def run_a2(job_dir: Path) -> A2Result:
    from lease_rag.ingestion.stage_a import read_result

    a1 = read_result(job_dir, "a1")
    if not isinstance(a1, A1Result) or not a1.ok:
        return A2Result(ok=False, reason="no_a1_result")
    pages: list[A2Page] = []
    for page in a1.pages:
        if page.source != "ocr" or page.image is None:
            continue
        try:
            text, confidence = ocr_image(job_dir / page.image)
        except OcrTextTooLong:
            return A2Result(ok=False, reason="ocr_text_too_long")
        except (OcrUnavailable, subprocess.SubprocessError, OSError) as error:
            return A2Result(ok=False, reason=ocr_failure_reason(error))
        pages.append(A2Page(number=page.number, text=text, confidence=confidence))
    return A2Result(ok=True, pages=pages)


RUNNERS: Final = {"a0": run_a0, "a1": run_a1, "a2": run_a2}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] not in RUNNERS:
        sys.stderr.write("usage: python -m lease_rag.ingestion.steps a0|a1|a2 JOB_DIR\n")
        return 2
    step, job_dir = args[0], Path(args[1])
    write_atomic(result_path(job_dir, step), RUNNERS[step](job_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
