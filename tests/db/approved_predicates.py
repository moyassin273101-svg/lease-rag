"""The approved RLS predicates (plan section 7), as PostgreSQL prints them, whitespace collapsed.

A policy whose expression is not one of these fails T3. Changing a predicate means changing
this file in the same reviewed change as the migration.
"""

from typing import Final

CITY_SELECT: Final = (
    "((city_id IN ( SELECT uc.city_id FROM (app.user_cities uc JOIN app.users u ON ((u.id = "
    "uc.user_id))) WHERE ((uc.user_id = (NULLIF(current_setting('app.user_id'::text, true), "
    "''::text))::uuid) AND u.is_active))) OR (EXISTS ( SELECT 1 FROM (((app.users u JOIN "
    "app.user_roles ur ON ((ur.user_id = u.id))) JOIN app.role_permissions rp ON "
    "((rp.role_id = ur.role_id))) JOIN app.permissions p ON ((p.id = rp.permission_id))) "
    "WHERE ((u.id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) "
    "AND u.is_active AND (p.code = 'contract:read_all'::text)))) OR ((city_id = "
    "'00000000-0000-0000-0000-000000000001'::uuid) AND (EXISTS ( SELECT 1 FROM (((app.users "
    "u JOIN app.user_roles ur ON ((ur.user_id = u.id))) JOIN app.role_permissions rp ON "
    "((rp.role_id = ur.role_id))) JOIN app.permissions p ON ((p.id = rp.permission_id))) "
    "WHERE ((u.id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) "
    "AND u.is_active AND (p.code = 'contract:assign_city'::text))))))"
)
ACTIVE: Final = (
    "(EXISTS ( SELECT 1 FROM app.users u WHERE ((u.id = "
    "(NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) AND u.is_active)))"
)
OWN_AUDIT: Final = (
    "(actor_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)"
)
OWN_USER: Final = "(id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)"
ASSIGNED_PERMISSION: Final = "(id IN ( SELECT rp.permission_id FROM app.role_permissions rp))"
OWN_ROLE_PERMISSIONS: Final = (
    "(role_id IN ( SELECT ur.role_id FROM app.user_roles ur WHERE (ur.user_id = "
    "(NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)))"
)
OWN_ROWS: Final = "(user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)"
VIA_AUTHZ_NOT_SYSTEM: Final = (
    "(pg_has_role(SESSION_USER, 'lease_app_rw'::name, 'MEMBER'::text) AND (NOT is_system))"
)
VIA_AUTHZ_NOT_RESERVED: Final = (
    "(pg_has_role(SESSION_USER, 'lease_app_rw'::name, 'MEMBER'::text) AND (city_id <> "
    "'00000000-0000-0000-0000-000000000001'::uuid))"
)
VIA_MAINT_NO_ACTOR: Final = (
    "(pg_has_role(SESSION_USER, 'lease_maint_x'::name, 'MEMBER'::text) AND (actor_user_id IS NULL))"
)
VIA_MAINT_EXPIRED_SESSION: Final = (
    "(pg_has_role(SESSION_USER, 'lease_maint_x'::name, 'MEMBER'::text) AND (idle_expires_at "
    "<= now()))"
)
VIA_MAINT_OLDER_THAN_15_MINUTES: Final = (
    "(pg_has_role(SESSION_USER, 'lease_maint_x'::name, 'MEMBER'::text) AND (occurred_at < "
    "(now() - '00:15:00'::interval)))"
)
VIA_MAINT_OLDER_THAN_24_HOURS: Final = (
    "(pg_has_role(SESSION_USER, 'lease_maint_x'::name, 'MEMBER'::text) AND (updated_at < "
    "(now() - '24:00:00'::interval)))"
)
VIA_AUTHZ: Final = "pg_has_role(SESSION_USER, 'lease_app_rw'::name, 'MEMBER'::text)"
VIA_OWNER: Final = "pg_has_role(SESSION_USER, 'lease_db_owner'::name, 'MEMBER'::text)"
APPROVED: Final = {
    "CITY_SELECT": CITY_SELECT,
    "ACTIVE": ACTIVE,
    "OWN_AUDIT": OWN_AUDIT,
    "OWN_USER": OWN_USER,
    "ASSIGNED_PERMISSION": ASSIGNED_PERMISSION,
    "OWN_ROLE_PERMISSIONS": OWN_ROLE_PERMISSIONS,
    "OWN_ROWS": OWN_ROWS,
    "VIA_AUTHZ_NOT_SYSTEM": VIA_AUTHZ_NOT_SYSTEM,
    "VIA_AUTHZ_NOT_RESERVED": VIA_AUTHZ_NOT_RESERVED,
    "VIA_MAINT_NO_ACTOR": VIA_MAINT_NO_ACTOR,
    "VIA_MAINT_EXPIRED_SESSION": VIA_MAINT_EXPIRED_SESSION,
    "VIA_MAINT_OLDER_THAN_15_MINUTES": VIA_MAINT_OLDER_THAN_15_MINUTES,
    "VIA_MAINT_OLDER_THAN_24_HOURS": VIA_MAINT_OLDER_THAN_24_HOURS,
    "VIA_AUTHZ": VIA_AUTHZ,
    "VIA_OWNER": VIA_OWNER,
}
