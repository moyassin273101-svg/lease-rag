"""T1, T2, T13: what the runtime role is, and what it cannot do."""

import asyncpg
import pytest
from dbsupport import Sql, city_id, contract_id, role_id, user_id

ADMIN = user_id("admin")
LOGIN_ROLES = {
    "lease_migrator",
    "lease_app",
    "lease_maint",
    "lease_ingest",
    "lease_fetch",
    "lease_mover",
    "lease_bootstrap",
}
REFUSED = (asyncpg.InsufficientPrivilegeError, asyncpg.InvalidSchemaNameError)


def test_the_tests_run_as_the_runtime_role(app_sql: Sql) -> None:
    row = app_sql.fetchrow("SELECT session_user::text AS s, current_user::text AS c")
    assert (row["s"], row["c"]) == ("lease_app", "lease_app")


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE app.t1_probe (id integer)",
        "CREATE TABLE public.t1_probe (id integer)",
        "CREATE TEMPORARY TABLE t1_probe (id integer)",
        "CREATE SCHEMA t1_probe",
        "CREATE FUNCTION authz.t1_probe() RETURNS integer LANGUAGE sql AS 'SELECT 1'",
        "CREATE FUNCTION app.t1_probe() RETURNS integer LANGUAGE sql AS 'SELECT 1'",
        "CREATE EXTENSION pg_trgm",
        "ALTER TABLE app.contracts ADD COLUMN t1_probe integer",
        "ALTER TABLE app.contracts DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE app.contracts NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE app.contracts OWNER TO lease_app",
        "CREATE POLICY t1_probe ON app.contracts FOR SELECT TO "
        "lease_app USING (city_id IS NOT NULL)",
        "DROP POLICY contracts_app_select ON app.contracts",
        "DROP TABLE app.contracts",
        "DROP FUNCTION authz.move_contract(uuid, uuid)",
        "TRUNCATE app.contracts",
        "TRUNCATE app.audit_log",
        "CREATE ROLE t1_probe",
        "ALTER ROLE lease_app BYPASSRLS",
        "ALTER ROLE lease_app SUPERUSER",
        "GRANT lease_db_owner TO lease_app",
        "GRANT SELECT ON app.sessions TO lease_app",
        "SET ROLE lease_db_owner",
        "SET ROLE lease_authz_definer",
        "SET ROLE lease_maint_definer",
        "SET ROLE lease_migrator",
        "SET ROLE lease_ingest_definer",
        "SET ROLE lease_bootstrap_definer",
        "SET ROLE lease_ingest_rw",
        "COPY app.contracts TO PROGRAM 'cat'",
    ],
)
def test_t1_runtime_role_cannot_change_structure_or_privileges(
    app_sql: Sql, statement: str
) -> None:
    error = app_sql.error(ADMIN, statement)
    assert isinstance(error, REFUSED), error


def test_t1_a_grant_by_the_runtime_role_has_no_effect(app_sql: Sql) -> None:
    """The role reads contracts but holds no grant option: PostgreSQL warns, grants nothing."""
    with app_sql.transaction(ADMIN):
        app_sql.execute("GRANT UPDATE ON app.contracts TO lease_app")
        app_sql.execute("GRANT SELECT ON app.contracts TO lease_maint")
        assert not app_sql.fetchval(
            "SELECT pg_catalog.has_table_privilege('lease_app', 'app.contracts', 'UPDATE')"
        )
        assert not app_sql.fetchval(
            "SELECT pg_catalog.has_table_privilege('lease_maint', 'app.contracts', 'SELECT')"
        )


