"""The store check of the loader, the mover and the development tools (store_check)."""

import os
from pathlib import Path

import pytest

from lease_rag.ingestion import loader, mover, register, store_check
from lease_rag.ingestion.store_check import (
    MISSING,
    NOT_LISTABLE,
    NOT_WRITABLE,
    UNREADABLE_FILES,
    StoreState,
    WrongStoreUser,
    check_store,
    require_store_user,
)

NAME = "ab" * 32 + ".pdf"


def _store(tmp_path: Path, files: int = 2) -> Path:
    store = tmp_path / "store"
    store.mkdir()
    for index in range(files):
        (store / f"{index:064x}.pdf").write_bytes(b"%PDF-")
    return store


def test_a_store_that_can_be_read_is_usable_and_counts_its_files(tmp_path: Path) -> None:
    state = check_store(_store(tmp_path), write=False)
    assert state.usable
    assert state.files == 2
    assert state.line("loader", "read") == "loader: the store can be read (2 files)"


def test_a_writer_tries_a_file_and_leaves_nothing_behind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    state = check_store(store, write=True)
    assert state.usable
    assert sorted(p.name for p in store.iterdir()) == [f"{i:064x}.pdf" for i in range(2)]


def test_a_missing_store_is_not_usable(tmp_path: Path) -> None:
    state = check_store(tmp_path / "absent", write=False)
    assert state.reason == MISSING
    assert "not started" in state.line("loader", "read")


def test_a_store_below_a_directory_that_cannot_be_passed_is_not_usable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(self: Path) -> bool:
        raise PermissionError

    monkeypatch.setattr(Path, "is_dir", refused)
    state = check_store(tmp_path / "store", write=False)
    assert state.reason == NOT_LISTABLE
    assert "not started" in state.line("loader", "read")


def test_an_empty_store_that_cannot_be_entered_is_not_usable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path, files=0)
    real = os.access

    def access(path: object, mode: int) -> bool:  # mode 0400: listed, not entered
        return not (str(path) == str(store) and mode & os.X_OK) and real(str(path), mode)

    monkeypatch.setattr(store_check.os, "access", access)
    state = check_store(store, write=False)
    assert state.reason == NOT_LISTABLE and state.files == 0


def test_files_the_process_cannot_read_are_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path, files=3)
    real = os.access

    def access(path: object, mode: int) -> bool:  # the files of another user, mode 0600
        return not str(path).endswith(f"{1:064x}.pdf") and real(str(path), mode)

    monkeypatch.setattr(store_check.os, "access", access)
    state = check_store(store, write=False)
    assert state.reason == UNREADABLE_FILES
    assert (state.unreadable, state.files) == (1, 3)
    line = state.line("loader", "read")
    assert "unreadable_files: 1 of 3 files" in line
    assert ".pdf" not in line  # no file name in a log line


def test_a_store_that_refuses_a_new_file_is_not_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(**_: object) -> tuple[int, str]:
        raise PermissionError

    monkeypatch.setattr(store_check.tempfile, "mkstemp", refuse)
    state = check_store(_store(tmp_path), write=True)
    assert state.reason == NOT_WRITABLE
    assert "cannot be written (not_writable" in state.line("mover", "written")


def test_the_line_names_the_two_users() -> None:
    state = StoreState(40, UNREADABLE_FILES, 40, process_uid=10001, owner_uid=0)
    assert state.line("loader", "read") == (
        "loader not started: the store cannot be read (unreadable_files: 40 of 40 files; "
        "process uid 10001, store owner uid 0)"
    )


@pytest.mark.parametrize(("uid", "owner"), [(0, 0), (0, 10001), (1000, 10001)])
def test_a_tool_refuses_root_and_any_user_but_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uid: int, owner: int
) -> None:
    store = _store(tmp_path)
    monkeypatch.setattr(store_check, "process_uid", lambda: uid)
    monkeypatch.setattr(store_check, "_owner_of", lambda _: owner)
    with pytest.raises(WrongStoreUser):
        require_store_user(store)


def test_a_tool_run_as_the_owner_may_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    monkeypatch.setattr(store_check, "process_uid", lambda: 10001)
    monkeypatch.setattr(store_check, "_owner_of", lambda _: 10001)
    require_store_user(store)


def test_a_platform_without_user_ids_is_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_check, "process_uid", lambda: None)
    require_store_user(_store(tmp_path))


def test_the_loader_does_not_start_on_a_store_it_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LEASE_DB_INGEST_PASSWORD", "x")
    monkeypatch.setenv("LEASE_DB_NAME", "x")
    monkeypatch.setenv("LEASE_DB_HOST", "db")
    monkeypatch.setenv("LEASE_STORE_DIR", str(tmp_path / "absent"))
    monkeypatch.setattr(loader, "configure_logging", lambda _: None)
    with caplog.at_level("INFO"):
        assert loader.main() == 1
    assert [r.getMessage() for r in caplog.records if "store" in r.getMessage()] == [
        "loader not started: the store cannot be read (missing: 0 files; "
        f"process uid {store_check._shown(store_check.process_uid())}, store owner uid unknown)"
    ]


def test_the_mover_does_not_start_on_a_store_it_cannot_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    monkeypatch.setenv("LEASE_DB_MOVER_PASSWORD", "x")
    monkeypatch.setenv("LEASE_DB_NAME", "x")
    monkeypatch.setenv("LEASE_DB_HOST", "db")
    monkeypatch.setenv("LEASE_STORE_DIR", str(tmp_path / "absent"))
    monkeypatch.setattr(mover, "configure_logging", lambda _: None)
    with caplog.at_level("INFO"):
        assert mover.main() == 1
    assert any(
        r.getMessage().startswith("mover not started: the store cannot be written (missing")
        for r in caplog.records
    )


def test_register_refuses_to_write_the_store_as_the_wrong_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _store(tmp_path)
    monkeypatch.setenv("LEASE_ENVIRONMENT", "development")
    monkeypatch.setenv("LEASE_DB_FETCH_PASSWORD", "x")
    monkeypatch.setenv("LEASE_DB_NAME", "x")
    monkeypatch.setenv("LEASE_DB_HOST", "db")
    monkeypatch.setenv("LEASE_STORE_DIR", str(store))
    monkeypatch.setattr(store_check, "process_uid", lambda: 0)
    monkeypatch.setattr(store_check, "_owner_of", lambda _: 10001)
    assert register.main(["--item", "dev:a", str(tmp_path / "a.pdf")]) == 2
    assert "runs as uid 0 and the file store belongs to uid 10001" in capsys.readouterr().err
    assert sorted(p.name for p in store.iterdir()) == [f"{i:064x}.pdf" for i in range(2)]
