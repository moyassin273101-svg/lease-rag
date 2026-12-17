"""T21, T26, T27: a contract's city changes only through the ``authz`` functions."""

from uuid import uuid4

import asyncpg
import pytest
from dbsupport import Owner, Sql, city_id, contract_id, user_id

from lease_rag.dev.data import UNASSIGNED_CITY_ID

ADMIN = user_id("admin")
RIYADH, JEDDAH, DAMMAM = city_id("RIYADH"), city_id("JEDDAH"), city_id("DAMMAM")
SYN1, SYN6, SYN9 = contract_id("SYN-0001"), contract_id("SYN-0006"), contract_id("SYN-0009")
MOVE = "SELECT authz.move_contract($1, $2)"
ASSIGN = "SELECT authz.assign_contract_city($1, $2)"


def visible(sql: Sql, username: str) -> list[str]:
    with sql.transaction(user_id(username)):
        rows = sql.fetch("SELECT contract_number FROM app.contracts ORDER BY contract_number")
        return [row["contract_number"] for row in rows]


def derived_cities(owner: Owner, contract: object) -> set[object]:
    rows = owner.run(
        ("app.contracts", "app.contract_pages", "app.city_suggestions"),
        "SELECT city_id FROM app.contracts WHERE id = $1 "
        "UNION ALL SELECT city_id FROM app.contract_pages WHERE contract_id = $1 "
        "UNION ALL SELECT city_id FROM app.city_suggestions WHERE contract_id = $1",
        contract,
    )
    return {row["city_id"] for row in rows}


def test_t21_move_changes_visibility_on_the_next_query(app_sql: Sql, owner: Owner) -> None:
    assert "SYN-0006" in visible(app_sql, "city_b")
    assert "SYN-0006" not in visible(app_sql, "city_a")
    marker = owner.audit_marker()

    assert app_sql.call(ADMIN, MOVE, SYN6, RIYADH) == "ok"

    assert "SYN-0006" in visible(app_sql, "city_a")
    assert visible(app_sql, "city_b") == ["SYN-0007"]
    # Derived rows followed, under FORCE, in the same transaction.
    assert derived_cities(owner, SYN6) == {RIYADH}
    with app_sql.transaction(user_id("city_a")):
        assert (
            app_sql.fetchval("SELECT count(*) FROM app.contract_pages WHERE contract_id = $1", SYN6)
            == 3
        )
    with app_sql.transaction(user_id("city_b")):
        assert (
            app_sql.fetchval("SELECT count(*) FROM app.contract_pages WHERE contract_id = $1", SYN6)
            == 0
        )

    assert owner.audit_since(marker) == [
        {
            "actor_user_id": ADMIN,
            "action": "contract.move",
            "outcome": "ok",
            "reason_code": None,
            "target_type": "contract",
            "target_id": str(SYN6),
            "detail": {"from_city_id": str(DAMMAM), "to_city_id": str(RIYADH)},
        }
    ]


def test_t21_move_inside_one_transaction_is_seen_by_the_next_statement(app_sql: Sql) -> None:
    with app_sql.transaction(ADMIN):
        assert app_sql.fetchval(MOVE, SYN6, JEDDAH) == "ok"
        app_sql.act_as(user_id("city_a"))
        assert app_sql.fetchval("SELECT count(*) FROM app.contracts WHERE id = $1", SYN6) == 1
        app_sql.act_as(user_id("city_b"))
        assert app_sql.fetchval("SELECT count(*) FROM app.contracts WHERE id = $1", SYN6) == 0


@pytest.mark.parametrize(
    ("username", "contract", "target", "result", "outcome", "reason"),
    [
        ("city_a", SYN1, DAMMAM, "denied:permission", "denied", "permission"),
        ("reader", SYN1, DAMMAM, "denied:permission", "denied", "permission"),
        ("admin", uuid4(), DAMMAM, "rejected:invalid_contract", "rejected", "invalid_contract"),
        ("admin", SYN9, DAMMAM, "rejected:invalid_contract", "rejected", "invalid_contract"),
        ("admin", SYN6, UNASSIGNED_CITY_ID, "rejected:invalid_city", "rejected", "invalid_city"),
        ("admin", SYN6, uuid4(), "rejected:invalid_city", "rejected", "invalid_city"),
        ("admin", SYN6, DAMMAM, "rejected:no_change", "rejected", "no_change"),
        ("admin", None, DAMMAM, "rejected:invalid_argument", "rejected", "invalid_argument"),
        ("admin", SYN6, None, "rejected:invalid_argument", "rejected", "invalid_argument"),
    ],
)
def test_t21_move_refusals_change_nothing_and_are_audited(
    app_sql: Sql,
    owner: Owner,
    username: str,
    contract: object,
    target: object,
    result: str,
    outcome: str,
    reason: str,
) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(user_id(username), MOVE, contract, target) == result
    assert derived_cities(owner, SYN6) == {DAMMAM}
    assert derived_cities(owner, SYN9) == {UNASSIGNED_CITY_ID}
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert (rows[0]["action"], rows[0]["outcome"], rows[0]["reason_code"]) == (
        "contract.move",
        outcome,
        reason,
    )
    assert rows[0]["actor_user_id"] == user_id(username)