def test_t2_no_role_is_privileged_and_login_roles_own_nothing(app_sql: Sql) -> None:
    roles = app_sql.fetch(
        "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication, "
        "rolcanlogin FROM pg_catalog.pg_roles WHERE rolname LIKE 'lease\\_%'"
    )
    # Phase 3b: lease_ingest_definer, lease_bootstrap_definer, lease_bootstrap_x, lease_bootstrap.
    # P-23 part 2 (0037): lease_mover_x, lease_mover.
    assert len(roles) == 18
    for role in roles:
        assert not role["rolsuper"], role["rolname"]
        assert not role["rolbypassrls"], role["rolname"]
        assert not role["rolcreaterole"], role["rolname"]
        assert not role["rolcreatedb"], role["rolname"]
        assert not role["rolreplication"], role["rolname"]
    assert {role["rolname"] for role in roles if role["rolcanlogin"]} == LOGIN_ROLES

    owned = app_sql.fetchval(
        "SELECT (SELECT count(*) FROM pg_catalog.pg_class c WHERE c.relowner = ANY($1::oid[]))"
        " + (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.proowner = ANY($1::oid[]))"
        " + (SELECT count(*) FROM pg_catalog.pg_namespace n WHERE n.nspowner = ANY($1::oid[]))"
        " + (SELECT count(*) FROM pg_catalog.pg_database d WHERE d.datdba = ANY($1::oid[]))",
        [
            row["oid"]
            for row in app_sql.fetch(
                "SELECT oid FROM pg_catalog.pg_roles WHERE rolname = ANY($1::text[])",
                sorted(LOGIN_ROLES),
            )
        ],
    )
    assert owned == 0


def test_t2_the_runtime_role_is_only_in_its_runtime_group(app_sql: Sql) -> None:
    groups = app_sql.fetch(
        "SELECT g.rolname FROM pg_catalog.pg_auth_members m "
        "JOIN pg_catalog.pg_roles g ON g.oid = m.roleid "
        "JOIN pg_catalog.pg_roles u ON u.oid = m.member WHERE u.rolname = 'lease_app'"
    )
    assert [row["rolname"] for row in groups] == ["lease_app_rw"]


SYN1 = contract_id("SYN-0001")
SYN2 = contract_id("SYN-0002")
RIYADH = city_id("RIYADH")
JEDDAH = city_id("JEDDAH")
NOCITY = user_id("nocity")


