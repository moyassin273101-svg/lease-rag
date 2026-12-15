"""Register local synthetic files for ingestion (development only, P-14):

    python -m lease_rag.ingestion.register FILE...

Stands in for the Graph fetcher (Phase 4b, blocked by OPEN-17 and OPEN-18) and uses the same
database path: ``ingest.enqueue_document`` as ``lease_fetch``, which can do nothing else (T38).
Each file is hashed, copied into the store as ``<sha256>.pdf`` (OPEN-8: development volume), and
registered with synthetic provenance. Refuses outside ``LEASE_ENVIRONMENT=development``. Prints
one result code per file, never the file's content.
"""

import asyncio
import hashlib
import os
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lease_rag.infrastructure.pg import FetchSettings, connect
from lease_rag.ingestion.stage_a import MAX_FILE_BYTES

MODIFIED_BY: Final = "uploader@dev.invalid"
_ENQUEUE: Final = "SELECT ingest.enqueue_document($1, $2, $3, $4, $5, $6)"


def source_values(path: Path, digest: bytes) -> tuple[str, str, str, datetime, str, bytes]:
    """Synthetic provenance: the item is the file name, the eTag the content hash."""
    return (
        f"dev:{path.stem}",
        digest.hex()[:32],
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


async def register(settings: FetchSettings, paths: Sequence[Path]) -> list[str]:
    connection = await connect(
        settings,
        user=settings.db_fetch_user,
        password=settings.db_fetch_password,
        application_name="lease-register",
    )
    results: list[str] = []
    try:
        for path in paths:
            try:
                digest = store(path, settings.store_dir)
            except TooLarge:
                results.append("rejected:too_large")
                continue
            async with connection.transaction():
                results.append(
                    str(await connection.fetchval(_ENQUEUE, *source_values(path, digest)))
                )
    finally:
        await connection.close()
    return results


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get("LEASE_ENVIRONMENT") != "development":
        sys.stderr.write("register runs only with LEASE_ENVIRONMENT=development\n")
        return 2
    if not args:
        sys.stderr.write("usage: python -m lease_rag.ingestion.register FILE...\n")
        return 2
    paths = [Path(arg) for arg in args]
    results = asyncio.run(register(FetchSettings(), paths))
    for path, result in zip(paths, results, strict=True):
        sys.stdout.write(f"{path.name}: {result}\n")
    return 0 if all(not r.startswith("rejected") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
