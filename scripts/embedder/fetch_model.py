"""Fetch the embedding model at build time and verify every file (Dockerfile.embedder).

    python fetch_model.py MANIFEST DEST [CACHE]

MANIFEST (committed, ``embedder/model.lock``): first line ``repo <owner/name> <revision>`` with a
full 40-character commit revision; then one ``<sha256>  <path>`` line per file. Each file is
downloaded from Hugging Face at that revision over HTTPS and must match its SHA-256; any
mismatch, a missing file, or a path outside DEST fails the build. Only files in the manifest are
fetched. CACHE (optional, CI): a directory with earlier downloads; a file there is used only when
its SHA-256 matches the manifest, so a wrong or changed cache costs a download, never a wrong
file. A failed download is tried again a few times. Standard library only.
"""

import hashlib
import re
import shutil
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

_REVISION = re.compile(r"^[0-9a-f]{40}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ENTRY = re.compile(r"^([0-9a-f]{64})  ([A-Za-z0-9_./-]+)$")
_CHUNK = 1 << 20
_ATTEMPTS = 4


def parse(manifest: str) -> tuple[str, str, list[tuple[str, str]]]:
    lines = [line for line in manifest.splitlines() if line and not line.startswith("#")]
    head = lines[0].split()
    if (
        len(head) != 3
        or head[0] != "repo"
        or not _REPO.match(head[1])
        or not _REVISION.match(head[2])
    ):
        msg = "first line must be: repo <owner/name> <40-hex revision>"
        raise ValueError(msg)
    entries = []
    for line in lines[1:]:
        match = _ENTRY.match(line)
        if not match or ".." in match.group(2).split("/") or match.group(2).startswith("/"):
            msg = f"bad manifest line: {line!r}"
            raise ValueError(msg)
        entries.append((match.group(1), match.group(2)))
    if not entries:
        msg = "the manifest lists no file"
        raise ValueError(msg)
    return head[1], head[2], entries


def _sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(_CHUNK):
            sha.update(block)
    return sha.hexdigest()


def _download(repo: str, revision: str, path: str, target: Path) -> None:
    url = f"https://huggingface.co/{repo}/resolve/{revision}/{path}"
    with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as out:
        shutil.copyfileobj(response, out, _CHUNK)


def fetch(
    repo: str,
    revision: str,
    entries: list[tuple[str, str]],
    dest: Path,
    cache: Path | None = None,
    download: Callable[[str, str, str, Path], None] = _download,
    pause: Callable[[float], None] = time.sleep,
) -> None:
    """Every file ends in ``dest`` with the SHA-256 of the manifest, or the build fails. A file
    already in ``dest`` or in ``cache`` is used only when it has that SHA-256 (neither is
    trusted); anything else is downloaded, with a few attempts, as one failed request must not
    fail the build."""
    for digest, path in entries:
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and _sha256(target) == digest:
            sys.stdout.write(f"ok {path} (present)\n")
            continue
        cached = None if cache is None else cache / path
        if cached is not None and cached.is_file() and _sha256(cached) == digest:
            shutil.copyfile(cached, target)
            sys.stdout.write(f"ok {path} (cache)\n")
            continue
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                download(repo, revision, path, target)
                break
            except OSError as error:  # URLError, HTTPError, timeouts, resets
                target.unlink(missing_ok=True)
                if attempt == _ATTEMPTS:
                    msg = f"download failed for {path}: {type(error).__name__}"
                    raise SystemExit(msg) from error
                pause(5.0 * attempt)
        if _sha256(target) != digest:
            target.unlink()
            msg = f"SHA-256 mismatch for {path}"
            raise SystemExit(msg)
        sys.stdout.write(f"ok {path}\n")


def main() -> None:
    manifest, dest = Path(sys.argv[1]), Path(sys.argv[2])
    cache = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    repo, revision, entries = parse(manifest.read_text(encoding="utf-8"))
    fetch(repo, revision, entries, dest, cache)


if __name__ == "__main__":
    main()
