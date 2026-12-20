"""P-18: username and password login (interim, ADR-0012 addendum). Synthetic users only.

Login, no user enumeration, lockout, session rotation, logout, temporary password and the forced
change, the own password change, cross-user refusals, the runtime role's lack of privilege, and
nothing secret in the logs.
"""

import logging
import secrets
from collections.abc import Iterator
from typing import Any

import asyncpg
import pytest
from dbsupport import ENV, ORIGIN, Owner, Sql, error_without_request_id, login, user_id
from fastapi.testclient import TestClient

from lease_rag.api import auth as auth_api
from lease_rag.infrastructure.db import PasswordCredentials
from lease_rag.services import passwords

# Made at random per run: no password is written in the repository.
PASSWORD = secrets.token_urlsafe(18)
NEW_PASSWORD = secrets.token_urlsafe(18)
HEADERS = {"Origin": ORIGIN}


def give_password(owner: Owner, username: str, login_name: str, *, must_change: bool) -> None:
    """A password for a seeded user, written directly (the admin route has its own tests)."""
    owner.run(
        ("app.user_credentials",),
        "INSERT INTO app.user_credentials (user_id, login_name, password_hash, must_change) "
        "VALUES ($1, $2, $3, $4) RETURNING 1",
        user_id(username),
        login_name,
        passwords.hash_password(PASSWORD),
        must_change,
    )


def password_login(client: TestClient, name: str, password: str) -> Any:
    return client.post(
        "/auth/login", json={"username": name, "password": password}, headers=HEADERS
    )


@pytest.fixture
def pw_client(make_client: Any) -> Iterator[TestClient]:
    with make_client(password_login=True) as client:
        yield client


