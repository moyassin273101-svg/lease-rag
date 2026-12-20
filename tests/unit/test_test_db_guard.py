"""The database tests refuse a database that is not marked as a test database.

They delete sessions, grants and other rows after every test; run against a demo database they
log its users out on every click (the project lead's local test, 2026-12-20). The marker is a
database-level setting that only the superuser sets with scripts/dev/mark-test-db.sh.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Final

import pytest
import yaml

ROOT: Final = Path(__file__).resolve().parents[2]


def dbsupport() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dbsupport_guard", ROOT / "tests/db/dbsupport.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("value", [None, "", "off", "true", "ON "])
def test_an_unmarked_database_is_refused(value: str | None) -> None:
    refusal = dbsupport().refusal_for_marker(value)
    assert refusal is not None
    assert "mark-test-db.sh" in refusal


def test_a_marked_database_is_accepted() -> None:
    assert dbsupport().refusal_for_marker("on") is None


def test_the_check_runs_on_the_first_connection_before_any_reset() -> None:
    conftest = (ROOT / "tests/db/conftest.py").read_text(encoding="utf-8")
    connect = conftest.index("def _connect(")
    check = conftest.index("refusal_for_marker(", connect)
    assert check < conftest.index("def owner(")  # the owner's reset needs a connection first
    assert "pytest.exit(refusal" in conftest


def test_ci_marks_its_database_before_pytest_and_the_e2e_stack_is_not_marked() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    runs = {name: [str(step.get("run", "")) for step in job["steps"]] for name, job in jobs.items()}
    quality = next(steps for steps in runs.values() if any("pytest -rs" in r for r in steps))
    mark = next(i for i, r in enumerate(quality) if "mark-test-db.sh" in r)
    assert mark < next(i for i, r in enumerate(quality) if "pytest -rs" in r)
    e2e = next(steps for steps in runs.values() if any("test:e2e" in r for r in steps))
    assert not any("mark-test-db.sh" in r for r in e2e)
