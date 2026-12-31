"""The approved RLS predicates (plan section 7), as PostgreSQL prints them, whitespace collapsed.

A policy whose expression is not one of these fails T3. Changing a predicate means changing
this file in the same reviewed change as the migration. These strings are compared with
``pg_policies``; they are never executed (hence the S608 exemptions below).
"""

from typing import Final

_CTX: Final = "(NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid"


def _holds(code: str) -> str:
    """HOLDS(code): the context user is active and holds the permission."""
    return (
        "(EXISTS ( SELECT 1 FROM (((app.users u JOIN app.user_roles ur ON ((ur.user_id = u.id))) "  # noqa: S608
        "JOIN app.role_permissions rp ON ((rp.role_id = ur.role_id))) JOIN app.permissions p ON "
        f"((p.id = rp.permission_id))) WHERE ((u.id = {_CTX}) AND u.is_active AND "
        f"(p.code = '{code}'::text))))"
    )


def _job_scoped(correlation: str) -> str:
    """JOB_SCOPED: HOLDS('contract:ingest') and a running job with a live lease for the row's
    contract. ``correlation`` is the row's contract column as PostgreSQL prints it."""
    return (
        f"({_holds('contract:ingest')} AND (EXISTS ( SELECT 1 FROM app.ingestion_jobs j WHERE "  # noqa: S608
        f"((j.contract_id = {correlation}) AND (j.status = 'running'::text) AND "
        "(j.lease_expires_at > now())))))"
    )


