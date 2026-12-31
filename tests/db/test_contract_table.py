"""P-23, part 1 (migration 0036): the admin contracts table, the search text and the upload
target list of the reader list, the right to upload, and the field code of a refused terms
request. Contract: docs/design/frontend-api-needs.md, "Contracts access and upload".

Seed: SYN-0001 to 0003 and SYN-0010 (archived) in Riyadh, 0004 and 0005 in Jeddah, 0006 and
0007 in Dammam, 0008 in Makkah, 0009 waits for its city and number. city_a holds Riyadh and
Jeddah, city_b Dammam, nocity none; admin holds the administrator role and reader_all.
Synthetic data only."""

import base64
import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from dbsupport import (
    ORIGIN,
    Owner,
    Sql,
    city_id,
    contract_id,
    error_without_request_id,
    login,
    role_id,
    user_id,
)
from fastapi.testclient import TestClient
from test_api_admin import actions, call, only_permissions
from test_confirm_terms import add_field, another_run_was_confirmed, put, queue, terms
from test_showroom import suggest

from lease_rag.api.errors import FIELD_CODES
from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC

HEAD = {"Origin": ORIGIN}
ALL = [f"SYN-{n:04d}" for n in range(1, 11)]
CITY_A = ALL[:5]
TABLE = "/admin/contracts"
NOT_FOUND = {"error": {"code": "not_found", "message": "Not Found"}}
FORBIDDEN = {"error": {"code": "forbidden", "message": "Forbidden"}}
ITEM_KEYS = {
    "id",
    "contract_number",
    "showroom_name",
    "unconfirmed",
    "city",
    "status",
    "renewal_confirmed",
    "renewed_by",
    "effective_from",
    "effective_to",
    "start_hijri",
    "end_hijri",
    "annual_rent",
    "end_not_stated",
    "rent_not_stated",
    "lessee_name",
    "unit_number",
    "confirmation",
    "number_confirmed_at",
    "terms_confirmed_at",
    "number_confirmed_by",
    "terms_confirmed_by",
    "version",
    "version_count",
    "newer_version_pending",
    "page_count",
    "archived",
    "created_at",
}
READER_KEYS = {
    "id",
    "contract_number",
    "showroom_name",
    "city",
    "status",
    "renewal_confirmed",
    "renewed_by",
    "effective_from",
    "effective_to",
    "unconfirmed",
    "archived",
}
OLAYA = "معرض العُليا"
CONFIRMERS = "SELECT contract_id FROM authz.contract_confirmers($1::uuid[])"


def rows_as(sql: Sql, user: UUID | None, statement: str, *arguments: object) -> list[Any]:
    with sql.transaction(user):
        return sql.fetch(statement, *arguments)


def table(client: TestClient, **params: object) -> dict[str, Any]:
    response = client.get(TABLE, params={"limit": 100, **params})
    assert response.status_code == 200, (response.status_code, params)
    body: dict[str, Any] = response.json()
    assert set(body) == {"items", "next_cursor", "total"}
    return body


def numbers(client: TestClient, **params: object) -> list[str]:
    return [item["contract_number"] for item in table(client, **params)["items"]]


def reader_list(client: TestClient, **params: object) -> list[str]:
    response = client.get("/contracts", params={"limit": 100, **params})
    assert response.status_code == 200, (response.status_code, params)
    items = response.json()["items"]
    assert all(set(item) == READER_KEYS for item in items)
    return [item["contract_number"] for item in items]


def table_reader(owner: Owner, username: str, *more: str) -> None:
    """The user reads the table within their own contracts (no administrator role)."""
    only_permissions(owner, username, "contract:read", "contract:read_details", *more)


# ------------------------------------------------------------------ the table: who and what
def test_the_table_needs_its_permission(client: TestClient, owner: Owner) -> None:
    assert client.get(TABLE).status_code == 401
    for username in ("city_a", "reader", "nocity"):
        client.cookies.clear()
        login(client, username)
        marker = owner.audit_marker()
        response = client.get(TABLE)
        assert response.status_code == 403
        assert error_without_request_id(response.json()) == FORBIDDEN
        assert [(row["action"], row["reason_code"]) for row in owner.audit_since(marker)] == [
            ("request.denied", "permission")
        ]


