"""P-16 PR-3 (item E, F-105): authz.link_renewal and the renews_contract_id field of the
confirmation. Seed: SYN-0002 renews SYN-0001; SYN-0009 waits for confirmation; SYN-0010 is
archived; the administrator holds contract:read_all and contract:assign_city."""

from typing import Any, Final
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
    user_id,
)
from fastapi.testclient import TestClient
from test_api_admin import only_permissions

from lease_rag.dev.data import UNASSIGNED_CITY_ID

LINK: Final = "SELECT authz.link_renewal($1, $2)"
PENDING: Final = contract_id("SYN-0009")
CONFIRM: Final = f"/admin/pending/{PENDING}/confirm"
HEAD: Final = {"Origin": ORIGIN}


def renews(owner: Owner, contract: UUID) -> UUID | None:
    rows = owner.run(
        ("app.contracts",), "SELECT renews_contract_id FROM app.contracts WHERE id = $1", contract
    )
    value: UUID | None = rows[0]["renews_contract_id"]
    return value


def link_audits(owner: Owner, marker: int) -> list[tuple[Any, ...]]:
    return [
        (row["outcome"], row["reason_code"], row["target_id"], row["detail"])
        for row in owner.audit_since(marker)
        if row["action"] == "contract.link_renewal"
    ]


def link(app_sql: Sql, user: str, new: str, old: str) -> str:
    result: str = app_sql.call(user_id(user), LINK, contract_id(new), contract_id(old))
    return result


