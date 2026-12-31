"""T23, T43, T44: login resolution and sessions, through the ``authz`` functions only."""

import asyncio
import hashlib
import secrets

import asyncpg
import pytest
from dbsupport import ENV, Owner, Sql, user_id
from pydantic import SecretStr

from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC
from lease_rag.infrastructure import purge
from lease_rag.infrastructure.pg import MaintenanceSettings

CITY_A = user_id("city_a")
CREATE = "SELECT authz.create_session($1, $2, $3, $4)"
RESOLVE = "SELECT authz.resolve_session($1)"


def new_token() -> tuple[str, bytes]:
    value = secrets.token_urlsafe(32)
    return value, hashlib.sha256(value.encode()).digest()


def sessions(owner: Owner) -> list[dict[str, object]]:
    return [dict(row) for row in owner.run(("app.sessions",), "SELECT * FROM app.sessions")]


def test_t23_resolve_login_returns_null_for_unknown_and_inactive_alike(
    app_sql: Sql, owner: Owner
) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(None, "SELECT authz.resolve_login('dev:city_a')") == CITY_A
    assert app_sql.call(None, "SELECT authz.resolve_login('dev:inactive')") is None
    assert app_sql.call(None, "SELECT authz.resolve_login('dev:nobody')") is None
    assert app_sql.call(None, "SELECT authz.resolve_login('')") is None
    assert app_sql.call(None, "SELECT authz.resolve_login(NULL)") is None
    assert app_sql.call(None, "SELECT authz.resolve_login($1)", "x" * 300) is None
    assert app_sql.call(None, "SELECT authz.resolve_login($1)", "' OR is_active --") is None
    rows = owner.audit_since(marker)
    # A success is audited; failures are counted in app.auth_failures by the API and audited in
    # aggregate by the purge (F-51, migration 0018), so they leave no row here.
    assert [(row["action"], row["outcome"], row["actor_user_id"]) for row in rows] == [
        ("auth.login", "ok", CITY_A),
    ]
    assert all(row["target_id"] is None and row["detail"] is None for row in rows)


def test_a_service_principal_never_logs_in_or_holds_a_session(app_sql: Sql) -> None:
    """T31: the folder-sync principal exists for jobs only."""
    assert app_sql.call(None, "SELECT authz.resolve_login('service:folder-sync')") is None
    _, digest = new_token()
    assert app_sql.call(None, CREATE, SERVICE_FOLDER_SYNC, digest, 28800, 1800) is False


def test_t23_public_cannot_execute_any_function(app_sql: Sql) -> None:
    rows = app_sql.fetch(
        "SELECT n.nspname || '.' || p.proname AS name, p.prosecdef, p.proconfig, "
        "  pg_catalog.has_function_privilege('public', p.oid, 'EXECUTE') AS public_execute, "
        "  pg_catalog.has_function_privilege('lease_app', p.oid, 'EXECUTE') AS app_execute, "
        "  pg_catalog.pg_get_userbyid(p.proowner) AS owner "
        "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname IN ('authz', 'maint', 'app', 'migrate', 'ingest')"
    )
    # 24 of Phase 3a; 8 more in authz (3 helpers, the circuit, the source lockout, archive,
    # unarchive, re-process; record_auth_failure replaced, not added); 5 bootstrap; 6 ingest;
    # 2 more in ingest for the sync path (enqueue_document and its audit helper, 0019); 2 more
    # for the item guard (_enqueue, enqueue_version, 0023); 2 for renewal links (link_renewal,
    # confirm_renewal, 0027). The trigger functions of 0009 and
    # 0022 are not SECURITY DEFINER and are left out here; PUBLIC cannot execute them either.
    triggers = {"app.contracts_never_back_to_unassigned", "app.contract_documents_guard_current"}
    assert {row["name"] for row in rows} >= triggers
    assert not any(
        row["public_execute"] or row["prosecdef"] for row in rows if row["name"] in triggers
    )
    # app.search_keys (0026) feeds a generated column: plain IMMUTABLE, not SECURITY DEFINER,
    # executable by its owner and the ingest role only. app.upload_reason (0037) maps an error
    # class to a reason code and reads no table: executable by the two definer roles only.
    helpers = {"app.search_keys", "app.upload_reason"}
    assert not any(
        row["public_execute"] or row["prosecdef"] or row["app_execute"]
        for row in rows
        if row["name"] in helpers
    )
    functions = [row for row in rows if row["name"] not in triggers | helpers]
    # 0032: import_users, _import_city. 0033: confirm_contract_terms,
    # confirm_contract_with_terms, terms_version and their helpers (_iso_date, _terms_problem,
    # _terms_of, _terms_version, _write_terms). 0034: ingest._showroom_ok, authz._showroom_ok,
    # and the three registration functions with the showroom argument (the ones without it
    # stay: nothing is dropped). 0035: authz._has_page_images, request_page_image_backfill.
    # 0036: fold_search, contract_confirmers, list_uploaders, and update_user with the right
    # to upload (the one of 0024 stays). 0037: 13 in authz (_upload_state, _upload_limit,
    # upload_admission, submit_upload, _own_uploads, list_uploads, get_upload,
    # _upload_decisions, list_upload_decisions, get_upload_decision, accept_upload,
    # reject_upload, renewed_contracts) and 4 in ingest (_upload_audit, received_uploads,
    # reject_upload, store_upload); request_reprocess, request_page_image_backfill and
    # ingest._enqueue are replaced, not added. 0038: authz._drop_chats_of_deactivated_user, the
    # trigger function that deletes a deactivated user's conversations (SECURITY DEFINER,
    # unlike the two trigger functions above); maint.purge_expired is replaced, not added.
    # 0039: maint.ingestion_counts. 0040: authz.renewal_states.
    assert len(functions) == 107
    superseded = {"complete_password_login", "change_own_password"}
    for row in functions:
        assert not row["public_execute"], row["name"]
        assert row["prosecdef"], row["name"]
        assert row["proconfig"] == ["search_path=pg_catalog, pg_temp"], row["name"]
        schema, name = row["name"].split(".")
        bootstrap = name.startswith(("bootstrap_", "_bootstrap_"))
        expected_owner = {
            "authz": "lease_bootstrap_definer" if bootstrap else "lease_authz_definer",
            "maint": "lease_maint_definer",
            "ingest": "lease_ingest_definer",
        }[schema]
        assert row["owner"] == expected_owner, row["name"]
        if name in superseded:
            continue  # two overloads: checked below
        assert row["app_execute"] == (
            schema == "authz"
            and not name.startswith("_")
            and not bootstrap
            and name != "normalize_city_name"
        ), row["name"]
    # 0031 replaced the one-argument forms; they stay, but only the new form is executable
    # (which one: test_api_password_login, test_the_superseded_password_functions_...).
    for name in superseded:
        executable = [row["app_execute"] for row in functions if row["name"] == f"authz.{name}"]
        assert sorted(executable) == [False, True], name


