"""T14: the security-relevant catalogue state equals the reviewed snapshot.

Roles and their attributes, memberships, role settings, schema / table / column / function
privileges, policies, and the security settings of every function. A difference fails the test:
either the change is unintended, or the snapshot is updated in the same reviewed change
(``LEASE_UPDATE_SNAPSHOT=1`` rewrites the file).
"""

import json
from pathlib import Path
from typing import Any

from dbsupport import ENV, Sql

SNAPSHOT = Path(__file__).parent / "snapshots" / "security.json"
_SCHEMAS = ["app", "authz", "maint", "migrate", "ingest", "ext", "public"]


def _rows(sql: Sql, statement: str, *arguments: object) -> list[dict[str, Any]]:
    return [dict(row) for row in sql.fetch(statement, *arguments)]


def collect(sql: Sql) -> dict[str, Any]:
    return {
        "roles": _rows(
            sql,
            "SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin, "
            "rolreplication, rolbypassrls, rolconnlimit, "
            "  coalesce((SELECT array_agg(c ORDER BY c) FROM "
            "unnest(rolconfig) AS c), '{}') AS settings "
            "FROM pg_catalog.pg_roles WHERE rolname LIKE 'lease\\_%' ORDER BY rolname",
        ),
        "memberships": _rows(
            sql,
            "SELECT g.rolname AS role, u.rolname AS member, "
            "m.admin_option, m.inherit_option, m.set_option "
            "FROM pg_catalog.pg_auth_members m "
            "JOIN pg_catalog.pg_roles g ON g.oid = m.roleid "
            "JOIN pg_catalog.pg_roles u ON u.oid = m.member "
            "WHERE g.rolname LIKE 'lease\\_%' OR u.rolname LIKE 'lease\\_%' ORDER BY 1, 2",
        ),
        "database": _rows(
            sql,
            "SELECT pg_catalog.pg_get_userbyid(d.datdba) AS owner, "
            "  coalesce((SELECT array_agg(a::text ORDER BY a::text) "
            "FROM unnest(d.datacl) AS a), '{}') AS acl "
            "FROM pg_catalog.pg_database d WHERE d.datname = current_database()",
        ),
        "schemas": _rows(
            sql,
            "SELECT n.nspname AS schema, pg_catalog.pg_get_userbyid(n.nspowner) AS owner, "
            "  coalesce((SELECT array_agg(a::text ORDER BY a::text) "
            "FROM unnest(n.nspacl) AS a), '{}') AS acl "
            "FROM pg_catalog.pg_namespace n WHERE n.nspname = ANY($1::text[]) ORDER BY 1",
            _SCHEMAS,
        ),
        "tables": _rows(
            sql,
            "SELECT n.nspname || '.' || c.relname AS name, "
            "pg_catalog.pg_get_userbyid(c.relowner) AS owner, "
            "  c.relrowsecurity AS rls, c.relforcerowsecurity AS force_rls, "
            "  coalesce((SELECT array_agg(a::text ORDER BY a::text) "
            "FROM unnest(c.relacl) AS a), '{}') AS acl "
            "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S') AND "
            "n.nspname = ANY($1::text[]) ORDER BY 1",
            _SCHEMAS,
        ),
        "columns": _rows(
            sql,
            "SELECT n.nspname || '.' || c.relname || '.' || a.attname AS name, "
            "  (SELECT array_agg(x::text ORDER BY x::text) FROM unnest(a.attacl) AS x) AS acl "
            "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE a.attacl IS NOT NULL AND n.nspname = ANY($1::text[]) ORDER BY 1",
            _SCHEMAS,
        ),
        "policies": _rows(
            sql,
            "SELECT schemaname || '.' || tablename AS \"table\", policyname AS name, permissive, "
            '  roles::text[] AS roles, cmd, qual AS "using", with_check '
            "FROM pg_catalog.pg_policies ORDER BY 1, 2",
        ),
        "functions": _rows(
            sql,
            "SELECT n.nspname || '.' || p.proname || '(' || "
            "  pg_catalog.pg_get_function_identity_arguments(p.oid) || ')' AS name, "
            "  pg_catalog.pg_get_userbyid(p.proowner) AS owner, p.prosecdef AS security_definer, "
            "  p.provolatile::text AS volatility, coalesce(p.proconfig, '{}') AS settings, "
            "  coalesce((SELECT array_agg(a::text ORDER BY a::text) "
            "FROM unnest(p.proacl) AS a), '{}') AS acl "
            "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname IN ('app', 'authz', 'maint', 'migrate', 'ingest', 'public') "
            "ORDER BY 1",
        ),
        "default_privileges": _rows(
            sql,
            "SELECT pg_catalog.pg_get_userbyid(d.defaclrole) AS role, "
            "  coalesce(n.nspname, '') AS schema, d.defaclobjtype::text AS object_type, "
            "  coalesce((SELECT array_agg(a::text ORDER BY a::text) FROM "
            "unnest(d.defaclacl) AS a), '{}') AS acl "
            "FROM pg_catalog.pg_default_acl d LEFT JOIN "
            "pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace "
            "ORDER BY 1, 2, 3",
        ),
    }


def test_t14_security_state_equals_the_snapshot(app_sql: Sql) -> None:
    actual = json.loads(json.dumps(collect(app_sql), ensure_ascii=True))
    if ENV.get("LEASE_UPDATE_SNAPSHOT") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(
            json.dumps(actual, indent=1, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n"
        )
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    for section in expected.keys() | actual.keys():
        assert actual.get(section) == expected.get(section), section
