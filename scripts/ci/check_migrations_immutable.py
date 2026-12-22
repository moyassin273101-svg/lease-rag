"""Fail when a pull request modifies, renames or deletes a migration that already exists on the
base branch (F-136). Applied migrations are immutable: a database that applied the old file keeps
it, and the migrator refuses the changed checksum. Change the schema with a NEW migration.

Run: python scripts/ci/check_migrations_immutable.py <base-sha>   (stdlib only)
"""

from __future__ import annotations

import shutil
import subprocess
import sys

MIGRATIONS = "migrations/"


def violations(name_status: str) -> list[str]:
    """Lines of ``git diff --name-status`` that touch an existing migration (anything but A)."""
    found = []
    for line in name_status.splitlines():
        if not line.strip():
            continue
        status, *paths = line.split("\t")
        touched = [p for p in paths if p.startswith(MIGRATIONS)]
        if touched and status != "A":
            found.append(f"{status} {' -> '.join(paths)}")
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: check_migrations_immutable.py <base-sha>\n")
        return 2
    git = shutil.which("git")
    if git is None:
        sys.stderr.write("git not found\n")
        return 2
    # Fixed argument lists, no shell; the base SHA comes from the pull request event.
    base = subprocess.run(  # noqa: S603
        [git, "merge-base", argv[1], "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    diff = subprocess.run(  # noqa: S603
        [git, "diff", "--name-status", "--find-renames", base, "HEAD", "--", MIGRATIONS],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    found = violations(diff)
    if found:
        sys.stdout.write("Existing migrations must not change (write a new migration):\n")
        for line in found:
            sys.stdout.write(f"  {line}\n")
        return 1
    sys.stdout.write("Migrations: only new files.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
