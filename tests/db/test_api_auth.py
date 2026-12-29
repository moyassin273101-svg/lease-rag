"""Login, session cookie, logout, CSRF Origin check, login lockout; T43 at the API; T11; T12."""

import asyncio
import hashlib
import logging

import pytest
from dbsupport import (
    ENV,
    ORIGIN,
    Owner,
    api_settings,
    error_without_request_id,
    login,
    session_cookie,
    user_id,
)
from fastapi.testclient import TestClient

import lease_rag.api.contracts as contracts_api
from lease_rag.infrastructure.db import Database, UserTransaction
from lease_rag.infrastructure.repositories import list_contracts

LOGIN = "/auth/dev-login"


def test_dev_users_lists_the_seeded_users_without_a_database_read(client: TestClient) -> None:
    body = client.get("/auth/dev-users").json()
    assert [user["username"] for user in body["users"]] == [
        "admin",
        "reader",
        "city_a",
        "city_b",
        "nocity",
        "inactive",
    ]
    assert set(body["users"][0]) == {"username", "display_name"}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example"},
        {"Origin": "http://testserver.evil.example"},
        {"Origin": "null"},
        {"Origin": "http://testserver:8000"},
        {"Referer": ORIGIN + "/"},
    ],
)
def test_csrf_unsafe_method_needs_a_trusted_origin(
    client: TestClient, owner: Owner, headers: dict[str, str]
) -> None:
    response = client.post(LOGIN, json={"username": "city_a"}, headers=headers)
    assert response.status_code == 403
    assert "set-cookie" not in response.headers
    assert owner.run(("app.sessions",), "SELECT count(*) AS n FROM app.sessions")[0]["n"] == 0


