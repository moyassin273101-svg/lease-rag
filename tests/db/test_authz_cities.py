"""T24, T34, T35, the city list (OPEN-20), and the role guards."""

from uuid import UUID, uuid4

import asyncpg
import pytest
from dbsupport import Owner, Sql, city_id, contract_id, role_id, user_id

from lease_rag.dev.data import UNASSIGNED_CITY_ID
from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC

ADMIN, NOCITY, CITY_A = user_id("admin"), user_id("nocity"), user_id("city_a")
RIYADH, JEDDAH = city_id("RIYADH"), city_id("JEDDAH")
GRANT = "SELECT authz.grant_city($1, $2)"
REVOKE = "SELECT authz.revoke_city($1, $2)"
# Arabic "Najran" and a spelling of "Riyadh" without the article, as code points.
NAJRAN_AR = "نجران"
RIYADH_VARIANT = "رياض"


def cities_of(owner: Owner, user: object) -> set[object]:
    rows = owner.run(
        ("app.user_cities",), "SELECT city_id FROM app.user_cities WHERE user_id = $1", user
    )
    return {row["city_id"] for row in rows}


def last_audit(owner: Owner, marker: int) -> tuple[object, ...]:
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    row = rows[0]
    return (row["actor_user_id"], row["action"], row["outcome"], row["reason_code"])


def test_t34_city_grant_and_revoke_through_the_functions(app_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, GRANT, NOCITY, RIYADH) == "ok"
    assert cities_of(owner, NOCITY) == {RIYADH}
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert rows[0]["target_id"] == str(NOCITY)
    assert rows[0]["detail"] == {"city_id": str(RIYADH)}
    granted_by = owner.run(
        ("app.user_cities",), "SELECT granted_by FROM app.user_cities WHERE user_id = $1", NOCITY
    )
    assert granted_by[0]["granted_by"] == ADMIN

    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, REVOKE, NOCITY, RIYADH) == "ok"
    assert cities_of(owner, NOCITY) == set()
    assert last_audit(owner, marker) == (ADMIN, "city.revoke", "ok", None)


@pytest.mark.parametrize(
    ("actor", "statement", "target", "city", "result"),
    [
        ("city_a", GRANT, NOCITY, RIYADH, "denied:permission"),
        ("reader", GRANT, NOCITY, RIYADH, "denied:permission"),
        ("nocity", GRANT, NOCITY, RIYADH, "denied:permission"),
        ("city_a", REVOKE, user_id("city_b"), city_id("DAMMAM"), "denied:permission"),
        ("admin", GRANT, ADMIN, RIYADH, "rejected:self"),
        ("admin", REVOKE, ADMIN, RIYADH, "rejected:self"),
        ("admin", GRANT, uuid4(), RIYADH, "rejected:unknown_user"),
        # The service principal reaches contracts through jobs only, never through cities.
        ("admin", GRANT, SERVICE_FOLDER_SYNC, RIYADH, "rejected:unknown_user"),
        ("admin", REVOKE, SERVICE_FOLDER_SYNC, RIYADH, "rejected:unknown_user"),
        ("admin", GRANT, NOCITY, uuid4(), "rejected:invalid_city"),
        ("admin", GRANT, CITY_A, RIYADH, "rejected:no_change"),
        ("admin", REVOKE, NOCITY, RIYADH, "rejected:no_change"),
        ("admin", GRANT, None, RIYADH, "rejected:invalid_argument"),
        ("admin", REVOKE, NOCITY, None, "rejected:invalid_argument"),
    ],
)
def test_t34_refusals_change_nothing_and_are_audited(
    app_sql: Sql,
    owner: Owner,
    actor: str,
    statement: str,
    target: object,
    city: object,
    result: str,
) -> None:
    before = (cities_of(owner, NOCITY), cities_of(owner, CITY_A), cities_of(owner, ADMIN))
    marker = owner.audit_marker()
    assert app_sql.call(user_id(actor), statement, target, city) == result
    assert (cities_of(owner, NOCITY), cities_of(owner, CITY_A), cities_of(owner, ADMIN)) == before
    row = owner.audit_since(marker)
    assert len(row) == 1
    assert f"{row[0]['outcome']}:{row[0]['reason_code']}" == result


