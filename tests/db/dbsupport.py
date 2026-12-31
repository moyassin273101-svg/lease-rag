"""Helpers of the database tests. The fixtures and the rules are in ``conftest.py``."""

import asyncio
import datetime
import json
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Final
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from lease_rag.config import Settings
from lease_rag.dev.data import CITIES, CONTRACTS, ROLE_IDS, UNASSIGNED_CITY_ID, USERS, dev_id
from lease_rag.dev.seed import seed
from lease_rag.domain.permissions import ROLE_INGESTION_SERVICE, SERVICE_FOLDER_SYNC

ENV: Final = {name: value for name, value in os.environ.items() if name.startswith("LEASE_")}
ORIGIN: Final = "http://testserver"

# The marker of a test database (tests/README or scripts/dev/mark-test-db.sh): a database-level
# setting only the PostgreSQL superuser sets, by an explicit command. The suite deletes sessions,
# grants and other rows after every test, so it must never run against a demo database.
TEST_DATABASE_SETTING: Final = "lease.test_database"


# Only the database-level setting counts: setrole = 0 is "this database, any role". A role-level
# setting (ALTER ROLE ... SET, or ALTER ROLE ... IN DATABASE ... SET) also changes
# current_setting() for that role's sessions, so the session value is not read.
DATABASE_SETTINGS_QUERY: Final = (
    "SELECT s.setrole, s.setconfig FROM pg_catalog.pg_db_role_setting AS s"
    " JOIN pg_catalog.pg_database AS d ON d.oid = s.setdatabase"
    " WHERE d.datname = pg_catalog.current_database()"
)
_MARKER_ENTRY: Final = f"{TEST_DATABASE_SETTING}=on"


def database_is_marked(rows: Sequence[Mapping[str, Any]]) -> bool:
    """True when the rows of DATABASE_SETTINGS_QUERY hold the marker at database level."""
    return any(row["setrole"] == 0 and _MARKER_ENTRY in (row["setconfig"] or ()) for row in rows)


def refusal_for_marker(marked: bool) -> str | None:
    """Why the suite refuses this database, or None when it is marked as a test database."""
    if marked:
        return None
    return (
        f"refusing to run: the database is not marked as a test database ({TEST_DATABASE_SETTING}"
        " is not 'on' at database level). The database tests wipe sessions and grants after every"
        " test. Mark a TEST database with scripts/dev/mark-test-db.sh; never mark a demo database."
    )


SHOW_RAW_ENVIRONMENTS: Final = frozenset({"development", "test"})


def show_raw_refusal(env: Mapping[str, str], marked: bool) -> str | None:
    """Why LEASE_EVAL_SHOW_RAW=1 is refused, or None. Eval-only: the live agent eval on a marked
    test database (synthetic seed) with LEASE_ENVIRONMENT development or test. The raw model text
    goes to the eval's stdout only; the app never sees the option."""
    if env.get("LEASE_LIVE_AGENT_EVAL") != "1":
        return "LEASE_EVAL_SHOW_RAW=1 runs only in the live agent eval (LEASE_LIVE_AGENT_EVAL=1)"
    if env.get("LEASE_ENVIRONMENT") not in SHOW_RAW_ENVIRONMENTS:
        return "LEASE_EVAL_SHOW_RAW=1 needs LEASE_ENVIRONMENT=development or test"
    if not marked:
        return f"LEASE_EVAL_SHOW_RAW=1 needs a test database ({_MARKER_ENTRY} at database level)"
    return None


EVAL_TRANSIENT_RETRIES: Final = 2


def eval_after_error(errors: Sequence[str], retries_done: int) -> str:
    """What the live eval does after a failed question: "stop" on a provider 429 (quota; the run
    ends at once and prints the resume point), "retry" a transient error at most
    EVAL_TRANSIENT_RETRIES times, then "give_up" (the question is scored as failed)."""
    if any("429" in error for error in errors):
        return "stop"
    if retries_done < EVAL_TRANSIENT_RETRIES:
        return "retry"
    return "give_up"


def refuse_unmarked_database(
    fetch: Callable[[str], Sequence[Mapping[str, Any]]],
    close: Callable[[], None],
    stop: Callable[..., Any] = pytest.exit,
) -> None:
    """On the first connection, before any reset: stop the whole run on an unmarked database."""
    refusal = refusal_for_marker(database_is_marked(fetch(DATABASE_SETTINGS_QUERY)))
    if refusal:
        close()
        stop(refusal, returncode=4)


