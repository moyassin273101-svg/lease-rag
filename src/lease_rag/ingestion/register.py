"""Register local synthetic files for ingestion (development only, P-14; item IDs P-15):

    python -m lease_rag.ingestion.register --item ID FILE [--item ID FILE ...]
    python -m lease_rag.ingestion.register --item ID --replaces-etag ETAG FILE

Stands in for the Graph fetcher (Phase 4b, blocked by OPEN-17 and OPEN-18) and uses the same
database path as ``lease_fetch``, which can do nothing else (T38): ``ingest.enqueue_document``
for a new source item, ``ingest.enqueue_version`` for a new version of an item. The item ID is
stated by the caller and is never taken from the file name (F-90). Each file is hashed, copied
into the store as ``<sha256>.pdf`` (OPEN-8: development volume), and registered with synthetic
provenance. Refuses outside ``LEASE_ENVIRONMENT=development``. Prints one result code per file,
never the file's content.
"""

import asyncio
import hashlib
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lease_rag.domain.showroom import showroom_from_file_name
from lease_rag.infrastructure.pg import FetchSettings, connect
from lease_rag.ingestion.stage_a import MAX_FILE_BYTES
from lease_rag.ingestion.store_check import WrongStoreUser, require_store_user

MODIFIED_BY: Final = "uploader@dev.invalid"
_ENQUEUE: Final = "SELECT ingest.enqueue_document($1, $2, $3, $4, $5, $6, $7)"
_ENQUEUE_VERSION: Final = "SELECT ingest.enqueue_version($1, $2, $3, $4, $5, $6, $7, $8)"
_ITEM_RE: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")


@dataclass(frozen=True)
class Submission:
    """One file to register. ``item`` is the stable ID of the source item and is stated by the
    caller, never taken from the file name (F-90). ``replaces_etag`` is the eTag of the item's
    latest registered version when the file is a new version of that item; ``None`` registers a
    new item."""

    item: str
    path: Path
    replaces_etag: str | None = None


def etag_of(digest: bytes) -> str:
    """The synthetic eTag of a development file: the start of its content hash."""
    return digest.hex()[:32]


def source_values(
    item: str, path: Path, digest: bytes
) -> tuple[str, str, str, datetime, str, bytes]:
    """Synthetic provenance: the eTag is derived from the content hash."""
    return (
        item,
        etag_of(digest),
        f"/dev/synthetic/{path.name}",
        datetime.fromtimestamp(path.stat().st_mtime, tz=UTC),
        MODIFIED_BY,
        digest,
    )


class TooLarge(ValueError):
    """The file is larger than Stage A accepts; it is neither stored nor registered."""


def store(path: Path, store_dir: Path) -> bytes:
    with path.open("rb") as source:
        data = source.read(MAX_FILE_BYTES + 1)  # never more than the limit in memory
    if len(data) > MAX_FILE_BYTES:
        raise TooLarge(path.name)
    digest = hashlib.sha256(data).digest()
    target = store_dir / f"{digest.hex()}.pdf"
    if not target.exists():
        # The bytes that were hashed, through a temporary file of this call only.
        handle, name = tempfile.mkstemp(dir=store_dir, prefix=".incoming-", suffix=".tmp")
        tmp = Path(name)
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    return digest


async def register(settings: FetchSettings, submissions: Sequence[Submission]) -> list[str]:
    connection = await connect(
        settings,
        user=settings.db_fetch_user,
        password=settings.db_fetch_password,
        application_name="lease-register",
    )
    results: list[str] = []
    try:
        for submission in submissions:
            try:
                digest = store(submission.path, settings.store_dir)
            except TooLarge:
                results.append("rejected:too_large")
                continue
            item, *values = source_values(submission.item, submission.path, digest)
            # P-22: the file name is the showroom name. A suggestion only, never a path or an
            # item ID; a name that cannot be used registers the document without one.
            showroom = showroom_from_file_name(submission.path.name)
            async with connection.transaction():
                if submission.replaces_etag is None:
                    code = await connection.fetchval(_ENQUEUE, item, *values, showroom)
                else:
                    code = await connection.fetchval(
                        _ENQUEUE_VERSION, item, submission.replaces_etag, *values, showroom
                    )
            results.append(str(code))
    finally:
        await connection.close()
    return results


USAGE: Final = (
    "usage: python -m lease_rag.ingestion.register "
    "--item ID [--replaces-etag ETAG] FILE [--item ID ... FILE ...]\n"
    "  --item ID             the stable ID of the source item (required for every file)\n"
    "  --replaces-etag ETAG  FILE is a new version of the item; ETAG is the eTag of the\n"
    "                        version registered last (development: the first 32 hex digits\n"
    "                        of that file's SHA-256)\n"
)


def parse_arguments(args: Sequence[str]) -> list[Submission] | None:
    """The submissions of a command line, or ``None`` when it is not valid. Every file needs an
    ``--item`` of its own before it."""
    submissions: list[Submission] = []
    item: str | None = None
    replaces: str | None = None
    position = 0
    while position < len(args):
        arg = args[position]
        if arg in ("--item", "--replaces-etag"):
            if position + 1 >= len(args):
                return None
            value = args[position + 1]
            if arg == "--item":
                if item is not None or _ITEM_RE.fullmatch(value) is None:
                    return None
                item = value
            else:
                if replaces is not None or not value:
                    return None
                replaces = value
            position += 2
            continue
        if arg.startswith("-") or item is None:
            return None
        submissions.append(Submission(item, Path(arg), replaces))
        item = replaces = None
        position += 1
    if item is not None or replaces is not None or not submissions:
        return None
    if len({submission.item for submission in submissions}) != len(submissions):
        return None  # one item twice in one call: versions are registered one call at a time
    return submissions


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get("LEASE_ENVIRONMENT") != "development":
        sys.stderr.write("register runs only with LEASE_ENVIRONMENT=development\n")
        return 2
    submissions = parse_arguments(args)
    if submissions is None:
        sys.stderr.write(USAGE)
        return 2
    settings = FetchSettings()
    try:
        require_store_user(settings.store_dir)
    except WrongStoreUser as error:
        sys.stderr.write(f"{error}\n")
        return 2
    results = asyncio.run(register(settings, submissions))
    for submission, result in zip(submissions, results, strict=True):
        sys.stdout.write(f"{submission.path.name}: {result}\n")
    return 0 if all(not r.startswith("rejected") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
