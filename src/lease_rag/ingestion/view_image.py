"""The page image a sandbox wrote for viewing: checked by the loader without decoding it.

A1 writes one ``view-NNN.png`` per page (docs/design/page-images-plan.md section 1). The file is
untrusted, like every Stage A output. The loader accepts it only as a regular file directly
inside the attempt's scratch directory, under the size cap, that is exactly what the A1 writer
produces: the PNG signature, one ``IHDR`` (8-bit grayscale, no interlace, bounded width and
height), ``IDAT`` chunks, one ``IEND``, and nothing after it. The pixel data is never inflated
and no checksum of a chunk is verified here: the bytes are stored as they are and only a browser
decodes them.
"""

import errno
import hashlib
import os
import stat
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Final

VIEW_DPI: Final = 150
# A page whose picture is over the size cap at the viewing resolution is rendered again at
# these, in order; a page still over the cap at the last one stops the job (A1).
VIEW_DPI_FALLBACK: Final = (120, 100)
# What A1 reports for that page; the loader stores it with the ``a1_`` prefix.
VIEW_TOO_LARGE: Final = "page_image_too_large"
# 4 MB per page image (OPEN-30); also the check of the column.
MAX_VIEW_BYTES: Final = 4 * 1024 * 1024
# 4000 pixels are about 68 cm at 150 dpi; A1 renders a larger page smaller, to fit.
MAX_VIEW_SIDE: Final = 4000
_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_IHDR_LENGTH: Final = 13
# 8 bits, grayscale, deflate, adaptive filtering, no interlace.
_IHDR_FORMAT: Final = (8, 0, 0, 0, 0)


class ViewRefused(ValueError):
    """The file is not a page image the loader stores."""


@dataclass(frozen=True)
class ViewImage:
    data: bytes
    sha256: bytes
    width: int
    height: int


def view_name(page_number: int) -> str:
    return f"view-{page_number:03d}.png"


def _read(job_dir: Path, name: str) -> bytes:
    # The name was written by a sandbox and matched the pattern of the model: no separator.
    # Opened without following a link and without waiting, then checked as opened.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(job_dir / name, flags)
    except FileNotFoundError as error:
        raise ViewRefused("missing") from error
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
            raise ViewRefused("not a regular file") from error
        raise
    try:
        status = os.fstat(descriptor)
        # One name only: a second link would be a file that also lives somewhere else.
        if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
            raise ViewRefused("not a regular file")
        if status.st_size > MAX_VIEW_BYTES:
            raise ViewRefused("too large")
    except BaseException:
        os.close(descriptor)
        raise
    with os.fdopen(descriptor, "rb") as handle:
        # Bounded read: the file may grow between the size check and the read.
        data = handle.read(MAX_VIEW_BYTES + 1)
    if len(data) > MAX_VIEW_BYTES:
        raise ViewRefused("too large")
    return data


def _dimensions(data: bytes) -> tuple[int, int]:
    """Width and height, after walking the chunks. Raises ViewRefused."""
    if not data.startswith(_SIGNATURE):
        raise ViewRefused("not a PNG")
    position = len(_SIGNATURE)
    kinds: list[bytes] = []
    width = height = 0
    while position < len(data):
        if position + 8 > len(data):
            raise ViewRefused("truncated")
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind = data[position + 4 : position + 8]
        end = position + 12 + length  # length, kind, data, checksum
        if end > len(data):
            raise ViewRefused("truncated")
        if not kinds:
            if kind != b"IHDR" or length != _IHDR_LENGTH:
                raise ViewRefused("no header")
            width, height, *form = struct.unpack(">IIBBBBB", data[position + 8 : position + 21])
            if tuple(form) != _IHDR_FORMAT:
                raise ViewRefused("not 8-bit grayscale")
            if not (1 <= width <= MAX_VIEW_SIDE and 1 <= height <= MAX_VIEW_SIDE):
                raise ViewRefused("dimensions")
        elif (
            kind not in (b"IDAT", b"IEND")
            or kinds[-1] == b"IEND"
            or (kind == b"IEND" and length != 0)
        ):
            raise ViewRefused("unexpected chunk")
        kinds.append(kind)
        position = end
    if len(kinds) < 3 or kinds[-1] != b"IEND" or b"IDAT" not in kinds:
        raise ViewRefused("incomplete")
    return width, height


def check_view(job_dir: Path, page_number: int) -> ViewImage:
    """The view image of one page of this attempt, or ViewRefused."""
    data = _read(job_dir, view_name(page_number))
    width, height = _dimensions(data)
    return ViewImage(data, hashlib.sha256(data).digest(), width, height)
