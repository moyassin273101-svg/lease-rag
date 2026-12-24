"""scripts/embedder/fetch_model.py: files come from a cache only when they match the lock, and a
failed download is tried again (no network here: the download is a stand-in)."""

import hashlib
import importlib.util
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "embedder" / "fetch_model.py"
_spec = importlib.util.spec_from_file_location("fetch_model", _SCRIPT)
assert _spec is not None
assert _spec.loader is not None
fetch_model: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_model)

GOOD = b"model bytes"
SHA = hashlib.sha256(GOOD).hexdigest()
ENTRIES = [(SHA, "sub/model.bin")]


class Download:
    def __init__(self, *outcomes: bytes | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self, repo: str, revision: str, path: str, target: Path) -> None:
        assert (repo, revision, path) == ("o/n", "a" * 40, "sub/model.bin")
        outcome = self.outcomes[self.calls]
        self.calls += 1
        if isinstance(outcome, Exception):
            target.write_bytes(b"partial")
            raise outcome
        target.write_bytes(outcome)


def run(dest: Path, cache: Path | None, download: Download) -> list[float]:
    pauses: list[float] = []
    fetch_model.fetch("o/n", "a" * 40, ENTRIES, dest, cache, download, pauses.append)
    return pauses


def test_a_matching_cached_file_is_used_without_a_download(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    (cache / "sub").mkdir(parents=True)
    (cache / "sub" / "model.bin").write_bytes(GOOD)
    download = Download()
    run(tmp_path / "dest", cache, download)
    assert download.calls == 0
    assert (tmp_path / "dest" / "sub" / "model.bin").read_bytes() == GOOD


def test_a_cached_file_that_does_not_match_is_downloaded_again(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    (cache / "sub").mkdir(parents=True)
    (cache / "sub" / "model.bin").write_bytes(b"something else")
    download = Download(GOOD)
    run(tmp_path / "dest", cache, download)
    assert download.calls == 1
    assert (tmp_path / "dest" / "sub" / "model.bin").read_bytes() == GOOD


def test_a_file_already_in_place_is_kept_only_when_it_matches(tmp_path: Path) -> None:
    dest = tmp_path / "dest"
    (dest / "sub").mkdir(parents=True)
    (dest / "sub" / "model.bin").write_bytes(GOOD)
    download = Download(GOOD)
    run(dest, None, download)
    assert download.calls == 0
    (dest / "sub" / "model.bin").write_bytes(b"changed")
    run(dest, None, download)
    assert download.calls == 1
    assert (dest / "sub" / "model.bin").read_bytes() == GOOD


def test_a_failed_download_is_tried_again(tmp_path: Path) -> None:
    download = Download(TimeoutError(), ConnectionResetError(), GOOD)
    pauses = run(tmp_path / "dest", None, download)
    assert download.calls == 3
    assert pauses == [5.0, 10.0]
    assert (tmp_path / "dest" / "sub" / "model.bin").read_bytes() == GOOD


def test_the_build_fails_after_the_last_attempt_and_leaves_no_partial_file(tmp_path: Path) -> None:
    download = Download(*[TimeoutError()] * 4)
    with pytest.raises(SystemExit, match="download failed for sub/model"):
        run(tmp_path / "dest", None, download)
    assert download.calls == 4
    assert not (tmp_path / "dest" / "sub" / "model.bin").exists()


def test_a_download_with_another_checksum_fails_the_build(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="SHA-256 mismatch"):
        run(tmp_path / "dest", None, Download(b"tampered"))
    assert not (tmp_path / "dest" / "sub" / "model.bin").exists()