def test_t34_direct_writes_to_user_cities_fail(app_sql: Sql) -> None:
    for statement in (
        "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2)",
        "DELETE FROM app.user_cities WHERE user_id = $1 AND city_id = $2",
        "UPDATE app.user_cities SET city_id = $2 WHERE user_id = $1",
    ):
        for actor in (ADMIN, CITY_A):
            error = app_sql.error(actor, statement, CITY_A, city_id("DAMMAM"))
            assert isinstance(error, asyncpg.InsufficientPrivilegeError), statement


def test_t24_revoking_one_of_two_cities_removes_exactly_that_city(app_sql: Sql) -> None:
    assert app_sql.call(ADMIN, REVOKE, CITY_A, JEDDAH) == "ok"
    with app_sql.transaction(CITY_A):
        rows = app_sql.fetch("SELECT contract_number FROM app.contracts ORDER BY contract_number")
    assert [row["contract_number"] for row in rows] == ["SYN-0001", "SYN-0002", "SYN-0003"]


def test_t35_the_reserved_city_cannot_be_granted(app_sql: Sql, owner: Owner) -> None:
    assert app_sql.call(ADMIN, GRANT, NOCITY, UNASSIGNED_CITY_ID) == "rejected:invalid_city"
    assert app_sql.call(ADMIN, REVOKE, NOCITY, UNASSIGNED_CITY_ID) == "rejected:invalid_city"
    assert cities_of(owner, NOCITY) == set()
    # Not even by the table owner: the table itself refuses the row.
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(
            ("app.user_cities",),
            "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2) RETURNING user_id",
            NOCITY,
            UNASSIGNED_CITY_ID,
        )


def test_t35_the_reserved_city_is_unique_and_immutable(app_sql: Sql, owner: Owner) -> None:
    assert app_sql.call(
        ADMIN, "SELECT authz.add_city_variant($1, 'unassigned')", UNASSIGNED_CITY_ID
    ) == ("rejected:invalid_city")
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(
            ("app.cities",),
            "INSERT INTO app.cities (code, name, name_ar, is_system) "
            "VALUES ('SECOND', 'Second', 'Second', true) RETURNING id",
        )
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(
            ("app.city_variants",),
            "INSERT INTO app.city_variants (city_id, variant, "
            "normalized) VALUES ($1, 'u', 'u') RETURNING id",
            UNASSIGNED_CITY_ID,
        )
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(
            ("app.city_suggestions",),
            "UPDATE app.city_suggestions SET suggested_city_id = $1 RETURNING id",
            UNASSIGNED_CITY_ID,
        )


def test_open20_administrator_adds_a_city_and_a_variant(app_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, "SELECT authz.add_city('NAJRAN', ' Najran ', $1)", NAJRAN_AR) == "ok"
    rows = owner.run(
        ("app.cities",), "SELECT id, name, name_ar, is_system FROM app.cities WHERE code = 'NAJRAN'"
    )
    assert [(row["name"], row["name_ar"], row["is_system"]) for row in rows] == [
        ("Najran", NAJRAN_AR, False)
    ]
    new_city = rows[0]["id"]
    audit = owner.audit_since(marker)
    assert [
        (row["actor_user_id"], row["action"], row["outcome"], row["target_id"]) for row in audit
    ] == [(ADMIN, "city.add", "ok", str(new_city))]
    # The new city behaves like every other city.
    assert app_sql.call(ADMIN, GRANT, NOCITY, new_city) == "ok"
    city_contract = contract_id("SYN-0007")
    assert (
        app_sql.call(ADMIN, "SELECT authz.move_contract($1, $2)", city_contract, new_city) == "ok"
    )
    with app_sql.transaction(NOCITY):
        assert (
            app_sql.fetchval("SELECT count(*) FROM app.contracts WHERE id = $1", city_contract) == 1
        )

    marker = owner.audit_marker()
    assert (
        app_sql.call(ADMIN, "SELECT authz.add_city_variant($1, $2)", RIYADH, RIYADH_VARIANT) == "ok"
    )
    assert last_audit(owner, marker) == (ADMIN, "city.add_variant", "ok", None)
    # The same spelling again, with other spacing and a diacritic, is the same variant.
    again = f"  {RIYADH_VARIANT[:2]}َ{RIYADH_VARIANT[2:]} "
    assert (
        app_sql.call(ADMIN, "SELECT authz.add_city_variant($1, $2)", JEDDAH, again)
        == "rejected:duplicate"
    )
    variants = owner.run(
        ("app.city_variants",), "SELECT city_id, variant, normalized FROM app.city_variants"
    )
    assert [(row["city_id"], row["variant"], row["normalized"]) for row in variants] == [
        (RIYADH, RIYADH_VARIANT, RIYADH_VARIANT)
    ]


