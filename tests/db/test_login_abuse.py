"""T50: login abuse limits (ADR-0010, F-51): per source, the global circuit, aggregated audit.

The per-source counter uses the socket peer, or X-Forwarded-For only from a listed trusted proxy
(the address rule itself is unit-tested in tests/unit/test_source_address.py). The circuit opens
when more than the threshold of failures fall into one fixed window and then answers 429 to
failing logins for the rest of that window and the next; known users still log in.

The circuit tests use fixed windows of 300 seconds; they assume the few milliseconds between the
failures of one test do not straddle a window boundary.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Final

from dbsupport import ORIGIN, Owner, Sql, api_settings
from fastapi.testclient import TestClient

from lease_rag.main import create_app

LOGIN: Final = "/auth/dev-login"
RECORD: Final = "SELECT authz.record_auth_failure($1, $2, $3, $4, 900, $5, 300)"
SOURCE_LOCK: Final = "SELECT authz.check_source_lockout($1, $2, 900)"


def digest(n: int) -> bytes:
    return n.to_bytes(32, "big")


def failure_count(owner: Owner) -> int:
    return int(
        owner.run(("app.auth_failures",), "SELECT count(*) AS n FROM app.auth_failures")[0]["n"]
    )


# ------------------------------------------------------------------ database functions


def test_t50_a_source_is_locked_after_its_failures_whatever_the_subjects(
    app_sql: Sql, owner: Owner
) -> None:
    source, other = digest(1000), digest(1001)
    marker = owner.audit_marker()
    for n in range(3):
        assert app_sql.call(None, RECORD, digest(n), source, 5, 3, 50) == 0
    wait = app_sql.call(None, SOURCE_LOCK, source, 3)
    assert 890 <= wait <= 900
    assert app_sql.call(None, SOURCE_LOCK, other, 3) == 0
    rows = owner.audit_since(marker)
    assert [(r["action"], r["reason_code"], r["actor_user_id"]) for r in rows] == [
        ("auth.source_lockout", "too_many_failures", None)
    ]
    assert rows[0]["detail"] == {"failures": 3, "window_seconds": 900}


def test_t50_the_circuit_opens_above_the_threshold_and_then_records_nothing(
    app_sql: Sql, owner: Owner
) -> None:
    marker = owner.audit_marker()
    results = [app_sql.call(None, RECORD, digest(n), digest(2000 + n), 5, 20, 3) for n in range(4)]
    # Three failures are at the threshold; the fourth passes it and opens the circuit.
    assert results[:3] == [0, 0, 0]
    assert 300 < results[3] <= 600
    assert failure_count(owner) == 4
    # While open, a failure is answered with the seconds left and not stored.
    assert app_sql.call(None, RECORD, digest(99), digest(2099), 5, 20, 3) > 300
    assert failure_count(owner) == 4
    assert [r["action"] for r in owner.audit_since(marker)] == ["auth.circuit_open"]


def test_t50_the_circuit_closes_after_the_next_window(app_sql: Sql, owner: Owner) -> None:
    for n in range(4):
        app_sql.call(None, RECORD, digest(n), digest(3000 + n), 5, 20, 3)
    # Two windows later the failures no longer count.
    owner.run(
        ("app.auth_failures",),
        "UPDATE app.auth_failures SET occurred_at = occurred_at - interval '601 seconds' "
        "RETURNING 1",
    )
    assert app_sql.call(None, RECORD, digest(50), digest(3050), 5, 20, 3) == 0


def test_t50_the_purge_writes_one_aggregated_row_per_subject_and_window(
    app_sql: Sql, maint_sql: Sql, owner: Owner
) -> None:
    subject_a, subject_b = digest(1), digest(2)
    for source in (digest(10), digest(11), digest(10)):
        app_sql.call(None, RECORD, subject_a, source, 5, 20, 50)
    app_sql.call(None, RECORD, subject_b, digest(12), 5, 20, 50)
    # Older than 30 minutes: always in a completed, purgeable window.
    owner.run(
        ("app.auth_failures",),
        "UPDATE app.auth_failures SET occurred_at = occurred_at - interval '31 minutes' "
        "RETURNING 1",
    )
    marker = owner.audit_marker()
    with maint_sql.transaction(commit=True):
        result = maint_sql.fetchval("SELECT maint.purge_expired()")
    assert '"auth_failures": 4' in result
    assert '"auth_failure_windows": 2' in result
    rows = [r for r in owner.audit_since(marker) if r["action"] == "auth.login_failures"]
    details = sorted((r["detail"]["failures"], r["detail"]["sources"]) for r in rows)
    assert details == [(1, 1), (3, 2)]
    for row in rows:
        assert row["actor_user_id"] is None
        assert row["outcome"] == "failed"
        assert set(row["detail"]) == {"window_start", "window_seconds", "failures", "sources"}
        assert row["detail"]["window_seconds"] == 900
    assert failure_count(owner) == 0


def test_t50_a_recent_window_is_not_purged(app_sql: Sql, maint_sql: Sql, owner: Owner) -> None:
    app_sql.call(None, RECORD, digest(1), digest(10), 5, 20, 50)
    with maint_sql.transaction(commit=True):
        maint_sql.fetchval("SELECT maint.purge_expired()")
    assert failure_count(owner) == 1


# ------------------------------------------------------------------ through the API


@contextmanager
def client_from(peer: str, owner: Owner, **overrides: Any) -> Iterator[TestClient]:
    """An API instance whose requests come from the socket address ``peer``."""
    assert owner  # seeded state first
    app = create_app(api_settings(**overrides))
    with TestClient(app, raise_server_exceptions=False, client=(peer, 50000)) as client:
        yield client


def attempt(client: TestClient, username: str, forwarded_for: str | None = None) -> int:
    headers = {"Origin": ORIGIN}
    if forwarded_for is not None:
        headers["X-Forwarded-For"] = forwarded_for
    return client.post(LOGIN, json={"username": username}, headers=headers).status_code


def test_t50_the_source_limit_ignores_x_forwarded_for_without_a_trusted_proxy(
    owner: Owner,
) -> None:
    with client_from("198.51.100.7", owner, login_source_max_failures=3) as client:
        # A client rotating X-Forwarded-For is still one source: its socket address.
        assert [attempt(client, f"nobody{n}", f"203.0.113.{n}") for n in range(3)] == [401] * 3
        response = client.post(
            LOGIN,
            json={"username": "city_a"},
            headers={"Origin": ORIGIN, "X-Forwarded-For": "203.0.113.99"},
        )
        # Locked per source: even a valid user from this address waits.
        assert response.status_code == 429
        assert 0 < int(response.headers["Retry-After"]) <= 900


def test_t50_a_trusted_proxy_forwards_the_client_address(owner: Owner) -> None:
    with client_from(
        "10.0.0.2",
        owner,
        login_source_max_failures=3,
        trusted_proxies=("10.0.0.0/24",),
    ) as client:
        # Three failures from one client behind the proxy lock that client only.
        assert [attempt(client, f"nobody{n}", "203.0.113.5") for n in range(3)] == [401] * 3
        assert attempt(client, "city_a", "203.0.113.5") == 429
        # Another client behind the same proxy is a different source.
        assert attempt(client, "city_a", "203.0.113.6") == 204


def test_t50_a_listed_proxy_does_not_make_an_unlisted_peer_trusted(owner: Owner) -> None:
    with client_from(
        "198.51.100.9",
        owner,
        login_source_max_failures=3,
        trusted_proxies=("10.0.0.0/24",),
    ) as client:
        assert [attempt(client, f"nobody{n}", f"203.0.113.{n}") for n in range(3)] == [401] * 3
        assert attempt(client, "city_a", "203.0.113.200") == 429


def test_t50_an_open_circuit_answers_429_to_failures_while_known_users_log_in(
    owner: Owner,
) -> None:
    with client_from(
        "198.51.100.20",
        owner,
        login_circuit_threshold=3,
        login_source_max_failures=100,
        login_max_failures=100,
    ) as client:
        statuses = [attempt(client, f"nobody{n}") for n in range(5)]
        assert statuses == [401, 401, 401, 429, 429]
        response = client.post(LOGIN, json={"username": "nobody9"}, headers={"Origin": ORIGIN})
        assert response.status_code == 429
        assert 0 < int(response.headers["Retry-After"]) <= 600
        assert attempt(client, "city_a") == 204
