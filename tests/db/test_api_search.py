"""T6 at the API, and the rest of POST /search on the real database (Phase 5a).

The seed gives every synthetic contract one chunk: "Synthetic chunk of SYN-nnnn (dev)."
"""

import logging
from typing import Any

import pytest
from dbsupport import (
    ORIGIN,
    Owner,
    Sql,
    city_id,
    contract_id,
    error_without_request_id,
    login,
    user_id,
)
from fastapi.testclient import TestClient

ALL = [f"SYN-{n:04d}" for n in range(1, 11)]
# SYN-0010 is archived: search leaves it out for everyone, also for who may read the archive.
FOUND = {
    "admin": ALL[:9],
    "reader": ALL[:9],
    "city_a": ALL[:5],
    "city_b": ["SYN-0006", "SYN-0007"],
    "nocity": [],
}


def post(client: TestClient, body: Any, **kwargs: Any) -> Any:
    return client.post("/search", json=body, headers={"Origin": ORIGIN}, **kwargs)


def numbers(client: TestClient, query: str, limit: int = 20) -> list[str]:
    response = post(client, {"query": query, "limit": limit})
    assert response.status_code == 200, response.status_code
    return [result["contract_number"] for result in response.json()["results"]]


@pytest.mark.parametrize(("username", "expected"), list(FOUND.items()))
def test_t6_search_returns_only_chunks_of_contracts_the_user_may_read(
    client: TestClient, username: str, expected: list[str]
) -> None:
    login(client, username)
    assert sorted(numbers(client, "synthetic chunk")) == expected
    # Naming a contract of another city finds nothing of it.
    for number in ALL:
        found = numbers(client, number)
        assert set(found) <= set(expected), number
        if number in expected:
            assert found[0] == number  # the rare term decides the order
        else:
            assert number not in found


def test_t6_the_order_tells_nothing_about_other_cities(client: TestClient, owner: Owner) -> None:
    """Term weights are counted over the caller's rows: what city_b gets for a query does not
    change when chunks of another city change."""
    login(client, "city_b")
    before = post(client, {"query": "synthetic chunk 0006 riyadhonly"}).json()["results"]
    owner.run(
        ("app.contract_chunks",),
        "UPDATE app.contract_chunks SET search_text = search_text || ' riyadhonly 0006 0006' "
        "WHERE city_id = $1 RETURNING 1",
        city_id("RIYADH"),
    )
    after = post(client, {"query": "synthetic chunk 0006 riyadhonly"}).json()["results"]
    assert after == before
    assert [r["contract_number"] for r in after] == ["SYN-0006", "SYN-0007"]


def test_result_fields_are_an_allow_list(client: TestClient) -> None:
    login(client, "city_b")
    response = post(client, {"query": "chunk SYN-0006", "limit": 1})
    body = response.json()
    assert set(body) == {"results", "request_id"}
    assert body["request_id"] == response.headers["X-Request-ID"]
    (result,) = body["results"]
    text = "Synthetic chunk of SYN-0006 (dev)."
    assert result == {
        "contract_id": str(contract_id("SYN-0006")),
        "contract_number": "SYN-0006",
        "city_name": result["city_name"],
        "page": 1,
        "status": "active",
        "snippet": text,
        "highlights": [
            {"start": 10, "end": 15},
            {"start": 19, "end": 22},
            {"start": 23, "end": 27},
        ],
        "newer_version_pending": False,
    }
    assert [text[h["start"] : h["end"]] for h in result["highlights"]] == ["chunk", "SYN", "0006"]
    assert any("؀" <= ch <= "ۿ" for ch in result["city_name"])  # the Arabic name


def test_the_limit_is_applied_and_capped_by_the_server(client: TestClient) -> None:
    login(client, "city_a")
    assert len(numbers(client, "synthetic", limit=2)) == 2
    assert len(post(client, {"query": "synthetic"}).json()["results"]) == 5
    assert post(client, {"query": "synthetic", "limit": 21}).status_code == 422


def test_a_query_of_question_words_or_unknown_words_finds_nothing(client: TestClient) -> None:
    login(client, "city_a")
    assert numbers(client, "ما هو؟") == []
    assert numbers(client, "؟!") == []
    assert numbers(client, "zzzunknownzzz") == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 501},
        {"query": ["synthetic"]},
        {"query": "synthetic", "limit": 0},
        {"query": "synthetic", "limit": "many"},
        {"query": "synthetic", "user_id": "00000000-0000-0000-0000-000000000000"},
        {"query": "synthetic", "city": "DAMMAM"},
        {"query": "synthetic", "permissions": ["contract:read_all"]},
        {"query": "synthetic", "include_archived": True},
        ["synthetic"],
    ],
)
def test_the_body_is_validated_and_unknown_fields_are_refused(
    client: TestClient, body: Any
) -> None:
    login(client, "city_b")
    assert post(client, body).status_code == 422


