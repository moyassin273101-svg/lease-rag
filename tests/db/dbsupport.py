"""Helpers of the database tests. The fixtures and the rules are in ``conftest.py``."""

import asyncio
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Final
from uuid import UUID

import asyncpg
from fastapi.testclient import TestClient

from lease_rag.config import Settings
from lease_rag.dev.data import CITIES, CONTRACTS, UNASSIGNED_CITY_ID, USERS, dev_id
from lease_rag.dev.seed import seed

ENV: Final = {name: value for name, value in os.environ.items() if name.startswith("LEASE_")}
ORIGIN: Final = "http://testserver"
LOGINS: Final = {
    "app": ("lease_app", "LEASE_DB_APP_PASSWORD"),
    "maint": ("lease_maint", "LEASE_DB_MAINT_PASSWORD"),
    "migrator": ("lease_migrator", "LEASE_DB_MIGRATOR_PASSWORD"),
}
# Tables the owner helper may open, with the statement that lifts FORCE on each. The statements
# are constants of this file: nothing here is built from input.
_LIFT_FORCE: Final = {
    "app.users": "ALTER TABLE app.users NO FORCE ROW LEVEL SECURITY",
    "app.user_roles": "ALTER TABLE app.user_roles NO FORCE ROW LEVEL SECURITY",
    "app.user_cities": "ALTER TABLE app.user_cities NO FORCE ROW LEVEL SECURITY",
    "app.cities": "ALTER TABLE app.cities NO FORCE ROW LEVEL SECURITY",
    "app.city_variants": "ALTER TABLE app.city_variants NO FORCE ROW LEVEL SECURITY",
    "app.contracts": "ALTER TABLE app.contracts NO FORCE ROW LEVEL SECURITY",
    "app.contract_pages": "ALTER TABLE app.contract_pages NO FORCE ROW LEVEL SECURITY",
    "app.city_suggestions": "ALTER TABLE app.city_suggestions NO FORCE ROW LEVEL SECURITY",
    "app.audit_log": "ALTER TABLE app.audit_log NO FORCE ROW LEVEL SECURITY",
    "app.sessions": "ALTER TABLE app.sessions NO FORCE ROW LEVEL SECURITY",
    "app.auth_failures": "ALTER TABLE app.auth_failures NO FORCE ROW LEVEL SECURITY",
    "app.rate_limit_state": "ALTER TABLE app.rate_limit_state NO FORCE ROW LEVEL SECURITY",
}
_SET_FORCE: Final = {
    table: statement.replace(" NO FORCE ", " FORCE ") for table, statement in _LIFT_FORCE.items()
}


def user_id(username: str) -> UUID:
    return dev_id("user", username)


def contract_id(number: str) -> UUID:
    return dev_id("contract", number)


def city_id(code: str) -> UUID:
    return dev_id("city", code)


def role_id(name: str) -> UUID:
    return dev_id("role", name)


class Sql:
    """A synchronous face of one asyncpg connection."""

    def __init__(self, loop: asyncio.AbstractEventLoop, connection: Any) -> None:
        self._loop = loop
        self._connection = connection

    def _run(self, awaitable: Any) -> Any:
        return self._loop.run_until_complete(awaitable)

    def fetch(self, statement: str, *arguments: object) -> list[Any]:
        return list(self._run(self._connection.fetch(statement, *arguments)))

    def fetchrow(self, statement: str, *arguments: object) -> Any:
        return self._run(self._connection.fetchrow(statement, *arguments))

    def fetchval(self, statement: str, *arguments: object) -> Any:
        return self._run(self._connection.fetchval(statement, *arguments))

    def execute(self, statement: str, *arguments: object) -> str:
        return str(self._run(self._connection.execute(statement, *arguments)))

    def act_as(self, user: UUID | str | None) -> None:
        """Set the transaction-local user context, exactly as the application does."""
        self.fetchval(
            "SELECT set_config('app.user_id', $1, true)", "" if user is None else str(user)
        )

    @contextmanager
    def transaction(
        self, user: UUID | str | None = None, *, commit: bool = False
    ) -> Iterator["Sql"]:
        """One transaction, as ``user`` when given. Rolled back unless ``commit`` is set."""
        transaction = self._connection.transaction()
        self._run(transaction.start())
        try:
            if user is not None:
                self.act_as(user)
            yield self
        except BaseException:
            self._run(transaction.rollback())
            raise
        if commit:
            self._run(transaction.commit())
        else:
            self._run(transaction.rollback())

    def error(self, user: UUID | None, statement: str, *arguments: object) -> Exception | None:
        """Run one statement in its own rolled-back transaction; return what it raised."""
        try:
            with self.transaction(user):
                self.fetch(statement, *arguments)
        except asyncpg.PostgresError as error:
            return error
        return None

    def call(self, user: UUID | None, statement: str, *arguments: object) -> Any:
        """Run one statement as ``user`` and COMMIT (authz functions audit their refusals)."""
        with self.transaction(user, commit=True):
            return self.fetchval(statement, *arguments)

    def close(self) -> None:
        self._run(self._connection.close())


