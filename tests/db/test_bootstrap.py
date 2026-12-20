"""T48, T49: the first-administrator procedure and the only path to contract:read_all (OPEN-16).

``lease_bootstrap`` can do nothing but execute the three ``authz.bootstrap_*`` functions.
``bootstrap_administrator`` succeeds only while no active person holds ``user:manage``;
``bootstrap_grant_read_all`` only for such a person. Audit rows carry no actor and never the
address.
"""

from typing import Final
from uuid import UUID, uuid4

import asyncpg
import pytest
from dbsupport import Owner, Sql, role_id, user_id

ADMINISTRATOR: Final = "SELECT authz.bootstrap_administrator($1, $2)"
GRANT: Final = "SELECT authz.bootstrap_grant_read_all($1)"
REVOKE: Final = "SELECT authz.bootstrap_revoke_read_all($1)"


def new_email() -> str:
    return f"first-admin-{uuid4().hex[:8]}@dev.invalid"


def deactivate(owner: Owner, username: str) -> None:
    owner.run(
        ("app.users",),
        "UPDATE app.users SET is_active = false WHERE id = $1 RETURNING 1",
        user_id(username),
    )


def user_by_email(owner: Owner, email: str) -> dict[str, object]:
    rows = owner.run(
        ("app.users",),
        "SELECT id, external_subject, is_active, is_service FROM app.users "
        "WHERE lower(email) = lower($1)",
        email,
    )
    return dict(rows[0])


def roles_of(owner: Owner, user: object) -> set[UUID]:
    rows = owner.run(
        ("app.user_roles",), "SELECT role_id FROM app.user_roles WHERE user_id = $1", user
    )
    return {row["role_id"] for row in rows}


def audit(owner: Owner, marker: int) -> list[tuple[object, ...]]:
    return [
        (r["actor_user_id"], r["action"], r["outcome"], r["reason_code"], r["target_id"])
        for r in owner.audit_since(marker)
    ]


def test_t48_refused_while_an_active_administrator_exists(bootstrap_sql: Sql, owner: Owner) -> None:
    email = new_email()
    marker = owner.audit_marker()
    assert bootstrap_sql.call(None, ADMINISTRATOR, email, "First admin (dev)") == (
        "rejected:administrator_exists"
    )
    assert audit(owner, marker) == [
        (None, "bootstrap.administrator", "rejected", "administrator_exists", None)
    ]
    assert not owner.run(("app.users",), "SELECT 1 FROM app.users WHERE lower(email) = $1", email)


def test_t48_creates_the_first_administrator_once(bootstrap_sql: Sql, owner: Owner) -> None:
    deactivate(owner, "admin")  # no active administrator left
    email = new_email()
    marker = owner.audit_marker()
    assert bootstrap_sql.call(None, ADMINISTRATOR, email.upper(), " First admin (dev) ") == "ok"
    created = user_by_email(owner, email)
    assert created["is_active"] is True
    assert created["is_service"] is False
    # A provisional subject, bound at the first identity-provider login; no address in it.
    assert str(created["external_subject"]).startswith("pending:")
    assert email not in str(created["external_subject"])
    assert roles_of(owner, created["id"]) == {role_id("administrator")}
    rows = owner.audit_since(marker)
    assert [(r["actor_user_id"], r["action"], r["outcome"], r["target_id"]) for r in rows] == [
        (None, "bootstrap.administrator", "ok", str(created["id"]))
    ]
    assert rows[0]["detail"] == {"created": True}
    assert email not in str(rows)
    # Once there is an administrator, the procedure refuses.
    assert bootstrap_sql.call(None, ADMINISTRATOR, new_email(), "Second (dev)") == (
        "rejected:administrator_exists"
    )


def test_t48_an_existing_user_is_activated_not_duplicated(bootstrap_sql: Sql, owner: Owner) -> None:
    deactivate(owner, "admin")
    marker = owner.audit_marker()
    assert (
        bootstrap_sql.call(None, ADMINISTRATOR, "admin@dev.invalid", "Rent manager (dev)") == "ok"
    )
    assert user_by_email(owner, "admin@dev.invalid")["is_active"] is True
    assert owner.audit_since(marker)[0]["detail"] == {"created": False}


@pytest.mark.parametrize(
    ("email", "name"),
    [
        ("not-an-address", "Name"),
        ("a@b@c", "Name"),
        ("x@dev.invalid", ""),
        ("x@dev.invalid", "n" * 201),
        (None, "Name"),
        ("folder-sync@service.invalid", "A service principal is not a person"),
    ],
)
def test_t48_invalid_arguments(
    bootstrap_sql: Sql, owner: Owner, email: str | None, name: str
) -> None:
    deactivate(owner, "admin")
    marker = owner.audit_marker()
    assert bootstrap_sql.call(None, ADMINISTRATOR, email, name) == "rejected:invalid_argument"
    assert audit(owner, marker) == [
        (None, "bootstrap.administrator", "rejected", "invalid_argument", None)
    ]