def test_the_query_travels_in_the_body_only(client: TestClient) -> None:
    login(client, "city_b")
    assert client.get("/search", params={"query": "synthetic"}).status_code == 405
    # A query string is not read: without a body the request is invalid.
    response = client.post("/search", params={"query": "synthetic"}, headers={"Origin": ORIGIN})
    assert response.status_code == 422
    # ... and with a body it changes nothing.
    with_params = post(client, {"query": "SYN-0006"}, params={"query": "SYN-0007", "limit": 1})
    assert with_params.json()["results"] == post(client, {"query": "SYN-0006"}).json()["results"]
    assert len(with_params.json()["results"]) == 2


@pytest.mark.parametrize(
    "query",
    ["' OR 1=1 --", "synthetic' | 'x", "a & !b | (c) :* <-> \\", "'); DROP TABLE app.users; --"],
)
def test_t10_query_text_is_data(client: TestClient, query: str) -> None:
    login(client, "city_b")
    assert set(numbers(client, query)) <= set(FOUND["city_b"])
    assert sorted(numbers(client, "synthetic")) == FOUND["city_b"]


def test_no_session_is_401_and_a_foreign_origin_is_refused(client: TestClient) -> None:
    assert post(client, {"query": "synthetic"}).status_code == 401
    login(client, "city_b")
    refused = client.post(
        "/search", json={"query": "synthetic"}, headers={"Origin": "https://evil.example"}
    )
    assert refused.status_code == 403


def test_without_the_read_permission_search_is_403_and_audited(
    client: TestClient, owner: Owner
) -> None:
    owner.run(
        ("app.user_roles",),
        "DELETE FROM app.user_roles WHERE user_id = $1 RETURNING 1",
        user_id("city_b"),
    )
    login(client, "city_b")
    marker = owner.audit_marker()
    response = post(client, {"query": "synthetic"})
    assert response.status_code == 403
    assert error_without_request_id(response.json()) == {
        "error": {"code": "forbidden", "message": "Forbidden"}
    }
    assert [
        (row["action"], row["outcome"], row["reason_code"], row["actor_user_id"])
        for row in owner.audit_since(marker)
    ] == [("request.denied", "denied", "permission", user_id("city_b"))]


def test_a_city_user_does_not_find_an_archived_contract_of_the_city(
    client: TestClient, app_sql: Sql
) -> None:
    login(client, "city_a")
    assert numbers(client, "SYN-0001")[0] == "SYN-0001"
    archived = app_sql.call(
        user_id("admin"),
        "SELECT authz.archive_contract($1, $2)",
        contract_id("SYN-0001"),
        "duplicate",
    )
    assert archived == "ok"
    assert "SYN-0001" not in numbers(client, "SYN-0001")
    client.cookies.clear()
    login(client, "admin")  # may read the archive through /contracts; search leaves it out
    assert "SYN-0001" not in numbers(client, "SYN-0001")
    assert "SYN-0010" not in numbers(client, "SYN-0010")


def _read_audit(owner: Owner, marker: int) -> list[tuple[object, ...]]:
    return [
        (row["actor_user_id"], row["target_id"], row["reason_code"], row["detail"])
        for row in owner.audit_since(marker)
        if row["action"] == "contract.read"
    ]


def test_t51_search_results_allowed_only_by_read_all_are_audited_per_contract(
    client: TestClient, owner: Owner
) -> None:
    login(client, "reader")  # read_all, no city
    marker = owner.audit_marker()
    assert numbers(client, "SYN-0006 SYN-0007", limit=2) == ["SYN-0006", "SYN-0007"]
    assert _read_audit(owner, marker) == [
        (user_id("reader"), str(contract_id(number)), "read_all", {"operation": "search"})
        for number in sorted(("SYN-0006", "SYN-0007"), key=lambda n: str(contract_id(n)))
    ]
    client.cookies.clear()
    login(client, "city_b")  # the same contracts through the user's own city
    marker = owner.audit_marker()
    assert numbers(client, "SYN-0006 SYN-0007", limit=2) == ["SYN-0006", "SYN-0007"]
    assert _read_audit(owner, marker) == []


