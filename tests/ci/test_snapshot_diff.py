"""Unit tests for scripts/ci/snapshot_diff.py (stdlib unittest).

Run: python -m unittest discover -s tests/ci -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci" / "snapshot_diff.py"
_spec = importlib.util.spec_from_file_location("snapshot_diff", SCRIPT)
assert _spec is not None and _spec.loader is not None
snapshot_diff = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snapshot_diff)


def _role(
    name: str, *, login: bool = False, settings: list[str] | None = None
) -> dict[str, object]:
    return {
        "rolname": name,
        "rolsuper": False,
        "rolcanlogin": login,
        "rolbypassrls": False,
        "settings": settings or [],
    }


BASE = {
    "roles": [_role("lease_app", login=True), _role("lease_app_rw")],
    "tables": [
        {"name": "app.contracts", "owner": "lease_db_owner", "rls": True, "acl": ["a=r/o"]},
    ],
    "policies": [
        {"table": "app.contracts", "name": "contracts_app_select", "cmd": "SELECT", "using": "x"},
    ],
    "functions": [{"name": "authz.f(p uuid)", "owner": "d", "acl": ["d=X/d"]}],
}


class SummaryTest(unittest.TestCase):
    def test_no_change(self) -> None:
        self.assertEqual(
            snapshot_diff.summarize(BASE, BASE), "## Security snapshot\n\nNo change.\n"
        )

    def test_added_removed_and_changed_entries_per_section(self) -> None:
        new = json.loads(json.dumps(BASE))
        new["roles"].append(_role("lease_bootstrap", login=True))
        new["roles"][1]["rolbypassrls"] = True
        new["functions"] = []
        new["tables"][0]["acl"] = ["a=r/o", "b=ar/o"]
        text = snapshot_diff.summarize(BASE, new)
        self.assertIn("### Roles and role attributes (+1 -0 ~1)", text)
        self.assertIn("- **added** `lease_bootstrap`", text)
        self.assertIn("  - rolcanlogin: `true`", text)
        self.assertIn("- **changed** `lease_app_rw`", text)
        self.assertIn("  - rolbypassrls: `false` -> `true`", text)
        self.assertIn("### Functions (+0 -1 ~0)", text)
        self.assertIn("- **removed** `authz.f(p uuid)`", text)
        # A grant change names the grant, not the whole list.
        self.assertIn("  - acl: + `b=ar/o`", text)
        self.assertNotIn("Policies", text)

    def test_a_removed_grant_is_listed(self) -> None:
        new = json.loads(json.dumps(BASE))
        new["tables"][0]["acl"] = []
        text = snapshot_diff.summarize(BASE, new)
        self.assertIn("  - acl: - `a=r/o`", text)

    def test_a_changed_policy_is_named_by_table_and_name(self) -> None:
        new = json.loads(json.dumps(BASE))
        new["policies"][0]["using"] = "y"
        text = snapshot_diff.summarize(BASE, new)
        self.assertIn("- **changed** `app.contracts: contracts_app_select`", text)
        self.assertIn('  - using: `"x"` -> `"y"`', text)

    def test_long_values_are_shortened(self) -> None:
        new = json.loads(json.dumps(BASE))
        new["policies"][0]["using"] = "z" * 1000
        text = snapshot_diff.summarize(BASE, new)
        self.assertIn("...", text)
        self.assertLess(max(len(line) for line in text.splitlines()), 700)

    def test_output_is_ascii(self) -> None:
        new = json.loads(json.dumps(BASE))
        new["roles"] = []
        snapshot_diff.summarize(BASE, new).encode("ascii")


class MainTest(unittest.TestCase):
    def _run(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = snapshot_diff.main(list(args))
        return code, out.getvalue()

    def test_files_are_compared(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder, "old.json"), Path(folder, "new.json")
            old.write_text(json.dumps(BASE), encoding="utf-8")
            changed = json.loads(json.dumps(BASE))
            changed["roles"].pop()
            new.write_text(json.dumps(changed), encoding="utf-8")
            code, text = self._run(str(old), str(new))
        self.assertEqual(code, 0)
        self.assertIn("- **removed** `lease_app_rw`", text)

    def test_a_missing_old_snapshot_lists_everything_as_added(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            new = Path(folder, "new.json")
            new.write_text(json.dumps(BASE), encoding="utf-8")
            code, text = self._run(str(Path(folder, "absent.json")), str(new))
        self.assertEqual(code, 0)
        self.assertIn("- **added** `lease_app`", text)

    def test_bad_input_and_usage(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder, "bad.json")
            bad.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(self._run(str(bad), str(bad))[0], 2)
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(self._run(str(bad), str(bad))[0], 2)
        self.assertEqual(self._run("only-one")[0], 2)


if __name__ == "__main__":
    unittest.main()