# ------------------------------------------------------------------ the function
def test_a_link_is_written_and_audited(app_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert link(app_sql, "admin", "SYN-0004", "SYN-0003") == "ok"
    assert renews(owner, contract_id("SYN-0004")) == contract_id("SYN-0003")
    assert link_audits(owner, marker) == [
        (
            "ok",
            None,
            str(contract_id("SYN-0004")),
            {"renews_contract_id": str(contract_id("SYN-0003"))},
        )
    ]


@pytest.mark.parametrize(
    ("new", "old", "answer"),
    [
        ("SYN-0005", "SYN-0001", "rejected:already_renewed"),  # SYN-0002 renews SYN-0001
        ("SYN-0002", "SYN-0003", "rejected:already_links"),  # SYN-0002 renews one already
        ("SYN-0001", "SYN-0002", "rejected:cycle"),  # SYN-0002 -> SYN-0001 -> SYN-0002
        ("SYN-0004", "SYN-0010", "rejected:archived"),
        ("SYN-0010", "SYN-0004", "rejected:archived"),
        ("SYN-0004", "SYN-0009", "rejected:not_confirmed"),  # still waits for confirmation
        ("SYN-0004", "SYN-0004", "rejected:invalid_argument"),
    ],
)
def test_refusals_change_nothing_and_are_audited(
    app_sql: Sql, owner: Owner, new: str, old: str, answer: str
) -> None:
    before = renews(owner, contract_id(new))
    marker = owner.audit_marker()
    assert link(app_sql, "admin", new, old) == answer
    assert renews(owner, contract_id(new)) == before
    ((outcome, reason, _, detail),) = link_audits(owner, marker)
    assert (outcome, reason, detail) == ("rejected", answer.split(":")[1], None)


def test_a_longer_cycle_is_refused(app_sql: Sql) -> None:
    assert link(app_sql, "admin", "SYN-0003", "SYN-0002") == "ok"  # 3 -> 2 -> 1
    assert link(app_sql, "admin", "SYN-0001", "SYN-0003") == "rejected:cycle"


def test_without_the_permission_the_call_is_denied(app_sql: Sql, owner: Owner) -> None:
    for user in ("city_a", "reader", "nocity"):
        marker = owner.audit_marker()
        assert link(app_sql, user, "SYN-0004", "SYN-0003") == "denied:permission"
        assert [row[0] for row in link_audits(owner, marker)] == ["denied"]
    assert app_sql.call(None, LINK, contract_id("SYN-0004"), contract_id("SYN-0003")) == (
        "denied:no_actor"
    )
    assert renews(owner, contract_id("SYN-0004")) is None


def test_an_unreadable_or_missing_contract_is_one_answer(app_sql: Sql, owner: Owner) -> None:
    # city_a (Riyadh) may assign cities but cannot read Dammam's SYN-0006.
    only_permissions(owner, "city_a", "contract:read", "contract:assign_city")
    city_a = user_id("city_a")
    for new, old in (
        (contract_id("SYN-0003"), contract_id("SYN-0006")),
        (contract_id("SYN-0006"), contract_id("SYN-0003")),
        (contract_id("SYN-0003"), uuid4()),
    ):
        assert app_sql.call(city_a, LINK, new, old) == "rejected:not_found"
    assert app_sql.call(city_a, LINK, contract_id("SYN-0003"), contract_id("SYN-0001")) == (
        "rejected:already_renewed"
    )


# ------------------------------------------------------------------ the confirmation route
def confirm(client: TestClient, renews_id: object) -> Any:
    body = {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009"}
    return client.post(CONFIRM, json=body | {"renews_contract_id": str(renews_id)}, headers=HEAD)


def still_waiting(owner: Owner) -> bool:
    rows = owner.run(
        ("app.contracts",),
        "SELECT city_id, number_confirmed_at, renews_contract_id FROM app.contracts WHERE id = $1",
        PENDING,
    )
    row = rows[0]
    return (
        row["city_id"] == UNASSIGNED_CITY_ID
        and row["number_confirmed_at"] is None
        and row["renews_contract_id"] is None
    )


def test_a_confirmation_can_link_the_renewal_in_the_same_step(
    client: TestClient, owner: Owner
) -> None:
    login(client, "admin")
    marker = owner.audit_marker()
    assert confirm(client, contract_id("SYN-0005")).status_code == 204
    assert renews(owner, PENDING) == contract_id("SYN-0005")
    actions = [(row["action"], row["outcome"]) for row in owner.audit_since(marker)]
    assert ("contract.confirm", "ok") in actions
    assert ("contract.link_renewal", "ok") in actions


@pytest.mark.parametrize(
    ("old", "status"),
    [
        (contract_id("SYN-0001"), 409),  # renewed by SYN-0002 already
        (contract_id("SYN-0010"), 404),  # archived
        (uuid4(), 404),
    ],
)
def test_a_refused_link_confirms_nothing(
    client: TestClient, owner: Owner, old: UUID, status: int
) -> None:
    login(client, "admin")
    marker = owner.audit_marker()
    response = confirm(client, old)
    assert response.status_code == status
    # Neutral: the body names neither contract nor reason.
    assert set(error_without_request_id(response.json())["error"]) == {"code", "message"}
    assert still_waiting(owner)
    audits = [(row["action"], row["outcome"]) for row in owner.audit_since(marker)]
    assert ("contract.confirm", "ok") not in audits
    assert ("contract.link_renewal", "rejected") in audits


def test_a_target_the_caller_cannot_read_is_404(client: TestClient, owner: Owner) -> None:
    # The first confirmation also needs contract:confirm_terms (0033, OPEN-26 decision 6).
    only_permissions(
        owner, "city_a", "contract:read", "contract:assign_city", "contract:confirm_terms"
    )
    login(client, "city_a")
    assert confirm(client, contract_id("SYN-0006")).status_code == 404  # Dammam
    assert still_waiting(owner)


def test_a_malformed_target_is_the_same_404_as_a_missing_one(
    client: TestClient, owner: Owner
) -> None:
    """Missing, forbidden and malformed give one 404 with one body (review of #26)."""
    login(client, "admin")
    malformed = confirm(client, "SYN-0005")
    missing = confirm(client, uuid4())
    assert malformed.status_code == missing.status_code == 404
    assert error_without_request_id(malformed.json()) == error_without_request_id(missing.json())
    assert "details" not in malformed.json()["error"]
    assert still_waiting(owner)


def test_other_field_errors_and_extra_fields_stay_422(client: TestClient, owner: Owner) -> None:
    login(client, "admin")
    bad_city = {"city_id": "x", "contract_number": "SYN-9009", "renews_contract_id": "x"}
    extra = {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009", "role": "x"}
    as_number = {
        "city_id": str(city_id("JEDDAH")),
        "contract_number": "SYN-9009",
        "renews_contract_id": 5,
    }
    for body in (bad_city, extra, as_number):
        assert client.post(CONFIRM, json=body, headers=HEAD).status_code == 422
    assert still_waiting(owner)