def test_t23_other_roles_cannot_reach_the_login_functions(maint_sql: Sql) -> None:
    for statement in (
        "SELECT authz.resolve_login('dev:city_a')",
        "SELECT authz.resolve_session('\\x00'::bytea)",
        "SELECT authz.move_contract(NULL, NULL)",
        "SELECT count(*) FROM app.sessions",
        "SELECT count(*) FROM app.contracts",
        "SELECT count(*) FROM app.users",
        "DELETE FROM app.audit_log WHERE true",
    ):
        assert isinstance(maint_sql.error(None, statement), asyncpg.InsufficientPrivilegeError), (
            statement
        )


def test_t43_only_the_hash_is_stored(app_sql: Sql, owner: Owner) -> None:
    value, digest = new_token()
    marker = owner.audit_marker()
    assert app_sql.call(None, CREATE, CITY_A, digest, 28800, 1800) is True
    stored = sessions(owner)
    assert len(stored) == 1
    assert stored[0]["token_hash"] == digest
    assert stored[0]["user_id"] == CITY_A
    assert value not in repr(stored)
    audit = owner.audit_since(marker)
    assert [(row["action"], row["outcome"], row["actor_user_id"]) for row in audit] == [
        ("session.create", "ok", CITY_A)
    ]
    assert value not in repr(audit)
    assert digest.hex() not in repr(audit)
    assert app_sql.call(None, RESOLVE, digest) == CITY_A
    # The raw value is not a key to anything.
    assert app_sql.call(None, RESOLVE, value.encode()[:32]) is None


def test_t43_the_runtime_role_cannot_read_or_write_the_session_table(app_sql: Sql) -> None:
    _, digest = new_token()
    app_sql.call(None, CREATE, CITY_A, digest, 28800, 1800)
    for statement in (
        "SELECT * FROM app.sessions",
        "SELECT user_id FROM app.sessions",
        "UPDATE app.sessions SET user_id = user_id",
        "INSERT INTO app.sessions (token_hash, user_id, "
        "absolute_expires_at, idle_seconds, idle_expires_at) "
        "SELECT token_hash, user_id, absolute_expires_at, "
        "idle_seconds, idle_expires_at FROM app.sessions",
        "DELETE FROM app.sessions WHERE true",
    ):
        for actor in (None, CITY_A, user_id("admin")):
            assert isinstance(
                app_sql.error(actor, statement), asyncpg.InsufficientPrivilegeError
            ), statement


def test_session_is_not_created_for_inactive_or_unknown_users(app_sql: Sql, owner: Owner) -> None:
    _, digest = new_token()
    assert app_sql.call(None, CREATE, user_id("inactive"), digest, 28800, 1800) is False
    assert app_sql.call(None, CREATE, None, digest, 28800, 1800) is False
    assert sessions(owner) == []