LOGINS: Final = {
    "app": ("lease_app", "LEASE_DB_APP_PASSWORD"),
    "maint": ("lease_maint", "LEASE_DB_MAINT_PASSWORD"),
    "migrator": ("lease_migrator", "LEASE_DB_MIGRATOR_PASSWORD"),
    "ingest": ("lease_ingest", "LEASE_DB_INGEST_PASSWORD"),
    "bootstrap": ("lease_bootstrap", "LEASE_DB_BOOTSTRAP_PASSWORD"),
    "fetch": ("lease_fetch", "LEASE_DB_FETCH_PASSWORD"),
    "mover": ("lease_mover", "LEASE_DB_MOVER_PASSWORD"),
}
# Tables the owner helper may open, with the statement that lifts FORCE on each. The statements
# are constants of this file: nothing here is built from input.
_LIFT_FORCE: Final = {
    "app.users": "ALTER TABLE app.users NO FORCE ROW LEVEL SECURITY",
    "app.roles": "ALTER TABLE app.roles NO FORCE ROW LEVEL SECURITY",
    "app.permissions": "ALTER TABLE app.permissions NO FORCE ROW LEVEL SECURITY",
    "app.role_permissions": "ALTER TABLE app.role_permissions NO FORCE ROW LEVEL SECURITY",
    "app.user_roles": "ALTER TABLE app.user_roles NO FORCE ROW LEVEL SECURITY",
    "app.user_cities": "ALTER TABLE app.user_cities NO FORCE ROW LEVEL SECURITY",
    "app.cities": "ALTER TABLE app.cities NO FORCE ROW LEVEL SECURITY",
    "app.city_variants": "ALTER TABLE app.city_variants NO FORCE ROW LEVEL SECURITY",
    "app.contracts": "ALTER TABLE app.contracts NO FORCE ROW LEVEL SECURITY",
    "app.contract_pages": "ALTER TABLE app.contract_pages NO FORCE ROW LEVEL SECURITY",
    "app.page_images": "ALTER TABLE app.page_images NO FORCE ROW LEVEL SECURITY",
    "app.uploads": "ALTER TABLE app.uploads NO FORCE ROW LEVEL SECURITY",
    "app.city_suggestions": "ALTER TABLE app.city_suggestions NO FORCE ROW LEVEL SECURITY",
    "app.audit_log": "ALTER TABLE app.audit_log NO FORCE ROW LEVEL SECURITY",
    "app.sessions": "ALTER TABLE app.sessions NO FORCE ROW LEVEL SECURITY",
    "app.auth_failures": "ALTER TABLE app.auth_failures NO FORCE ROW LEVEL SECURITY",
    "app.rate_limit_state": "ALTER TABLE app.rate_limit_state NO FORCE ROW LEVEL SECURITY",
    "app.chat_limit_state": "ALTER TABLE app.chat_limit_state NO FORCE ROW LEVEL SECURITY",
    "app.chat_conversations": "ALTER TABLE app.chat_conversations NO FORCE ROW LEVEL SECURITY",
    "app.chat_messages": "ALTER TABLE app.chat_messages NO FORCE ROW LEVEL SECURITY",
    "app.chat_message_sources": (
        "ALTER TABLE app.chat_message_sources NO FORCE ROW LEVEL SECURITY"
    ),
    "app.chat_message_scope_cities": (
        "ALTER TABLE app.chat_message_scope_cities NO FORCE ROW LEVEL SECURITY"
    ),
    "app.user_credentials": "ALTER TABLE app.user_credentials NO FORCE ROW LEVEL SECURITY",
    "app.contract_documents": "ALTER TABLE app.contract_documents NO FORCE ROW LEVEL SECURITY",
    "app.ingestion_jobs": "ALTER TABLE app.ingestion_jobs NO FORCE ROW LEVEL SECURITY",
    "app.extraction_runs": "ALTER TABLE app.extraction_runs NO FORCE ROW LEVEL SECURITY",
    "app.contract_fields": "ALTER TABLE app.contract_fields NO FORCE ROW LEVEL SECURITY",
    "app.contract_chunks": "ALTER TABLE app.contract_chunks NO FORCE ROW LEVEL SECURITY",
    "app.chunk_embeddings": "ALTER TABLE app.chunk_embeddings NO FORCE ROW LEVEL SECURITY",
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
    """The fixed ID of a role of migration 0013."""
    return {**ROLE_IDS, "ingestion_service": ROLE_INGESTION_SERVICE}[name]


CATALOGUE_ROLES: Final = [*ROLE_IDS.values(), ROLE_INGESTION_SERVICE]
SEEDED_USERS: Final = [dev_id("user", user.username) for user in USERS]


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

    def drop_read_all(self, username: str) -> None:
        """Remove reader_all from a user, to test the other branches alone (the dev
        administrator holds it, OPEN-16). Undone by ``reset``."""
        self.run(
            ("app.user_roles",),
            "DELETE FROM app.user_roles WHERE user_id = $1 AND role_id = $2",
            user_id(username),
            role_id("reader_all"),
        )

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
                contract.archived,
            )
            for contract in CONTRACTS
        ]
        seeded = {contract_id(contract.number): contract for contract in CONTRACTS}
        with self._sql.transaction(commit=True):
            self._sql.execute("SET LOCAL ROLE lease_db_owner")
            for lift in _LIFT_FORCE.values():
                self._sql.execute(lift)
            # Derived rows are removed and written again by the seed with the contracts' seeded
            # city and archive state (children first: the foreign keys RESTRICT).
            for statement in (
                "DELETE FROM app.sessions WHERE true",
                # Uploads point at documents, jobs and contracts (P-23): they go first.
                "DELETE FROM app.uploads WHERE true",
                # The seed sets no password (P-18): a test that sets one starts from none.
                "DELETE FROM app.user_credentials WHERE true",
                "DELETE FROM app.auth_failures WHERE true",
                "DELETE FROM app.rate_limit_state WHERE true",
                "DELETE FROM app.chat_limit_state WHERE true",
                # P-24: messages, sources and scope rows go with their conversation.
                "DELETE FROM app.chat_conversations WHERE true",
                "DELETE FROM app.city_variants WHERE true",
                "DELETE FROM app.user_cities WHERE true",
                # The guard refuses to remove a current run; only this reset needs to, before
                # it deletes the runs (the foreign key of the current run RESTRICTs).
                "ALTER TABLE app.contract_documents "
                "DISABLE TRIGGER contract_documents_guard_current",
                "UPDATE app.contract_documents SET is_current = false, current_run_id = NULL "
                "WHERE true",
                "ALTER TABLE app.contract_documents "
                "ENABLE TRIGGER contract_documents_guard_current",
                "DELETE FROM app.chunk_embeddings WHERE true",
                "DELETE FROM app.contract_chunks WHERE true",
                "DELETE FROM app.contract_fields WHERE true",
                "DELETE FROM app.extraction_runs WHERE true",
                "DELETE FROM app.ingestion_jobs WHERE true",
                "DELETE FROM app.city_suggestions WHERE true",
                "DELETE FROM app.page_images WHERE true",
                "DELETE FROM app.contract_pages WHERE true",
                "DELETE FROM app.contract_documents WHERE true",
                # The trigger refuses a move back to the reserved city for every role; only the
                # reset of the seeded state needs it, inside this transaction.
                "ALTER TABLE app.contracts DISABLE TRIGGER contracts_never_back_to_unassigned",
            ):
                self._sql.execute(statement)
            self._sql.execute("DELETE FROM app.user_roles WHERE user_id <> $1", SERVICE_FOLDER_SYNC)
            self._sql.execute(
                "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                SERVICE_FOLDER_SYNC,
                ROLE_INGESTION_SERVICE,
            )
            # Roles a test added (the catalogue of migration 0013 stays).
            self._sql.execute(
                "DELETE FROM app.role_permissions WHERE role_id <> ALL($1::uuid[])", CATALOGUE_ROLES
            )
            self._sql.execute("DELETE FROM app.roles WHERE id <> ALL($1::uuid[])", CATALOGUE_ROLES)
            # Contracts a test created (the seeded ones are restored below).
            self._sql.execute(
                "DELETE FROM app.contracts WHERE id <> ALL($1::uuid[])",
                [contract for contract, _, _ in contract_cities],
            )
            for contract, city, archived in contract_cities:
                self._sql.execute(
                    "UPDATE app.contracts SET city_id = $2, archived = $3, "
                    "archived_at = CASE WHEN $3 THEN coalesce(archived_at, now()) END, "
                    "archived_by = CASE WHEN $3 THEN coalesce(archived_by, $4) END, "
                    # A confirmation (P-15) changes the number and marks it confirmed; a test
                    # may also change what a contract renews and when it starts and ends.
                    "contract_number = $5, renews_contract_id = $6, effective_to = $8, "
                    "effective_from = $9, "
                    # Confirmed terms (P-21, 0033).
                    "annual_rent = NULL, start_hijri = NULL, end_hijri = NULL, "
                    "end_not_stated = false, rent_not_stated = false, terms_confirmed_at = NULL, "
                    "terms_confirmed_by = NULL, terms_confirmed_run_id = NULL, "
                    # The showroom name (P-22, 0034).
                    "showroom_name = NULL, showroom_seen = NULL, "
                    "number_confirmed_by = NULL, "
                    "number_confirmed_at = CASE WHEN $7 THEN coalesce(number_confirmed_at, now()) "
                    "END WHERE id = $1",
                    contract,
                    city,
                    archived,
                    user_id("admin"),
                    seeded[contract].number,
                    None
                    if seeded[contract].renews is None
                    else contract_id(str(seeded[contract].renews)),
                    seeded[contract].city is not None,
                    datetime.date.fromisoformat(seeded[contract].effective_to),
                    datetime.date.fromisoformat(seeded[contract].effective_from),
                )
            self._sql.execute(
                "ALTER TABLE app.contracts ENABLE TRIGGER contracts_never_back_to_unassigned"
            )
            for user in USERS:
                self._sql.execute(
                    "UPDATE app.users SET is_active = $2 WHERE id = $1 AND is_active <> $2",
                    user_id(user.username),
                    user.is_active,
                )
            # Users created by a test (bootstrap) stay, because audit rows may name them; they
            # are deactivated and hold no role.
            self._sql.execute(
                "UPDATE app.users SET is_active = false "
                "WHERE id <> ALL($1::uuid[]) AND NOT is_service AND is_active",
                SEEDED_USERS,
            )
            self._sql.execute(
                "DELETE FROM app.cities WHERE NOT is_system AND id <> ALL($1::uuid[])",
                [city_id(city.code) for city in CITIES],
            )
            # Two steps: names are unique, and a test may have given one seeded city the name of
            # another, so every seeded city first gets a random temporary name (one that no
            # stored name can match), then its seeded names.
            for city in CITIES:
                self._sql.execute(
                    "UPDATE app.cities SET name = 'reset ' || gen_random_uuid(), "
                    "name_ar = 'reset ' || gen_random_uuid() "
                    "WHERE id = $1 AND (name, name_ar) IS DISTINCT FROM ($2, $3)",
                    city_id(city.code),
                    city.name,
                    city.name_ar,
                )
            for city in CITIES:
                self._sql.execute(
                    "UPDATE app.cities SET name = $2, name_ar = $3, is_active = true "
                    "WHERE id = $1 AND (name, name_ar, is_active) IS DISTINCT FROM ($2, $3, true)",
                    city_id(city.code),
                    city.name,
                    city.name_ar,
                )
            for force in _SET_FORCE.values():
                self._sql.execute(force)
        self._sql._run(seed(self._sql._connection))


def document_id(number: str, version: int = 1) -> UUID:
    return dev_id("document", f"{number}:{version}")


def queue_job(owner: Owner, number: str, *, kind: str = "sync", max_attempts: int = 3) -> UUID:
    """A queued job for the seeded document of a contract (the sync path itself is Phase 4).

    The seeded job of that document is finished, so this is its only open job.
    """
    rows = owner.run(
        ("app.ingestion_jobs", "app.contracts", "app.contract_documents"),
        "INSERT INTO app.ingestion_jobs (contract_id, city_id, archived, document_id, "
        "content_sha256, kind, reason, max_attempts, submitted_by) "
        "SELECT c.id, c.city_id, c.archived, d.id, d.content_sha256, $3, "
        "CASE WHEN $3 = 'reprocess' THEN 'other' END, $4, $5 "
        "FROM app.contracts c JOIN app.contract_documents d ON d.contract_id = c.id "
        "WHERE c.id = $1 AND d.id = $2 RETURNING id",
        contract_id(number),
        document_id(number),
        kind,
        max_attempts,
        SERVICE_FOLDER_SYNC,
    )
    return UUID(str(rows[0]["id"]))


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