def test_login_with_the_right_password_starts_a_session(pw_client: TestClient, owner: Owner):
    give_password(owner, "city_a", "user.a", must_change=False)
    response = password_login(pw_client, "User.A", PASSWORD)  # the name is case-insensitive
    assert response.status_code == 200
    assert response.json() == {"must_change_password": False}
    assert "lease_session=" in response.headers["set-cookie"]
    me = pw_client.get("/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is False
    assert pw_client.get("/contracts").status_code == 200


def test_every_refusal_is_the_same_401_no_user_enumeration(pw_client: TestClient, owner: Owner):
    give_password(owner, "city_a", "user.a", must_change=False)
    give_password(owner, "inactive", "user.inactive", must_change=False)
    attempts = {
        "wrong password": ("user.a", "not-the-password-at-all"),
        "unknown name": ("nobody.here", PASSWORD),
        "inactive user": ("user.inactive", PASSWORD),
        "user without a password": ("city_b", PASSWORD),
        "malformed name": ("<script>", PASSWORD),
    }
    seen = set()
    for reason, (name, password) in attempts.items():
        response = password_login(pw_client, name, password)
        assert response.status_code == 401, reason
        assert "set-cookie" not in response.headers, reason
        seen.add(repr(error_without_request_id(response.json())))
    assert seen == {repr({"error": {"code": "unauthorized", "message": "Unauthorized"}})}


def test_an_unknown_name_still_runs_one_password_verification(
    pw_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str | None] = []
    original = passwords.verify

    def counting(stored: str | None, password: str) -> passwords.Verified:
        calls.append(stored)
        return original(stored, password)

    monkeypatch.setattr(passwords, "verify", counting)
    assert password_login(pw_client, "nobody.here", PASSWORD).status_code == 401
    assert calls == [None]  # verify(None, ...) checks the dummy hash: the same argon2 work


def test_lockout_after_five_failures_also_stops_the_right_password(
    pw_client: TestClient, owner: Owner
) -> None:
    give_password(owner, "city_a", "user.a", must_change=False)
    statuses = [
        password_login(pw_client, "user.a", "wrong-password-x").status_code for _ in range(5)
    ]
    assert statuses == [401] * 5
    locked = password_login(pw_client, "user.a", PASSWORD)
    assert locked.status_code == 429
    assert 1 <= int(locked.headers["Retry-After"]) <= 900
    # The counter holds keyed digests, never the login name.
    rows = owner.run(("app.auth_failures",), "SELECT subject_hmac FROM app.auth_failures")
    assert all(b"user.a" not in row["subject_hmac"] for row in rows)


def test_login_rotates_the_session_and_logout_ends_it(pw_client: TestClient, owner: Owner):
    give_password(owner, "city_a", "user.a", must_change=False)
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 200
    first = pw_client.cookies.get("lease_session")
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 200
    second = pw_client.cookies.get("lease_session")
    assert first and second and first != second
    pw_client.cookies.clear()
    pw_client.cookies.set("lease_session", first)
    assert pw_client.get("/me").status_code == 401  # the session sent with the login was ended
    pw_client.cookies.clear()
    pw_client.cookies.set("lease_session", second)
    assert pw_client.post("/auth/logout", headers=HEADERS).status_code == 204
    pw_client.cookies.clear()
    pw_client.cookies.set("lease_session", second)
    assert pw_client.get("/me").status_code == 401


def test_the_development_login_is_not_offered_with_the_password_login(pw_client: TestClient):
    assert pw_client.get("/auth/dev-users").status_code == 404
    response = pw_client.post("/auth/dev-login", json={"username": "admin"}, headers=HEADERS)
    assert response.status_code in (404, 405)


def test_a_temporary_password_allows_only_me_change_and_logout(pw_client: TestClient, owner: Owner):
    give_password(owner, "city_a", "user.a", must_change=True)
    response = password_login(pw_client, "user.a", PASSWORD)
    assert response.json() == {"must_change_password": True}
    assert pw_client.get("/me").json()["must_change_password"] is True
    for path in ("/contracts", "/cities"):
        assert pw_client.get(path).status_code == 403, path
    assert pw_client.post("/search", json={"query": "صيانة"}, headers=HEADERS).status_code == 403
    changed = pw_client.post(
        "/auth/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=HEADERS,
    )
    assert changed.status_code == 204
    assert pw_client.get("/me").json()["must_change_password"] is False
    assert pw_client.get("/contracts").status_code == 200
    pw_client.cookies.clear()
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 401
    assert password_login(pw_client, "user.a", NEW_PASSWORD).status_code == 200


def test_a_password_change_ends_every_other_session(make_client: Any, owner: Owner) -> None:
    give_password(owner, "city_a", "user.a", must_change=False)
    with make_client(password_login=True) as one, make_client(password_login=True) as two:
        assert password_login(one, "user.a", PASSWORD).status_code == 200
        assert password_login(two, "user.a", PASSWORD).status_code == 200
        old = one.cookies.get("lease_session")
        response = one.post(
            "/auth/password",
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            headers=HEADERS,
        )
        assert response.status_code == 204
        assert one.cookies.get("lease_session") != old  # a new cookie for this browser
        assert one.get("/me").status_code == 200
        assert two.get("/me").status_code == 401


@pytest.mark.parametrize(
    ("current", "new", "status"),
    [
        ("wrong-current-password", NEW_PASSWORD, 401),
        (PASSWORD, "short", 422),
        (PASSWORD, PASSWORD, 422),
        (PASSWORD, "user.a", 422),
        (PASSWORD, "x" * 129, 422),
    ],
)
def test_a_password_change_checks_the_current_password_and_the_policy(
    pw_client: TestClient, owner: Owner, current: str, new: str, status: int
) -> None:
    give_password(owner, "city_a", "user.a", must_change=False)
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 200
    response = pw_client.post(
        "/auth/password", json={"current_password": current, "new_password": new}, headers=HEADERS
    )
    assert response.status_code == status
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 200  # unchanged


def test_a_user_without_a_password_cannot_use_the_change_route(make_client: Any) -> None:
    # The dev login is not mounted with the password login: the session comes from a dev app.
    with make_client() as dev:
        login(dev, "city_b")
        cookie = dev.cookies.get("lease_session")
    with make_client(password_login=True) as client:
        client.cookies.set("lease_session", cookie)
        response = client.post(
            "/auth/password",
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            headers=HEADERS,
        )
        assert response.status_code == 403


def test_an_administrator_sets_a_temporary_password_shown_once(
    make_client: Any, owner: Owner
) -> None:
    marker = owner.audit_marker()
    with make_client() as admin:
        login(admin, "admin")
        response = admin.post(
            f"/admin/users/{user_id('city_b')}/password",
            json={"login_name": "  User.B "},
            headers=HEADERS,
        )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["login_name"] == "user.b"
    temporary = body["temporary_password"]
    assert len(temporary) == passwords.TEMPORARY_LENGTH
    with make_client(password_login=True) as client:
        assert password_login(client, "user.b", temporary).json() == {"must_change_password": True}
    audit = owner.audit_since(marker)
    assert [r["action"] for r in audit if r["outcome"] == "ok"].count("user.set_password") == 1
    assert temporary not in repr(audit)
    assert "user.b" not in repr(audit)


def test_setting_a_password_ends_that_users_sessions(make_client: Any, owner: Owner) -> None:
    with make_client() as admin, make_client() as victim:
        login(victim, "city_b")
        assert victim.get("/me").status_code == 200
        login(admin, "admin")
        response = admin.post(
            f"/admin/users/{user_id('city_b')}/password",
            json={"login_name": "user.b"},
            headers=HEADERS,
        )
        assert response.status_code == 200
        assert victim.get("/me").status_code == 401


@pytest.mark.parametrize(
    ("actor", "target", "body", "status"),
    [
        # Cross-user: a city user cannot set another person's password (no user:manage).
        ("city_a", "city_b", {"login_name": "user.b"}, 403),
        # Nor the administrator their own (that is the own change, with the current password).
        ("admin", "admin", {"login_name": "the.admin"}, 403),
        # An unknown user is 404, like every other object lookup.
        ("admin", "00000000-0000-0000-0000-00000000dead", {"login_name": "ghost.user"}, 404),
        ("admin", "not-a-uuid", {"login_name": "ghost.user"}, 404),
        ("admin", "city_b", {"login_name": "x"}, 422),
        ("admin", "city_b", {"login_name": "user.b", "user_id": "city_a"}, 422),
    ],
)
def test_setting_a_password_is_refused(
    make_client: Any, actor: str, target: str, body: dict[str, str], status: int
) -> None:
    path_id = str(user_id(target)) if target in ("admin", "city_b") else target
    with make_client() as client:
        login(client, actor)
        response = client.post(f"/admin/users/{path_id}/password", json=body, headers=HEADERS)
    assert response.status_code == status


def test_a_login_name_held_by_another_user_is_a_conflict(make_client: Any, owner: Owner) -> None:
    give_password(owner, "city_a", "user.a", must_change=False)
    with make_client() as admin:
        login(admin, "admin")
        response = admin.post(
            f"/admin/users/{user_id('city_b')}/password",
            json={"login_name": "user.a"},
            headers=HEADERS,
        )
    assert response.status_code == 409


def test_the_own_password_change_never_acts_on_another_user(pw_client: TestClient, owner: Owner):
    give_password(owner, "city_a", "user.a", must_change=False)
    give_password(owner, "city_b", "user.b", must_change=False)
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 200
    # An ID in the body is refused (extra fields are forbidden); the route has no path ID.
    sneaky = pw_client.post(
        "/auth/password",
        json={
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "user_id": str(user_id("city_b")),
        },
        headers=HEADERS,
    )
    assert sneaky.status_code == 422
    assert password_login(pw_client, "user.b", PASSWORD).status_code == 200


def test_the_runtime_role_has_no_privilege_on_the_credentials(app_sql: Sql) -> None:
    for statement in (
        "SELECT count(*) FROM app.user_credentials",
        "UPDATE app.user_credentials SET must_change = false",
        "DELETE FROM app.user_credentials",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            app_sql.fetch(statement)


def test_no_password_hash_or_login_name_reaches_the_logs(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    make_client: Any,
    owner: Owner,
) -> None:
    login_name = f"user.{secrets.token_hex(6)}"
    wrong_guess = secrets.token_urlsafe(16)
    give_password(owner, "city_a", login_name, must_change=True)
    stored = owner.run(("app.user_credentials",), "SELECT password_hash FROM app.user_credentials")
    marker = owner.audit_marker()
    with caplog.at_level(logging.DEBUG), make_client(password_login=True) as client:
        assert password_login(client, login_name, wrong_guess).status_code == 401
        assert password_login(client, login_name, PASSWORD).status_code == 200
        client.post(
            "/auth/password",
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            headers=HEADERS,
        )
    everything = repr(owner.audit_since(marker)) + caplog.text + "".join(capsys.readouterr())
    assert '"path": "/auth/login"' in everything  # the request log is part of what is searched
    for secret in (PASSWORD, NEW_PASSWORD, wrong_guess, login_name, stored[0][0]):
        assert secret not in everything
    assert ENV["LEASE_AUTH_HMAC_KEY"] not in everything


# --- P-18 follow-up: post-merge review of #37 (CodeRabbit CLI) -------------------------------


def test_no_session_when_the_verified_hash_was_replaced_meanwhile(
    pw_client: TestClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The login read a hash, verified the password against it, and the password was changed
    before the session was made: no session (CWE-367, finding 3)."""
    give_password(owner, "city_a", "user.a", must_change=False)
    stale = owner.run(
        ("app.user_credentials",),
        "SELECT user_id, password_hash FROM app.user_credentials WHERE login_name = 'user.a'",
    )[0]
    owner.run(
        ("app.user_credentials",),
        "UPDATE app.user_credentials SET password_hash = $1 WHERE login_name = 'user.a' "
        "RETURNING 1",
        passwords.hash_password(NEW_PASSWORD),
    )
    gateway = pw_client.app.state.sessions._gateway  # type: ignore[attr-defined]

    async def stale_read(_name: str) -> PasswordCredentials:
        return PasswordCredentials(stale["user_id"], stale["password_hash"], False)

    monkeypatch.setattr(gateway, "password_credentials", stale_read)
    marker = owner.audit_marker()
    response = password_login(pw_client, "user.a", PASSWORD)
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert not any(row["action"] == "auth.login" for row in owner.audit_since(marker))
    assert not owner.run(
        ("app.sessions",), "SELECT 1 FROM app.sessions WHERE user_id = $1", stale["user_id"]
    )


def test_the_own_change_does_not_overwrite_a_reset_made_meanwhile(
    pw_client: TestClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The current password was checked against a hash an administrator has replaced since:
    nothing is written, 409, audited (CWE-367, finding 2)."""
    give_password(owner, "city_a", "user.a", must_change=False)
    assert password_login(pw_client, "user.a", PASSWORD).status_code == 200
    stale_hash = owner.run(
        ("app.user_credentials",),
        "SELECT password_hash FROM app.user_credentials WHERE login_name = 'user.a'",
    )[0]["password_hash"]
    reset_hash = passwords.hash_password(secrets.token_urlsafe(18))
    owner.run(
        ("app.user_credentials",),
        "UPDATE app.user_credentials SET password_hash = $1, must_change = true "
        "WHERE login_name = 'user.a' RETURNING 1",
        reset_hash,
    )

    async def stale_own(_tx: object) -> tuple[str, str]:
        return "user.a", stale_hash

    monkeypatch.setattr(auth_api, "own_password_credentials", stale_own)
    marker = owner.audit_marker()
    response = pw_client.post(
        "/auth/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=HEADERS,
    )
    assert response.status_code == 409
    row = owner.run(
        ("app.user_credentials",),
        "SELECT password_hash, must_change FROM app.user_credentials WHERE login_name = 'user.a'",
    )[0]
    assert (row["password_hash"], row["must_change"]) == (reset_hash, True)
    audit = owner.audit_since(marker)
    assert any(
        (r["action"], r["reason_code"]) == ("user.change_password", "password_changed")
        for r in audit
    )


def test_the_superseded_password_functions_are_not_callable(app_sql: Sql) -> None:
    for statement in (
        "SELECT authz.complete_password_login(gen_random_uuid())",
        "SELECT authz.change_own_password('$argon2id$x')",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            app_sql.fetch(statement)


def test_the_password_change_works_with_a_pool_of_one_connection(
    make_client: Any, owner: Owner
) -> None:
    """The check of the current password uses the request's own transaction: with one pooled
    connection it neither waits for ever nor loses the failure count (finding 4)."""
    give_password(owner, "city_a", "user.a", must_change=False)
    with make_client(password_login=True, db_pool_min_size=1, db_pool_max_size=1) as client:
        assert password_login(client, "user.a", PASSWORD).status_code == 200
        wrong = {"current_password": secrets.token_urlsafe(18), "new_password": NEW_PASSWORD}
        statuses = [
            client.post("/auth/password", json=wrong, headers=HEADERS).status_code for _ in range(6)
        ]
        assert statuses[:5] == [401] * 5
        assert statuses[5] == 429  # the failures were counted, so the lockout applies