def test_the_administrator_sees_every_contract_with_an_allow_list_of_fields(
    client: TestClient,
) -> None:
    login(client, "admin")
    body = table(client)
    assert [item["contract_number"] for item in body["items"]] == ALL
    assert (body["total"], body["next_cursor"]) == (10, None)
    assert all(set(item) == ITEM_KEYS for item in body["items"])
    by_number = {item["contract_number"]: item for item in body["items"]}
    waiting = by_number["SYN-0009"]
    assert (waiting["city"], waiting["confirmation"]) == (None, "pending")
    assert waiting["number_confirmed_at"] is None
    assert by_number["SYN-0010"]["archived"] is True
    first = by_number["SYN-0001"]
    assert first["status"] == "renewed"
    assert first["renewed_by"] == {
        "contract_id": str(contract_id("SYN-0002")),
        "contract_number": "SYN-0002",
        "starts_on": None,
    }
    assert first["city"]["code"] == "RIYADH"
    assert (first["version"], first["version_count"], first["page_count"]) == (1, 1, 3)
    assert (first["confirmation"], first["annual_rent"]) == ("terms_unconfirmed", None)
    assert first["number_confirmed_by"] is None and first["terms_confirmed_by"] is None


@pytest.mark.parametrize(
    ("username", "expected"),
    [("city_a", CITY_A), ("city_b", ["SYN-0006", "SYN-0007"]), ("nocity", [])],
)
def test_the_permission_opens_the_table_not_a_row(
    client: TestClient, owner: Owner, username: str, expected: list[str]
) -> None:
    """Cross-city: a holder of contract:read_details sees the contracts RLS shows them and no
    other, whatever the filter; the total counts only those."""
    table_reader(owner, username)
    login(client, username)
    marker = owner.audit_marker()
    body = table(client)
    assert [item["contract_number"] for item in body["items"]] == expected
    assert body["total"] == len(expected)
    for sort in ("-created_at", "annual_rent", "-effective_to"):
        assert sorted(numbers(client, sort=sort)) == expected
    # A city of someone else, an unknown city and a contract number of another city: the same
    # empty list, never a 404 and never a hint.
    other = "DAMMAM" if username != "city_b" else "RIYADH"
    foreign = "SYN-0006" if username != "city_b" else "SYN-0001"
    empty = {"items": [], "next_cursor": None, "total": 0}
    assert table(client, city_id=city_id(other)) == empty
    assert table(client, city_id=uuid4()) == empty
    assert table(client, q=foreign) == empty
    assert table(client, confirmation="pending") == empty
    # Own rows: nothing is audited as a read_all read.
    assert actions(owner, marker, "contract.read") == []


def test_a_read_all_reader_of_the_table_is_audited_for_the_returned_page(
    client: TestClient, owner: Owner
) -> None:
    only_permissions(owner, "reader", "contract:read", "contract:read_all", "contract:read_details")
    login(client, "reader")
    marker = owner.audit_marker()
    body = client.get(TABLE, params={"limit": 3, "sort": "-contract_number"}).json()
    assert [item["contract_number"] for item in body["items"]] == ALL[:-4:-1]
    assert body["total"] == 10 and body["next_cursor"] is not None
    rows = actions(owner, marker, "contract.read")
    # The page, not the look-ahead row and not the other seven.
    assert sorted(row["target_id"] for row in rows) == sorted(
        str(contract_id(number)) for number in ALL[-3:]
    )
    assert all(
        (row["reason_code"], row["detail"]) == ("read_all", {"operation": "table"}) for row in rows
    )


# ------------------------------------------------------------------ filters, order, pages
def test_filters_narrow_the_table_and_the_total(client: TestClient) -> None:
    login(client, "admin")
    assert numbers(client, city_id=city_id("JEDDAH")) == ["SYN-0004", "SYN-0005"]
    assert numbers(client, status="renewed") == ["SYN-0001"]
    assert numbers(client, status="active") == ["SYN-0002", "SYN-0006"]
    assert numbers(client, confirmation="pending") == ["SYN-0009"]
    assert numbers(client, confirmation="confirmed") == []
    body = table(client, city_id=city_id("RIYADH"), status="expired", limit=1)
    assert [item["contract_number"] for item in body["items"]] == ["SYN-0003"]
    assert body["total"] == 2 and body["next_cursor"] is not None


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"status": "open"},
        {"confirmation": "done"},
        {"sort": "city"},
        {"sort": "+contract_number"},
        {"city_id": "RIYADH"},
        {"q": ""},
        {"q": "   "},
        {"q": "x" * 81},
        {"q": "a\x00b"},
        {"cursor": "!"},
        {"cursor": base64.urlsafe_b64encode(b"not a cursor").decode()},
        {"user_id": str(uuid4())},
        {"role": "administrator"},
        {"scope": "upload_target"},
        {"offset": 5},
    ],
)
def test_an_unknown_parameter_or_value_is_refused(
    client: TestClient, params: dict[str, object]
) -> None:
    login(client, "admin")
    response = client.get(TABLE, params=params)
    assert response.status_code == 422, params
    for value in params.values():
        if isinstance(value, str) and len(value) > 8:
            assert value not in response.text


