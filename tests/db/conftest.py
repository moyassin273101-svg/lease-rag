"""Fixtures of the database tests: a real PostgreSQL with the real roles.

- Every access test connects as ``lease_app`` (the runtime role). No test connects as a superuser.
- ``owner`` is the test harness's way to look at and repair state: it connects as
  ``lease_migrator``, becomes ``lease_db_owner``, and inside ONE transaction lifts ``FORCE`` on
  the tables it names, runs its statement, and sets ``FORCE`` again (the same technique as the
  development seed). It is used to read the audit log, to backdate rows for expiry tests, and
  to put the seeded state back after every test. It is never the subject of an access check.
- The data is the synthetic development data set (``lease_rag.dev.data``).

The suite needs ``LEASE_DB_HOST``, ``LEASE_DB_APP_PASSWORD``, ``LEASE_DB_MIGRATOR_PASSWORD``,
``LEASE_DB_MAINT_PASSWORD``, ``LEASE_DB_INGEST_PASSWORD``, ``LEASE_DB_BOOTSTRAP_PASSWORD``,
``LEASE_DB_FETCH_PASSWORD`` and ``LEASE_AUTH_HMAC_KEY`` (``.env.dev``). Without a database it
is skipped, unless ``LEASE_REQUIRE_DB_TESTS=1`` (CI), where a missing database is a failure.
- The suite runs only against a database marked as a test database (``lease.test_database``
  is ``on`` at database level, not for a role; set by ``scripts/dev/mark-test-db.sh`` as the
  superuser). Otherwise it stops before the first test: it deletes sessions and grants after
  every test, so a demo database must never be its target.
"""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

import asyncpg
import pytest
from dbsupport import (
    ENV,
    LOGINS,
    Owner,
    Sql,
    api_settings,
    refuse_unmarked_database,
)
from fastapi.testclient import TestClient

from lease_rag.main import create_app


@pytest.fixture(scope="session")
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    event_loop = asyncio.new_event_loop()
    yield event_loop
    event_loop.close()


@pytest.fixture(scope="session")
def connect(loop: asyncio.AbstractEventLoop) -> Callable[[str], Sql]:
    """Open a connection as one of the login roles: ``app``, ``maint``, ``migrator``."""
    if "LEASE_DB_HOST" not in ENV:
        if ENV.get("LEASE_REQUIRE_DB_TESTS") == "1":
            pytest.fail("LEASE_REQUIRE_DB_TESTS=1 but LEASE_DB_HOST is not set")
        pytest.skip("no database configured (LEASE_DB_HOST)")

    checked: list[bool] = []

    def _connect(login: str) -> Sql:
        user, password_variable = LOGINS[login]
        connection = loop.run_until_complete(
            asyncpg.connect(
                host=ENV["LEASE_DB_HOST"],
                port=int(ENV.get("LEASE_DB_PORT", "5432")),
                database=ENV.get("LEASE_DB_NAME", "lease_rag"),
                user=user,
                password=ENV[password_variable],
                ssl="disable",
                timeout=10,
                server_settings={"application_name": "lease-tests"},
            )
        )
        sql = Sql(loop, connection)
        if not checked:
            # Before any test, and so before the first reset: refuse an unmarked database.
            refuse_unmarked_database(sql.fetch, sql.close)
            checked.append(True)
        return sql

    return _connect


@pytest.fixture(scope="session")
def owner(connect: Callable[[str], Sql]) -> Iterator[Owner]:
    sql = connect("migrator")
    helper = Owner(sql)
    helper.reset()
    yield helper
    sql.close()


@pytest.fixture(autouse=True)
def _seeded_state(owner: Owner) -> Iterator[None]:
    """Every test starts from the seeded state, whatever the test before it did."""
    yield
    owner.reset()


@pytest.fixture
def app_sql(connect: Callable[[str], Sql]) -> Iterator[Sql]:
    """A connection as ``lease_app``, the runtime role."""
    sql = connect("app")
    yield sql
    sql.close()


@pytest.fixture
def maint_sql(connect: Callable[[str], Sql]) -> Iterator[Sql]:
    sql = connect("maint")
    yield sql
    sql.close()


@pytest.fixture
def ingest_sql(connect: Callable[[str], Sql]) -> Iterator[Sql]:
    """A connection as ``lease_ingest``, the loader (acts as the service principal)."""
    sql = connect("ingest")
    yield sql
    sql.close()


@pytest.fixture
def bootstrap_sql(connect: Callable[[str], Sql]) -> Iterator[Sql]:
    """A connection as ``lease_bootstrap``, the first-administrator tool."""
    sql = connect("bootstrap")
    yield sql
    sql.close()


@pytest.fixture
def fetch_sql(connect: Callable[[str], Sql]) -> Iterator[Sql]:
    """A connection as ``lease_fetch``, the fetcher: it can only call enqueue_document."""
    sql = connect("fetch")
    yield sql
    sql.close()


@pytest.fixture
def mover_sql(connect: Callable[[str], Sql]) -> Iterator[Sql]:
    """A connection as ``lease_mover`` (P-23): it can only call its three functions."""
    sql = connect("mover")
    yield sql
    sql.close()


ClientFactory = Callable[..., AbstractContextManager[TestClient]]


@pytest.fixture
def make_client(owner: Owner) -> ClientFactory:
    """Build an API instance on the real database. ``owner`` first, so the state is seeded."""

    @contextmanager
    def _make(
        embedder: Any = None, chat_model: Any = None, **overrides: Any
    ) -> Iterator[TestClient]:
        # embedder: the query embedder of hybrid search; None (the default) is keyword search.
        # chat_model: the model of POST /chat; None (the default) is no chat (503).
        app = create_app(api_settings(**overrides), embedder, chat_model)
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client

    return _make


@pytest.fixture
def client(make_client: ClientFactory) -> Iterator[TestClient]:
    with make_client() as test_client:
        yield test_client
