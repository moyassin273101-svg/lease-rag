"""T47 and T29 (part): no DELETE path exists for contract data (plan section 7.4).

Archiving replaces deletion (OPEN-5). The DELETE privileges that exist are on authorization and
system tables only, for revocation, logout and the purge, and this test pins exactly that list.
The owner role holds every privilege as the owner, but under FORCE without an owner policy it
reaches no row, and the reserved-city trigger holds even for it.
"""

from collections.abc import Callable
from typing import Final

import asyncpg
import pytest
from dbsupport import Owner, Sql, city_id, contract_id

from lease_rag.dev.data import UNASSIGNED_CITY_ID

CONTRACT_TABLES: Final = (
    "app.contracts",
    "app.contract_documents",
    "app.contract_pages",
    "app.city_suggestions",
    "app.ingestion_jobs",
    "app.extraction_runs",
    "app.contract_fields",
    "app.contract_chunks",
)
# (table, role) pairs that may delete, and why (plan section 7.4).
APPROVED_DELETE: Final = {
    ("app.user_roles", "lease_authz_definer"),  # authz.revoke_role
    ("app.user_roles", "lease_bootstrap_definer"),  # authz.bootstrap_revoke_read_all
    ("app.user_cities", "lease_authz_definer"),  # authz.revoke_city
    ("app.sessions", "lease_authz_definer"),  # authz.end_session (logout)
    ("app.sessions", "lease_maint_definer"),  # maint.purge_expired
    ("app.auth_failures", "lease_maint_definer"),
    ("app.rate_limit_state", "lease_maint_definer"),
}


def test_t47_exactly_the_approved_delete_privileges_exist(app_sql: Sql) -> None:
    rows = app_sql.fetch(
        "SELECT n.nspname || '.' || c.relname AS tbl, r.rolname, "
        "  pg_catalog.has_table_privilege(r.oid, c.oid, 'DELETE') AS can_delete, "
        "  pg_catalog.has_table_privilege(r.oid, c.oid, 'TRUNCATE') AS can_truncate "
        "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "CROSS JOIN pg_catalog.pg_roles r "
        "WHERE c.relkind IN ('r', 'p') AND n.nspname IN ('app', 'migrate') "
        "  AND r.rolname LIKE 'lease\\_%' AND r.rolname <> 'lease_db_owner' "
        "  AND NOT pg_catalog.pg_has_role(r.oid, 'lease_db_owner', 'USAGE')"
    )
    deleting = {(row["tbl"], row["rolname"]) for row in rows if row["can_delete"]}
    # Login roles included: only the NOLOGIN definer roles hold DELETE, and no login role is a
    # member of them with INHERIT, so a login role can delete nothing directly.
    assert deleting == APPROVED_DELETE
    assert not [row for row in rows if row["can_truncate"]]
    assert not [pair for pair in deleting if pair[0] in CONTRACT_TABLES]


def test_t47_no_delete_policy_on_contract_data(app_sql: Sql) -> None:
    rows = app_sql.fetch(
        "SELECT schemaname || '.' || tablename AS tbl, policyname FROM pg_catalog.pg_policies "
        "WHERE cmd = 'DELETE'"
    )
    assert not [row for row in rows if row["tbl"] in CONTRACT_TABLES]
    assert {row["tbl"] for row in rows} == {table for table, _ in APPROVED_DELETE}


@pytest.mark.parametrize("login", ["app", "ingest", "maint", "bootstrap"])
def test_t29_no_login_role_deletes_contract_data(connect: Callable[[str], Sql], login: str) -> None:
    sql = connect(login)
    try:
        for table in CONTRACT_TABLES:
            statement = f"DELETE FROM {table} WHERE true"  # noqa: S608 - constant table list
            error = sql.error(None, statement)
            assert isinstance(
                error, asyncpg.InsufficientPrivilegeError | asyncpg.InvalidSchemaNameError
            ), (login, table, error)
    finally:
        sql.close()


def test_t47_the_reserved_city_trigger_holds_even_for_the_owner(owner: Owner) -> None:
    """No role, not even the owner, can move an assigned contract back to UNASSIGNED."""
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(
            ("app.contracts",),
            "UPDATE app.contracts SET city_id = $1 WHERE id = $2 RETURNING 1",
            UNASSIGNED_CITY_ID,
            contract_id("SYN-0001"),
        )
    rows = owner.run(
        ("app.contracts",),
        "SELECT city_id FROM app.contracts WHERE id = $1",
        contract_id("SYN-0001"),
    )
    assert rows[0]["city_id"] == city_id("RIYADH")


def test_t47_the_owner_without_lifted_force_reaches_no_row(connect: Callable[[str], Sql]) -> None:
    sql = connect("migrator")
    try:
        with sql.transaction():
            sql.execute("SET LOCAL ROLE lease_db_owner")
            for table in CONTRACT_TABLES:
                assert sql.fetchval(f"SELECT count(*) FROM {table}") == 0, table  # noqa: S608
                assert sql.execute(f"DELETE FROM {table} WHERE true") == "DELETE 0", table  # noqa: S608
    finally:
        sql.close()