class Owner:
    """State inspection and repair for the tests. See the module text."""

    def __init__(self, sql: Sql) -> None:
        self._sql = sql

    def run(self, tables: tuple[str, ...], statement: str, *arguments: object) -> list[Any]:
        unknown = set(tables) - set(_LIFT_FORCE)
        if unknown:
            raise AssertionError(unknown)
        with self._sql.transaction(commit=True):
            self._sql.execute("SET LOCAL ROLE lease_db_owner")
            for table in tables:
                self._sql.execute(_LIFT_FORCE[table])
            rows = self._sql.fetch(statement, *arguments)
            for table in tables:
                self._sql.execute(_SET_FORCE[table])
        return rows

    def audit_marker(self) -> int:
        rows = self.run(("app.audit_log",), "SELECT coalesce(max(id), 0) AS id FROM app.audit_log")
        return int(rows[0]["id"])

    def audit_since(self, marker: int) -> list[dict[str, Any]]:
        rows = self.run(
            ("app.audit_log",),
            "SELECT actor_user_id, action, outcome, reason_code, target_type, target_id, detail "
            "FROM app.audit_log WHERE id > $1 ORDER BY id",
            marker,
        )
        return [
            {**dict(row), "detail": None if row["detail"] is None else json.loads(row["detail"])}
            for row in rows
        ]

    def reset(self) -> None:
        """Put back the seeded state. Audit rows stay (the log is append-only)."""
        contract_cities = [
            (
                contract_id(contract.number),
                UNASSIGNED_CITY_ID if contract.city is None else city_id(contract.city),
            )
            for contract in CONTRACTS
        ]
        with self._sql.transaction(commit=True):
            self._sql.execute("SET LOCAL ROLE lease_db_owner")
            for lift in _LIFT_FORCE.values():
                self._sql.execute(lift)
            for statement in (
                "DELETE FROM app.sessions WHERE true",
                "DELETE FROM app.auth_failures WHERE true",
                "DELETE FROM app.rate_limit_state WHERE true",
                "DELETE FROM app.city_variants WHERE true",
                "DELETE FROM app.user_cities WHERE true",
                "DELETE FROM app.user_roles WHERE true",
            ):
                self._sql.execute(statement)
            for contract, city in contract_cities:
                self._sql.execute(
                    "UPDATE app.contracts SET city_id = $2 WHERE id = $1 AND city_id <> $2",
                    contract,
                    city,
                )
            for user in USERS:
                self._sql.execute(
                    "UPDATE app.users SET is_active = $2 WHERE id = $1 AND is_active <> $2",
                    user_id(user.username),
                    user.is_active,
                )
            self._sql.execute(
                "DELETE FROM app.cities WHERE NOT is_system AND id <> ALL($1::uuid[])",
                [city_id(city.code) for city in CITIES],
            )
            for force in _SET_FORCE.values():
                self._sql.execute(force)
        self._sql._run(seed(self._sql._connection))


def api_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "development",
        "dev_auth": True,
        "db_host": ENV.get("LEASE_DB_HOST"),
        "db_port": int(ENV.get("LEASE_DB_PORT", "5432")),
        "db_name": ENV.get("LEASE_DB_NAME", "lease_rag"),
        "db_app_password": ENV.get("LEASE_DB_APP_PASSWORD"),
        "db_sslmode": "disable",
        "db_pool_min_size": 0,
        "db_pool_max_size": 2,
        "auth_hmac_key": ENV.get("LEASE_AUTH_HMAC_KEY"),
        "session_cookie_secure": False,
        # The test client talks to the API directly, without the proxy that adds "/api".
        "session_cookie_path": "/",
        "trusted_origins": (ORIGIN,),
    }
    values.update(overrides)
    return Settings(**values)


def login(client: TestClient, username: str) -> None:
    response = client.post(
        "/auth/dev-login", json={"username": username}, headers={"Origin": ORIGIN}
    )
    assert response.status_code == 204, response.status_code


def session_cookie(client: TestClient) -> str:
    return str(client.cookies["lease_session"])


def use_session(client: TestClient, value: str) -> None:
    """Replace the client's session cookie (one API instance, several users, one event loop)."""
    client.cookies.clear()
    client.cookies.set("lease_session", value)


def error_without_request_id(body: dict[str, Any]) -> dict[str, Any]:
    error = dict(body["error"])
    error.pop("request_id")
    return {"error": error}