def test_t51_one_returned_read_all_result_is_exactly_one_audit_row_in_the_same_transaction(
    client: TestClient, owner: Owner
) -> None:
    """Architect decision on F-98: what is RETURNED through read_all only is audited, in the
    transaction of the read; a city-scoped result writes no read_all row."""
    login(client, "reader")
    marker = owner.audit_marker()
    (result,) = post(client, {"query": "SYN-0006", "limit": 1}).json()["results"]
    assert result["contract_number"] == "SYN-0006"
    assert _read_audit(owner, marker) == [
        (user_id("reader"), str(contract_id("SYN-0006")), "read_all", {"operation": "search"})
    ]
    # Several passages of one contract in one answer are one read of that contract.
    marker = owner.audit_marker()
    assert numbers(client, "zzzunknownzzz") == []
    assert _read_audit(owner, marker) == []  # nothing returned, nothing audited
    client.cookies.clear()
    login(client, "city_b")
    marker = owner.audit_marker()
    (result,) = post(client, {"query": "SYN-0006", "limit": 1}).json()["results"]
    assert result["contract_number"] == "SYN-0006"
    assert _read_audit(owner, marker) == []


def test_the_read_all_audit_row_and_the_read_share_one_transaction(
    client: TestClient, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the audit row cannot be written, the search fails: no unaudited result is returned."""
    from lease_rag.infrastructure import repositories

    monkeypatch.setattr(repositories, "_AUDIT_READ_ALL", "SELECT 1 / 0")
    login(client, "reader")
    marker = owner.audit_marker()
    response = post(client, {"query": "SYN-0006", "limit": 1})
    assert response.status_code == 500
    assert "results" not in response.json()
    assert _read_audit(owner, marker) == []
    client.cookies.clear()
    login(client, "city_b")  # no read_all row is needed here: the search still works
    assert post(client, {"query": "SYN-0006", "limit": 1}).status_code == 200


def test_the_query_text_reaches_no_log_and_no_audit_row(
    client: TestClient, owner: Owner, caplog: pytest.LogCaptureFixture
) -> None:
    login(client, "reader")
    marker = owner.audit_marker()
    with caplog.at_level(logging.DEBUG):
        assert numbers(client, "zzsecretmarker synthetic") != []
        assert post(client, {"query": "zzsecretmarker", "limit": 99}).status_code == 422
    assert "zzsecretmarker" not in caplog.text
    audit = owner.audit_since(marker)
    assert audit != []
    assert "zzsecretmarker" not in str(audit)
    assert "Synthetic chunk" not in caplog.text + str(audit)


def test_search_has_its_own_limit_per_user(make_client: Any, owner: Owner) -> None:
    with make_client(rate_limit_search_per_minute=2) as client:
        login(client, "city_a")
        assert [post(client, {"query": "synthetic"}).status_code for _ in range(2)] == [200, 200]
        marker = owner.audit_marker()
        refused = post(client, {"query": "synthetic"})
        assert refused.status_code == 429
        assert 1 <= int(refused.headers["Retry-After"]) <= 60
        assert refused.json()["error"]["code"] == "too_many_requests"
        assert [
            (row["action"], row["outcome"], row["reason_code"], row["actor_user_id"])
            for row in owner.audit_since(marker)
        ] == [("request.rate_limited", "denied", "search_rate_limit", user_id("city_a"))]
        # Only search is held back, and only for this user.
        assert client.get("/contracts").status_code == 200
        client.cookies.clear()
        login(client, "city_b")
        assert post(client, {"query": "synthetic"}).status_code == 200


def test_a_refused_request_is_not_counted_against_the_search_limit(
    make_client: Any, owner: Owner
) -> None:
    with make_client(rate_limit_search_per_minute=1) as client:
        login(client, "city_b")
        owner.run(
            ("app.user_roles",),
            "DELETE FROM app.user_roles WHERE user_id = $1 RETURNING 1",
            user_id("city_b"),
        )
        assert [post(client, {"query": "x"}).status_code for _ in range(3)] == [403] * 3
        names = owner.run(
            ("app.rate_limit_state",),
            "SELECT limit_name FROM app.rate_limit_state WHERE user_id = $1",
            user_id("city_b"),
        )
        assert [row["limit_name"] for row in names] == ["api"]


def test_the_general_limit_still_covers_search(make_client: Any) -> None:
    with make_client(rate_limit_api_per_minute=2) as client:
        login(client, "city_a")
        statuses = [post(client, {"query": "synthetic"}).status_code for _ in range(3)]
        assert statuses == [200, 200, 429]