def test_t21_without_a_user_context_the_functions_refuse(app_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(None, MOVE, SYN6, RIYADH) == "denied:no_actor"
    assert app_sql.call(None, ASSIGN, SYN9, RIYADH) == "denied:no_actor"
    assert derived_cities(owner, SYN6) == {DAMMAM}
    assert [
        (row["actor_user_id"], row["outcome"], row["reason_code"])
        for row in owner.audit_since(marker)
    ] == [
        (None, "denied", "no_actor"),
        (None, "denied", "no_actor"),
    ]


def test_an_inactive_user_is_no_actor_whatever_roles_remain(app_sql: Sql, owner: Owner) -> None:
    owner.run(
        ("app.users",), "UPDATE app.users SET is_active = false WHERE id = $1 RETURNING id", ADMIN
    )
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, MOVE, SYN6, RIYADH) == "denied:no_actor"
    assert (
        app_sql.call(ADMIN, "SELECT authz.grant_city($1, $2)", user_id("nocity"), RIYADH)
        == "denied:no_actor"
    )
    assert derived_cities(owner, SYN6) == {DAMMAM}
    assert [(row["outcome"], row["reason_code"]) for row in owner.audit_since(marker)] == [
        ("denied", "no_actor"),
        ("denied", "no_actor"),
    ]


def test_t21_direct_update_of_the_city_fails(app_sql: Sql, owner: Owner) -> None:
    for statement in (
        "UPDATE app.contracts SET city_id = $2 WHERE id = $1",
        "UPDATE app.contract_pages SET city_id = $2 WHERE contract_id = $1",
        "UPDATE app.city_suggestions SET city_id = $2 WHERE contract_id = $1",
    ):
        error = app_sql.error(ADMIN, statement, SYN6, RIYADH)
        assert isinstance(error, asyncpg.InsufficientPrivilegeError), statement
    assert derived_cities(owner, SYN6) == {DAMMAM}


def test_t21_granting_and_revoking_a_city_changes_visibility(app_sql: Sql) -> None:
    nocity = user_id("nocity")
    assert visible(app_sql, "nocity") == []
    assert app_sql.call(ADMIN, "SELECT authz.grant_city($1, $2)", nocity, DAMMAM) == "ok"
    assert visible(app_sql, "nocity") == ["SYN-0006", "SYN-0007"]
    assert app_sql.call(ADMIN, "SELECT authz.revoke_city($1, $2)", nocity, DAMMAM) == "ok"
    assert visible(app_sql, "nocity") == []


def test_t26_a_suggestion_changes_nothing(app_sql: Sql, owner: Owner) -> None:
    rows = owner.run(
        ("app.city_suggestions",),
        "SELECT suggested_city_id, city_id FROM app.city_suggestions WHERE contract_id = $1",
        SYN9,
    )
    assert [(row["suggested_city_id"], row["city_id"]) for row in rows] == [
        (JEDDAH, UNASSIGNED_CITY_ID)
    ]
    assert derived_cities(owner, SYN9) == {UNASSIGNED_CITY_ID}
    assert "SYN-0009" not in visible(app_sql, "city_a")


def _confirm_number(owner: Owner, contract: object) -> None:
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET number_confirmed_at = now() WHERE id = $1 RETURNING id",
        contract,
    )


def test_a_contract_without_a_confirmed_number_is_not_assigned_a_city_alone(
    app_sql: Sql, owner: Owner
) -> None:
    """It stays in the confirmation queue until authz.confirm_contract sets city and number
    together (review of #21)."""
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, ASSIGN, SYN9, JEDDAH) == "rejected:number_not_confirmed"
    assert derived_cities(owner, SYN9) == {UNASSIGNED_CITY_ID}
    (row,) = owner.audit_since(marker)
    assert (row["action"], row["reason_code"]) == ("contract.assign_city", "number_not_confirmed")