@pytest.mark.parametrize(
    "arguments",
    [
        (b"short", 28800, 1800),
        (None, 28800, 1800),
        (b"x" * 32, 0, 1),
        (b"x" * 32, 90000, 60),
        (b"x" * 32, 60, 120),
    ],
)
def test_session_arguments_are_validated(app_sql: Sql, arguments: tuple[object, ...]) -> None:
    error = app_sql.error(None, CREATE, CITY_A, *arguments)
    assert isinstance(error, asyncpg.InvalidParameterValueError), error


def test_t44_idle_expiry(app_sql: Sql, owner: Owner) -> None:
    _, digest = new_token()
    app_sql.call(None, CREATE, CITY_A, digest, 28800, 1800)
    assert app_sql.call(None, RESOLVE, digest) == CITY_A
    owner.run(
        ("app.sessions",),
        "UPDATE app.sessions SET idle_expires_at = now() - interval '1 second' RETURNING 1",
    )
    assert app_sql.call(None, RESOLVE, digest) is None
    # A touch does not revive it.
    app_sql.call(None, "SELECT authz.touch_session($1)", digest)
    assert app_sql.call(None, RESOLVE, digest) is None


def test_t44_absolute_expiry(app_sql: Sql, owner: Owner) -> None:
    _, digest = new_token()
    app_sql.call(None, CREATE, CITY_A, digest, 28800, 1800)
    # Use never moves the idle expiry past the absolute one ...
    owner.run(
        ("app.sessions",),
        "UPDATE app.sessions SET absolute_expires_at = now() + interval '10 seconds', "
        "idle_expires_at = now() + interval '5 seconds' RETURNING 1",
    )
    app_sql.call(None, "SELECT authz.touch_session($1)", digest)
    row = sessions(owner)[0]
    assert row["idle_expires_at"] == row["absolute_expires_at"]
    # ... and past the absolute expiry the session is gone, however recently it was used.
    owner.run(
        ("app.sessions",),
        "UPDATE app.sessions SET created_at = now() - interval '8 hours', last_used_at = now(), "
        "absolute_expires_at = now() - interval '1 second', "
        "idle_expires_at = now() - interval '1 second' "
        "RETURNING 1",
    )
    assert app_sql.call(None, RESOLVE, digest) is None


def test_t44_session_of_a_deactivated_user_and_an_ended_session(app_sql: Sql, owner: Owner) -> None:
    _, first = new_token()
    _, second = new_token()
    app_sql.call(None, CREATE, CITY_A, first, 28800, 1800)
    app_sql.call(None, CREATE, user_id("city_b"), second, 28800, 1800)

    marker = owner.audit_marker()
    app_sql.call(None, "SELECT authz.end_session($1)", second)
    assert app_sql.call(None, RESOLVE, second) is None
    assert [(row["action"], row["actor_user_id"]) for row in owner.audit_since(marker)] == [
        ("session.end", user_id("city_b"))
    ]
    app_sql.call(None, "SELECT authz.end_session($1)", second)  # ending twice is not an error

    owner.run(
        ("app.users",), "UPDATE app.users SET is_active = false WHERE id = $1 RETURNING 1", CITY_A
    )
    assert app_sql.call(None, RESOLVE, first) is None


def test_t44_purge_removes_expired_sessions_only(
    app_sql: Sql, maint_sql: Sql, owner: Owner
) -> None:
    _, expired = new_token()
    _, live = new_token()
    app_sql.call(None, CREATE, CITY_A, expired, 28800, 1800)
    app_sql.call(None, CREATE, CITY_A, live, 28800, 1800)
    owner.run(
        ("app.sessions",),
        "UPDATE app.sessions SET idle_expires_at = now() - interval "
        "'1 second' WHERE token_hash = $1 RETURNING 1",
        expired,
    )
    marker = owner.audit_marker()
    with maint_sql.transaction(commit=True):
        result = maint_sql.fetchval("SELECT maint.purge_expired()")
    assert '"sessions": 1' in result
    assert [row["token_hash"] for row in sessions(owner)] == [live]
    audit = owner.audit_since(marker)
    assert [(row["action"], row["actor_user_id"]) for row in audit] == [("maint.purge", None)]
    assert audit[0]["detail"] == {
        "sessions": 1,
        "auth_failures": 0,
        "auth_failure_windows": 0,
        "rate_limit_state": 0,
        "chat_conversations": 0,
    }


def test_purge_job_runs_as_the_maintenance_login(owner: Owner) -> None:
    settings = MaintenanceSettings(
        db_host=ENV["LEASE_DB_HOST"],
        db_port=int(ENV.get("LEASE_DB_PORT", "5432")),
        db_name=ENV.get("LEASE_DB_NAME", "lease_rag"),
        db_sslmode="disable",
        db_maint_password=SecretStr(ENV["LEASE_DB_MAINT_PASSWORD"]),
    )
    counts = asyncio.run(purge.run(settings))
    assert counts == {
        "sessions": 0,
        "auth_failures": 0,
        "auth_failure_windows": 0,
        "rate_limit_state": 0,
        "chat_conversations": 0,
    }
