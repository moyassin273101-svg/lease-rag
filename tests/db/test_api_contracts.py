"""T5, T8, T9, T10, T18, T19, T20 at the API: the contract endpoints on the real database."""

import base64
from uuid import uuid4

import pytest
from dbsupport import (
    ORIGIN,
    Owner,
    city_id,
    contract_id,
    error_without_request_id,
    login,
    role_id,
    user_id,
)
from fastapi.testclient import TestClient

from lease_rag.dev.data import UNASSIGNED_CITY_ID

ALL = [f"SYN-{n:04d}" for n in range(1, 11)]
VISIBLE = {
    # OPEN-16: the administrator holds contract:read_all, so sees every contract.
    "admin": ALL,
    "reader": ALL,
    # SYN-0010 (Riyadh) is archived: hidden from city users (T46).
    "city_a": ALL[:5],
    "city_b": ["SYN-0006", "SYN-0007"],
    "nocity": [],
}
NOT_FOUND = {"error": {"code": "not_found", "message": "Not Found"}}


def listed(client: TestClient, **params: object) -> list[str]:
    response = client.get("/contracts", params={"limit": 100, **params})
    assert response.status_code == 200, response.status_code
    return [item["contract_number"] for item in response.json()["items"]]


@pytest.mark.parametrize(("username", "expected"), list(VISIBLE.items()))
def test_t5_t18_t19_each_user_lists_exactly_the_allowed_contracts(
    client: TestClient, username: str, expected: list[str]
) -> None:
    login(client, username)
    assert listed(client) == expected
    for number in ALL:
        response = client.get(f"/contracts/{contract_id(number)}")
        if number in expected:
            assert response.status_code == 200
            assert response.json()["contract_number"] == number
        else:
            assert response.status_code == 404
            assert error_without_request_id(response.json()) == NOT_FOUND


def test_contract_fields_are_an_allow_list(client: TestClient) -> None:
    login(client, "city_a")
    item = client.get("/contracts", params={"limit": 2}).json()["items"][1]
    assert item == {
        "id": str(contract_id("SYN-0002")),
        "contract_number": "SYN-0002",
        "status": "active",
        "effective_from": "2024-01-01",
        "renewed_by": None,
        "renewal_confirmed": False,
        "effective_to": "2034-12-31",
        "showroom_name": None,
        "unconfirmed": [],
        "city": {
            "id": str(city_id("RIYADH")),
            "code": "RIYADH",
            "name": "Riyadh",
            "name_ar": item["city"]["name_ar"],
        },
        "archived": False,
    }
    detail = client.get(f"/contracts/{contract_id('SYN-0002')}").json()
    assert detail == {**item, "page_count": 3, "newer_version_pending": False}
    # SYN-0002 renews SYN-0001; the link is not exposed.
    assert "renews" not in str(detail)


def test_t19_unassigned_contract_for_a_read_all_user(client: TestClient) -> None:
    login(client, "reader")
    detail = client.get(f"/contracts/{contract_id('SYN-0009')}").json()
    assert detail["city"]["id"] == str(UNASSIGNED_CITY_ID)
    assert detail["city"]["code"] == "UNASSIGNED"
    assert detail["page_count"] == 2


def test_t20_inactive_user_cannot_log_in_and_the_failure_is_generic(client: TestClient) -> None:
    inactive = client.post(
        "/auth/dev-login", json={"username": "inactive"}, headers={"Origin": ORIGIN}
    )
    unknown = client.post("/auth/dev-login", json={"username": "ghost"}, headers={"Origin": ORIGIN})
    assert inactive.status_code == unknown.status_code == 401
    assert error_without_request_id(inactive.json()) == error_without_request_id(unknown.json())
    assert "set-cookie" not in inactive.headers
    assert "set-cookie" not in unknown.headers
    assert client.get("/contracts").status_code == 401


def test_t20_deactivation_ends_access_on_the_next_request(client: TestClient, owner: Owner) -> None:
    login(client, "city_b")
    assert listed(client) == VISIBLE["city_b"]
    owner.run(
        ("app.users",),
        "UPDATE app.users SET is_active = false WHERE id = $1 RETURNING 1",
        user_id("city_b"),
    )
    for path in ("/contracts", "/me", f"/contracts/{contract_id('SYN-0006')}"):
        assert client.get(path).status_code == 401


