"""T45 and the limits themselves: failed-login lockout and the per-user API limit (T41 in part)."""

import asyncpg
import pytest
from dbsupport import ORIGIN, Owner, Sql, login, session_cookie, use_session, user_id

CITY_A, CITY_B = user_id("city_a"), user_id("city_b")
HIT = (
    "INSERT INTO app.rate_limit_state AS r (user_id, limit_name, window_start, request_count) "
    "VALUES ($1, 'api', now(), 1) "
    "ON CONFLICT (user_id, limit_name) DO UPDATE SET request_count = r.request_count + 1 "
    "RETURNING request_count"
)
# subject, source, max per subject, max per source, window, circuit threshold, circuit window
RECORD = "SELECT authz.record_auth_failure($1, $2, 5, 20, 900, 50, 300)"
SOURCE = b"n" * 32


def test_t45_rate_limit_state_holds_a_user_a_window_and_a_count_only(app_sql: Sql) -> None:
    rows = app_sql.fetch(
        "SELECT a.attname FROM pg_catalog.pg_attribute a "
        "WHERE a.attrelid = 'app.rate_limit_state'::regclass "
        "AND a.attnum > 0 AND NOT a.attisdropped"
    )
    # No address, no path, no user agent, nothing of the request.
    assert {row["attname"] for row in rows} == {
        "user_id",
        "limit_name",
        "window_start",
        "request_count",
        "updated_at",
    }
    failures = app_sql.fetch(
        "SELECT a.attname FROM pg_catalog.pg_attribute a "
        "WHERE a.attrelid = 'app.auth_failures'::regclass AND a.attnum > 0 AND NOT a.attisdropped"
    )
    # Keyed digests only: never the subject or the address itself (F-51).
    assert {row["attname"] for row in failures} == {
        "id",
        "subject_hmac",
        "source_hmac",
        "occurred_at",
    }


def test_t45_a_user_reaches_only_the_own_counter(app_sql: Sql) -> None:
    assert app_sql.call(CITY_A, HIT, CITY_A) == 1
    assert app_sql.call(CITY_B, HIT, CITY_B) == 1
    with app_sql.transaction(CITY_A):
        assert [
            row["user_id"] for row in app_sql.fetch("SELECT user_id FROM app.rate_limit_state")
        ] == [CITY_A]
        # Another user's row cannot be reset or raised: it is not there.
        assert (
            app_sql.execute(
                "UPDATE app.rate_limit_state SET request_count = 0 WHERE user_id = $1", CITY_B
            )
            == "UPDATE 0"
        )
    for statement in (
        # a counter for somebody else
        "INSERT INTO app.rate_limit_state (user_id, limit_name, window_start, request_count) "
        "VALUES ($1, 'api', now(), 0) ON CONFLICT (user_id, "
        "limit_name) DO UPDATE SET request_count = 0",
        # handing the own row to somebody else
        "UPDATE app.rate_limit_state SET user_id = $1",
    ):
        error = app_sql.error(CITY_A, statement, user_id("nocity"))
        assert isinstance(error, asyncpg.InsufficientPrivilegeError), statement
    with app_sql.transaction(CITY_B):
        assert app_sql.fetchval("SELECT request_count FROM app.rate_limit_state") == 1


def test_t45_purge_after_24_hours_and_failed_logins_of_completed_windows(
    app_sql: Sql, maint_sql: Sql, owner: Owner
) -> None:
    app_sql.call(CITY_A, HIT, CITY_A)
    app_sql.call(CITY_B, HIT, CITY_B)
    for subject in (b"a" * 32, b"b" * 32):
        app_sql.call(None, RECORD, subject, SOURCE)
    owner.run(
        ("app.rate_limit_state",),
        "UPDATE app.rate_limit_state SET updated_at = now() - "
        "interval '25 hours' WHERE user_id = $1 RETURNING 1",
        CITY_A,
    )
    # Older than 30 minutes is always before the cutoff (start of the current 15-minute window
    # minus 15 minutes); a fresh row is never.
    owner.run(
        ("app.auth_failures",),
        "UPDATE app.auth_failures SET occurred_at = now() - interval '31 "
        "minutes' WHERE subject_hmac = $1 RETURNING 1",
        b"a" * 32,
    )
    with maint_sql.transaction(commit=True):
        maint_sql.fetchval("SELECT maint.purge_expired()")
    left = owner.run(("app.rate_limit_state",), "SELECT user_id FROM app.rate_limit_state")
    assert [row["user_id"] for row in left] == [CITY_B]
    failures = owner.run(("app.auth_failures",), "SELECT subject_hmac FROM app.auth_failures")
    assert [row["subject_hmac"] for row in failures] == [b"b" * 32]


