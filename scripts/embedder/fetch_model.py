"""Fetch the embedding model at build time and verify every file (Dockerfile.embedder).

    python fetch_model.py MANIFEST DEST

MANIFEST (committed, ``embedder/model.lock``): first line ``repo <owner/name> <revision>`` with a
full 40-character commit revision; then one ``<sha256>  <path>`` line per file. Each file is
downloaded from Hugging Face at that revision over HTTPS and must match its SHA-256; any
mismatch, a missing file, or a path outside DEST fails the build. Only files in the manifest are
fetched. Standard library only.
"""

import hashlib
import re
import sys
import urllib.request
from pathlib import Path

_REVISION = re.compile(r"^[0-9a-f]{40}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ENTRY = re.compile(r"^([0-9a-f]{64})  ([A-Za-z0-9_./-]+)$")
_CHUNK = 1 << 20


def parse(manifest: str) -> tuple[str, str, list[tuple[str, str]]]:
    lines = [line for line in manifest.splitlines() if line and not line.startswith("#")]
    head = lines[0].split()
    if len(head) != 3 or head[0] != "repo" or not _REPO.match(head[1]) or not _REVISION.match(
        head[2]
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


def fetch(repo: str, revision: str, entries: list[tuple[str, str]], dest: Path) -> None:
    for digest, path in entries:
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{repo}/resolve/{revision}/{path}"
        sha = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as out:  # noqa: S310 (fixed https host)
            while block := response.read(_CHUNK):
                sha.update(block)
                out.write(block)
        if sha.hexdigest() != digest:
            target.unlink()
            msg = f"SHA-256 mismatch for {path}"
            raise SystemExit(msg)
        sys.stdout.write(f"ok {path}\n")


def main() -> None:
    manifest, dest = Path(sys.argv[1]), Path(sys.argv[2])
    repo, revision, entries = parse(manifest.read_text(encoding="utf-8"))
    fetch(repo, revision, entries, dest)


if __name__ == "__main__":
    main()