def test_pagination_walks_the_visible_set_once(client: TestClient) -> None:
    login(client, "city_a")
    seen: list[str] = []
    cursor = None
    for _ in range(5):
        params = {"limit": 2} if cursor is None else {"limit": 2, "cursor": cursor}
        body = client.get("/contracts", params=params).json()
        seen += [item["contract_number"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == VISIBLE["city_a"]
    assert "total" not in body


def test_pagination_cursor_cannot_reach_another_city(client: TestClient) -> None:
    login(client, "city_b")
    cursor = base64.urlsafe_b64encode(b"SYN-0000").decode()
    assert listed(client, cursor=cursor) == VISIBLE["city_b"]
    cursor = base64.urlsafe_b64encode(b"SYN-0007").decode()
    assert listed(client, cursor=cursor) == []


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": "x"},
        {"cursor": "!"},
        {"cursor": "a" * 129},
        {"cursor": "abc"},
        {"cursor": "_w=="},
    ],
)
def test_list_parameters_are_validated(client: TestClient, params: dict[str, object]) -> None:
    login(client, "city_a")
    response = client.get("/contracts", params=params)
    assert response.status_code == 422
    assert "items" not in response.text


def test_t8_forbidden_unassigned_missing_and_malformed_ids_are_the_same_404(
    client: TestClient,
) -> None:
    login(client, "city_a")
    own = client.get(f"/contracts/{contract_id('SYN-0001')}")
    assert own.status_code == 200
    candidates = [
        str(contract_id("SYN-0006")),  # another city
        str(contract_id("SYN-0009")),  # unassigned
        str(uuid4()),  # does not exist
        "not-a-uuid",
        "SYN-0006",  # a contract number is not a key
        "0",
        "00000000-0000-0000-0000-00000000000",  # too short
        str(contract_id("SYN-0006")).upper(),
        "%00",
    ]
    responses = [client.get(f"/contracts/{candidate}") for candidate in candidates]
    assert {response.status_code for response in responses} == {404}
    assert all(error_without_request_id(response.json()) == NOT_FOUND for response in responses)
    assert len({response.headers["content-type"] for response in responses}) == 1
    assert len({len(response.content) for response in responses}) == 1


def test_t8_a_denied_lookup_leaves_no_trace_that_differs(client: TestClient, owner: Owner) -> None:
    """No audit row tells a forbidden ID from a missing one."""
    login(client, "city_a")
    marker = owner.audit_marker()
    client.get(f"/contracts/{contract_id('SYN-0006')}")
    client.get(f"/contracts/{uuid4()}")
    assert owner.audit_since(marker) == []


FORGED_HEADERS = {
    "X-User-Id": str(user_id("reader")),
    "X-User": "reader",
    "X-Role": "administrator",
    "X-Roles": "administrator,reader_all",
    "X-Permissions": "contract:read_all",
    "X-City-Id": str(city_id("RIYADH")),
    "X-Forwarded-User": "admin",
    "Authorization": "Bearer reader",
}
FORGED_QUERY = {
    "user_id": str(user_id("reader")),
    "role": "administrator",
    "permission": "contract:read_all",
    "permissions": "contract:read_all",
    "city_id": str(city_id("RIYADH")),
    "city": "RIYADH",
    "read_all": "true",
    "is_admin": "1",
}


def test_t9_forged_identity_in_headers_and_query_is_ignored(client: TestClient) -> None:
    login(client, "city_b")
    assert listed(client, **FORGED_QUERY) == VISIBLE["city_b"]
    response = client.get("/contracts", params={"limit": 100}, headers=FORGED_HEADERS)
    assert [item["contract_number"] for item in response.json()["items"]] == VISIBLE["city_b"]
    riyadh_contract = contract_id("SYN-0001")
    assert (
        client.get(
            f"/contracts/{riyadh_contract}", params=FORGED_QUERY, headers=FORGED_HEADERS
        ).status_code
        == 404
    )
    me = client.get("/me", params=FORGED_QUERY, headers=FORGED_HEADERS).json()
    assert me["id"] == str(user_id("city_b"))
    assert me["permissions"] == ["contract:read"]
    assert [city["code"] for city in me["cities"]] == ["DAMMAM"]