def _expected_order(items: list[dict[str, Any]], key: str, descending: bool) -> list[str]:
    """Empty values last in both directions; ties follow the contract ID."""
    filled = [item for item in items if item[key] is not None]
    empty = [item for item in items if item[key] is None]
    filled.sort(key=lambda item: item["id"])
    filled.sort(key=lambda item: item[key], reverse=descending)
    empty.sort(key=lambda item: item["id"])
    return [item["contract_number"] for item in filled + empty]


@pytest.mark.parametrize("key", ["contract_number", "effective_to", "annual_rent", "created_at"])
@pytest.mark.parametrize("descending", [False, True])
def test_every_order_pages_through_all_rows_once(
    client: TestClient, key: str, descending: bool
) -> None:
    login(client, "admin")
    # Two rents, so that the order by rent has values and empty ones.
    for number, rent in (("SYN-0003", 120000.5), ("SYN-0005", 90000)):
        body = {"terms": terms(annual_rent=rent)}
        assert put(client, contract_id(number), body).status_code == 204
    everything = table(client)["items"]
    assert sum(item["annual_rent"] is not None for item in everything) == 2
    # SYN-0003 and SYN-0010 end on the same day: a tie.
    sort = ("-" if descending else "") + key
    seen: list[str] = []
    cursor = None
    for _ in range(10):
        params = {"limit": 3, "sort": sort} | ({} if cursor is None else {"cursor": cursor})
        page = client.get(TABLE, params=params)
        assert page.status_code == 200
        body = page.json()
        assert body["total"] == 10
        seen += [item["contract_number"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert cursor is None
    assert seen == _expected_order(everything, key, descending)
    assert sorted(seen) == ALL


def test_a_cursor_is_bound_to_its_order_and_filters(client: TestClient) -> None:
    login(client, "admin")
    cursor = client.get(TABLE, params={"limit": 2}).json()["next_cursor"]
    assert client.get(TABLE, params={"limit": 2, "cursor": cursor}).status_code == 200
    for other in (
        {"sort": "-contract_number"},
        {"sort": "created_at"},
        {"status": "expired"},
        {"confirmation": "terms_unconfirmed"},
        {"city_id": str(city_id("RIYADH"))},
        {"q": "SYN"},
    ):
        response = client.get(TABLE, params={"limit": 2, "cursor": cursor, **other})
        assert response.status_code == 422, other
    # A sort value that is not one of the order's type is refused here, not by the database.
    for sort, key in (
        ("effective_to", "2025-02-30"),
        ("effective_to", "x"),
        ("annual_rent", "NaN"),
        ("annual_rent", "1e99"),
        ("created_at", "2026-01-01T00:00:00"),
        ("created_at", 5),
        ("contract_number", "a\x00b"),
    ):
        first = client.get(TABLE, params={"limit": 2, "sort": sort}).json()["next_cursor"]
        raw = json.loads(base64.urlsafe_b64decode(first))
        forged = base64.urlsafe_b64encode(json.dumps([raw[0], key, raw[2]]).encode("utf-8")).decode(
            "ascii"
        )
        response = client.get(TABLE, params={"limit": 2, "sort": sort, "cursor": forged})
        assert response.status_code == 422, (sort, key)
        short = base64.urlsafe_b64encode(json.dumps([raw[0], raw[1]]).encode()).decode("ascii")
        assert client.get(TABLE, params={"sort": sort, "cursor": short}).status_code == 422


def test_a_cursor_carries_every_contract_number_a_confirmation_accepts(
    client: TestClient, owner: Owner
) -> None:
    """Review of #84: a number with a no-break space is a valid number; the page after it
    must be reachable."""
    number = "SYN-0001\u00a0A"
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET contract_number = $2 WHERE id = $1 RETURNING 1",
        contract_id("SYN-0001"),
        number,
    )
    login(client, "admin")
    first = client.get(TABLE, params={"limit": 1}).json()
    assert [item["contract_number"] for item in first["items"]] == [number]
    following = client.get(TABLE, params={"limit": 1, "cursor": first["next_cursor"]})
    assert following.status_code == 200
    assert [item["contract_number"] for item in following.json()["items"]] == ["SYN-0002"]


def test_a_forged_cursor_moves_only_inside_the_callers_rows(
    client: TestClient, owner: Owner
) -> None:
    """A cursor is not an access token: one that names a contract of another city gives the
    caller their own rows after that position, and nothing of the other contract."""
    table_reader(owner, "city_b")
    login(client, "city_b")
    first = client.get(TABLE, params={"limit": 1}).json()["next_cursor"]
    raw = json.loads(base64.urlsafe_b64decode(first))
    forged = base64.urlsafe_b64encode(
        json.dumps([raw[0], "SYN-0001", str(contract_id("SYN-0001"))]).encode()
    ).decode("ascii")
    body = client.get(TABLE, params={"cursor": forged}).json()
    assert [item["contract_number"] for item in body["items"]] == ["SYN-0006", "SYN-0007"]
    assert body["total"] == 2


# ------------------------------------------------------------------ the text looked for
def test_the_text_matches_the_number_or_the_showroom_name_folded(
    client: TestClient, owner: Owner
) -> None:
    suggest(owner, "SYN-0002", OLAYA)
    suggest(owner, "SYN-0004", "أبها مول 100%")
    login(client, "admin")
    for view in (numbers, reader_list):
        # Diacritics, tatweel, letter forms and case are folded on both sides.
        assert view(client, q="العليا") == ["SYN-0002"]
        assert view(client, q="  معرض الـعـليا ") == ["SYN-0002"]
        assert view(client, q="ابها") == ["SYN-0004"]
        assert view(client, q="إبها مول \u0661\u0660\u0660") == ["SYN-0004"]
        assert view(client, q="syn-0007") == ["SYN-0007"]
        assert view(client, q="SYN-000") == ALL[:9]
        # Plain characters, never a pattern.
        assert view(client, q="100%") == ["SYN-0004"]
        assert view(client, q="%") == ["SYN-0004"]
        assert view(client, q="SYN_0001") == []
        assert view(client, q="_") == []
        # A text that folds to nothing matches nothing.
        assert view(client, q="ـ") == []
        assert view(client, q="َُ") == []
    assert table(client, q="العليا")["total"] == 1
    # Never repeated in a response.
    response = client.get(TABLE, params={"q": "نص-لا-يطابق-شيئا"})
    assert response.json() == {"items": [], "next_cursor": None, "total": 0}
    assert client.get("/contracts", params={"q": "x" * 81}).status_code == 422
    assert client.get("/contracts", params={"q": " "}).status_code == 422


def test_the_text_finds_nothing_outside_the_callers_contracts(
    client: TestClient, owner: Owner
) -> None:
    suggest(owner, "SYN-0006", OLAYA)  # Dammam
    login(client, "city_a")
    assert reader_list(client, q="العليا") == []
    assert reader_list(client, q="SYN-0006") == []
    assert reader_list(client, q="SYN-0009") == []  # waits for its city
    assert reader_list(client, q="SYN-0010") == []  # archived
    assert reader_list(client, q="SYN-000") == CITY_A


# ------------------------------------------------------------------ derived values
def test_confirmed_terms_readings_and_confirmers(client: TestClient, owner: Owner) -> None:
    add_field(owner, "SYN-0003", "lessee_name", "شركة تجريبية للاختبار")
    add_field(owner, "SYN-0003", "unit_number", "B-12")
    login(client, "admin")
    assert put(client, contract_id("SYN-0003"), {"terms": terms()}).status_code == 204
    (item,) = table(client, q="SYN-0003")["items"]
    assert (item["annual_rent"], item["start_hijri"], item["end_hijri"]) == (
        120000.5,
        "1445-08-20",
        None,
    )
    assert (item["lessee_name"], item["unit_number"]) == ("شركة تجريبية للاختبار", "B-12")
    assert item["confirmation"] == "confirmed"
    assert item["terms_confirmed_by"] == {
        "id": str(user_id("admin")),
        "display_name": "Rent manager (dev)",
    }
    assert item["terms_confirmed_at"] is not None
    assert numbers(client, confirmation="confirmed") == ["SYN-0003"]
    # Another holder of the table in the same city sees who confirmed; nothing else of them.
    client.cookies.clear()
    table_reader(owner, "city_a")
    login(client, "city_a")
    (theirs,) = table(client, q="SYN-0003")["items"]
    assert theirs["terms_confirmed_by"] == item["terms_confirmed_by"]


def test_needs_review_is_the_rule_of_the_terms_queue(client: TestClient, owner: Owner) -> None:
    add_field(owner, "SYN-0003", "end_date_gregorian", "2026-02-28")
    login(client, "admin")
    assert put(client, contract_id("SYN-0003"), {"terms": terms()}).status_code == 204
    another_run_was_confirmed(owner, contract_id("SYN-0003"))
    assert numbers(client, confirmation="needs_review") == []
    owner.run(
        ("app.contract_fields",),
        "UPDATE app.contract_fields SET value_text = '2026-12-31' "
        "WHERE contract_id = $1 AND field_name = 'end_date_gregorian' RETURNING 1",
        contract_id("SYN-0003"),
    )
    assert numbers(client, confirmation="needs_review") == ["SYN-0003"]
    # A file name that differs from the one the terms were confirmed beside.
    assert put(client, contract_id("SYN-0005"), {"terms": terms()}).status_code == 204
    suggest(owner, "SYN-0005", OLAYA)
    assert numbers(client, confirmation="needs_review") == ["SYN-0003", "SYN-0005"]
    states = queue(client)
    by_number = {item["contract_number"]: item for item in table(client)["items"]}
    for number, item in by_number.items():
        expected = {"unconfirmed": "terms_unconfirmed", "needs_review": "needs_review"}.get(
            states.get(number, "")
        )
        if expected is not None:
            assert item["confirmation"] == expected, number
        else:
            # The queue leaves out waiting, confirmed and archived contracts.
            assert item["confirmation"] in {"pending", "confirmed"} or item["archived"], number
    # The confirmed value stays in effect.
    assert by_number["SYN-0003"]["effective_to"] == "2026-02-28"


def test_the_table_and_the_reader_list_show_the_same_values(
    client: TestClient, owner: Owner
) -> None:
    suggest(owner, "SYN-0002", OLAYA)
    add_field(owner, "SYN-0009", "end_date_gregorian", "2031-01-31")
    login(client, "admin")
    listed = {
        item["id"]: item for item in client.get("/contracts", params={"limit": 100}).json()["items"]
    }
    for item in table(client)["items"]:
        reader = listed[item["id"]]
        for key in READER_KEYS - {"city"}:
            assert item[key] == reader[key], (item["contract_number"], key)
        if item["city"] is not None:
            assert item["city"] == reader["city"]


def test_confirmers_are_named_only_for_contracts_the_caller_reads(
    app_sql: Sql, owner: Owner
) -> None:
    riyadh, dammam = contract_id("SYN-0001"), contract_id("SYN-0006")
    asked = [riyadh, dammam, uuid4()]
    assert app_sql.call(None, CONFIRMERS, asked) is None
    # No permission: nothing, also for the own city.
    assert rows_as(app_sql, user_id("city_a"), CONFIRMERS, asked) == []
    table_reader(owner, "city_a")
    # With it: the own contract only; the other city's one and an unknown ID give no row alike.
    assert [
        row["contract_id"] for row in rows_as(app_sql, user_id("city_a"), CONFIRMERS, asked)
    ] == [riyadh]
    assert rows_as(app_sql, user_id("city_a"), CONFIRMERS, [dammam]) == []
    assert rows_as(app_sql, user_id("city_a"), CONFIRMERS, [uuid4()]) == []
    # More than one page of the table: no row at all.
    many = [riyadh, *(uuid4() for _ in range(100))]
    assert rows_as(app_sql, user_id("city_a"), CONFIRMERS, many) == []


# ------------------------------------------------------------------ the upload target list
def test_the_target_list_needs_the_right_to_upload(client: TestClient, owner: Owner) -> None:
    for username in ("city_a", "reader"):
        client.cookies.clear()
        login(client, username)
        marker = owner.audit_marker()
        response = client.get("/contracts", params={"scope": "upload_target"})
        assert response.status_code == 403
        assert error_without_request_id(response.json()) == FORBIDDEN
        assert [(row["action"], row["reason_code"]) for row in owner.audit_since(marker)] == [
            ("request.denied", "permission")
        ]
        assert client.get("/contracts", params={"scope": "all"}).status_code == 422
        assert client.get("/contracts", params={"scope": ""}).status_code == 422


def test_an_uploader_targets_only_the_own_cities(client: TestClient, owner: Owner) -> None:
    only_permissions(owner, "city_a", "contract:read", "contract:upload")
    login(client, "city_a")
    assert reader_list(client, scope="upload_target") == CITY_A
    assert reader_list(client, scope="upload_target", q="SYN-0004") == ["SYN-0004"]
    assert reader_list(client, scope="upload_target", q="SYN-0006") == []


def test_read_all_does_not_widen_the_target_list(client: TestClient, owner: Owner) -> None:
    """OPEN-31: a holder of contract:read_all who may upload, without contract:assign_city,
    targets only the own cities: here Dammam, and nothing without a city."""
    only_permissions(owner, "reader", "contract:read", "contract:read_all", "contract:upload")
    login(client, "reader")
    assert reader_list(client) == ALL
    marker = owner.audit_marker()
    assert reader_list(client, scope="upload_target") == []
    assert reader_list(client, scope="upload_target", q="SYN-0001") == []
    assert actions(owner, marker, "contract.read") == []
    owner.run(
        ("app.user_cities",),
        "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2)",
        user_id("reader"),
        city_id("DAMMAM"),
    )
    assert reader_list(client, scope="upload_target") == ["SYN-0006", "SYN-0007"]


def test_an_administrator_targets_every_confirmed_contract(client: TestClient) -> None:
    login(client, "admin")
    # Not SYN-0009 (its number is not confirmed) and not SYN-0010 (archived).
    assert reader_list(client, scope="upload_target") == ALL[:8]


# ------------------------------------------------------------------ the right to upload
def _user(client: TestClient, username: str) -> dict[str, Any]:
    items = client.get("/admin/users").json()["items"]
    (item,) = [entry for entry in items if entry["id"] == str(user_id(username))]
    return dict(item)


def _holds_uploader(owner: Owner, username: str) -> bool:
    rows = owner.run(
        ("app.user_roles",),
        "SELECT 1 FROM app.user_roles WHERE user_id = $1 AND role_id = $2",
        user_id(username),
        role_id("contract_uploader"),
    )
    return bool(rows)


def test_the_right_to_upload_is_given_and_taken_with_audit_rows(
    client: TestClient, owner: Owner
) -> None:
    path = f"/admin/users/{user_id('city_a')}"
    login(client, "admin")
    assert _user(client, "city_a")["can_upload"] is False
    marker = owner.audit_marker()
    response = call(client, "PATCH", path, {"can_upload": True})
    assert response.status_code == 200
    assert response.json()["can_upload"] is True
    assert sorted(response.json()["roles"]) == ["city_reader", "contract_uploader"]
    # The same value again changes nothing and writes nothing.
    assert call(client, "PATCH", path, {"can_upload": True}).status_code == 200
    assert _user(client, "city_a")["can_upload"] is True
    detail = {"role_id": str(role_id("contract_uploader"))}
    granted = actions(owner, marker, "role.grant")
    assert [
        (row["actor_user_id"], row["outcome"], row["target_id"], row["detail"]) for row in granted
    ] == [(user_id("admin"), "ok", str(user_id("city_a")), detail)]
    mine = dict(client.cookies)
    client.cookies.clear()
    login(client, "city_a")
    assert client.get("/me").json()["permissions"] == ["contract:read", "contract:upload"]
    assert reader_list(client, scope="upload_target") == CITY_A
    client.cookies.clear()
    client.cookies.update(mine)
    marker = owner.audit_marker()
    response = call(client, "PATCH", path, {"can_upload": False})
    assert (response.status_code, response.json()["can_upload"]) == (200, False)
    assert call(client, "PATCH", path, {"can_upload": False}).status_code == 200
    revoked = actions(owner, marker, "role.revoke")
    assert [(row["outcome"], row["target_id"], row["detail"]) for row in revoked] == [
        ("ok", str(user_id("city_a")), detail)
    ]
    assert not _holds_uploader(owner, "city_a")


def test_an_actor_cannot_give_what_the_actor_does_not_hold(
    client: TestClient, owner: Owner
) -> None:
    """Cross-user: user:manage without contract:upload does not give the right to upload,
    and nothing of the same request is applied."""
    only_permissions(owner, "reader", "user:manage")
    login(client, "reader")
    path = f"/admin/users/{user_id('city_a')}"
    for body in ({"can_upload": True}, {"can_upload": True, "is_active": False}):
        marker = owner.audit_marker()
        response = call(client, "PATCH", path, body)
        assert response.status_code == 403, body
        assert error_without_request_id(response.json()) == FORBIDDEN
        assert [
            (row["outcome"], row["reason_code"]) for row in actions(owner, marker, "user.update")
        ] == [("rejected", "exceeds_actor")]
    assert not _holds_uploader(owner, "city_a")
    assert _user(client, "city_a")["is_active"] is True
    # Taking it away needs user:manage only.
    owner.run(
        ("app.user_roles",),
        "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2)",
        user_id("city_a"),
        role_id("contract_uploader"),
    )
    assert call(client, "PATCH", path, {"can_upload": False}).status_code == 200
    assert not _holds_uploader(owner, "city_a")


def test_the_right_to_upload_needs_user_manage_and_is_never_the_own(
    client: TestClient, owner: Owner
) -> None:
    login(client, "admin")
    own = call(client, "PATCH", f"/admin/users/{user_id('admin')}", {"can_upload": True})
    assert own.status_code == 403
    assert not _holds_uploader(owner, "admin")
    client.cookies.clear()
    # user:manage_cities alone reaches the route, not this field.
    only_permissions(owner, "reader", "user:manage_cities", "contract:upload")
    login(client, "reader")
    path = f"/admin/users/{user_id('city_a')}"
    for body in ({"can_upload": True}, {"can_upload": False}, {"can_upload": True, "city_ids": []}):
        assert call(client, "PATCH", path, body).status_code == 403, body
    assert not _holds_uploader(owner, "city_a")
    assert _user(client, "city_a")["cities"] != []
    client.cookies.clear()
    login(client, "city_a")
    assert call(client, "PATCH", path, {"can_upload": True}).status_code == 403
    assert (
        call(client, "PATCH", f"/admin/users/{user_id('city_b')}", {"can_upload": True}).status_code
        == 403
    )


def test_an_unknown_user_and_a_service_principal_are_the_same_404(client: TestClient) -> None:
    login(client, "admin")
    answers = [
        call(client, "PATCH", f"/admin/users/{target}", {"can_upload": True})
        for target in (uuid4(), SERVICE_FOLDER_SYNC, "not-a-uuid")
    ]
    assert [response.status_code for response in answers] == [404, 404, 404]
    assert all(error_without_request_id(response.json()) == NOT_FOUND for response in answers)


@pytest.mark.parametrize(
    "body",
    [
        {"can_upload": "true"},
        {"can_upload": 1},
        {"can_upload": None},
        {"can_upload": True, "roles": ["administrator"]},
        {"can_upload": True, "role_id": "00000000-0000-0000-0001-000000000002"},
        {"can_upload": True, "permissions": ["contract:read_all"]},
        {"can_upload": True, "can_read_all": True},
        {"can_upload": True, "granted_by": str(uuid4())},
        {"can_upload": True, "user_id": str(uuid4())},
    ],
)
def test_mass_assignment_is_refused(
    client: TestClient, owner: Owner, body: dict[str, object]
) -> None:
    login(client, "admin")
    before = _user(client, "city_a")
    response = call(client, "PATCH", f"/admin/users/{user_id('city_a')}", body)
    assert response.status_code == 422, body
    assert _user(client, "city_a") == before
    assert not _holds_uploader(owner, "city_a")


def test_the_function_checks_the_caller_itself(app_sql: Sql, owner: Owner) -> None:
    update = "SELECT authz.update_user($1, $2, $3::uuid[], $4)"
    target = user_id("city_a")
    assert app_sql.call(None, update, target, None, None, True) == "denied:no_actor"
    assert app_sql.call(user_id("city_b"), update, target, None, None, True) == "denied:permission"
    assert app_sql.call(user_id("admin"), update, user_id("admin"), None, None, True) == (
        "rejected:self"
    )
    assert app_sql.call(user_id("admin"), update, None, None, None, True) == (
        "rejected:invalid_argument"
    )
    # The reserved roles stay out of reach: this path names one role only.
    assert app_sql.call(user_id("admin"), update, target, None, None, True) == "ok"
    rows = owner.run(
        ("app.user_roles",),
        "SELECT role_id FROM app.user_roles WHERE user_id = $1 ORDER BY role_id",
        target,
    )
    assert [row["role_id"] for row in rows] == [
        role_id("city_reader"),
        role_id("contract_uploader"),
    ]
    # A refused part refuses the whole: the unknown city leaves the role as it is.
    assert app_sql.call(user_id("admin"), update, target, None, [uuid4()], False) == (
        "rejected:invalid_city"
    )
    assert _holds_uploader(owner, "city_a")
    # The list of uploaders answers only a user manager.
    uploaders = "SELECT u FROM authz.list_uploaders() AS u"
    assert rows_as(app_sql, user_id("city_b"), uploaders) == []
    assert [row["u"] for row in rows_as(app_sql, user_id("admin"), uploaders)] == [target]


# ------------------------------------------------------------------ the field code of a 422
def _fields(response: Any) -> list[str]:
    assert response.status_code == 422, response.status_code
    details = response.json()["error"]["details"]
    assert details and all(item["field"] in FIELD_CODES for item in details)
    return sorted({item["field"] for item in details})


def test_a_refused_terms_request_names_its_field(client: TestClient) -> None:
    contract = contract_id("SYN-0003")
    login(client, "admin")
    cases: list[tuple[dict[str, Any], list[str]]] = [
        ({"terms": terms(end_date="2020-01-01")}, ["end_date"]),
        ({"terms": terms(start_date="1800-01-01")}, ["start_date"]),
        ({"terms": terms(start_date="not-a-date-value")}, ["start_date"]),
        ({"terms": terms(annual_rent="a-secret-amount")}, ["annual_rent"]),
        ({"terms": terms(annual_rent=None)}, ["annual_rent"]),
        ({"terms": terms(end_not_stated=True)}, ["end_date"]),
        ({"terms": terms(start_hijri="1445-13-40")}, ["start_hijri"]),
        ({"terms": terms(rent_not_stated="yes")}, ["rent_not_stated"]),
        ({"terms": terms(showroom_name="a/b")}, ["showroom_name"]),
        ({"terms": terms(landlord_iban="SA-not-a-field")}, ["terms"]),
        ({"terms": "the-whole-object"}, ["terms"]),
        ({"terms": terms(), "version": "not-a-version"}, ["version"]),
        ({"terms": terms(), "reason": "x"}, ["reason"]),
        ({"terms": terms(), "approved_by": "someone-else"}, ["terms"]),
        ({"terms": terms(end_date="2020-01-01", annual_rent=-1)}, ["annual_rent"]),
    ]
    for body, expected in cases:
        response = put(client, contract, body)
        assert _fields(response) == expected, body
        for text in ("a-secret-amount", "not-a-date-value", "SA-not-a-field", "someone-else"):
            assert text not in response.text
    # Changing a confirmed value without a reason: refused by the function, named as "reason".
    assert put(client, contract, {"terms": terms()}).status_code == 204
    response = put(client, contract, {"terms": terms(annual_rent=1)})
    assert _fields(response) == ["reason"]
    assert response.json()["error"]["details"] == [{"field": "reason"}]
    assert (
        put(client, contract, {"terms": terms(annual_rent=1), "reason": "تصحيح"}).status_code == 204
    )


def test_a_refused_confirmation_names_its_field(client: TestClient) -> None:
    path = f"/admin/pending/{contract_id('SYN-0009')}/confirm"
    login(client, "admin")
    good = {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-0009"}
    cases: list[tuple[dict[str, Any], list[str]]] = [
        ({**good, "city_id": "not-a-city"}, ["city_id"]),
        ({**good, "contract_number": "DOC-123"}, ["contract_number"]),
        ({"city_id": good["city_id"]}, ["contract_number"]),
        ({**good, "renews_contract_id": 5}, ["renews_contract_id"]),
        ({**good, "terms": terms()}, ["terms"]),
        ({**good, "terms": terms(), "terms_version": "zz"}, ["version"]),
        ({**good, "terms": terms(end_date="2020-01-01"), "terms_version": "0" * 32}, ["end_date"]),
        ({**good, "confirmed_by": str(uuid4())}, ["terms"]),
    ]
    for body, expected in cases:
        assert _fields(call(client, "POST", path, body)) == expected, body


def test_other_routes_keep_their_details(client: TestClient) -> None:
    login(client, "admin")
    response = call(client, "PATCH", f"/admin/users/{user_id('city_a')}", {"is_active": "no"})
    assert response.status_code == 422
    assert all(set(item) == {"loc", "type"} for item in response.json()["error"]["details"])
