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


def violations(name_status_z: str) -> list[str]:
    """Entries of ``git diff --name-status -z`` that touch an existing migration (anything but A).

    NUL-separated fields keep paths unquoted: without ``-z`` Git quotes and escapes a path with
    non-ASCII characters (for example an Arabic digit), and a prefix check would miss it.
    """
    found = []
    fields = name_status_z.split("\0")
    i = 0
    while i < len(fields):
        status = fields[i]
        i += 1
        if not status:
            continue
        count = 2 if status[0] in "RC" else 1
        paths = fields[i : i + count]
        i += count
        if status != "A" and any(p.startswith(MIGRATIONS) for p in paths):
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
    try:
        diff = subprocess.run(  # noqa: S603
            [git, "diff", "--name-status", "-z", "--find-renames", base, "HEAD", "--", MIGRATIONS],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except UnicodeDecodeError:
        # Fail closed: the migrator accepts only ASCII names ([0-9]{4}_*.sql) anyway.
        sys.stdout.write(
            "A file name under migrations/ is not valid UTF-8; migration names must be ASCII "
            "([0-9]{4}_name.sql).\n"
        )
        return 1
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
