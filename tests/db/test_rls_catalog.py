"""T3: every table has RLS enabled and forced, and every policy is an approved one."""

from typing import Final

from approved_predicates import APPROVED
from dbsupport import Sql

# table, policy, command, role, USING predicate, WITH CHECK predicate (names of plan section 7)
POLICIES: Final = (
    ("app.audit_log", "audit_log_app_insert", "INSERT", "lease_app_rw", None, "OWN_AUDIT"),
    ("app.audit_log", "audit_log_authz_insert", "INSERT", "lease_authz_definer", None, "VIA_AUTHZ"),
    (
        "app.audit_log",
        "audit_log_bootstrap_insert",
        "INSERT",
        "lease_bootstrap_definer",
        None,
        "VIA_BOOTSTRAP_NO_ACTOR",
    ),
    (
        "app.audit_log",
        "audit_log_fetchfn_insert",
        "INSERT",
        "lease_ingest_definer",
        None,
        "VIA_FETCH_NO_ACTOR",
    ),
    (
        "app.audit_log",
        "audit_log_ingestfn_insert",
        "INSERT",
        "lease_ingest_definer",
        None,
        "VIA_INGEST_NO_ACTOR",
    ),
    ("app.audit_log", "audit_log_loader_insert", "INSERT", "lease_ingest_rw", None, "OWN_AUDIT"),
    (
        "app.audit_log",
        "audit_log_maint_insert",
        "INSERT",
        "lease_maint_definer",
        None,
        "VIA_MAINT_NO_ACTOR",
    ),
    (
        "app.auth_failures",
        "auth_failures_authz_insert",
        "INSERT",
        "lease_authz_definer",
        None,
        "VIA_AUTHZ",
    ),
    (
        "app.auth_failures",
        "auth_failures_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.auth_failures",
        "auth_failures_maint_delete",
        "DELETE",
        "lease_maint_definer",
        "VIA_MAINT_OLDER_THAN_15_MINUTES",
        None,
    ),
    (
        "app.auth_failures",
        "auth_failures_maint_select",
        "SELECT",
        "lease_maint_definer",
        "VIA_MAINT_OLDER_THAN_15_MINUTES",
        None,
    ),
    ("app.cities", "cities_app_select", "SELECT", "lease_app_rw", "ACTIVE", None),
    (
        "app.cities",
        "cities_authz_insert",
        "INSERT",
        "lease_authz_definer",
        None,
        "VIA_AUTHZ_NOT_SYSTEM",
    ),
    ("app.cities", "cities_authz_select", "SELECT", "lease_authz_definer", "VIA_AUTHZ", None),
    (
        "app.cities",
        "cities_authz_update",
        "UPDATE",
        "lease_authz_definer",
        "VIA_AUTHZ_NOT_SYSTEM",
        "VIA_AUTHZ_NOT_SYSTEM",
    ),
    ("app.cities", "cities_loader_select", "SELECT", "lease_ingest_rw", "HOLDS_INGEST", None),
    (
        "app.city_suggestions",
        "city_suggestions_app_select",
        "SELECT",
        "lease_app_rw",
        "ARCHIVE_AWARE_SELECT",
        None,
    ),
    (
        "app.city_suggestions",
        "city_suggestions_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.city_suggestions",
        "city_suggestions_loader_insert",
        "INSERT",
        "lease_ingest_rw",
        None,
        "JOB_SCOPED_SUGGESTIONS",
    ),
    (
        "app.city_suggestions",
        "city_suggestions_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_SUGGESTIONS",
        None,
    ),
    (
        "app.city_variants",
        "city_variants_authz_insert",
        "INSERT",
        "lease_authz_definer",
        None,
        "VIA_AUTHZ",
    ),
    (
        "app.city_variants",
        "city_variants_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.city_variants",
        "city_variants_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "HOLDS_INGEST",
        None,
    ),
    (
        "app.contract_chunks",
        "contract_chunks_app_select",
        "SELECT",
        "lease_app_rw",
        "ARCHIVE_AWARE_SELECT",
        None,
    ),
    (
        "app.contract_chunks",
        "contract_chunks_loader_insert",
        "INSERT",
        "lease_ingest_rw",
        None,
        "JOB_SCOPED_CHUNKS",
    ),
    (
        "app.contract_chunks",
        "contract_chunks_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_CHUNKS",
        None,
    ),
    (
        "app.contract_documents",
        "contract_documents_app_select",
        "SELECT",
        "lease_app_rw",
        "ARCHIVE_AWARE_SELECT",
        None,
    ),
    (
        "app.contract_documents",
        "contract_documents_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.contract_documents",
        "contract_documents_fetchfn_insert",
        "INSERT",
        "lease_ingest_definer",
        None,
        "VIA_FETCH",
    ),
    (
        "app.contract_documents",
        "contract_documents_fetchfn_select",
        "SELECT",
        "lease_ingest_definer",
        "VIA_FETCH",
        None,
    ),
    (
        "app.contract_documents",
        "contract_documents_ingestfn_select",
        "SELECT",
        "lease_ingest_definer",
        "VIA_INGEST",
        None,
    ),
    (
        "app.contract_documents",
        "contract_documents_ingestfn_update",
        "UPDATE",
        "lease_ingest_definer",
        "VIA_INGEST",
        "VIA_INGEST",
    ),
    (
        "app.contract_documents",
        "contract_documents_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_DOCUMENTS",
        None,
    ),
    (
        "app.contract_documents",
        "contract_documents_loader_update",
        "UPDATE",
        "lease_ingest_rw",
        "JOB_SCOPED_DOCUMENTS",
        "JOB_SCOPED_DOCUMENTS",
    ),
    (
        "app.contract_fields",
        "contract_fields_app_select",
        "SELECT",
        "lease_app_rw",
        "ARCHIVE_AWARE_SELECT",
        None,
    ),
    (
        "app.contract_fields",
        "contract_fields_loader_insert",
        "INSERT",
        "lease_ingest_rw",
        None,
        "JOB_SCOPED_FIELDS",
    ),
    (
        "app.contract_fields",
        "contract_fields_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_FIELDS",
        None,
    ),
    (
        "app.contract_pages",
        "contract_pages_app_select",
        "SELECT",
        "lease_app_rw",
        "ARCHIVE_AWARE_SELECT",
        None,
    ),
    (
        "app.contract_pages",
        "contract_pages_loader_insert",
        "INSERT",
        "lease_ingest_rw",
        None,
        "JOB_SCOPED_PAGES",
    ),
    (
        "app.contract_pages",
        "contract_pages_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_PAGES",
        None,
    ),
    (
        "app.contract_pages",
        "contract_pages_loader_update",
        "UPDATE",
        "lease_ingest_rw",
        "JOB_SCOPED_PAGES",
        "JOB_SCOPED_PAGES",
    ),
    (
        "app.contracts",
        "contracts_app_select",
        "SELECT",
        "lease_app_rw",
        "ARCHIVE_AWARE_SELECT",
        None,
    ),
    ("app.contracts", "contracts_authz_select", "SELECT", "lease_authz_definer", "VIA_AUTHZ", None),
    (
        "app.contracts",
        "contracts_authz_update",
        "UPDATE",
        "lease_authz_definer",
        "VIA_AUTHZ",
        "VIA_AUTHZ",
    ),
    (
        "app.contracts",
        "contracts_fetchfn_insert",
        "INSERT",
        "lease_ingest_definer",
        None,
        "VIA_FETCH",
    ),
    (
        "app.contracts",
        "contracts_fetchfn_select",
        "SELECT",
        "lease_ingest_definer",
        "VIA_FETCH",
        None,
    ),
    (
        "app.contracts",
        "contracts_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_CONTRACTS",
        None,
    ),
    (
        "app.extraction_runs",
        "extraction_runs_loader_insert",
        "INSERT",
        "lease_ingest_rw",
        None,
        "JOB_SCOPED_RUNS",
    ),
    (
        "app.extraction_runs",
        "extraction_runs_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "JOB_SCOPED_RUNS",
        None,
    ),
    (
        "app.extraction_runs",
        "extraction_runs_loader_update",
        "UPDATE",
        "lease_ingest_rw",
        "JOB_SCOPED_RUNS",
        "JOB_SCOPED_RUNS",
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_authz_insert",
        "INSERT",
        "lease_authz_definer",
        None,
        "VIA_AUTHZ",
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_fetchfn_insert",
        "INSERT",
        "lease_ingest_definer",
        None,
        "VIA_FETCH",
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_fetchfn_select",
        "SELECT",
        "lease_ingest_definer",
        "VIA_FETCH",
        None,
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_ingestfn_select",
        "SELECT",
        "lease_ingest_definer",
        "VIA_INGEST",
        None,
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_ingestfn_update",
        "UPDATE",
        "lease_ingest_definer",
        "VIA_INGEST",
        "VIA_INGEST",
    ),
    (
        "app.ingestion_jobs",
        "ingestion_jobs_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "LOADER_OPEN_JOBS",
        None,
    ),
    (
        "app.permissions",
        "permissions_app_select",
        "SELECT",
        "lease_app_rw",
        "ASSIGNED_PERMISSION",
        None,
    ),
    (
        "app.permissions",
        "permissions_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.permissions",
        "permissions_bootstrap_select",
        "SELECT",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        None,
    ),
    (
        "app.permissions",
        "permissions_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "ASSIGNED_PERMISSION",
        None,
    ),
    (
        "app.rate_limit_state",
        "rate_limit_state_app_insert",
        "INSERT",
        "lease_app_rw",
        None,
        "OWN_ROWS",
    ),
    (
        "app.rate_limit_state",
        "rate_limit_state_app_select",
        "SELECT",
        "lease_app_rw",
        "OWN_ROWS",
        None,
    ),
    (
        "app.rate_limit_state",
        "rate_limit_state_app_update",
        "UPDATE",
        "lease_app_rw",
        "OWN_ROWS",
        "OWN_ROWS",
    ),
    (
        "app.rate_limit_state",
        "rate_limit_state_maint_delete",
        "DELETE",
        "lease_maint_definer",
        "VIA_MAINT_OLDER_THAN_24_HOURS",
        None,
    ),
    (
        "app.rate_limit_state",
        "rate_limit_state_maint_select",
        "SELECT",
        "lease_maint_definer",
        "VIA_MAINT_OLDER_THAN_24_HOURS",
        None,
    ),
    (
        "app.role_permissions",
        "role_permissions_app_select",
        "SELECT",
        "lease_app_rw",
        "OWN_ROLE_PERMISSIONS",
        None,
    ),
    (
        "app.role_permissions",
        "role_permissions_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.role_permissions",
        "role_permissions_bootstrap_select",
        "SELECT",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        None,
    ),
    (
        "app.role_permissions",
        "role_permissions_loader_select",
        "SELECT",
        "lease_ingest_rw",
        "OWN_ROLE_PERMISSIONS",
        None,
    ),
    ("app.roles", "roles_authz_select", "SELECT", "lease_authz_definer", "VIA_AUTHZ", None),
    (
        "app.roles",
        "roles_bootstrap_select",
        "SELECT",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        None,
    ),
    ("app.sessions", "sessions_authz_delete", "DELETE", "lease_authz_definer", "VIA_AUTHZ", None),
    ("app.sessions", "sessions_authz_insert", "INSERT", "lease_authz_definer", None, "VIA_AUTHZ"),
    ("app.sessions", "sessions_authz_select", "SELECT", "lease_authz_definer", "VIA_AUTHZ", None),
    (
        "app.sessions",
        "sessions_authz_update",
        "UPDATE",
        "lease_authz_definer",
        "VIA_AUTHZ",
        "VIA_AUTHZ",
    ),
    (
        "app.sessions",
        "sessions_maint_delete",
        "DELETE",
        "lease_maint_definer",
        "VIA_MAINT_EXPIRED_SESSION",
        None,
    ),
    (
        "app.sessions",
        "sessions_maint_select",
        "SELECT",
        "lease_maint_definer",
        "VIA_MAINT_EXPIRED_SESSION",
        None,
    ),
    ("app.user_cities", "user_cities_app_select", "SELECT", "lease_app_rw", "OWN_ROWS", None),
    (
        "app.user_cities",
        "user_cities_authz_delete",
        "DELETE",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.user_cities",
        "user_cities_authz_insert",
        "INSERT",
        "lease_authz_definer",
        None,
        "VIA_AUTHZ",
    ),
    (
        "app.user_cities",
        "user_cities_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    ("app.user_roles", "user_roles_app_select", "SELECT", "lease_app_rw", "OWN_ROWS", None),
    (
        "app.user_roles",
        "user_roles_authz_delete",
        "DELETE",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.user_roles",
        "user_roles_authz_insert",
        "INSERT",
        "lease_authz_definer",
        None,
        "VIA_AUTHZ",
    ),
    (
        "app.user_roles",
        "user_roles_authz_select",
        "SELECT",
        "lease_authz_definer",
        "VIA_AUTHZ",
        None,
    ),
    (
        "app.user_roles",
        "user_roles_bootstrap_delete",
        "DELETE",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        None,
    ),
    (
        "app.user_roles",
        "user_roles_bootstrap_insert",
        "INSERT",
        "lease_bootstrap_definer",
        None,
        "VIA_BOOTSTRAP",
    ),
    (
        "app.user_roles",
        "user_roles_bootstrap_select",
        "SELECT",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        None,
    ),
    ("app.user_roles", "user_roles_loader_select", "SELECT", "lease_ingest_rw", "OWN_ROWS", None),
    ("app.users", "users_app_select", "SELECT", "lease_app_rw", "OWN_USER", None),
    ("app.users", "users_authz_select", "SELECT", "lease_authz_definer", "VIA_AUTHZ", None),
    (
        "app.users",
        "users_authz_update",
        "UPDATE",
        "lease_authz_definer",
        "VIA_AUTHZ_NOT_SERVICE",
        "VIA_AUTHZ_NOT_SERVICE",
    ),
    (
        "app.users",
        "users_bootstrap_insert",
        "INSERT",
        "lease_bootstrap_definer",
        None,
        "VIA_BOOTSTRAP",
    ),
    (
        "app.users",
        "users_bootstrap_select",
        "SELECT",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        None,
    ),
    (
        "app.users",
        "users_bootstrap_update",
        "UPDATE",
        "lease_bootstrap_definer",
        "VIA_BOOTSTRAP",
        "VIA_BOOTSTRAP",
    ),
    ("app.users", "users_loader_select", "SELECT", "lease_ingest_rw", "OWN_USER", None),
    (
        "migrate.schema_migrations",
        "schema_migrations_owner_insert",
        "INSERT",
        "lease_db_owner",
        None,
        "VIA_OWNER",
    ),
    (
        "migrate.schema_migrations",
        "schema_migrations_owner_select",
        "SELECT",
        "lease_db_owner",
        "VIA_OWNER",
        None,
    ),
)
_NAMES: Final = {expression: name for name, expression in APPROVED.items()}


def _name(expression: str | None) -> str | None:
    if expression is None:
        return None
    return _NAMES.get(" ".join(expression.split()), f"NOT APPROVED: {expression}")


def test_t3_every_table_has_rls_enabled_and_forced(app_sql: Sql) -> None:
    tables = app_sql.fetch(
        "SELECT n.nspname || '.' || c.relname AS name, c.relrowsecurity, c.relforcerowsecurity, "
        "  (SELECT count(*) FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid) AS policies "
        "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind IN ('r', 'p') AND n.nspname IN ('app', "
        "'authz', 'maint', 'migrate', 'ext', 'public')"
    )
    assert len(tables) == 21
    for table in tables:
        assert table["relrowsecurity"], table["name"]
        assert table["relforcerowsecurity"], table["name"]
        assert table["policies"] >= 1, table["name"]
    assert {table["name"] for table in tables} == {policy[0] for policy in POLICIES}


def test_t3_every_policy_is_an_approved_one(app_sql: Sql) -> None:
    rows = app_sql.fetch(
        "SELECT schemaname || '.' || tablename AS tbl, policyname, cmd, roles::text[] AS roles, "
        "permissive, qual, with_check FROM pg_catalog.pg_policies ORDER BY 1, 2"
    )
    actual = []
    for row in rows:
        assert row["permissive"] == "PERMISSIVE", row["policyname"]
        assert "public" not in row["roles"], row["policyname"]
        for expression in (row["qual"], row["with_check"]):
            assert expression is None or expression.strip().lower() not in {"true", "(true)"}
        actual.append(
            (
                row["tbl"],
                row["policyname"],
                row["cmd"],
                ",".join(row["roles"]),
                _name(row["qual"]),
                _name(row["with_check"]),
            )
        )
    assert tuple(actual) == POLICIES


def test_t3_no_policy_for_all_commands_and_none_for_the_login_roles(app_sql: Sql) -> None:
    rows = app_sql.fetch("SELECT cmd, roles::text[] AS roles FROM pg_catalog.pg_policies")
    assert all(row["cmd"] != "ALL" for row in rows)
    granted_to = {role for row in rows for role in row["roles"]}
    assert granted_to == {
        "lease_app_rw",
        "lease_authz_definer",
        "lease_maint_definer",
        "lease_db_owner",
        # Phase 3b: the loader (job-scoped), the job and bootstrap function owners.
        "lease_ingest_rw",
        "lease_ingest_definer",
        "lease_bootstrap_definer",
    }


def test_t3_approved_predicates_never_read_a_session_level_setting() -> None:
    """Every context read is the transaction-local setting, guarded against the empty string."""
    for name, expression in APPROVED.items():
        assert expression.count("current_setting(") == expression.count(
            "NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid"
        ), name