def test_t49_read_all_is_granted_to_the_administrator_only(
    bootstrap_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    owner.drop_read_all("admin")
    marker = owner.audit_marker()
    assert bootstrap_sql.call(None, GRANT, "admin@dev.invalid") == "ok"
    assert role_id("reader_all") in roles_of(owner, user_id("admin"))
    assert bootstrap_sql.call(None, GRANT, "admin@dev.invalid") == "rejected:no_change"
    assert bootstrap_sql.call(None, GRANT, "city_a@dev.invalid") == "rejected:not_administrator"
    assert bootstrap_sql.call(None, GRANT, "nobody@dev.invalid") == "rejected:unknown_user"
    assert bootstrap_sql.call(None, GRANT, "folder-sync@service.invalid") == "rejected:unknown_user"
    assert [row[1:4] for row in audit(owner, marker)] == [
        ("bootstrap.grant_read_all", "ok", None),
        ("bootstrap.grant_read_all", "rejected", "no_change"),
        ("bootstrap.grant_read_all", "rejected", "not_administrator"),
        ("bootstrap.grant_read_all", "rejected", "unknown_user"),
        ("bootstrap.grant_read_all", "rejected", "unknown_user"),
    ]
    # The administrator, now holding read_all, still cannot hand it out (T49).
    assert (
        app_sql.call(
            user_id("admin"),
            "SELECT authz.grant_role($1, $2)",
            user_id("city_a"),
            role_id("reader_all"),
        )
        == "rejected:reserved_role"
    )


def test_t49_read_all_is_revoked_only_through_the_bootstrap_path(
    bootstrap_sql: Sql, owner: Owner
) -> None:
    assert bootstrap_sql.call(None, REVOKE, "admin@dev.invalid") == "ok"
    assert role_id("reader_all") not in roles_of(owner, user_id("admin"))
    assert bootstrap_sql.call(None, REVOKE, "admin@dev.invalid") == "rejected:no_change"
    assert bootstrap_sql.call(None, REVOKE, "nobody@dev.invalid") == "rejected:unknown_user"


@pytest.mark.parametrize("login", ["app", "ingest", "maint"])
def test_t48_only_the_bootstrap_login_executes_the_procedure(connect, login: str) -> None:  # type: ignore[no-untyped-def]
    sql = connect(login)
    try:
        for statement, arguments in (
            (ADMINISTRATOR, (new_email(), "x")),
            (GRANT, ("admin@dev.invalid",)),
            (REVOKE, ("admin@dev.invalid",)),
        ):
            error = sql.error(user_id("admin"), statement, *arguments)
            assert isinstance(
                error, asyncpg.InsufficientPrivilegeError | asyncpg.InvalidSchemaNameError
            ), (login, statement)
    finally:
        sql.close()


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT count(*) FROM app.users",
        "SELECT count(*) FROM app.contracts",
        "SELECT count(*) FROM app.user_roles",
        "INSERT INTO app.user_roles (user_id, role_id) SELECT id, id FROM app.roles",
        "UPDATE app.users SET is_active = true",
        "SELECT authz.grant_role(gen_random_uuid(), gen_random_uuid())",
        "SELECT authz._bootstrap_audit('bootstrap.probe', 'ok', NULL, NULL, NULL)",
        "SELECT maint.purge_expired()",
    ],
)
def test_t48_the_bootstrap_login_can_do_nothing_else(bootstrap_sql: Sql, statement: str) -> None:
    error = bootstrap_sql.error(None, statement)
    assert isinstance(error, asyncpg.InsufficientPrivilegeError | asyncpg.InvalidSchemaNameError), (
        statement,
        error,
    )


# ---------------------------------------------------------------- P-18: set-password
SET_CREDENTIAL: Final = "SELECT authz.bootstrap_set_password($1, $2, $3)"


def test_p18_the_administrator_gets_a_temporary_password(bootstrap_sql: Sql, owner: Owner) -> None:
    from lease_rag.services import passwords

    marker = owner.audit_marker()
    hashed = passwords.hash_password("synthetic temporary value")
    assert (
        bootstrap_sql.call(None, SET_CREDENTIAL, "Admin@dev.invalid", "the.admin", hashed) == "ok"
    )
    rows = owner.run(
        ("app.user_credentials",),
        "SELECT user_id, login_name, password_hash, must_change FROM app.user_credentials",
    )
    assert [tuple(row) for row in rows] == [(user_id("admin"), "the.admin", hashed, True)]
    assert audit(owner, marker) == [
        (None, "bootstrap.set_password", "ok", None, str(user_id("admin")))
    ]
    assert "the.admin" not in repr(owner.audit_since(marker))


@pytest.mark.parametrize(
    ("email", "login_name", "hashed", "result"),
    [
        ("city_a@dev.invalid", "user.a", "$argon2id$v=19$x", "rejected:not_administrator"),
        ("nobody@dev.invalid", "user.x", "$argon2id$v=19$x", "rejected:not_administrator"),
        ("admin@dev.invalid", "BAD NAME", "$argon2id$v=19$x", "rejected:invalid_argument"),
        ("admin@dev.invalid", "the.admin", "plain-text-password", "rejected:invalid_argument"),
    ],
)
def test_p18_set_password_refusals(
    bootstrap_sql: Sql, owner: Owner, email: str, login_name: str, hashed: str, result: str
) -> None:
    assert bootstrap_sql.call(None, SET_CREDENTIAL, email, login_name, hashed) == result
    rows = owner.run(("app.user_credentials",), "SELECT count(*) AS n FROM app.user_credentials")
    assert rows[0]["n"] == 0