@pytest.mark.parametrize(("target", "verdict"), [(JEDDAH, "confirmed"), (RIYADH, "corrected")])
def test_t26_assignment_by_a_permitted_user(
    app_sql: Sql, owner: Owner, target: object, verdict: str
) -> None:
    owner.drop_read_all("admin")  # so that only the assignment-queue branch shows SYN-0009
    _confirm_number(owner, SYN9)  # only a contract with a confirmed number is assigned here
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, ASSIGN, SYN9, target) == "ok"

    assert "SYN-0009" in visible(app_sql, "city_a")
    assert "SYN-0009" not in visible(app_sql, "admin")  # no longer in the unassigned queue
    assert derived_cities(owner, SYN9) == {target}  # contract, 2 pages, and the suggestion row
    assert owner.audit_since(marker) == [
        {
            "actor_user_id": ADMIN,
            "action": "contract.assign_city",
            "outcome": "ok",
            "reason_code": None,
            "target_type": "contract",
            "target_id": str(SYN9),
            "detail": {
                "from_city_id": str(UNASSIGNED_CITY_ID),
                "to_city_id": str(target),
                "suggestion": verdict,
            },
        }
    ]
    # Assigned once: a second assignment is a move, not an assignment.
    assert app_sql.call(ADMIN, ASSIGN, SYN9, DAMMAM) == "rejected:not_unassigned"
    assert derived_cities(owner, SYN9) == {target}


@pytest.mark.parametrize(
    ("username", "contract", "target", "result"),
    [
        ("city_a", SYN9, JEDDAH, "denied:permission"),
        ("reader", SYN9, JEDDAH, "denied:permission"),
        ("admin", SYN1, JEDDAH, "rejected:not_unassigned"),
        ("admin", uuid4(), JEDDAH, "rejected:not_unassigned"),
        ("admin", SYN9, UNASSIGNED_CITY_ID, "rejected:invalid_city"),
        ("admin", SYN9, uuid4(), "rejected:invalid_city"),
        ("admin", None, JEDDAH, "rejected:invalid_argument"),
    ],
)
def test_t26_assignment_refusals(
    app_sql: Sql, owner: Owner, username: str, contract: object, target: object, result: str
) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(user_id(username), ASSIGN, contract, target) == result
    assert derived_cities(owner, SYN9) == {UNASSIGNED_CITY_ID}
    assert derived_cities(owner, SYN1) == {RIYADH}
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert f"{rows[0]['outcome']}:{rows[0]['reason_code']}" == result


@pytest.mark.parametrize(
    "role", ["lease_app", "lease_app_rw", "lease_authz_definer", "lease_maint_definer"]
)
@pytest.mark.parametrize("privilege", ["INSERT", "UPDATE", "DELETE"])
def test_t27_nothing_can_write_a_suggestion_or_apply_one(
    app_sql: Sql, role: str, privilege: str
) -> None:
    """Partial (see the plan): no role of the running system can create or change a suggestion,
    and the only function that reads one is the manual assignment. Automatic assignment has no
    code path; the setting that would enable it is refused (tests/unit/test_config.py)."""
    assert not app_sql.fetchval(
        "SELECT pg_catalog.has_table_privilege($1, 'app.city_suggestions', $2)", role, privilege
    )


# ------------------------------------------------------------------ inactive cities (F-104)
def _switch_off(owner: Owner, city: object) -> None:
    owner.run(("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city)


def test_f104_an_inactive_city_takes_no_new_contract_and_no_new_grant(
    app_sql: Sql, owner: Owner
) -> None:
    _switch_off(owner, JEDDAH)
    marker = owner.audit_marker()
    grant = "SELECT authz.grant_city($1, $2)"
    assert app_sql.call(ADMIN, ASSIGN, SYN9, JEDDAH) == "rejected:invalid_city"
    assert app_sql.call(ADMIN, MOVE, SYN6, JEDDAH) == "rejected:invalid_city"
    assert app_sql.call(ADMIN, grant, user_id("nocity"), JEDDAH) == "rejected:invalid_city"
    assert derived_cities(owner, SYN9) == {UNASSIGNED_CITY_ID}
    assert derived_cities(owner, SYN6) == {DAMMAM}
    assert visible(app_sql, "nocity") == []
    assert [
        (row["action"], row["outcome"], row["reason_code"]) for row in owner.audit_since(marker)
    ] == [
        ("contract.assign_city", "rejected", "invalid_city"),
        ("contract.move", "rejected", "invalid_city"),
        ("city.grant", "rejected", "invalid_city"),
    ]


def test_f104_contracts_of_an_inactive_city_stay_readable_and_can_be_moved(
    app_sql: Sql, owner: Owner
) -> None:
    before = visible(app_sql, "city_b")
    assert "SYN-0006" in before
    _switch_off(owner, DAMMAM)
    # The users who hold the city read its contracts as before.
    assert visible(app_sql, "city_b") == before
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, MOVE, SYN6, RIYADH) == "ok"
    assert derived_cities(owner, SYN6) == {RIYADH}
    assert "SYN-0006" in visible(app_sql, "city_a")
    (row,) = owner.audit_since(marker)
    assert (row["action"], row["outcome"]) == ("contract.move", "ok")
    assert row["detail"] == {"from_city_id": str(DAMMAM), "to_city_id": str(RIYADH)}
    # A grant that exists can still be taken away.
    assert (
        app_sql.call(ADMIN, "SELECT authz.revoke_city($1, $2)", user_id("city_b"), DAMMAM) == "ok"
    )
