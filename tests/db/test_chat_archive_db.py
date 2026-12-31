"""P-24: the chat archive in the database (migration 0038).

Owner only for the runtime role; the purge sees expired conversations and the deactivation
those of an inactive user, each by its filter columns and never the content.
"""

import json
from typing import Any, Final

import asyncpg
import pytest
from dbsupport import ORIGIN, Owner, Sql, city_id, login, user_id

A: Final = user_id("city_a")
B: Final = user_id("city_b")
READER: Final = user_id("reader")
ADMIN: Final = user_id("admin")
TABLES: Final = (
    "app.chat_conversations",
    "app.chat_messages",
    "app.chat_message_sources",
    "app.chat_message_scope_cities",
)
# Constant statements, one per table: no SQL is built from a name (CLAUDE.md rule 9).
COUNT: Final = {
    "app.chat_conversations": "SELECT count(*) AS n FROM app.chat_conversations",
    "app.chat_messages": "SELECT count(*) AS n FROM app.chat_messages",
    "app.chat_message_sources": "SELECT count(*) AS n FROM app.chat_message_sources",
    "app.chat_message_scope_cities": "SELECT count(*) AS n FROM app.chat_message_scope_cities",
}
DELETE_ALL: Final = {
    "app.chat_conversations": "DELETE FROM app.chat_conversations WHERE true",
    "app.chat_messages": "DELETE FROM app.chat_messages WHERE true",
    "app.chat_message_sources": "DELETE FROM app.chat_message_sources WHERE true",
    "app.chat_message_scope_cities": "DELETE FROM app.chat_message_scope_cities WHERE true",
}
NEW: Final = (
    "INSERT INTO app.chat_conversations (owner_user_id, title) VALUES ($1, 'title') RETURNING id"
)
MESSAGE: Final = (
    "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, content) "
    "VALUES ($1, $2, $3, $4, 'text') RETURNING position"
)
SCOPE: Final = (
    "INSERT INTO app.chat_message_scope_cities "
    "(conversation_id, position, owner_user_id, city_id) VALUES ($1, 2, $2, $3) RETURNING 1"
)


def conversation(app_sql: Sql, owner_id: Any) -> Any:
    """A conversation of ``owner_id`` with a question and an answer, written as that user."""
    with app_sql.transaction(owner_id, commit=True):
        found = app_sql.fetchval(NEW, owner_id)
        app_sql.fetchval(MESSAGE, found, owner_id, 1, "user")
        app_sql.fetchval(MESSAGE, found, owner_id, 2, "assistant")
    return found


def count(owner: Owner, table: str = "app.chat_conversations") -> int:
    return int(owner.run(TABLES, COUNT[table])[0]["n"])


@pytest.mark.parametrize("other", [B, READER, ADMIN, None])
def test_nobody_but_the_owner_reaches_a_conversation(
    app_sql: Sql, owner: Owner, other: Any
) -> None:
    mine = conversation(app_sql, A)
    with app_sql.transaction(other, commit=True):
        for table in TABLES:
            assert app_sql.fetchval(COUNT[table]) == 0
        assert app_sql.execute("DELETE FROM app.chat_conversations WHERE true") == "DELETE 0"
        assert (
            app_sql.execute("UPDATE app.chat_conversations SET message_count = 9 WHERE true")
            == "UPDATE 0"
        )
    assert count(owner) == 1 and count(owner, "app.chat_messages") == 2
    # Nor can another user write into it, or make a conversation in the owner's name.
    for statement, arguments in (
        (NEW, (A,)),
        (MESSAGE, (mine, A, 3, "user")),
        (SCOPE, (mine, A, city_id("RIYADH"))),
    ):
        error = app_sql.error(other, statement, *arguments)
        assert isinstance(error, asyncpg.InsufficientPrivilegeError), (statement, error)
    with app_sql.transaction(A):
        assert app_sql.fetchval("SELECT count(*) FROM app.chat_messages") == 2