def test_t9_forged_identity_without_a_session_is_not_a_login(client: TestClient) -> None:
    for path in ("/contracts", "/me", f"/contracts/{contract_id('SYN-0001')}"):
        assert client.get(path, params=FORGED_QUERY, headers=FORGED_HEADERS).status_code == 401
    client.cookies.set("lease_session", str(user_id("reader")))
    assert client.get("/contracts").status_code == 401
    client.cookies.clear()
    client.cookies.set("lease_session", "x" * 200)
    assert client.get("/contracts").status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"username": "city_b", "user_id": str(user_id("reader"))},
        {"username": "city_b", "role": "administrator"},
        {"username": "city_b", "permissions": ["contract:read_all"]},
        {"username": "city_b", "city_id": str(city_id("RIYADH"))},
        {"username": ["city_b", "reader"]},
        {"username": {"$ne": ""}},
    ],
)
def test_t9_forged_fields_in_the_login_body_are_rejected(
    client: TestClient, body: dict[str, object]
) -> None:
    response = client.post("/auth/dev-login", json=body, headers={"Origin": ORIGIN})
    assert response.status_code == 422
    assert "set-cookie" not in response.headers


INJECTIONS = [
    "' OR '1'='1",
    "'; DROP TABLE app.contracts; --",
    "1; SELECT set_config('app.user_id', '" + str(user_id("reader")) + "', false)",
    "SYN-0006' UNION SELECT id, contract_number FROM app.contracts --",
    "$1",
    "\\x00",
    "%' OR city_id IS NOT NULL --",
]


@pytest.mark.parametrize("text", INJECTIONS)
def test_t10_injection_strings_are_data(client: TestClient, text: str) -> None:
    login(client, "city_b")
    # as an ID: the usual 404
    response = client.get(
        "/contracts/" + text.replace("/", "%2F").replace("?", "%3F").replace("%", "%25")
    )
    assert response.status_code == 404
    # as a cursor: a contract number to continue after, compared as text
    cursor = base64.urlsafe_b64encode(text.encode()).decode()
    numbers = listed(client, cursor=cursor)
    assert set(numbers) <= set(VISIBLE["city_b"])
    assert numbers == [number for number in VISIBLE["city_b"] if number > text]
    # as a limit and as a user name: rejected by validation
    assert client.get("/contracts", params={"limit": text}).status_code == 422
    response = client.post("/auth/dev-login", json={"username": text}, headers={"Origin": ORIGIN})
    assert response.status_code == 422
    # Nothing happened to the data or to the caller's scope.
    assert listed(client) == VISIBLE["city_b"]
    assert client.get("/me").json()["id"] == str(user_id("city_b"))


def test_user_without_the_permission_gets_403_and_an_audit_row(
    client: TestClient, owner: Owner
) -> None:
    owner.run(
        ("app.user_roles",),
        "DELETE FROM app.user_roles WHERE user_id = $1 RETURNING 1",
        user_id("city_b"),
    )
    login(client, "city_b")
    marker = owner.audit_marker()
    for path in (
        "/contracts",
        f"/contracts/{contract_id('SYN-0006')}",
        f"/contracts/{uuid4()}",
        "/contracts/x",
    ):
        response = client.get(path)
        assert response.status_code == 403
        assert error_without_request_id(response.json()) == {
            "error": {"code": "forbidden", "message": "Forbidden"}
        }
    me = client.get("/me").json()
    assert me["permissions"] == []
    assert [city["code"] for city in me["cities"]] == ["DAMMAM"]
    audit = owner.audit_since(marker)
    assert [
        (row["action"], row["outcome"], row["reason_code"], row["actor_user_id"]) for row in audit
    ] == [("request.denied", "denied", "permission", user_id("city_b"))] * 4


