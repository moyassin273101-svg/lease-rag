"""Unit tests for scripts/ci/check_migrations_immutable.py (stdlib unittest, F-136)."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci" / "check_migrations_immutable.py"
_spec = importlib.util.spec_from_file_location("check_migrations_immutable", SCRIPT)
assert _spec is not None and _spec.loader is not None
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class Violations(unittest.TestCase):
    def test_a_new_migration_passes(self) -> None:
        self.assertEqual(check.violations("A\tmigrations/0032_new.sql\n"), [])

    def test_a_modified_migration_fails(self) -> None:
        self.assertEqual(
            check.violations("M\tmigrations/0022_current_version.sql\n"),
            ["M migrations/0022_current_version.sql"],
        )

    def test_a_deleted_or_renamed_migration_fails(self) -> None:
        diff = "D\tmigrations/0001_a.sql\nR100\tmigrations/0002_b.sql\tmigrations/0002_c.sql\n"
        self.assertEqual(
            check.violations(diff),
            ["D migrations/0001_a.sql", "R100 migrations/0002_b.sql -> migrations/0002_c.sql"],
        )

    def test_other_files_are_ignored(self) -> None:
        self.assertEqual(check.violations("M\tsrc/x.py\nD\tdocs/y.md\n"), [])


if __name__ == "__main__":
    unittest.main()