def test_a_child_row_cannot_name_another_owner_than_its_conversation(app_sql: Sql) -> None:
    mine = conversation(app_sql, A)
    error = app_sql.error(B, MESSAGE, mine, B, 3, "user")
    assert isinstance(error, asyncpg.ForeignKeyViolationError)
    error = app_sql.error(B, SCOPE, mine, B, city_id("DAMMAM"))
    assert isinstance(error, asyncpg.ForeignKeyViolationError)


def test_the_runtime_role_changes_no_message_and_no_title(app_sql: Sql) -> None:
    conversation(app_sql, A)
    for statement in (
        "UPDATE app.chat_messages SET content = 'other' WHERE true",
        "DELETE FROM app.chat_messages WHERE true",
        "DELETE FROM app.chat_message_sources WHERE true",
        "DELETE FROM app.chat_message_scope_cities WHERE true",
        "UPDATE app.chat_conversations SET title = 'other' WHERE true",
        "UPDATE app.chat_conversations SET owner_user_id = owner_user_id WHERE true",
    ):
        assert isinstance(app_sql.error(A, statement), asyncpg.InsufficientPrivilegeError)


def test_the_period_and_the_scope_are_held_by_checks(app_sql: Sql) -> None:
    mine = conversation(app_sql, A)
    for statement in (
        # The period follows the last message: it cannot be made longer.
        "UPDATE app.chat_conversations SET expires_at = expires_at + interval '1 day' WHERE true",
        # An answer with results or sources has a scope; a question has none.
        "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, "
        "content, results) VALUES ($1, $2, 4, 'assistant', 'x', '[]')",
        "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, "
        "content, source_count) VALUES ($1, $2, 4, 'assistant', 'x', 1)",
        "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, "
        "content, scope) VALUES ($1, $2, 3, 'user', 'x', 'all')",
        "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, "
        "content, scope, scope_city_count) VALUES ($1, $2, 4, 'assistant', 'x', 'all', 2)",
        "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, "
        "content) VALUES ($1, $2, 101, 'user', 'x')",
    ):
        arguments = (mine, A) if "$1" in statement else ()
        error = app_sql.error(A, statement, *arguments)
        assert isinstance(error, asyncpg.CheckViolationError), (statement, error)


@pytest.mark.parametrize("login_role", ["maint", "ingest", "bootstrap"])
def test_no_other_login_reads_or_deletes_the_archive(
    connect: Any, app_sql: Sql, owner: Owner, login_role: str
) -> None:
    conversation(app_sql, A)
    sql = connect(login_role)
    try:
        for table in TABLES:
            for statement in (COUNT[table], DELETE_ALL[table]):
                error = sql.error(None, statement)
                assert isinstance(
                    error, asyncpg.InsufficientPrivilegeError | asyncpg.InvalidSchemaNameError
                ), (login_role, statement, error)
    finally:
        sql.close()
    assert count(owner) == 1


def test_the_definer_roles_hold_their_filter_columns_only(app_sql: Sql) -> None:
    readable: dict[str, set[tuple[str, str]]] = {}
    for row in app_sql.fetch(
        "SELECT r.rolname, c.relname, a.attname "
        "FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'app' "
        "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 "
        "  AND NOT a.attisdropped "
        "CROSS JOIN pg_catalog.pg_roles r "
        "WHERE c.relname IN ('chat_conversations', 'chat_messages', 'chat_message_sources', "
        "                    'chat_message_scope_cities') "
        "  AND r.rolname LIKE 'lease\\_%' ESCAPE '\\' AND r.rolname <> 'lease_db_owner' "
        "  AND NOT pg_catalog.pg_has_role(r.oid, 'lease_db_owner', 'USAGE') "
        "  AND pg_catalog.has_column_privilege(r.oid, c.oid, a.attnum, 'SELECT')"
    ):
        readable.setdefault(row["rolname"], set()).add((row["relname"], row["attname"]))
    assert readable["lease_maint_definer"] == {
        ("chat_conversations", "id"),
        ("chat_conversations", "expires_at"),
    }
    assert readable["lease_authz_definer"] == {
        ("chat_conversations", "id"),
        ("chat_conversations", "owner_user_id"),
    }
    # Content, title and results: the runtime role alone.
    holders = {
        role
        for role, columns in readable.items()
        if columns & {("chat_messages", "content"), ("chat_messages", "results"),
                      ("chat_conversations", "title")}
    }  # fmt: skip
    assert holders == {"lease_app_rw", "lease_app"}
    assert set(readable) == {"lease_app_rw", "lease_app", "lease_maint_definer",
                             "lease_authz_definer"}  # fmt: skip


