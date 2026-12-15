#!/usr/bin/env python3
"""Readable summary of a change to the database security snapshot (stdlib only, Python 3.12).

The snapshot (tests/db/snapshots/security.json, test T14) pins roles, memberships, grants,
policies, functions and default privileges. When a pull request changes it, this script prints
what was added, removed and changed, section by section, as Markdown for the job summary
(finding F-62). It reads two files and prints; it never connects to anything.

Usage: python scripts/ci/snapshot_diff.py OLD.json NEW.json
       OLD may be "-" or a missing file (the snapshot is new): everything is "added".
Exit code 0 always when both inputs parse; 2 for unreadable input.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

Entry = dict[str, Any]

# How one entry of each section is named. A section not listed here is compared as a whole.
KEYS: dict[str, Callable[[Entry], str]] = {
    "roles": lambda e: str(e["rolname"]),
    "memberships": lambda e: f"{e['member']} in {e['role']}",
    "database": lambda e: "database",
    "schemas": lambda e: str(e["schema"]),
    "tables": lambda e: str(e["name"]),
    "columns": lambda e: str(e["name"]),
    "policies": lambda e: f"{e['table']}: {e['name']}",
    "functions": lambda e: str(e["name"]),
    "default_privileges": lambda e: (
        f"{e['role']} {e['schema'] or '(all schemas)'} {e['object_type']}"
    ),
}
TITLES = {
    "roles": "Roles and role attributes",
    "memberships": "Role memberships",
    "database": "Database privileges",
    "schemas": "Schema privileges",
    "tables": "Tables (owner, RLS, grants)",
    "columns": "Column grants",
    "policies": "RLS policies",
    "functions": "Functions",
    "default_privileges": "Default privileges",
}
# A field shown as its added and removed items rather than as old -> new.
LIST_FIELDS = {"acl", "settings", "roles"}
MAX_VALUE = 300


def _short(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 3] + "..."


def _index(section: str, entries: Iterable[Entry]) -> dict[str, Entry]:
    key: Callable[[Entry], str] = KEYS.get(section, _short)
    return {key(entry): entry for entry in entries}


def _fields(entry: Entry) -> list[str]:
    """An added entry, field by field."""
    lines = []
    for field in sorted(entry):
        value = entry[field]
        if field in LIST_FIELDS and isinstance(value, list):
            shown = ", ".join(f"`{item}`" for item in sorted(value)) or "(none)"
            lines.append(f"  - {field}: {shown}")
        else:
            lines.append(f"  - {field}: `{_short(value)}`")
    return lines


def _field_changes(old: Entry, new: Entry) -> list[str]:
    lines = []
    for field in sorted(set(old) | set(new)):
        before, after = old.get(field), new.get(field)
        if before == after:
            continue
        if (
            field in LIST_FIELDS
            and isinstance(before or [], list)
            and isinstance(after or [], list)
        ):
            gone = sorted(set(before or []) - set(after or []))
            came = sorted(set(after or []) - set(before or []))
            parts = [f"+ `{item}`" for item in came] + [f"- `{item}`" for item in gone]
            lines.append(f"  - {field}: " + ", ".join(parts))
        else:
            lines.append(f"  - {field}: `{_short(before)}` -> `{_short(after)}`")
    return lines


def diff_section(section: str, old: list[Entry], new: list[Entry]) -> list[str]:
    """Markdown lines for one section; empty when nothing changed."""
    before, after = _index(section, old), _index(section, new)
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(name for name in set(before) & set(after) if before[name] != after[name])
    if not (added or removed or changed):
        return []
    lines = [
        f"### {TITLES.get(section, section)} (+{len(added)} -{len(removed)} ~{len(changed)})",
        "",
    ]
    for name in added:
        lines.append(f"- **added** `{name}`")
        lines.extend(_fields(after[name]))
    for name in removed:
        lines.append(f"- **removed** `{name}`")
    for name in changed:
        lines.append(f"- **changed** `{name}`")
        lines.extend(_field_changes(before[name], after[name]))
    lines.append("")
    return lines


def summarize(old: dict[str, list[Entry]], new: dict[str, list[Entry]]) -> str:
    sections = list(new) + [name for name in old if name not in new]
    body: list[str] = []
    for section in sections:
        body.extend(diff_section(section, old.get(section, []), new.get(section, [])))
    if not body:
        return "## Security snapshot\n\nNo change.\n"
    return "## Security snapshot changes\n\n" + "\n".join(body)


def _load(path: str) -> dict[str, list[Entry]]:
    if path == "-" or not Path(path).exists():
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        msg = f"{path}: the snapshot must be a JSON object"
        raise ValueError(msg)
    return data


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write(__doc__ or "")
        return 2
    try:
        old, new = _load(argv[0]), _load(argv[1])
    except (OSError, ValueError) as error:
        sys.stderr.write(f"snapshot_diff: {error}\n")
        return 2
    sys.stdout.write(summarize(old, new))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