# Rows of an archived contract are hidden from city users and the assignment queue; read_all
# sees everything; contract:archive holders also see archived rows (plan section 7.1).
ARCHIVE_AWARE_SELECT: Final = (
    "(((NOT archived) AND ((city_id IN ( SELECT uc.city_id FROM (app.user_cities uc JOIN "  # noqa: S608
    "app.users u ON ((u.id = uc.user_id))) WHERE ((uc.user_id = "
    f"{_CTX}) AND u.is_active))) OR ((city_id = "
    "'00000000-0000-0000-0000-000000000001'::uuid) AND "
    f"{_holds('contract:assign_city')}))) OR {_holds('contract:read_all')} OR (archived AND "
    f"{_holds('contract:archive')}))"
)
JOB_SCOPED_CONTRACTS: Final = _job_scoped("contracts.id")
JOB_SCOPED_DOCUMENTS: Final = _job_scoped("contract_documents.contract_id")
JOB_SCOPED_PAGES: Final = _job_scoped("contract_pages.contract_id")
JOB_SCOPED_SUGGESTIONS: Final = _job_scoped("city_suggestions.contract_id")
JOB_SCOPED_RUNS: Final = _job_scoped("extraction_runs.contract_id")
JOB_SCOPED_FIELDS: Final = _job_scoped("contract_fields.contract_id")
JOB_SCOPED_CHUNKS: Final = _job_scoped("contract_chunks.contract_id")
JOB_SCOPED_EMBEDDINGS: Final = _job_scoped("chunk_embeddings.contract_id")
JOB_SCOPED_PAGE_IMAGES: Final = _job_scoped("page_images.contract_id")
# The loader sees open jobs only (it reads no submitter and changes nothing: no UPDATE grant).
LOADER_OPEN_JOBS: Final = (
    f"({_holds('contract:ingest')} AND (status = ANY (ARRAY['queued'::text, 'running'::text])))"
)
VIA_INGEST: Final = "pg_has_role(SESSION_USER, 'lease_ingest_rw'::name, 'MEMBER'::text)"
VIA_INGEST_NO_ACTOR: Final = (
    "(pg_has_role(SESSION_USER, 'lease_ingest_rw'::name, 'MEMBER'::text) AND (actor_user_id IS "
    "NULL))"
)
# Reachable only inside ingest.enqueue_document, called by the fetcher login (migration 0019).
VIA_FETCH: Final = "pg_has_role(SESSION_USER, 'lease_fetch_x'::name, 'MEMBER'::text)"
VIA_FETCH_NO_ACTOR: Final = (
    "(pg_has_role(SESSION_USER, 'lease_fetch_x'::name, 'MEMBER'::text) AND (actor_user_id IS NULL))"
)
# Reachable only inside the three ingest functions the mover login may call (migration 0037).
VIA_MOVER: Final = "pg_has_role(SESSION_USER, 'lease_mover_x'::name, 'MEMBER'::text)"
VIA_MOVER_NO_ACTOR: Final = (
    "(pg_has_role(SESSION_USER, 'lease_mover_x'::name, 'MEMBER'::text) AND (actor_user_id IS NULL))"
)
# The loader's read of the city list (reference data for the city suggestion, M5).
HOLDS_INGEST: Final = _holds("contract:ingest")
# The same for the cities themselves, active ones only: an inactive city is never suggested
# (F-104).
HOLDS_INGEST_ACTIVE_CITY: Final = f"(is_active AND {HOLDS_INGEST})"
VIA_BOOTSTRAP: Final = "pg_has_role(SESSION_USER, 'lease_bootstrap_x'::name, 'MEMBER'::text)"
VIA_BOOTSTRAP_NO_ACTOR: Final = (
    "(pg_has_role(SESSION_USER, 'lease_bootstrap_x'::name, 'MEMBER'::text) AND (actor_user_id IS "
    "NULL))"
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
VIA_AUTHZ_NOT_SERVICE: Final = (
    "(pg_has_role(SESSION_USER, 'lease_app_rw'::name, 'MEMBER'::text) AND (NOT is_service))"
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
# The counts of the monitoring (0039): any row, the granted columns only.
VIA_MAINT: Final = "pg_has_role(SESSION_USER, 'lease_maint_x'::name, 'MEMBER'::text)"
VIA_AUTHZ: Final = "pg_has_role(SESSION_USER, 'lease_app_rw'::name, 'MEMBER'::text)"
# P-24, the chat archive: the owner and nobody else; the purge reaches expired conversations
# only, the deactivation the conversations of an inactive user only.
CHAT_OWNER: Final = (
    "(owner_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)"
)
VIA_MAINT_EXPIRED_CHAT: Final = (
    "(pg_has_role(SESSION_USER, 'lease_maint_x'::name, 'MEMBER'::text) AND (expires_at <= now()))"
)
VIA_AUTHZ_INACTIVE_OWNER: Final = (
    "(pg_has_role(SESSION_USER, 'lease_app_rw'::name, 'MEMBER'::text) AND (EXISTS ( SELECT 1 "
    "FROM app.users u WHERE ((u.id = chat_conversations.owner_user_id) AND "
    "(NOT u.is_active)))))"
)
VIA_OWNER: Final = "pg_has_role(SESSION_USER, 'lease_db_owner'::name, 'MEMBER'::text)"
APPROVED: Final = {
    "CHAT_OWNER": CHAT_OWNER,
    "VIA_MAINT": VIA_MAINT,
    "VIA_MAINT_EXPIRED_CHAT": VIA_MAINT_EXPIRED_CHAT,
    "VIA_AUTHZ_INACTIVE_OWNER": VIA_AUTHZ_INACTIVE_OWNER,
    "ARCHIVE_AWARE_SELECT": ARCHIVE_AWARE_SELECT,
    "JOB_SCOPED_CONTRACTS": JOB_SCOPED_CONTRACTS,
    "JOB_SCOPED_DOCUMENTS": JOB_SCOPED_DOCUMENTS,
    "JOB_SCOPED_PAGES": JOB_SCOPED_PAGES,
    "JOB_SCOPED_SUGGESTIONS": JOB_SCOPED_SUGGESTIONS,
    "JOB_SCOPED_RUNS": JOB_SCOPED_RUNS,
    "JOB_SCOPED_FIELDS": JOB_SCOPED_FIELDS,
    "JOB_SCOPED_CHUNKS": JOB_SCOPED_CHUNKS,
    "JOB_SCOPED_EMBEDDINGS": JOB_SCOPED_EMBEDDINGS,
    "JOB_SCOPED_PAGE_IMAGES": JOB_SCOPED_PAGE_IMAGES,
    "LOADER_OPEN_JOBS": LOADER_OPEN_JOBS,
    "VIA_INGEST": VIA_INGEST,
    "VIA_INGEST_NO_ACTOR": VIA_INGEST_NO_ACTOR,
    "VIA_FETCH": VIA_FETCH,
    "VIA_FETCH_NO_ACTOR": VIA_FETCH_NO_ACTOR,
    "VIA_MOVER": VIA_MOVER,
    "VIA_MOVER_NO_ACTOR": VIA_MOVER_NO_ACTOR,
    "HOLDS_INGEST": HOLDS_INGEST,
    "HOLDS_INGEST_ACTIVE_CITY": HOLDS_INGEST_ACTIVE_CITY,
    "VIA_BOOTSTRAP": VIA_BOOTSTRAP,
    "VIA_BOOTSTRAP_NO_ACTOR": VIA_BOOTSTRAP_NO_ACTOR,
    "ACTIVE": ACTIVE,
    "OWN_AUDIT": OWN_AUDIT,
    "OWN_USER": OWN_USER,
    "ASSIGNED_PERMISSION": ASSIGNED_PERMISSION,
    "OWN_ROLE_PERMISSIONS": OWN_ROLE_PERMISSIONS,
    "OWN_ROWS": OWN_ROWS,
    "VIA_AUTHZ_NOT_SYSTEM": VIA_AUTHZ_NOT_SYSTEM,
    "VIA_AUTHZ_NOT_SERVICE": VIA_AUTHZ_NOT_SERVICE,
    "VIA_MAINT_NO_ACTOR": VIA_MAINT_NO_ACTOR,
    "VIA_MAINT_EXPIRED_SESSION": VIA_MAINT_EXPIRED_SESSION,
    "VIA_MAINT_OLDER_THAN_15_MINUTES": VIA_MAINT_OLDER_THAN_15_MINUTES,
    "VIA_MAINT_OLDER_THAN_24_HOURS": VIA_MAINT_OLDER_THAN_24_HOURS,
    "VIA_AUTHZ": VIA_AUTHZ,
    "VIA_OWNER": VIA_OWNER,
}