@pytest.mark.parametrize(
    ("actor", "statement", "arguments", "result"),
    [
        (
            "city_a",
            "SELECT authz.add_city($1, $2, $3)",
            ("NAJRAN", "Najran", NAJRAN_AR),
            "denied:permission",
        ),
        (
            "reader",
            "SELECT authz.add_city($1, $2, $3)",
            ("NAJRAN", "Najran", NAJRAN_AR),
            "denied:permission",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("RIYADH", "Other", NAJRAN_AR),
            "rejected:duplicate",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("NAJRAN", "Riyadh", NAJRAN_AR),
            "rejected:duplicate",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("UNASSIGNED", "Other", NAJRAN_AR),
            "rejected:duplicate",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("najran", "Najran", NAJRAN_AR),
            "rejected:invalid_argument",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("NAJRAN", "  ", NAJRAN_AR),
            "rejected:invalid_argument",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("NAJRAN", "Najran", None),
            "rejected:invalid_argument",
        ),
        (
            "admin",
            "SELECT authz.add_city($1, $2, $3)",
            ("X'; DROP TABLE app.cities; --", "N", "N"),
            "rejected:invalid_argument",
        ),
        ("city_a", "SELECT authz.add_city_variant($1, $2)", (RIYADH, "riyad"), "denied:permission"),
        (
            "admin",
            "SELECT authz.add_city_variant($1, $2)",
            (uuid4(), "riyad"),
            "rejected:invalid_city",
        ),
        (
            "admin",
            "SELECT authz.add_city_variant($1, $2)",
            (RIYADH, "   "),
            "rejected:invalid_argument",
        ),
        (
            "admin",
            "SELECT authz.add_city_variant($1, $2)",
            (RIYADH, "x" * 101),
            "rejected:invalid_argument",
        ),
        (
            "admin",
            "SELECT authz.add_city_variant($1, $2)",
            (None, "riyad"),
            "rejected:invalid_argument",
        ),
    ],
)
def test_open20_city_list_refusals(
    app_sql: Sql,
    owner: Owner,
    actor: str,
    statement: str,
    arguments: tuple[object, ...],
    result: str,
) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(user_id(actor), statement, *arguments) == result
    assert owner.run(("app.cities",), "SELECT count(*) AS n FROM app.cities")[0]["n"] == 11
    assert (
        owner.run(("app.city_variants",), "SELECT count(*) AS n FROM app.city_variants")[0]["n"]
        == 0
    )
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert f"{rows[0]['outcome']}:{rows[0]['reason_code']}" == result


GRANT_ROLE = "SELECT authz.grant_role($1, $2)"
REVOKE_ROLE = "SELECT authz.revoke_role($1, $2)"


def roles_of(owner: Owner, user: object) -> set[object]:
    rows = owner.run(
        ("app.user_roles",), "SELECT role_id FROM app.user_roles WHERE user_id = $1", user
    )
    return {row["role_id"] for row in rows}


def test_role_grant_and_revoke(app_sql: Sql, owner: Owner) -> None:
    reader, city_reader = user_id("reader"), role_id("city_reader")
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, GRANT_ROLE, reader, city_reader) == "ok"
    assert roles_of(owner, reader) == {role_id("reader_all"), city_reader}
    assert last_audit(owner, marker) == (ADMIN, "role.grant", "ok", None)
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, REVOKE_ROLE, reader, city_reader) == "ok"
    assert roles_of(owner, reader) == {role_id("reader_all")}
    assert last_audit(owner, marker) == (ADMIN, "role.revoke", "ok", None)