def test_lockout_after_the_configured_number_of_failures(app_sql: Sql, owner: Owner) -> None:
    subject, other = b"s" * 32, b"o" * 32
    marker = owner.audit_marker()
    for _ in range(4):
        assert app_sql.call(None, RECORD, subject, SOURCE) == 0
    assert app_sql.call(None, "SELECT authz.check_auth_lockout($1, 5, 900)", subject) == 0
    assert app_sql.call(None, RECORD, subject, SOURCE) == 0
    wait = app_sql.call(None, "SELECT authz.check_auth_lockout($1, 5, 900)", subject)
    assert 890 <= wait <= 900
    assert app_sql.call(None, "SELECT authz.check_auth_lockout($1, 5, 900)", other) == 0
    audit = owner.audit_since(marker)
    assert [
        (row["action"], row["outcome"], row["reason_code"], row["actor_user_id"]) for row in audit
    ] == [("auth.lockout", "denied", "too_many_failures", None)]
    assert audit[0]["detail"] == {"failures": 5, "window_seconds": 900}
    # Failures older than the window no longer count.
    owner.run(
        ("app.auth_failures",),
        "UPDATE app.auth_failures SET occurred_at = now() - interval '901 seconds' RETURNING 1",
    )
    assert app_sql.call(None, "SELECT authz.check_auth_lockout($1, 5, 900)", subject) == 0


@pytest.mark.parametrize(
    "arguments", [(b"short", 5, 900), (b"s" * 32, 0, 900), (b"s" * 32, 5, 10), (None, 5, 900)]
)
def test_lockout_arguments_are_validated(app_sql: Sql, arguments: tuple[object, ...]) -> None:
    subject, maximum, window = arguments
    for statement, values in (
        ("SELECT authz.check_auth_lockout($1, $2, $3)", arguments),
        ("SELECT authz.check_source_lockout($1, $2, $3)", arguments),
        # the subject, then the source, in each position
        (
            "SELECT authz.record_auth_failure($1, $2, $3, $3, $4, 50, 300)",
            (subject, SOURCE, maximum, window),
        ),
        (
            "SELECT authz.record_auth_failure($1, $2, $3, $3, $4, 50, 300)",
            (SOURCE, subject, maximum, window),
        ),
    ):
        assert isinstance(
            app_sql.error(None, statement, *values), asyncpg.InvalidParameterValueError
        ), statement


@pytest.mark.parametrize(("threshold", "window"), [(0, 300), (50, 59), (50, 451), (None, 300)])
def test_circuit_arguments_are_validated(app_sql: Sql, threshold: object, window: object) -> None:
    error = app_sql.error(
        None,
        "SELECT authz.record_auth_failure($1, $2, 5, 20, 900, $3, $4)",
        b"s" * 32,
        SOURCE,
        threshold,
        window,
    )
    assert isinstance(error, asyncpg.InvalidParameterValueError)


def test_api_limit_is_per_user_and_shared_by_every_instance(make_client, owner: Owner) -> None:
    """Two API instances, one database: the third-plus-one request is refused wherever it lands."""
    with (
        make_client(rate_limit_api_per_minute=3) as first,
        make_client(rate_limit_api_per_minute=3) as second,
    ):
        login(first, "city_a")
        use_session(second, session_cookie(first))

        assert first.get("/me").status_code == 200
        assert second.get("/me").status_code == 200
        assert first.get("/contracts").status_code == 200
        marker = owner.audit_marker()
        refused = second.get("/contracts")
        assert refused.status_code == 429
        assert 1 <= int(refused.headers["Retry-After"]) <= 60
        assert refused.json()["error"]["code"] == "too_many_requests"
        assert first.get("/me").status_code == 429
        # Logging out is not a way around the count, and neither is the other instance.
        assert first.post("/auth/logout", headers={"Origin": ORIGIN}).status_code == 429

        audit = owner.audit_since(marker)
        assert {
            (row["action"], row["outcome"], row["reason_code"], row["actor_user_id"])
            for row in audit
        } == {("request.rate_limited", "denied", "rate_limit", CITY_A)}
        assert len(audit) == 3


def test_api_limit_of_one_user_does_not_touch_another(make_client) -> None:
    with make_client(rate_limit_api_per_minute=2) as client:
        login(client, "city_a")
        assert [client.get("/me").status_code for _ in range(3)] == [200, 200, 429]
        session_a = session_cookie(client)
        client.cookies.clear()
        login(client, "city_b")
        assert client.get("/me").status_code == 200
        use_session(client, session_a)
        assert client.get("/me").status_code == 429


def test_api_limit_window_resets(make_client, owner: Owner) -> None:
    with make_client(rate_limit_api_per_minute=1) as client:
        login(client, "city_a")
        assert [client.get("/me").status_code for _ in range(2)] == [200, 429]
        owner.run(
            ("app.rate_limit_state",),
            "UPDATE app.rate_limit_state SET window_start = now() "
            "- interval '61 seconds' RETURNING 1",
        )
        assert client.get("/me").status_code == 200