def test_csrf_logout_from_another_origin_is_refused_and_the_session_survives(
    client: TestClient,
) -> None:
    login(client, "city_a")
    assert (
        client.post("/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    )
    assert client.post("/auth/logout").status_code == 403
    assert client.get("/me").status_code == 200


def test_csrf_safe_methods_are_not_affected(client: TestClient) -> None:
    login(client, "city_a")
    assert client.get("/me", headers={"Origin": "https://evil.example"}).status_code == 200


def test_session_cookie_attributes(make_client) -> None:
    with make_client(session_cookie_path="/api") as client:
        response = client.post(LOGIN, json={"username": "city_a"}, headers={"Origin": ORIGIN})
    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    name_value, *attributes = [part.strip() for part in cookie.split(";")]
    assert name_value.startswith("lease_session=")
    assert len(name_value.split("=", 1)[1]) >= 43  # 256 bits, URL-safe
    assert set(attributes) == {"HttpOnly", "Max-Age=28800", "Path=/api", "SameSite=strict"}
    assert response.content == b""


def test_login_gives_a_new_session_value_each_time(client: TestClient) -> None:
    login(client, "city_a")
    first = session_cookie(client)
    client.cookies.clear()
    login(client, "city_a")
    assert session_cookie(client) != first


def test_t43_the_raw_session_value_is_stored_and_logged_nowhere(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, make_client, owner: Owner
) -> None:
    marker = owner.audit_marker()
    # The application is built here, not in a fixture: its log handler binds the output stream
    # at start-up, and capsys uses a new stream for the test body.
    with caplog.at_level(logging.DEBUG), make_client() as client:
        login(client, "city_a")
        value = session_cookie(client)
        assert client.get("/me").status_code == 200
        assert client.get("/contracts").status_code == 200
    stored = owner.run(("app.sessions",), "SELECT token_hash FROM app.sessions")
    assert [row["token_hash"] for row in stored] == [hashlib.sha256(value.encode()).digest()]
    everything = repr(owner.audit_since(marker)) + caplog.text + "".join(capsys.readouterr())
    assert '"path": "/me"' in everything  # the request log really is part of what is searched
    assert value not in everything
    assert hashlib.sha256(value.encode()).hexdigest() not in everything
    for secret in ("LEASE_DB_APP_PASSWORD", "LEASE_AUTH_HMAC_KEY"):
        assert ENV[secret] not in everything


def test_logout_ends_the_session_on_the_server(client: TestClient, owner: Owner) -> None:
    login(client, "city_a")
    value = session_cookie(client)
    response = client.post("/auth/logout", headers={"Origin": ORIGIN})
    assert response.status_code == 204
    cleared = response.headers["set-cookie"]
    assert cleared.startswith('lease_session=""') or cleared.startswith("lease_session=;")
    assert "Max-Age=0" in cleared
    assert owner.run(("app.sessions",), "SELECT count(*) AS n FROM app.sessions")[0]["n"] == 0
    # The old value is worthless even if the browser kept it.
    client.cookies.clear()
    client.cookies.set("lease_session", value)
    assert client.get("/me").status_code == 401
    assert client.post("/auth/logout", headers={"Origin": ORIGIN}).status_code == 401


def test_expired_session_is_refused(client: TestClient, owner: Owner) -> None:
    login(client, "city_a")
    assert client.get("/me").status_code == 200
    owner.run(
        ("app.sessions",),
        "UPDATE app.sessions SET idle_expires_at = now() - interval '1 second' RETURNING 1",
    )
    assert client.get("/me").status_code == 401


def test_use_moves_the_idle_expiry_forward(client: TestClient, owner: Owner) -> None:
    login(client, "city_a")
    owner.run(
        ("app.sessions",),
        "UPDATE app.sessions SET idle_expires_at = now() + interval '5 seconds' RETURNING 1",
    )
    assert client.get("/me").status_code == 200
    left = owner.run(
        ("app.sessions",),
        "SELECT extract(epoch FROM idle_expires_at - now()) AS s FROM app.sessions",
    )
    assert 1700 < float(left[0]["s"]) <= 1800


@pytest.mark.parametrize("username", ["ghost", "inactive"])
def test_login_lockout_after_five_failures(client: TestClient, owner: Owner, username: str) -> None:
    marker = owner.audit_marker()
    statuses = [
        client.post(LOGIN, json={"username": username}, headers={"Origin": ORIGIN}).status_code
        for _ in range(5)
    ]
    assert statuses == [401] * 5
    locked = client.post(LOGIN, json={"username": username}, headers={"Origin": ORIGIN})
    assert locked.status_code == 429
    assert 1 <= int(locked.headers["Retry-After"]) <= 900
    assert error_without_request_id(locked.json()) == {
        "error": {"code": "too_many_requests", "message": "Too Many Requests"}
    }
    # The lock is on the tried subject, not on the caller: another user still logs in.
    login(client, "city_a")
    audit = owner.audit_since(marker)
    assert [row["action"] for row in audit].count("auth.lockout") == 1
    # The failed-login rows hold a keyed digest, never the name that was tried.
    rows = owner.run(("app.auth_failures",), "SELECT subject_hmac FROM app.auth_failures")
    assert len(rows) == 5
    assert all(username.encode() not in row["subject_hmac"] for row in rows)
    assert {row["subject_hmac"] for row in rows} != {
        hashlib.sha256(f"dev:{username}".encode()).digest()
    }


def test_lockout_also_stops_a_correct_login_for_that_subject(make_client) -> None:
    with make_client(login_max_failures=2) as client:
        # "inactive" is refused twice, which locks that subject; the lock answers before any check.
        for _ in range(2):
            assert (
                client.post(
                    LOGIN, json={"username": "inactive"}, headers={"Origin": ORIGIN}
                ).status_code
                == 401
            )
        assert (
            client.post(
                LOGIN, json={"username": "inactive"}, headers={"Origin": ORIGIN}
            ).status_code
            == 429
        )


def test_t11_a_database_error_gives_the_generic_body(
    capsys: pytest.CaptureFixture[str], make_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(
        tx: UserTransaction, principal: object, after: str | None, limit: int, **_: object
    ) -> list[object]:
        # A real error from the real database: the runtime role may not read this table.
        await tx.fetch("SELECT token_hash FROM app.sessions")
        return []

    with make_client() as client:
        login(client, "city_a")
        monkeypatch.setattr(contracts_api, "list_contracts", failing)
        response = client.get("/contracts")
        # The failed transaction left nothing behind for the next request on that connection.
        monkeypatch.setattr(contracts_api, "list_contracts", list_contracts)
        assert client.get("/contracts").status_code == 200
    assert response.status_code == 500
    assert error_without_request_id(response.json()) == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
    secret = ENV["LEASE_DB_APP_PASSWORD"]
    for text in (
        "sessions",
        "permission denied",
        "SELECT",
        "lease_app",
        "asyncpg",
        "token_hash",
        secret,
    ):
        assert text not in response.text, text
    # The log names the error type and where it happened, not the statement or any value.
    logged = "".join(capsys.readouterr())
    assert '"error_type": "InsufficientPrivilegeError"' in logged
    assert "token_hash" not in logged
    assert "permission denied" not in logged
    assert secret not in logged


def test_readiness_reports_an_unreachable_database_without_detail(make_client) -> None:
    with make_client(db_port=1) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert error_without_request_id(response.json()) == {
            "error": {"code": "service_unavailable", "message": "Service Unavailable"}
        }
    with make_client() as client:
        assert client.get("/health/ready").json() == {"status": "ok"}


def test_every_connection_of_the_pool_runs_without_jit(owner: Owner) -> None:
    # F-146. Also after a connection went back to the pool (RESET ALL keeps start values) and
    # inside a user's transaction.
    async def scenario() -> list[object]:
        database = await Database.connect(api_settings(db_pool_min_size=1, db_pool_max_size=2))
        seen: list[object] = []
        try:
            async with database._pool.acquire() as one, database._pool.acquire() as two:
                seen += [await one.fetchval("SHOW jit"), await two.fetchval("SHOW jit")]
                await one.execute("SET jit = on")  # a session change does not survive release
            async with database._pool.acquire() as again, database._pool.acquire() as other:
                seen += [await again.fetchval("SHOW jit"), await other.fetchval("SHOW jit")]
            async with database.user_transaction(user_id("admin")) as tx:
                seen.append(await tx.fetchval("SELECT current_setting('jit')"))
                seen.append(await tx.fetchval("SELECT current_setting('application_name')"))
        finally:
            await database.close()
        return seen

    assert asyncio.run(scenario()) == ["off", "off", "off", "off", "off", "lease-api"]


def test_t12_one_pooled_connection_carries_no_context_between_users(owner: Owner) -> None:
    async def scenario() -> list[object]:
        database = await Database.connect(api_settings(db_pool_min_size=1, db_pool_max_size=1))
        seen: list[object] = []
        try:
            for username in ("city_a", "city_b", "nocity", "reader", "city_b", "city_a"):
                async with database.user_transaction(user_id(username)) as tx:
                    seen.append(await tx.fetchval("SELECT count(*) FROM app.contracts"))
                    seen.append(await tx.fetchval("SELECT pg_backend_pid()"))
                # Between users, on the same connection, with no context set by anyone:
                async with database._pool.acquire() as connection:
                    seen.append(await connection.fetchval("SELECT count(*) FROM app.contracts"))
                    seen.append(
                        await connection.fetchval("SELECT current_setting('app.user_id', true)")
                    )
            # A failed transaction leaves no context either.
            try:
                async with database.user_transaction(user_id("reader")) as tx:
                    await tx.fetchval("SELECT 1/0")
            except ZeroDivisionError:  # pragma: no cover - asyncpg raises its own error type
                pass
            except Exception:  # noqa: S110 - any database error will do here
                pass
            async with database._pool.acquire() as connection:
                seen.append(await connection.fetchval("SELECT count(*) FROM app.contracts"))
        finally:
            await database.close()
        return seen

    seen = asyncio.run(scenario())
    counts, pids = seen[0:24:4], set(seen[1:24:4])
    # The read-all reader also sees the archived contract (SYN-0010).
    assert counts == [5, 2, 0, 10, 2, 5]
    assert len(pids) == 1  # really one connection
    assert seen[2:24:4] == [0] * 6
    assert all(value in (None, "") for value in seen[3:24:4])
    assert seen[24] == 0