MANAGER_ONLY = UUID("00000000-0000-0000-00ff-000000000001")


def test_a_role_with_more_than_the_actor_holds_is_refused(app_sql: Sql, owner: Owner) -> None:
    """exceeds_actor: a user manager without the contract permissions cannot grant them."""
    tables = ("app.roles", "app.role_permissions", "app.user_roles", "app.permissions")
    owner.run(
        tables,
        "INSERT INTO app.roles (id, name, description, is_system) "
        "VALUES ($1, 'test_manager', 'Test only', false)",
        MANAGER_ONLY,
    )
    owner.run(
        tables,
        "INSERT INTO app.role_permissions (role_id, permission_id) "
        "SELECT $1, p.id FROM app.permissions p WHERE p.code = 'user:manage'",
        MANAGER_ONLY,
    )
    owner.run(
        tables,
        "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2)",
        user_id("city_b"),
        MANAGER_ONLY,
    )
    marker = owner.audit_marker()
    assert (
        app_sql.call(user_id("city_b"), GRANT_ROLE, NOCITY, role_id("administrator"))
        == "rejected:exceeds_actor"
    )
    assert roles_of(owner, NOCITY) == {role_id("city_reader")}
    assert last_audit(owner, marker) == (
        user_id("city_b"),
        "role.grant",
        "rejected",
        "exceeds_actor",
    )


@pytest.mark.parametrize(
    ("actor", "statement", "target", "role", "result"),
    [
        ("city_a", GRANT_ROLE, NOCITY, role_id("reader_all"), "denied:permission"),
        ("reader", GRANT_ROLE, user_id("reader"), role_id("administrator"), "denied:permission"),
        ("nocity", REVOKE_ROLE, ADMIN, role_id("administrator"), "denied:permission"),
        ("admin", GRANT_ROLE, ADMIN, role_id("reader_all"), "rejected:self"),
        ("admin", REVOKE_ROLE, ADMIN, role_id("administrator"), "rejected:self"),
        # T49 / OPEN-16: contract:read_all and contract:ingest are reserved for the bootstrap
        # path and the migration, even for an administrator who holds read_all.
        ("admin", GRANT_ROLE, NOCITY, role_id("reader_all"), "rejected:reserved_role"),
        ("admin", REVOKE_ROLE, user_id("reader"), role_id("reader_all"), "rejected:reserved_role"),
        ("admin", GRANT_ROLE, NOCITY, role_id("ingestion_service"), "rejected:reserved_role"),
        # A service principal is not a user an administrator can manage.
        ("admin", GRANT_ROLE, SERVICE_FOLDER_SYNC, role_id("city_reader"), "rejected:unknown_user"),
        (
            "admin",
            REVOKE_ROLE,
            SERVICE_FOLDER_SYNC,
            role_id("ingestion_service"),
            "rejected:unknown_user",
        ),
        ("admin", GRANT_ROLE, uuid4(), role_id("city_reader"), "rejected:unknown_user"),
        ("admin", GRANT_ROLE, NOCITY, uuid4(), "rejected:unknown_role"),
        ("admin", GRANT_ROLE, NOCITY, role_id("city_reader"), "rejected:no_change"),
        ("admin", REVOKE_ROLE, NOCITY, role_id("administrator"), "rejected:no_change"),
        ("admin", GRANT_ROLE, None, role_id("city_reader"), "rejected:invalid_argument"),
    ],
)
def test_role_guards(
    app_sql: Sql,
    owner: Owner,
    actor: str,
    statement: str,
    target: object,
    role: object,
    result: str,
) -> None:
    before = (roles_of(owner, NOCITY), roles_of(owner, ADMIN), roles_of(owner, user_id("reader")))
    marker = owner.audit_marker()
    assert app_sql.call(user_id(actor), statement, target, role) == result
    assert (
        roles_of(owner, NOCITY),
        roles_of(owner, ADMIN),
        roles_of(owner, user_id("reader")),
    ) == before
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert f"{rows[0]['outcome']}:{rows[0]['reason_code']}" == result
