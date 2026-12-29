"""Can this process use the file store? Asked once at start by the loader and the mover, and
before a development tool writes into it.

The store is one directory of ``<sha256>.pdf`` files that belong to the service user (compose:
uid 10001). Files written by another user, for example by a tool started as root in a plain
container, are private to that user (mode 0600): the loader then cannot read them and every job
of theirs dies, and the mover cannot add a file. The check finds that before a job is claimed.

Nothing here logs a file name or a path below the store.
"""

import contextlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# Reasons, as they appear in the log line.
MISSING: Final = "missing"
NOT_LISTABLE: Final = "not_listable"
UNREADABLE_FILES: Final = "unreadable_files"
NOT_WRITABLE: Final = "not_writable"


@dataclass(frozen=True)
class StoreState:
    """``reason`` is ``None`` when the store can be used."""

    files: int
    reason: str | None = None
    unreadable: int = 0
    process_uid: int | None = None
    owner_uid: int | None = None

    @property
    def usable(self) -> bool:
        return self.reason is None

    def line(self, service: str, use: str) -> str:
        """The one log line of the start: what was checked and what was found."""
        if self.usable:
            return f"{service}: the store can be {use} ({self.files} files)"
        detail = (
            f"{self.unreadable} of {self.files} files"
            if self.reason == UNREADABLE_FILES
            else f"{self.files} files"
        )
        return (
            f"{service} not started: the store cannot be {use} ({self.reason}: {detail}; "
            f"process uid {_shown(self.process_uid)}, store owner uid {_shown(self.owner_uid)})"
        )


def _shown(uid: int | None) -> str:
    return "unknown" if uid is None else str(uid)


def process_uid() -> int | None:
    """The effective user of this process; ``None`` where the platform has none (Windows)."""
    geteuid = getattr(os, "geteuid", None)
    return int(geteuid()) if callable(geteuid) else None


def _owner_of(store_dir: Path) -> int | None:
    """The user the store belongs to; ``None`` where it cannot be told."""
    try:
        return store_dir.stat().st_uid if process_uid() is not None else None
    except OSError:
        return None


def check_store(store_dir: Path, *, write: bool) -> StoreState:
    """A reader must be able to read every stored file; a writer must be able to add one (it
    is tried with a temporary file, removed at once)."""
    uid = process_uid()
    try:
        found = store_dir.is_dir()
    except OSError:
        # A parent directory this user cannot pass: the store is there, and out of reach.
        return StoreState(0, NOT_LISTABLE, process_uid=uid)
    if not found:
        return StoreState(0, MISSING, process_uid=uid)
    owner = _owner_of(store_dir)
    try:
        names = [entry.name for entry in os.scandir(store_dir) if entry.name.endswith(".pdf")]
    except OSError:
        return StoreState(0, NOT_LISTABLE, process_uid=uid, owner_uid=owner)
    # Listing needs "read"; opening a file in it needs "search" as well. An empty store that
    # can be listed and not entered would pass the file check below with nothing to check.
    if not os.access(store_dir, os.R_OK | os.X_OK):
        return StoreState(len(names), NOT_LISTABLE, process_uid=uid, owner_uid=owner)
    if write:
        try:
            handle, name = tempfile.mkstemp(dir=store_dir, prefix=".check-", suffix=".tmp")
        except OSError:
            return StoreState(len(names), NOT_WRITABLE, process_uid=uid, owner_uid=owner)
        os.close(handle)
        with contextlib.suppress(OSError):
            Path(name).unlink()
    else:
        unreadable = sum(1 for name in names if not os.access(store_dir / name, os.R_OK))
        if unreadable:
            return StoreState(len(names), UNREADABLE_FILES, unreadable, uid, owner)
    return StoreState(len(names), process_uid=uid, owner_uid=owner)


class WrongStoreUser(RuntimeError):
    """A development tool was about to write the store as a user its services cannot follow."""

    def __init__(self, uid: int, owner: int) -> None:
        super().__init__(
            f"this command runs as uid {uid} and the file store belongs to uid {owner}: files "
            "written now could not be read by the loader. Run it as the user of the ingestion "
            "services (compose: --user 10001:10001), on a store that belongs to that user"
        )


def require_store_user(store_dir: Path) -> None:
    """For the development tools that write the store (register, the evaluation, the demo
    corpus). Refuses root, and any user other than the store's owner. A platform without user
    IDs (Windows) is not checked: its files carry no owner a container would refuse."""
    uid = process_uid()
    owner = _owner_of(store_dir)
    if uid is None or owner is None:
        return
    if uid == 0 or uid != owner:
        raise WrongStoreUser(uid, owner)
