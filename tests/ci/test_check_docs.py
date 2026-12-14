"""Unit tests for scripts/ci/check_docs.py (stdlib unittest).

Run: python -m unittest discover -s tests/ci -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci" / "check_docs.py"
_spec = importlib.util.spec_from_file_location("check_docs", SCRIPT)
assert _spec is not None and _spec.loader is not None
check_docs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_docs)

DB_SECURITY = """\
# Database security

## 15. Security testing

| # | Test | Level |
|---|---|---|
| T1 | first | SQL |
| T2 | second | SQL |
| T3 | third | SQL |

## 16. Open business decisions

| ID | Question |
|---|---|
| OPEN-1 | One organization? |
| OPEN-2 | Access granularity? |
"""

ARCHITECTURE = """\
# Architecture

## 9. Architecture decisions (open)

| ID | Question |
|---|---|
| ARCH-1 | OCR approach |
"""

CLAUDE_MD = """\
# Project

See [security](docs/security/database-security.md#15-security-testing) and **[OPEN-1]**.
Decision ADR-0001 and question ARCH-1.
"""


class CheckDocsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("docs/security/database-security.md", DB_SECURITY)
        self.write("docs/architecture/architecture-and-build-plan.md", ARCHITECTURE)
        self.write("docs/adr/0001-first-decision.md", "# 0001 — First decision\n")
        self.write("CLAUDE.md", CLAUDE_MD)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, relative: str, content: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content), encoding="utf-8")

    def errors(self) -> list[str]:
        found: list[str] = check_docs.run(self.root)
        return found

    def exit_code(self) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            code: int = check_docs.main(["check_docs.py", str(self.root)])
            return code

    def test_valid_tree_passes(self) -> None:
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.exit_code(), 0)

    def test_broken_link(self) -> None:
        self.write("HANDOFF.md", "See [missing](docs/nope.md).\n")
        errors = self.errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("broken link 'docs/nope.md'", errors[0])
        self.assertTrue(errors[0].startswith("HANDOFF.md:1:"))
        self.assertEqual(self.exit_code(), 1)

    def test_broken_anchor(self) -> None:
        self.write("HANDOFF.md", "See [tests](docs/security/database-security.md#99-nothing).\n")
        errors = self.errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("broken anchor", errors[0])

    def test_anchor_in_same_file_and_unicode_heading(self) -> None:
        self.write(
            "docs/notes.md",
            "# Notes — عقود\n\n## Two `code` words\n\n[a](#two-code-words) [b](#notes--عقود)\n",
        )
        self.assertEqual(self.errors(), [])

    def test_links_in_code_are_ignored(self) -> None:
        self.write("docs/notes.md", "`[x](missing.md)`\n\n```\n[y](missing.md)\n```\n")
        self.assertEqual(self.errors(), [])

    def test_undefined_open_id(self) -> None:
        self.write("HANDOFF.md", "Blocked by **[OPEN-7]**.\n")
        errors = self.errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("OPEN-7 is not defined", errors[0])

    def test_undefined_arch_id(self) -> None:
        self.write("HANDOFF.md", "See ARCH-4.\n")
        self.assertIn("ARCH-4 is not defined", "\n".join(self.errors()))

    def test_undefined_adr(self) -> None:
        self.write("HANDOFF.md", "Per ADR-0009.\n")
        self.assertIn("ADR-0009 has no file", "\n".join(self.errors()))

    def test_id_defined_twice(self) -> None:
        self.write(
            "docs/security/database-security.md",
            DB_SECURITY + "| OPEN-2 | duplicate row |\n",
        )
        self.assertIn("OPEN-2 defined 2 times", "\n".join(self.errors()))

    def test_duplicate_t_number(self) -> None:
        self.write(
            "docs/security/database-security.md",
            DB_SECURITY.replace("| T3 | third", "| T2 | third"),
        )
        self.assertIn("T2 duplicated", "\n".join(self.errors()))

    def test_gap_in_t_numbers(self) -> None:
        self.write(
            "docs/security/database-security.md",
            DB_SECURITY.replace("| T2 | second | SQL |\n", ""),
        )
        self.assertIn("missing T2", "\n".join(self.errors()))

    def test_t_rows_outside_section_15_are_ignored(self) -> None:
        self.write(
            "docs/security/database-security.md",
            DB_SECURITY + "\n## 17. Risks\n\n| T9 | not a test row |\n",
        )
        self.assertEqual(self.errors(), [])

    def test_claude_md_line_limit(self) -> None:
        self.write("CLAUDE.md", CLAUDE_MD + "line\n" * 116)  # 4 + 116 = 120 lines
        self.assertIn("120 lines; must stay under 120", "\n".join(self.errors()))
        self.write("CLAUDE.md", CLAUDE_MD + "line\n" * 115)  # 119 lines
        self.assertEqual(self.errors(), [])


if __name__ == "__main__":
    unittest.main()
