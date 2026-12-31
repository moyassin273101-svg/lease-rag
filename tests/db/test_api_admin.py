"""P-15: the administration routes, the derived contract status and the version list, on the
real database. Each route: no session, no permission, out of scope, unknown fields, audit rows."""

import base64
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final
from uuid import UUID, uuid4

import asyncpg
import pytest
from dbsupport import (
    ORIGIN,
    Owner,
    Sql,
    city_id,
    contract_id,
    document_id,
    error_without_request_id,
    login,
    session_cookie,
    use_session,
    user_id,
)
from fastapi.testclient import TestClient

from lease_rag.dev.data import UNASSIGNED_CITY_ID, USERS
from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC

HEAD: Final = {"Origin": ORIGIN}
NOT_FOUND: Final = {"error": {"code": "not_found", "message": "Not Found"}}
FORBIDDEN: Final = {"error": {"code": "forbidden", "message": "Forbidden"}}
CONFLICT: Final = {"error": {"code": "conflict", "message": "Conflict"}}
PENDING: Final = contract_id("SYN-0009")
CONFIRM: Final = f"/admin/pending/{PENDING}/confirm"
# (method, path, body) of every route of this prompt.
ROUTES: Final[tuple[tuple[str, str, dict[str, Any] | None], ...]] = (
    ("GET", "/admin/pending", None),
    ("POST", CONFIRM, {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009"}),
    ("GET", "/admin/needs-attention", None),
    ("GET", "/cities", None),
    ("GET", "/admin/cities", None),
    ("POST", "/admin/cities", {"code": "HAIL", "name": "Hail", "name_ar": "Hail (ar)"}),
    ("PATCH", f"/admin/cities/{city_id('TAIF')}", {"is_active": False}),
    ("GET", "/admin/users", None),
    ("PATCH", f"/admin/users/{user_id('city_b')}", {"is_active": False}),
    ("GET", f"/contracts/{contract_id('SYN-0001')}/versions", None),
    # P-21
    ("GET", "/admin/terms", None),
    ("GET", f"/admin/contracts/{contract_id('SYN-0003')}/terms", None),
    (
        "PUT",
        f"/admin/contracts/{contract_id('SYN-0003')}/terms",
        {
            "terms": {
                "start_date": "2024-03-01",
                "end_date": "2026-02-28",
                "annual_rent": 90000,
                "end_not_stated": False,
                "rent_not_stated": False,
            },
            "version": "0" * 32,
        },
    ),
    # P-23
    ("GET", "/admin/contracts", None),
)


def call(client: TestClient, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return client.request(method, path, json=body, headers=HEAD)


def error(response: Any) -> dict[str, Any]:
    return error_without_request_id(response.json())


def only_permissions(owner: Owner, username: str, *codes: str) -> None:
    """Give a user one new role with exactly these permissions (undone by the reset)."""
    role = uuid4()
    owner.run(
        ("app.roles",), "INSERT INTO app.roles (id, name) VALUES ($1, $2)", role, f"t_{role.hex}"
    )
    owner.run(
        ("app.role_permissions", "app.permissions"),
        "INSERT INTO app.role_permissions (role_id, permission_id) "
        "SELECT $1, p.id FROM app.permissions p WHERE p.code = ANY($2::text[])",
        role,
        list(codes),
    )
    owner.run(
        ("app.user_roles",), "DELETE FROM app.user_roles WHERE user_id = $1", user_id(username)
    )
    owner.run(
        ("app.user_roles",),
        "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2)",
        user_id(username),
        role,
    )


def contract_row(owner: Owner, contract: UUID) -> dict[str, Any]:
    rows = owner.run(
        ("app.contracts",),
        "SELECT contract_number, city_id, number_confirmed_at, number_confirmed_by "
        "FROM app.contracts WHERE id = $1",
        contract,
    )
    return dict(rows[0])


def add_pending(owner: Owner, number: str) -> UUID:
    contract = uuid4()
    owner.run(
        ("app.contracts",),
        "INSERT INTO app.contracts (id, contract_number) VALUES ($1, $2)",
        contract,
        number,
    )
    return contract


def mark_attention(owner: Owner, number: str, reason: str = "permanent_error") -> None:
    owner.run(
        ("app.contract_documents",),
        "UPDATE app.contract_documents SET attention = $2, attention_at = now() WHERE id = $1",
        document_id(number),
        reason,
    )


def add_version(owner: Owner, number: str, version: int) -> None:
    owner.run(
        ("app.contract_documents", "app.contracts"),
        "INSERT INTO app.contract_documents (contract_id, city_id, archived, version, "
        "source_item_id, source_etag, source_path, source_modified_at, source_modified_by, "
        "content_sha256) "
        "SELECT c.id, c.city_id, c.archived, $2, 'test:item', $3, 'synthetic/secret-path.pdf', "
        "now(), 'someone@dev.invalid', $4 FROM app.contracts c WHERE c.id = $1",
        contract_id(number),
        version,
        f"etag-{version}",
        os.urandom(32),
    )


def actions(owner: Owner, marker: int, prefix: str) -> list[dict[str, Any]]:
    return [row for row in owner.audit_since(marker) if row["action"].startswith(prefix)]


# ------------------------------------------------------------------ session and permission
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_needs_a_session(
    client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    assert call(client, method, path, body).status_code == 401


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_refuses_a_user_without_the_permission(
    client: TestClient, owner: Owner, method: str, path: str, body: dict[str, Any] | None
) -> None:
    login(client, "city_a")
    marker = owner.audit_marker()
    response = call(client, method, path, body)
    assert response.status_code == 403
    assert error(response) == FORBIDDEN
    assert [
        (row["action"], row["outcome"], row["reason_code"]) for row in owner.audit_since(marker)
    ] == [("request.denied", "denied", "permission")]
    # Nothing happened.
    assert contract_row(owner, PENDING)["city_id"] == UNASSIGNED_CITY_ID


def test_the_rate_limit_applies_to_the_administration_routes(make_client: Any) -> None:
    with make_client(rate_limit_api_per_minute=2) as client:
        login(client, "admin")
        codes = [client.get("/admin/pending").status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# ------------------------------------------------------------------ confirmation queue
def test_the_queue_lists_the_waiting_contracts_with_suggestion_and_number_reading(
    client: TestClient,
) -> None:
    login(client, "admin")
    body = client.get("/admin/pending").json()
    assert body["next_cursor"] is None
    (item,) = body["items"]
    assert set(item) == {
        "id",
        "contract_number",
        "page_count",
        "received_at",
        "suggestion",
        "number_reading",
    }
    assert item["id"] == str(PENDING)
    assert item["page_count"] == 2
    assert item["suggestion"] == {
        "city": {
            "id": str(city_id("JEDDAH")),
            "code": "JEDDAH",
            "name": "Jeddah",
            "name_ar": item["suggestion"]["city"]["name_ar"],
        },
        "confidence": 0.8,
        "method": "label_anchor",
    }
    assert set(item["number_reading"]) == {"value", "page", "confidence"}
    assert item["number_reading"]["page"] == 1


def test_the_queue_shows_no_suggestion_of_an_inactive_city(
    client: TestClient, owner: Owner
) -> None:
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("JEDDAH")
    )
    login(client, "admin")
    (item,) = client.get("/admin/pending").json()["items"]
    assert item["id"] == str(PENDING)
    assert item["suggestion"] is None
    assert item["number_reading"] is not None


def test_a_choice_after_a_suggestion_of_an_inactive_city_is_not_called_a_correction(
    client: TestClient, owner: Owner
) -> None:
    """The queue did not show the suggestion, so the audit row does not refer to it."""
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("JEDDAH")
    )
    login(client, "admin")
    marker = owner.audit_marker()
    body = {"city_id": str(city_id("RIYADH")), "contract_number": "SYN-9009"}
    assert call(client, "POST", CONFIRM, body).status_code == 204
    (audit,) = actions(owner, marker, "contract.confirm")
    assert audit["detail"]["suggestion"] == "no_suggestion"


def test_the_queue_is_paged_by_an_opaque_cursor(client: TestClient, owner: Owner) -> None:
    added = [add_pending(owner, f"DOC-TEST{n:04d}") for n in range(2)]
    login(client, "admin")
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(3):
        params: dict[str, Any] = {"limit": 1} if cursor is None else {"limit": 1, "cursor": cursor}
        body = client.get("/admin/pending", params=params).json()
        seen += [item["id"] for item in body["items"]]
        cursor = body["next_cursor"]
    assert seen == [str(PENDING), *(str(contract) for contract in added)]
    assert cursor is None
    # A contract without a version, a suggestion or a reading still lists.
    last = client.get("/admin/pending", params={"limit": 100}).json()["items"][-1]
    assert (last["page_count"], last["suggestion"], last["number_reading"]) == (0, None, None)
    for bad in ("x", "bm90LWEtY3Vyc29y", "!"):
        assert client.get("/admin/pending", params={"cursor": bad}).status_code == 422
    # A time that leaves the supported years once it is in UTC is malformed too.
    for when in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-01:00", "2026-01-01T00:00:00"):
        cursor = base64.urlsafe_b64encode(f"{when}|{uuid4()}".encode()).decode()
        for path in ("/admin/pending", "/admin/needs-attention"):
            assert client.get(path, params={"cursor": cursor}).status_code == 422, when
    assert client.get("/admin/pending", params={"limit": 101}).status_code == 422


def test_a_confirmation_sets_city_and_number_in_one_step_and_is_audited(
    client: TestClient, owner: Owner
) -> None:
    login(client, "admin")
    marker = owner.audit_marker()
    response = call(
        client,
        "POST",
        CONFIRM,
        {"city_id": str(city_id("RIYADH")), "contract_number": "  SYN-9009 "},
    )
    assert response.status_code == 204
    row = contract_row(owner, PENDING)
    assert (row["contract_number"], row["city_id"]) == ("SYN-9009", city_id("RIYADH"))
    assert row["number_confirmed_by"] == user_id("admin")
    assert row["number_confirmed_at"] is not None
    (audit,) = actions(owner, marker, "contract.confirm")
    assert (audit["actor_user_id"], audit["outcome"], audit["target_id"]) == (
        user_id("admin"),
        "ok",
        str(PENDING),
    )
    assert audit["detail"] == {
        "from_city_id": str(UNASSIGNED_CITY_ID),
        "to_city_id": str(city_id("RIYADH")),
        "suggestion": "corrected",
        "from_number": "SYN-0009",
        "to_number": "SYN-9009",
    }
    assert client.get("/admin/pending").json()["items"] == []
    # A second confirmation finds nothing to confirm.
    again = call(
        client, "POST", CONFIRM, {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9010"}
    )
    assert (again.status_code, error(again)) == (404, NOT_FOUND)
    # The city user of the new city reads it now, under the confirmed number.
    client.cookies.clear()
    login(client, "city_a")
    assert client.get(f"/contracts/{PENDING}").json()["contract_number"] == "SYN-9009"


@pytest.mark.parametrize(
    "body",
    [
        {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009", "user_id": "x"},
        {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009", "confirmed_by": "x"},
        {"city_id": str(city_id("JEDDAH")), "contract_number": "DOC-0123456789ABCDEF"},
        {"city_id": str(city_id("JEDDAH")), "contract_number": "   "},
        {"city_id": str(city_id("JEDDAH")), "contract_number": "A\u0007B"},
        {"city_id": str(city_id("JEDDAH")), "contract_number": "9" * 65},
        {"city_id": "JEDDAH", "contract_number": "SYN-9009"},
        {"contract_number": "SYN-9009"},
        {"city_id": str(city_id("JEDDAH"))},
    ],
)
def test_a_confirmation_body_is_validated_and_refuses_unknown_fields(
    client: TestClient, owner: Owner, body: dict[str, Any]
) -> None:
    login(client, "admin")
    response = call(client, "POST", CONFIRM, body)
    assert response.status_code == 422
    # The rejected value is not echoed.
    assert "SYN-9009" not in response.text and "DOC-" not in response.text
    assert contract_row(owner, PENDING)["contract_number"] == "SYN-0009"


def test_a_confirmation_of_anything_out_of_reach_is_one_404(
    client: TestClient, owner: Owner
) -> None:
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("TABUK")
    )
    # Without contract:read_all the administrator reaches the waiting contracts only.
    owner.drop_read_all("admin")
    login(client, "admin")
    good = {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009"}
    cases = [
        (f"/admin/pending/{uuid4()}/confirm", good),
        ("/admin/pending/not-a-uuid/confirm", good),
        # A contract of another city (already assigned), and an archived one.
        (f"/admin/pending/{contract_id('SYN-0006')}/confirm", good),
        (f"/admin/pending/{contract_id('SYN-0010')}/confirm", good),
        (CONFIRM, {**good, "city_id": str(uuid4())}),
        (CONFIRM, {**good, "city_id": str(UNASSIGNED_CITY_ID)}),
        (CONFIRM, {**good, "city_id": str(city_id("TABUK"))}),
    ]
    bodies = []
    for path, body in cases:
        response = call(client, "POST", path, body)
        assert response.status_code == 404, path
        bodies.append(error(response))
    assert bodies == [NOT_FOUND] * len(cases)
    assert contract_row(owner, PENDING)["city_id"] == UNASSIGNED_CITY_ID
    assert contract_row(owner, contract_id("SYN-0006"))["contract_number"] == "SYN-0006"


@pytest.mark.parametrize("taken", ["SYN-0001", "SYN-0006", "SYN-0010"])
def test_a_number_in_use_is_a_neutral_409(client: TestClient, owner: Owner, taken: str) -> None:
    """The same answer for a contract of the caller's reach, another city's, and an archived
    one: nothing about the other contract is in the response."""
    owner.drop_read_all("admin")
    login(client, "admin")
    marker = owner.audit_marker()
    response = call(
        client, "POST", CONFIRM, {"city_id": str(city_id("JEDDAH")), "contract_number": taken}
    )
    assert response.status_code == 409
    assert error(response) == CONFLICT
    for hidden in (taken, str(contract_id(taken)), "DAMMAM", "RIYADH", str(city_id("DAMMAM"))):
        assert hidden not in response.text
    row = contract_row(owner, PENDING)
    assert (row["contract_number"], row["city_id"]) == ("SYN-0009", UNASSIGNED_CITY_ID)
    (audit,) = actions(owner, marker, "contract.confirm")
    assert (audit["outcome"], audit["reason_code"], audit["target_id"], audit["detail"]) == (
        "rejected",
        "number_conflict",
        str(PENDING),
        None,
    )


# ------------------------------------------------------------------ needs attention
def test_needs_attention_lists_marked_versions_in_the_callers_scope(
    client: TestClient, owner: Owner
) -> None:
    mark_attention(owner, "SYN-0006")
    mark_attention(owner, "SYN-0009", "no_searchable_text")
    login(client, "admin")
    marker = owner.audit_marker()
    items = client.get("/admin/needs-attention").json()["items"]
    assert [(item["contract_number"], item["version"], item["reason"]) for item in items] == [
        ("SYN-0006", 1, "permanent_error"),
        ("SYN-0009", 1, "no_searchable_text"),
    ]
    assert set(items[0]) == {"contract_id", "contract_number", "city", "version", "reason", "since"}
    # The Dammam contract was readable only through contract:read_all: that read is audited.
    assert [
        (row["action"], row["reason_code"], row["target_id"], row["detail"])
        for row in owner.audit_since(marker)
    ] == [
        (
            "contract.read",
            "read_all",
            str(contract_id("SYN-0006")),
            {"operation": "needs_attention"},
        )
    ]
    page = client.get("/admin/needs-attention", params={"limit": 1}).json()
    assert [item["contract_number"] for item in page["items"]] == ["SYN-0006"]
    rest = client.get(
        "/admin/needs-attention", params={"limit": 1, "cursor": page["next_cursor"]}
    ).json()
    assert [item["contract_number"] for item in rest["items"]] == ["SYN-0009"]
    assert rest["next_cursor"] is None
    # Without contract:read_all the other city's version is not there.
    owner.drop_read_all("admin")
    scoped = client.get("/admin/needs-attention").json()["items"]
    assert [item["contract_number"] for item in scoped] == ["SYN-0009"]


def test_a_failed_version_below_the_current_one_is_not_listed(
    client: TestClient, owner: Owner
) -> None:
    """Version 2 failed, version 3 was loaded since: nothing is left to attend to."""
    owner.run(
        ("app.contract_documents",),
        "UPDATE app.contract_documents SET version = 3 WHERE id = $1",
        document_id("SYN-0009"),
    )
    add_version(owner, "SYN-0009", 2)
    add_version(owner, "SYN-0009", 4)
    owner.run(
        ("app.contract_documents",),
        "UPDATE app.contract_documents SET attention = 'permanent_error', attention_at = now() "
        "WHERE contract_id = $1 AND version IN (2, 4)",
        PENDING,
    )
    login(client, "admin")
    items = client.get("/admin/needs-attention").json()["items"]
    assert [(item["contract_number"], item["version"]) for item in items] == [("SYN-0009", 4)]


# ------------------------------------------------------------------ commit before the response
def _failing_commits(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every request transaction fails at its end, after the handler: as a failed commit."""
    database = client.app.state.database  # type: ignore[attr-defined]
    original = type(database).user_transaction

    @asynccontextmanager
    async def failing(self: Any, user_id: UUID) -> AsyncIterator[Any]:
        async with original(self, user_id) as tx:
            yield tx
            raise asyncpg.exceptions.SerializationError("commit failed (test)")

    monkeypatch.setattr(type(database), "user_transaction", failing)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/admin/cities", {"code": "HAIL", "name": "Hail", "name_ar": "Hail (ar)"}),
        ("POST", CONFIRM, {"city_id": "JEDDAH", "contract_number": "SYN-9009"}),
        ("PATCH", "/admin/users/city_b", {"is_active": False}),
    ],
)
def test_a_failed_commit_is_an_error_and_changes_nothing(
    client: TestClient,
    owner: Owner,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict[str, Any],
) -> None:
    """The transaction ends before the response is sent: a commit that fails is a 5xx, never a
    2xx for a change or an audit row that did not persist."""
    if "city_id" in body:
        body = {**body, "city_id": str(city_id(body["city_id"]))}
    path = path.replace("/city_b", f"/{user_id('city_b')}")
    login(client, "admin")
    marker = owner.audit_marker()
    _failing_commits(client, monkeypatch)
    response = call(client, method, path, body)
    assert response.status_code == 500
    assert owner.audit_since(marker) == []
    (state,) = owner.run(
        ("app.cities", "app.contracts", "app.users"),
        "SELECT (SELECT count(*) FROM app.cities WHERE code = 'HAIL') AS cities, "
        "(SELECT contract_number FROM app.contracts WHERE id = $1) AS number, "
        "(SELECT is_active FROM app.users WHERE id = $2) AS active",
        PENDING,
        user_id("city_b"),
    )
    assert (state["cities"], state["number"], state["active"]) == (0, "SYN-0009", True)


@pytest.mark.parametrize(
    ("method", "path", "body", "lister"),
    [
        ("POST", "/admin/cities", {"code": "HAIL", "name": "Hail", "name_ar": "x"}, "list_cities"),
        ("PATCH", "/admin/cities/TAIF", {"name": "Taif2"}, "list_cities"),
        ("PATCH", "/admin/users/city_b", {"is_active": False}, "list_users"),
    ],
)
def test_a_write_whose_readback_sees_no_row_is_a_404_and_changes_nothing(
    client: TestClient,
    owner: Owner,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict[str, Any],
    lister: str,
) -> None:
    """A readback after a write that does not see the row answers 404, never an IndexError."""
    from lease_rag.api import admin

    async def nothing(*_: Any) -> list[Any]:
        return []

    path = path.replace("/TAIF", f"/{city_id('TAIF')}").replace("/city_b", f"/{user_id('city_b')}")
    login(client, "admin")
    marker = owner.audit_marker()
    monkeypatch.setattr(admin.store, lister, nothing)
    response = call(client, method, path, body)
    assert (response.status_code, error(response)) == (404, NOT_FOUND)
    assert owner.audit_since(marker) == []
    (state,) = owner.run(
        ("app.cities", "app.users"),
        "SELECT (SELECT count(*) FROM app.cities WHERE code = 'HAIL') AS cities, "
        "(SELECT name FROM app.cities WHERE id = $1) AS taif, "
        "(SELECT is_active FROM app.users WHERE id = $2) AS active",
        city_id("TAIF"),
        user_id("city_b"),
    )
    assert (state["cities"], state["taif"] != "Taif2", state["active"]) == (0, True, True)


# ------------------------------------------------------------------ cities
def test_the_city_lists(client: TestClient, owner: Owner) -> None:
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("TABUK")
    )
    login(client, "admin")
    items = client.get("/admin/cities").json()["items"]
    assert len(items) == 11
    assert items[0] == {
        "id": str(UNASSIGNED_CITY_ID),
        "code": "UNASSIGNED",
        "name": "Unassigned",
        "name_ar": items[0]["name_ar"],
        "is_system": True,
        "is_active": True,
        "variants": [],
    }
    assert {item["code"] for item in items if not item["is_active"]} == {"TABUK"}
    assignable = client.get("/cities").json()["items"]
    assert len(assignable) == 9
    assert not {"UNASSIGNED", "TABUK"} & {item["code"] for item in assignable}
    assert set(assignable[0]) == {"id", "code", "name", "name_ar"}


def test_the_user_administrator_reads_the_active_cities(client: TestClient, owner: Owner) -> None:
    """HANDOFF §4 2026-12-20: user:manage_cities alone may read GET /cities; inactive cities
    and the reserved city are left out, and no flag or spelling variant is sent."""
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("TABUK")
    )
    only_permissions(owner, "reader", "user:manage_cities")
    login(client, "reader")
    response = client.get("/cities")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 9
    assert not {"UNASSIGNED", "TABUK"} & {item["code"] for item in items}
    assert all(set(item) == {"id", "code", "name", "name_ar"} for item in items)
    # Without it (user:manage only, or contract:read): refused.
    for permission in ("user:manage", "contract:read"):
        only_permissions(owner, "reader", permission)
        assert client.get("/cities").status_code == 403


def test_the_active_city_function_gives_nothing_without_a_permission(
    app_sql: Sql, owner: Owner
) -> None:
    """Below the API: authz.list_active_cities checks the permission itself."""
    for user in (user_id("city_a"), user_id("inactive"), None):
        assert app_sql.call(user, "SELECT count(*) FROM authz.list_active_cities()") == 0
    only_permissions(owner, "reader", "user:manage_cities")
    assert app_sql.call(user_id("reader"), "SELECT count(*) FROM authz.list_active_cities()") == 10
    only_permissions(owner, "reader", "user:manage")
    assert app_sql.call(user_id("reader"), "SELECT count(*) FROM authz.list_active_cities()") == 0


def test_a_city_is_created_changed_and_audited(client: TestClient, owner: Owner) -> None:
    login(client, "admin")
    marker = owner.audit_marker()
    created = call(
        client, "POST", "/admin/cities", {"code": "HAIL", "name": " Hail ", "name_ar": "Hail (ar)"}
    )
    assert created.status_code == 201
    city = created.json()
    assert (city["code"], city["name"], city["is_active"], city["variants"]) == (
        "HAIL",
        "Hail",
        True,
        [],
    )
    path = f"/admin/cities/{city['id']}"
    changed = call(
        client,
        "PATCH",
        path,
        {"name": "Ha'il", "is_active": False, "add_variants": ["Hayil", "Haail"]},
    )
    assert changed.status_code == 200
    assert changed.json() == {
        **city,
        "name": "Ha'il",
        "is_active": False,
        "variants": ["Haail", "Hayil"],
    }
    # The same values again change nothing and leave no audit row.
    assert call(client, "PATCH", path, {"name": "Ha'il", "is_active": False}).status_code == 200
    rows = actions(owner, marker, "city.")
    assert [(row["action"], row["outcome"], row["target_id"]) for row in rows] == [
        ("city.add", "ok", city["id"]),
        ("city.update", "ok", city["id"]),
    ]
    assert rows[1]["detail"] == {
        "from_name": "Hail",
        "to_name": "Ha'il",
        "from_is_active": True,
        "to_is_active": False,
        "variants_added": 2,
    }
    assert rows[1]["actor_user_id"] == user_id("admin")


def test_city_changes_are_refused_cleanly(client: TestClient, owner: Owner) -> None:
    login(client, "admin")
    taif = f"/admin/cities/{city_id('TAIF')}"
    assert call(client, "PATCH", taif, {"add_variants": ["Tayef"]}).status_code == 200
    conflicts = [
        call(client, "POST", "/admin/cities", {"code": "TAIF", "name": "T2", "name_ar": "T2 ar"}),
        call(client, "POST", "/admin/cities", {"code": "TAIF2", "name": "Taif", "name_ar": "x"}),
        call(client, "PATCH", taif, {"name": "Riyadh"}),
        call(client, "PATCH", f"/admin/cities/{city_id('ABHA')}", {"add_variants": ["tayef"]}),
        call(client, "PATCH", taif, {"add_variants": ["New", "new"]}),
    ]
    assert [(response.status_code, error(response)) for response in conflicts] == [
        (409, CONFLICT)
    ] * len(conflicts)
    # The reserved city is read-only; it answers like an unknown or malformed ID.
    missing = [
        call(client, "PATCH", f"/admin/cities/{UNASSIGNED_CITY_ID}", {"name": "Other"}),
        call(client, "PATCH", f"/admin/cities/{UNASSIGNED_CITY_ID}", {"is_active": False}),
        call(client, "PATCH", f"/admin/cities/{uuid4()}", {"name": "Other"}),
        call(client, "PATCH", "/admin/cities/UNASSIGNED", {"name": "Other"}),
    ]
    assert [(response.status_code, error(response)) for response in missing] == [
        (404, NOT_FOUND)
    ] * len(missing)
    invalid: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/admin/cities", {"code": "hail", "name": "Hail", "name_ar": "x"}),
        ("POST", "/admin/cities", {"code": "HAIL", "name": "Hail", "name_ar": "x", "id": "1"}),
        ("POST", "/admin/cities", {"code": "HAIL", "name": "Hail", "name_ar": "x", "is_system": 1}),
        ("PATCH", taif, {}),
        ("PATCH", taif, {"name": None}),
        ("PATCH", taif, {"add_variants": []}),
        ("PATCH", taif, {"name": None, "name_ar": None, "is_active": None}),
        ("PATCH", taif, {"is_system": True}),
        ("PATCH", taif, {"code": "TAIF2"}),
        ("PATCH", taif, {"is_active": "yes"}),
        ("PATCH", taif, {"name": " "}),
        # PostgreSQL refuses NUL in text: refused here, not an error there.
        ("PATCH", taif, {"name": "Ta\x00if"}),
        ("PATCH", taif, {"add_variants": ["Tay\x00ef"]}),
        ("POST", "/admin/cities", {"code": "HAIL", "name": "Hail", "name_ar": "x\x00y"}),
        ("PATCH", taif, {"add_variants": ["v"] * 51}),
        ("PATCH", taif, {"remove_variants": ["Tayef"]}),
    ]
    for method, path, body in invalid:
        assert call(client, method, path, body).status_code == 422, body
    rows = owner.run(
        ("app.cities",),
        "SELECT code, name, is_active, is_system FROM app.cities WHERE id = ANY($1::uuid[]) "
        "ORDER BY code",
        [city_id("TAIF"), UNASSIGNED_CITY_ID],
    )
    assert [tuple(row) for row in rows] == [
        ("TAIF", "Taif", True, False),
        ("UNASSIGNED", "Unassigned", True, True),
    ]


# ------------------------------------------------------------------ users
def test_the_user_list_shows_people_without_credentials(client: TestClient) -> None:
    login(client, "admin")
    response = client.get("/admin/users")
    items = response.json()["items"]
    # The six seeded people; users that other tests created stay listed, switched off.
    assert {str(user_id(user.username)) for user in USERS} <= {item["id"] for item in items}
    assert all(
        set(item) == {"id", "display_name", "is_active", "cities", "roles", "can_upload"}
        for item in items
    )
    by_id = {item["id"]: item for item in items}
    city_a = by_id[str(user_id("city_a"))]
    assert [city["code"] for city in city_a["cities"]] == ["JEDDAH", "RIYADH"]
    assert (city_a["is_active"], city_a["roles"]) == (True, ["city_reader"])
    assert by_id[str(user_id("inactive"))]["is_active"] is False
    assert str(SERVICE_FOLDER_SYNC) not in by_id
    assert "dev.invalid" not in response.text and "dev:" not in response.text


def test_a_user_is_switched_off_and_on_with_an_audit_row(client: TestClient, owner: Owner) -> None:
    path = f"/admin/users/{user_id('city_b')}"
    login(client, "city_b")
    assert client.get("/contracts").status_code == 200
    theirs = session_cookie(client)
    client.cookies.clear()
    login(client, "admin")
    mine = session_cookie(client)
    marker = owner.audit_marker()
    response = call(client, "PATCH", path, {"is_active": False})
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    # The open session of that user ends with the next request, and no new one starts.
    use_session(client, theirs)
    assert client.get("/contracts").status_code == 401
    client.cookies.clear()
    refused = client.post("/auth/dev-login", json={"username": "city_b"}, headers=HEAD)
    assert refused.status_code == 401
    use_session(client, mine)
    assert call(client, "PATCH", path, {"is_active": False}).status_code == 200
    assert call(client, "PATCH", path, {"is_active": True}).json()["is_active"] is True
    # Deactivation deleted the session: the old cookie stays invalid after reactivation.
    use_session(client, theirs)
    assert client.get("/contracts").status_code == 401
    (sessions,) = owner.run(
        ("app.sessions",),
        "SELECT count(*) AS n FROM app.sessions WHERE user_id = $1",
        user_id("city_b"),
    )
    assert sessions["n"] == 0
    client.cookies.clear()
    login(client, "city_b")
    rows = actions(owner, marker, "user.update")
    assert [
        (row["actor_user_id"], row["outcome"], row["target_id"], row["detail"]) for row in rows
    ] == [
        (
            user_id("admin"),
            "ok",
            str(user_id("city_b")),
            {"from_is_active": not active, "to_is_active": active},
        )
        for active in (False, True)
    ]


def test_the_cities_of_a_user_are_set_as_a_whole(client: TestClient, owner: Owner) -> None:
    login(client, "admin")
    marker = owner.audit_marker()
    path = f"/admin/users/{user_id('city_b')}"
    wanted = [str(city_id("RIYADH")), str(city_id("JEDDAH"))]
    response = call(client, "PATCH", path, {"city_ids": wanted})
    assert response.status_code == 200
    assert [city["code"] for city in response.json()["cities"]] == ["JEDDAH", "RIYADH"]
    rows = actions(owner, marker, "city.")
    assert sorted(
        (row["action"], row["outcome"], row["target_id"], row["detail"]["city_id"]) for row in rows
    ) == sorted(
        [
            ("city.revoke", "ok", str(user_id("city_b")), str(city_id("DAMMAM"))),
            ("city.grant", "ok", str(user_id("city_b")), str(city_id("RIYADH"))),
            ("city.grant", "ok", str(user_id("city_b")), str(city_id("JEDDAH"))),
        ]
    )
    # The same set again changes nothing.
    marker = owner.audit_marker()
    assert call(client, "PATCH", path, {"city_ids": wanted}).status_code == 200
    assert owner.audit_since(marker) == []
    assert call(client, "PATCH", path, {"city_ids": []}).json()["cities"] == []
    client.cookies.clear()
    login(client, "city_b")
    assert client.get("/contracts").json()["items"] == []


def test_user_changes_are_refused_cleanly(client: TestClient, owner: Owner) -> None:
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("TABUK")
    )
    login(client, "admin")
    target = f"/admin/users/{user_id('city_b')}"
    own = call(client, "PATCH", f"/admin/users/{user_id('admin')}", {"is_active": False})
    assert (own.status_code, error(own)) == (403, FORBIDDEN)
    missing = [
        call(client, "PATCH", f"/admin/users/{uuid4()}", {"is_active": False}),
        call(client, "PATCH", "/admin/users/city_b", {"is_active": False}),
        # A service principal is not a user of this screen.
        call(client, "PATCH", f"/admin/users/{SERVICE_FOLDER_SYNC}", {"is_active": False}),
        call(client, "PATCH", target, {"city_ids": [str(uuid4())]}),
        call(client, "PATCH", target, {"city_ids": [str(UNASSIGNED_CITY_ID)]}),
        # An inactive city is not granted anew.
        call(client, "PATCH", target, {"city_ids": [str(city_id("TABUK"))]}),
        # One bad city refuses the whole change.
        call(client, "PATCH", target, {"is_active": False, "city_ids": [str(uuid4())]}),
    ]
    assert [(response.status_code, error(response)) for response in missing] == [
        (404, NOT_FOUND)
    ] * len(missing)
    invalid: list[dict[str, Any]] = [
        {},
        {"is_active": None},
        {"is_active": "false"},
        {"is_active": False, "role": "administrator"},
        {"is_active": False, "roles": ["administrator"]},
        {"is_active": False, "permissions": ["contract:read_all"]},
        {"display_name": "Other"},
        {"city_ids": "RIYADH"},
        {"city_ids": [str(city_id("RIYADH"))] * 2},
    ]
    for body in invalid:
        assert call(client, "PATCH", target, body).status_code == 422, body
    listed = {item["id"]: item for item in client.get("/admin/users").json()["items"]}
    unchanged = listed[str(user_id("city_b"))]
    assert unchanged["is_active"] is True
    assert [city["code"] for city in unchanged["cities"]] == ["DAMMAM"]
    assert unchanged["roles"] == ["city_reader"]


def test_each_field_of_a_user_change_needs_its_own_permission(
    client: TestClient, owner: Owner
) -> None:
    only_permissions(owner, "reader", "user:manage_cities")
    login(client, "reader")
    target = f"/admin/users/{user_id('city_b')}"
    marker = owner.audit_marker()
    refused = call(
        client, "PATCH", target, {"is_active": False, "city_ids": [str(city_id("RIYADH"))]}
    )
    assert (refused.status_code, error(refused)) == (403, FORBIDDEN)
    assert [
        (row["action"], row["outcome"], row["reason_code"]) for row in owner.audit_since(marker)
    ] == [("user.update", "denied", "permission")]
    allowed = call(client, "PATCH", target, {"city_ids": [str(city_id("RIYADH"))]})
    assert [city["code"] for city in allowed.json()["cities"]] == ["RIYADH"]
    assert allowed.json()["is_active"] is True
    # The other half: user:manage alone switches a user off and cannot touch the cities.
    only_permissions(owner, "reader", "user:manage")
    assert call(client, "PATCH", target, {"city_ids": []}).status_code == 403
    assert call(client, "PATCH", target, {"is_active": False}).json()["is_active"] is False
    # Neither permission: the route itself refuses, and the city routes too.
    assert client.get("/admin/cities").status_code == 403
    assert client.get("/cities").status_code == 403
    only_permissions(owner, "reader", "contract:read")
    assert client.get("/admin/users").status_code == 403


def test_the_list_functions_give_nothing_without_the_permission(app_sql: Sql) -> None:
    for user in (user_id("city_a"), user_id("inactive"), None):
        assert app_sql.call(user, "SELECT count(*) FROM authz.list_users()") == 0
        assert app_sql.call(user, "SELECT count(*) FROM authz.list_cities()") == 0
    assert app_sql.call(user_id("admin"), "SELECT count(*) FROM authz.list_users()") >= 6
    assert app_sql.call(user_id("admin"), "SELECT count(*) FROM authz.list_cities()") == 11


def test_the_change_functions_refuse_a_caller_without_the_permission(
    app_sql: Sql, owner: Owner
) -> None:
    """Below the API: the functions do not rely on the route's check."""
    for user in (user_id("city_a"), user_id("reader")):
        assert (
            app_sql.call(
                user,
                "SELECT authz.confirm_contract($1, $2, 'SYN-9009')",
                PENDING,
                city_id("JEDDAH"),
            )
            == "denied:permission"
        )
        assert (
            app_sql.call(
                user,
                "SELECT authz.update_city($1, 'Other', NULL, NULL, NULL)",
                city_id("TAIF"),
            )
            == "denied:permission"
        )
        assert (
            app_sql.call(user, "SELECT authz.update_user($1, false, NULL)", user_id("city_b"))
            == "denied:permission"
        )
    assert (
        app_sql.call(
            None, "SELECT authz.confirm_contract($1, $2, 'SYN-9009')", PENDING, city_id("JEDDAH")
        )
        == "denied:no_actor"
    )
    assert app_sql.call(None, "SELECT authz.update_user($1, false, NULL)", user_id("city_b")) == (
        "denied:no_actor"
    )
    assert contract_row(owner, PENDING)["contract_number"] == "SYN-0009"


# ------------------------------------------------------------------ derived status (OPEN-24)
def statuses(client: TestClient) -> dict[str, tuple[str, Any]]:
    items = client.get("/contracts", params={"limit": 100}).json()["items"]
    return {item["contract_number"]: (item["status"], item["renewed_by"]) for item in items}


def test_the_status_is_derived_from_the_renewal_and_the_end_date(client: TestClient) -> None:
    login(client, "city_a")
    assert statuses(client) == {
        "SYN-0001": (
            "renewed",
            {
                "contract_id": str(contract_id("SYN-0002")),
                "contract_number": "SYN-0002",
                "starts_on": None,  # no person confirmed its terms
            },
        ),
        "SYN-0002": ("active", None),
        "SYN-0003": ("expired", None),
        "SYN-0004": ("expired", None),
        "SYN-0005": ("expired", None),
    }
    detail = client.get(f"/contracts/{contract_id('SYN-0001')}").json()
    assert (detail["status"], detail["renewed_by"]["contract_number"]) == ("renewed", "SYN-0002")
    assert client.get(f"/contracts/{contract_id('SYN-0002')}").json()["status"] == "active"


def test_the_renewing_contract_is_named_only_to_a_caller_who_can_read_it(
    client: TestClient, owner: Owner
) -> None:
    # A Dammam contract renews a Jeddah one.
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET renews_contract_id = $2 WHERE id = $1",
        contract_id("SYN-0006"),
        contract_id("SYN-0004"),
    )
    login(client, "city_a")
    assert statuses(client)["SYN-0004"] == ("renewed", None)
    detail = client.get(f"/contracts/{contract_id('SYN-0004')}")
    assert (detail.json()["status"], detail.json()["renewed_by"]) == ("renewed", None)
    for hidden in ("SYN-0006", str(contract_id("SYN-0006")), "DAMMAM"):
        assert hidden not in detail.text
    client.cookies.clear()
    login(client, "admin")
    assert statuses(client)["SYN-0004"] == (
        "renewed",
        {
            "contract_id": str(contract_id("SYN-0006")),
            "contract_number": "SYN-0006",
            "starts_on": None,
        },
    )


def test_the_renewing_contract_read_through_read_all_is_audited(
    client: TestClient, owner: Owner
) -> None:
    """The row of SYN-0001 names SYN-0002: for a read-all reader both are read."""
    login(client, "reader")
    marker = owner.audit_marker()
    assert client.get(f"/contracts/{contract_id('SYN-0001')}").status_code == 200
    assert [
        (row["action"], row["reason_code"], row["target_id"]) for row in owner.audit_since(marker)
    ] == [
        ("contract.read", "read_all", str(contract_id("SYN-0001"))),
        ("contract.read", "read_all", str(contract_id("SYN-0002"))),
    ]
    # A city user reads both through the city: no audit row.
    client.cookies.clear()
    login(client, "city_a")
    marker = owner.audit_marker()
    assert client.get(f"/contracts/{contract_id('SYN-0001')}").json()["renewed_by"] is not None
    assert owner.audit_since(marker) == []


def test_only_a_confirmed_live_contract_renews(client: TestClient, owner: Owner) -> None:
    login(client, "city_a")
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET number_confirmed_at = NULL WHERE id = $1",
        contract_id("SYN-0002"),
    )
    assert statuses(client)["SYN-0001"] == ("expired", None)
    # An archived renewing contract does not count either (SYN-0010 is archived).
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET renews_contract_id = $2 WHERE id = $1",
        contract_id("SYN-0010"),
        contract_id("SYN-0003"),
    )
    assert statuses(client)["SYN-0003"] == ("expired", None)


def test_is_renewed_answers_only_for_a_readable_contract(app_sql: Sql) -> None:
    renewed = contract_id("SYN-0001")
    assert app_sql.call(user_id("city_a"), "SELECT authz.is_renewed($1)", renewed) is True
    for user in (user_id("city_b"), user_id("nocity"), user_id("inactive"), None):
        assert app_sql.call(user, "SELECT authz.is_renewed($1)", renewed) is False
    assert app_sql.call(user_id("city_a"), "SELECT authz.is_renewed($1)", uuid4()) is False


# ------------------------------------------------------------------ versions
def test_the_versions_of_a_contract_for_the_administrator(client: TestClient, owner: Owner) -> None:
    add_version(owner, "SYN-0001", 2)
    add_version(owner, "SYN-0001", 3)
    owner.run(
        ("app.contract_documents",),
        "UPDATE app.contract_documents SET attention = 'permanent_error', attention_at = now() "
        "WHERE contract_id = $1 AND version = 2",
        contract_id("SYN-0001"),
    )
    login(client, "admin")
    response = client.get(f"/contracts/{contract_id('SYN-0001')}/versions")
    items = response.json()["items"]
    assert [(item["version"], item["state"], item["page_count"]) for item in items] == [
        (3, "pending", None),
        (2, "needs_attention", None),
        (1, "current", 3),
    ]
    assert set(items[0]) == {"version", "received_at", "page_count", "state"}
    assert "secret-path" not in response.text and "dev.invalid" not in response.text
    assert client.get(f"/contracts/{contract_id('SYN-0001')}").json()["newer_version_pending"]


def test_the_versions_read_only_through_read_all_are_audited(
    client: TestClient, owner: Owner
) -> None:
    """The administrator holds no city: SYN-0006 is read through contract:read_all."""
    login(client, "admin")
    marker = owner.audit_marker()
    assert client.get(f"/contracts/{contract_id('SYN-0006')}/versions").status_code == 200
    assert [
        (row["action"], row["reason_code"], row["target_id"], row["detail"]["operation"])
        for row in owner.audit_since(marker)
    ] == [
        ("contract.read", "read_all", str(contract_id("SYN-0006")), "get"),
        ("contract.read", "read_all", str(contract_id("SYN-0006")), "versions"),
    ]
    # A reader of the contract's city reads them without an audit row.
    owner.run(
        ("app.user_cities",),
        "INSERT INTO app.user_cities (user_id, city_id, granted_by) VALUES ($1, $2, $1)",
        user_id("admin"),
        city_id("DAMMAM"),
    )
    marker = owner.audit_marker()
    assert client.get(f"/contracts/{contract_id('SYN-0006')}/versions").status_code == 200
    assert owner.audit_since(marker) == []


def test_the_versions_of_a_contract_out_of_scope_are_one_404(
    client: TestClient, owner: Owner
) -> None:
    owner.drop_read_all("admin")
    login(client, "admin")
    assert client.get(f"/contracts/{PENDING}/versions").status_code == 200
    missing = [
        client.get(f"/contracts/{contract_id('SYN-0001')}/versions"),
        client.get(f"/contracts/{contract_id('SYN-0006')}/versions"),
        client.get(f"/contracts/{uuid4()}/versions"),
        client.get("/contracts/x/versions"),
    ]
    assert [(response.status_code, error(response)) for response in missing] == [
        (404, NOT_FOUND)
    ] * len(missing)
