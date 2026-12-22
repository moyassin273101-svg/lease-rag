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


ROLE_OID: Final = 16384  # any role: a role-level setting has setrole <> 0


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"setrole": 0, "setconfig": ["lease.test_database=off"]}],
        [{"setrole": 0, "setconfig": ["lease.test_database=true"]}],
        [{"setrole": 0, "setconfig": None}],
        # ALTER ROLE ... SET or ALTER ROLE ... IN DATABASE ... SET: current_setting() would say
        # "on" in that role's sessions, but the database itself is not marked.
        [{"setrole": ROLE_OID, "setconfig": ["lease.test_database=on"]}],
    ],
    ids=["no-settings", "off", "not-on", "null-config", "role-level-only"],
)
def test_an_unmarked_database_stops_the_run_before_anything_else(rows: list[dict]) -> None:
    support = dbsupport()
    calls: list[str] = []

    def fetch(statement: str) -> list[dict]:
        assert statement == support.DATABASE_SETTINGS_QUERY
        calls.append("fetch")
        return rows

    def close() -> None:
        calls.append("close")

    # The real pytest.exit: it raises, so nothing after the guard (the owner's reset) can run.
    with pytest.raises(pytest.exit.Exception) as stopped:
        support.refuse_unmarked_database(fetch, close)
    assert stopped.value.returncode == 4
    assert "mark-test-db.sh" in str(stopped.value)
    assert calls == ["fetch", "close"]


def test_a_database_level_marker_is_accepted() -> None:
    support = dbsupport()
    rows = [
        {"setrole": ROLE_OID, "setconfig": ["search_path=x"]},
        {"setrole": 0, "setconfig": ["lease.other=1", "lease.test_database=on"]},
    ]
    calls: list[str] = []
    support.refuse_unmarked_database(lambda _statement: rows, lambda: calls.append("close"))
    assert calls == []


def test_the_guard_reads_the_database_setting_not_the_session_value() -> None:
    query = dbsupport().DATABASE_SETTINGS_QUERY
    assert "pg_db_role_setting" in query
    assert "current_database()" in query
    assert "current_setting" not in query


def test_extra_the_check_runs_on_the_first_connection_before_any_reset() -> None:
    conftest = (ROOT / "tests/db/conftest.py").read_text(encoding="utf-8")
    connect = conftest.index("def _connect(")
    check = conftest.index("refuse_unmarked_database(sql.fetch", connect)
    assert check < conftest.index("def owner(")  # the owner's reset needs a connection first


def test_ci_marks_its_database_before_pytest_and_the_e2e_stack_is_not_marked() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    runs = {name: [str(step.get("run", "")) for step in job["steps"]] for name, job in jobs.items()}
    quality = next(steps for steps in runs.values() if any("pytest -rs" in r for r in steps))
    mark = next(i for i, r in enumerate(quality) if "mark-test-db.sh" in r)
    assert mark < next(i for i, r in enumerate(quality) if "pytest -rs" in r)
    e2e = next(steps for steps in runs.values() if any("test:e2e" in r for r in steps))
    assert not any("mark-test-db.sh" in r for r in e2e)


EVAL_ENV: Final = {"LEASE_LIVE_AGENT_EVAL": "1", "LEASE_ENVIRONMENT": "development"}


@pytest.mark.parametrize("environment", ["development", "test"])
def test_show_raw_runs_in_the_live_eval_on_a_marked_test_database(environment: str) -> None:
    env = {**EVAL_ENV, "LEASE_ENVIRONMENT": environment}
    assert dbsupport().show_raw_refusal(env, marked=True) is None


@pytest.mark.parametrize(
    ("env", "marked"),
    [
        (EVAL_ENV, False),  # demo or dev database
        ({**EVAL_ENV, "LEASE_ENVIRONMENT": "production"}, True),
        ({"LEASE_LIVE_AGENT_EVAL": "1"}, True),  # no environment
        ({"LEASE_ENVIRONMENT": "development"}, True),  # not the live eval
    ],
)
def test_show_raw_is_refused_outside_the_eval_on_a_test_database(
    env: dict[str, str], marked: bool
) -> None:
    assert dbsupport().show_raw_refusal(env, marked=marked) is not None


def test_the_eval_stops_at_once_on_a_429() -> None:
    after = dbsupport().eval_after_error
    assert after(["ChatModelUnavailable: status 429"], 0) == "stop"
    assert after(["ChatModelUnavailable: status 429"], 1) == "stop"


def test_the_eval_retries_a_transient_error_at_most_twice() -> None:
    after = dbsupport().eval_after_error
    assert after(["ChatModelUnavailable: status 503"], 0) == "retry"
    assert after(["ChatModelUnavailable: status 503"], 1) == "retry"
    assert after(["ChatModelUnavailable: status 503"], 2) == "give_up"
    assert after([], 2) == "give_up"  # an error event without an adapter error