@pytest.mark.parametrize(
    ("statement", "arguments"),
    [
        # RBAC tables
        ("INSERT INTO app.roles (name) VALUES ('t13_probe')", ()),
        ("UPDATE app.roles SET name = 't13_probe'", ()),
        ("INSERT INTO app.permissions (code, description) VALUES ('probe:probe', 'x')", ()),
        ("DELETE FROM app.permissions WHERE true", ()),
        (
            "INSERT INTO app.role_permissions SELECT $1, id FROM app.permissions",
            (role_id("city_reader"),),
        ),
        ("DELETE FROM app.role_permissions WHERE true", ()),
        (
            "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2)",
            (NOCITY, role_id("reader_all")),
        ),
        ("DELETE FROM app.user_roles WHERE true", ()),
        # users
        ("UPDATE app.users SET is_active = true", ()),
        ("UPDATE app.users SET display_name = 'x'", ()),
        (
            "INSERT INTO app.users (external_subject, email, "
            "display_name) VALUES ('p', 'p@dev.invalid', 'p')",
            (),
        ),
        ("DELETE FROM app.users WHERE true", ()),
        ("SELECT email FROM app.users", ()),
        ("SELECT external_subject FROM app.users", ()),
        ("SELECT * FROM app.users", ()),
        # cities and city grants
        ("INSERT INTO app.cities (code, name, name_ar) VALUES ('PROBE', 'Probe', 'Probe')", ()),
        ("UPDATE app.cities SET name = 'x'", ()),
        ("DELETE FROM app.cities WHERE true", ()),
        ("SELECT * FROM app.city_variants", ()),
        (
            "INSERT INTO app.city_variants (city_id, variant, normalized) VALUES ($1, 'p', 'p')",
            (RIYADH,),
        ),
        ("INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2)", (NOCITY, RIYADH)),
        ("INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2)", (ADMIN, RIYADH)),
        ("DELETE FROM app.user_cities WHERE true", ()),
        # contracts and derived rows
        ("UPDATE app.contracts SET city_id = $1 WHERE id = $2", (JEDDAH, SYN1)),
        ("UPDATE app.contracts SET renews_contract_id = NULL WHERE id = $1", (SYN2,)),
        ("UPDATE app.contracts SET renews_contract_id = $1 WHERE id = $2", (SYN2, SYN1)),
        ("UPDATE app.contracts SET status = 'archived' WHERE id = $1", (SYN1,)),
        ("INSERT INTO app.contracts (contract_number) VALUES ('SYN-PROBE')", ()),
        (
            "INSERT INTO app.contracts (contract_number, city_id) VALUES ('SYN-PROBE', $1)",
            (RIYADH,),
        ),
        ("DELETE FROM app.contracts WHERE id = $1", (SYN1,)),
        ("UPDATE app.contract_pages SET city_id = $1", (JEDDAH,)),
        ("DELETE FROM app.contract_pages WHERE true", ()),
        (
            "INSERT INTO app.contract_pages (contract_id, city_id, page_number, text_source) "
            "VALUES ($1, $2, 99, 'ocr')",
            (SYN1, RIYADH),
        ),
        ("UPDATE app.city_suggestions SET suggested_city_id = $1", (RIYADH,)),
        ("DELETE FROM app.city_suggestions WHERE true", ()),
        # audit log: append only, and not readable
        ("UPDATE app.audit_log SET outcome = 'ok'", ()),
        ("DELETE FROM app.audit_log WHERE true", ()),
        ("SELECT * FROM app.audit_log", ()),
        ("SELECT count(*) FROM app.audit_log", ()),
        # an audit row for somebody else, or for nobody
        (
            "INSERT INTO app.audit_log (actor_user_id, action, "
            "outcome) VALUES ($1, 'probe.probe', 'ok')",
            (NOCITY,),
        ),
        (
            "INSERT INTO app.audit_log (actor_user_id, action, "
            "outcome) VALUES (NULL, 'probe.probe', 'ok')",
            (),
        ),
        # sessions, failed logins, rate limits
        ("SELECT * FROM app.sessions", ()),
        ("SELECT count(*) FROM app.sessions", ()),
        ("DELETE FROM app.sessions WHERE true", ()),
        ("SELECT count(*) FROM app.auth_failures", ()),
        ("DELETE FROM app.auth_failures WHERE true", ()),
        ("DELETE FROM app.rate_limit_state WHERE true", ()),
        (
            "INSERT INTO app.rate_limit_state (user_id, limit_name, window_start, request_count) "
            "VALUES ($1, 'api', now(), 0)",
            (NOCITY,),
        ),
        # Phase 3b: archiving only through authz.archive_contract
        ("UPDATE app.contracts SET archived = true WHERE id = $1", (SYN1,)),
        # derived tables and jobs: read-only for the runtime role, no DELETE anywhere
        ("UPDATE app.contract_documents SET page_count = 1", ()),
        ("DELETE FROM app.contract_documents WHERE true", ()),
        ("UPDATE app.contract_fields SET verified = true", ()),
        ("DELETE FROM app.contract_fields WHERE true", ()),
        ("UPDATE app.contract_chunks SET text = 'x'", ()),
        ("DELETE FROM app.contract_chunks WHERE true", ()),
        ("SELECT * FROM app.ingestion_jobs", ()),
        ("UPDATE app.ingestion_jobs SET status = 'dead'", ()),
        ("SELECT * FROM app.extraction_runs", ()),
        (
            "INSERT INTO app.contract_chunks (contract_id, city_id, document_id, "
            "extraction_run_id, chunk_index, text, page_from, page_to, char_start, char_end) "
            "SELECT contract_id, city_id, document_id, id, 99, 'x', 1, 1, 0, 1 "
            "FROM app.extraction_runs",
            (),
        ),
        # job and bootstrap functions belong to other roles
        ("SELECT ingest.claim_job('w', 60)", ()),
        ("SELECT authz.bootstrap_administrator('p@dev.invalid', 'p')", ()),
        ("SELECT authz.bootstrap_grant_read_all('admin@dev.invalid')", ()),
        # migration bookkeeping
        ("SELECT * FROM migrate.schema_migrations", ()),
        # helper and maintenance functions
        ("SELECT authz._holds($1, 'contract:read_all')", (ADMIN,)),
        ("SELECT authz._actor()", ()),
        ("SELECT authz._audit($1, 'probe.probe', 'ok', NULL, NULL, NULL, NULL)", (ADMIN,)),
        ("SELECT authz.normalize_city_name('x')", ()),
        ("SELECT maint.purge_expired()", ()),
    ],
)
def test_t13_runtime_role_cannot_write_protected_data(
    app_sql: Sql, statement: str, arguments: tuple[object, ...]
) -> None:
    """With the most privileged user's context: the refusal is the role's, not the user's."""
    error = app_sql.error(ADMIN, statement, *arguments)
    assert isinstance(error, REFUSED), (statement, error)
