"""Stage A results: the files a sandbox writes and the loader reads (ADR-0004).

Everything a sandbox writes is untrusted input for Stage B: these models bound every field, and
the loader rejects a file that does not validate. The models are shared by both sides so the
contract is in one place.
"""

import errno
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_FILE_BYTES: Final = 20 * 1024 * 1024
MAX_PAGES: Final = 100
MAX_PAGE_TEXT: Final = 50_000
MAX_RESULT_BYTES: Final = 8 * 1024 * 1024

INPUT_NAME: Final = "input.pdf"
REQUEST_NAME: Final = "request.json"
STEPS: Final = ("a0", "a1", "a2")

Hex64 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Reason = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,40}$")]
PageText = Annotated[str, StringConstraints(max_length=MAX_PAGE_TEXT)]
ImageName = Annotated[str, StringConstraints(pattern=r"^page-[0-9]{3}\.png$")]
ViewName = Annotated[str, StringConstraints(pattern=r"^view-[0-9]{3}\.png$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Request(_Strict):
    """Written by the loader; tells the sandboxes a job directory is ready."""

    job_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f-]{36}$")]


class A0Result(_Strict):
    ok: bool
    reason: Reason | None = None
    page_count: int = Field(default=0, ge=0, le=MAX_PAGES)
    sha256: Hex64 | None = None
    size_bytes: int = Field(default=0, ge=0, le=MAX_FILE_BYTES)
    encrypted: bool = False
    javascript: bool = False
    embedded_files: bool = False


class A1Page(_Strict):
    number: int = Field(ge=1, le=MAX_PAGES)
    source: Literal["text_layer_repaired", "ocr"]
    # The repaired, display-normalized text of a text-layer page; empty for an OCR page.
    text: PageText = ""
    image: ImageName | None = None
    # The picture of the page for viewing (page-images-plan.md): every page has one.
    view: ViewName
    reason: Reason


class A1Result(_Strict):
    ok: bool
    reason: Reason | None = None
    page_count: int = Field(default=0, ge=0, le=MAX_PAGES)
    pages: list[A1Page] = Field(default_factory=list, max_length=MAX_PAGES)


class A2Page(_Strict):
    number: int = Field(ge=1, le=MAX_PAGES)
    text: PageText
    confidence: float = Field(ge=0, le=1)


class A2Result(_Strict):
    ok: bool
    reason: Reason | None = None
    pages: list[A2Page] = Field(default_factory=list, max_length=MAX_PAGES)


RESULT_MODELS: Final[dict[str, type[BaseModel]]] = {"a0": A0Result, "a1": A1Result, "a2": A2Result}


def real_directories(scratch: Path) -> list[tuple[Path, float]]:
    """The directories directly under the scratch root with their modification times, in name
    order. Links are never followed and an entry that cannot be examined is left out: the
    sandboxes can create entries there, and none of them may stop a reader of the root."""
    found: list[tuple[Path, float]] = []
    for entry in sorted(scratch.iterdir()):
        try:
            status = entry.lstat()
        except OSError:  # removed meanwhile, or not ours to look at
            continue
        if stat.S_ISDIR(status.st_mode):
            found.append((entry, status.st_mtime))
    return found


def result_path(job_dir: Path, step: str) -> Path:
    return job_dir / f"{step}.json"


def write_atomic(path: Path, model: BaseModel) -> None:
    """Write to a temporary name, then rename, so a reader never sees half a file."""
    # A new, random name created exclusively: a name that can be guessed could be prepared by
    # a sandbox as a FIFO (the writer would wait forever) or as a link (written elsewhere).
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(model.model_dump_json())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def read_result(job_dir: Path, step: str) -> BaseModel | None:
    """The step's result, ``None`` while it is missing. Raises ValueError if it is invalid."""
    path = result_path(job_dir, step)
    model = RESULT_MODELS[step]
    # The path is written by a sandbox: open it without following a link and without waiting
    # (a FIFO would block the reader), then check what was opened, not what the name said.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as error:
        # A link, a FIFO without a writer, a directory: the sandbox's doing, so invalid output.
        # Anything else (no descriptor left, an I/O error) is ours and may pass: let it out.
        if error.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
            raise ValueError("result is not a regular file") from error
        raise
    try:
        status = os.fstat(descriptor)
    except OSError:
        os.close(descriptor)
        raise
    if not stat.S_ISREG(status.st_mode):
        os.close(descriptor)
        raise ValueError("result is not a regular file")
    with os.fdopen(descriptor, "rb") as handle:
        if status.st_size > MAX_RESULT_BYTES:
            raise ValueError("result too large")
        # Bounded read: the file may grow between the size check and the read.
        raw = handle.read(MAX_RESULT_BYTES + 1)
    if len(raw) > MAX_RESULT_BYTES:
        raise ValueError("result too large")
    return model.model_validate(json.loads(raw.decode("utf-8")))