def test_the_purge_deletes_expired_conversations_only(
    app_sql: Sql, maint_sql: Sql, owner: Owner
) -> None:
    old, live = conversation(app_sql, A), conversation(app_sql, B)
    owner.run(
        TABLES,
        "UPDATE app.chat_conversations SET last_message_at = now() - interval '90 days 1 second', "
        "expires_at = now() - interval '1 second' WHERE id = $1 RETURNING 1",
        old,
    )
    marker = owner.audit_marker()
    with maint_sql.transaction(commit=True):
        result = json.loads(maint_sql.fetchval("SELECT maint.purge_expired()"))
    assert result["chat_conversations"] == 1
    left = owner.run(TABLES, "SELECT conversation_id FROM app.chat_messages")
    assert {row["conversation_id"] for row in left} == {live}
    (audit,) = owner.audit_since(marker)
    assert audit["action"] == "maint.purge" and audit["detail"]["chat_conversations"] == 1
    assert "title" not in repr(audit) and "text" not in repr(audit)


def test_deactivating_a_user_deletes_that_users_conversations(
    make_client: Any, app_sql: Sql, owner: Owner
) -> None:
    conversation(app_sql, A)
    conversation(app_sql, A)
    kept = conversation(app_sql, B)
    head = {"Origin": ORIGIN}
    with make_client() as client:
        login(client, "admin")
        marker = owner.audit_marker()
        off = client.patch(f"/admin/users/{A}", json={"is_active": False}, headers=head)
        assert off.status_code == 200, off.text
        left = owner.run(TABLES, "SELECT id FROM app.chat_conversations")
        assert [row["id"] for row in left] == [kept]
        assert count(owner, "app.chat_messages") == 2
        audit = [r for r in owner.audit_since(marker) if r["action"].startswith("chat.")]
        assert [(r["action"], r["reason_code"], r["target_id"], r["detail"]) for r in audit] == [
            ("chat.conversations_delete", "user_deactivated", str(A), {"conversations": 2})
        ]
        assert audit[0]["actor_user_id"] == ADMIN
        # Active again: the user starts with no history. Switching on deletes nothing.
        marker = owner.audit_marker()
        on = client.patch(f"/admin/users/{A}", json={"is_active": True}, headers=head)
        assert on.status_code == 200
        assert [
            row["id"] for row in owner.run(TABLES, "SELECT id FROM app.chat_conversations")
        ] == [kept]
        assert not [r for r in owner.audit_since(marker) if r["action"].startswith("chat.")]


def test_the_definer_roles_reach_only_the_rows_they_may_delete(
    app_sql: Sql, maint_sql: Sql, owner: Owner
) -> None:
    # Nothing expired and nobody inactive: the purge and a change of a user that does not
    # deactivate delete nothing.
    conversation(app_sql, A)
    with maint_sql.transaction(commit=True):
        assert (
            json.loads(maint_sql.fetchval("SELECT maint.purge_expired()"))["chat_conversations"]
            == 0
        )
    with app_sql.transaction(ADMIN, commit=True):
        assert app_sql.fetchval("SELECT authz.update_user($1, true, NULL::uuid[])", A) in (
            "ok",
            "rejected:no_change",
        )
    assert count(owner) == 1