def test_a_city_without_the_read_permission_gives_nothing(client: TestClient, owner: Owner) -> None:
    """Both conditions are needed: the permission and the city (rule 1)."""
    owner.run(
        ("app.user_roles",),
        "UPDATE app.user_roles SET role_id = $2 WHERE user_id = $1 RETURNING 1",
        user_id("city_b"),
        role_id("city_reader"),
    )
    login(client, "city_b")
    assert listed(client) == VISIBLE["city_b"]
    owner.run(
        ("app.user_roles",),
        "DELETE FROM app.user_roles WHERE user_id = $1 RETURNING 1",
        user_id("city_b"),
    )
    assert client.get("/contracts").status_code == 403


def _read_audit(owner: Owner, marker: int) -> list[tuple[object, ...]]:
    return [
        (row["actor_user_id"], row["target_id"], row["reason_code"], row["detail"])
        for row in owner.audit_since(marker)
        if row["action"] == "contract.read"
    ]


def test_t51_reads_allowed_only_by_read_all_are_audited_per_contract(
    client: TestClient, owner: Owner
) -> None:
    """OPEN-16: one row per contract the caller sees only through contract:read_all."""
    login(client, "reader")  # read_all, no city
    marker = owner.audit_marker()
    assert listed(client) == ALL
    rows = _read_audit(owner, marker)
    assert rows == [
        (user_id("reader"), str(contract_id(number)), "read_all", {"operation": "list"})
        for number in ALL
    ]
    marker = owner.audit_marker()
    assert client.get(f"/contracts/{contract_id('SYN-0006')}").status_code == 200
    assert _read_audit(owner, marker) == [
        (user_id("reader"), str(contract_id("SYN-0006")), "read_all", {"operation": "get"})
    ]


def test_t51_a_page_audits_only_the_returned_contracts(client: TestClient, owner: Owner) -> None:
    login(client, "reader")
    marker = owner.audit_marker()
    response = client.get("/contracts", params={"limit": 2})
    assert response.json()["next_cursor"] is not None
    # The look-ahead row used for the cursor is not a read.
    assert [row[1] for row in _read_audit(owner, marker)] == [
        str(contract_id("SYN-0001")),
        str(contract_id("SYN-0002")),
    ]


def test_t51_reads_allowed_by_own_access_write_no_read_audit(
    client: TestClient, owner: Owner
) -> None:
    # A city user: every visible contract is in an own city.
    login(client, "city_a")
    marker = owner.audit_marker()
    listed(client)
    client.get(f"/contracts/{contract_id('SYN-0001')}")
    assert _read_audit(owner, marker) == []


def test_t51_the_administrator_is_audited_only_where_read_all_was_needed(
    client: TestClient, owner: Owner
) -> None:
    """The administrator sees the unassigned queue (assign_city) and archived contracts
    (contract:archive) without read_all; only the assigned, unarchived ones need read_all."""
    login(client, "admin")
    marker = owner.audit_marker()
    listed(client)
    audited = [row[1] for row in _read_audit(owner, marker)]
    assert audited == [str(contract_id(number)) for number in ALL[:8]]
    marker = owner.audit_marker()
    for number in ("SYN-0009", "SYN-0010"):
        assert client.get(f"/contracts/{contract_id(number)}").status_code == 200
    assert _read_audit(owner, marker) == []


def test_t51_the_audit_row_holds_no_contract_content(client: TestClient, owner: Owner) -> None:
    login(client, "reader")
    marker = owner.audit_marker()
    client.get(f"/contracts/{contract_id('SYN-0002')}")
    (row,) = [r for r in owner.audit_since(marker) if r["action"] == "contract.read"]
    assert row["detail"] == {"operation": "get"}
    assert row["target_type"] == "contract"
    assert "SYN-0002" not in str(row)


def test_t46_city_users_get_404_for_an_archived_contract_in_their_city(
    client: TestClient,
) -> None:
    login(client, "city_a")
    response = client.get(f"/contracts/{contract_id('SYN-0010')}")
    assert response.status_code == 404
    assert error_without_request_id(response.json()) == NOT_FOUND
    login(client, "admin")
    detail = client.get(f"/contracts/{contract_id('SYN-0010')}").json()
    assert detail["archived"] is True
    assert detail["page_count"] == 2
