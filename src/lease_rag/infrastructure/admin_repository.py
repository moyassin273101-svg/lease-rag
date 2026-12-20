"""Queries of the administration routes. Every function takes a ``UserTransaction``.

Reads of contract data are plain statements under RLS, as in ``repositories``: a contract the
caller may not see is not there. Lists that RLS does not open to the runtime role (all users,
spelling variants) and every change go through an ``authz`` function, which checks the
permission again, validates, and writes the audit row. Those functions answer ``ok``,
``denied:<reason>`` or ``rejected:<reason>``.
"""

import datetime
from dataclasses import dataclass
from uuid import UUID

from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.db import UserTransaction
from lease_rag.infrastructure.repositories import CityRow, Principal


@dataclass(frozen=True)
class SuggestionRow:
    city: CityRow
    confidence: float
    method: str


@dataclass(frozen=True)
class NumberReadingRow:
    value: str
    page: int
    confidence: float


@dataclass(frozen=True)
class PendingRow:
    id: UUID
    contract_number: str
    received_at: datetime.datetime
    page_count: int
    suggestion: SuggestionRow | None
    number_reading: NumberReadingRow | None


@dataclass(frozen=True)
class AttentionRow:
    document_id: UUID
    contract_id: UUID
    contract_number: str
    city: CityRow
    version: int
    reason: str
    since: datetime.datetime
    own_access: bool


@dataclass(frozen=True)
class VersionRow:
    version: int
    received_at: datetime.datetime
    page_count: int | None
    state: str


@dataclass(frozen=True)
class AdminCityRow:
    city: CityRow
    is_system: bool
    is_active: bool
    variants: tuple[str, ...]


@dataclass(frozen=True)
class AdminUserRow:
    id: UUID
    display_name: str
    is_active: bool
    city_ids: tuple[UUID, ...]
    roles: tuple[str, ...]


# Contracts waiting in the reserved city, oldest first. The suggestion is the newest stored one;
# a suggestion of a city that is no longer active is not shown (F-104; the city list comes from
# authz.list_cities(), which answers a holder of contract:assign_city, the queue's permission);
# the number reading is the best "contract_number" field of the current run. Both are data for
# the administrator, never an access decision. No other contract text is read.
_PENDING = (
    "SELECT c.id, c.contract_number, c.created_at, "
    "COALESCE((SELECT d.page_count FROM app.contract_documents d "
    "          WHERE d.contract_id = c.id AND d.is_current), 0) AS page_count, "
    "s.confidence AS suggestion_confidence, s.method AS suggestion_method, "
    "s.city_id AS suggestion_city_id, s.code AS suggestion_code, s.name AS suggestion_name, "
    "s.name_ar AS suggestion_name_ar, "
    "f.value_text AS reading_value, f.page_number AS reading_page, "
    "f.confidence AS reading_confidence "
    "FROM app.contracts c "
    "LEFT JOIN LATERAL (SELECT n.* FROM ("
    "                     SELECT g.confidence, g.method, ci.id AS city_id, ci.code, ci.name, "
    "                            ci.name_ar, ci.is_active "
    "                     FROM app.city_suggestions g "
    "                     JOIN authz.list_cities() ci ON ci.id = g.suggested_city_id "
    "                     WHERE g.contract_id = c.id "
    "                     ORDER BY g.created_at DESC, g.id LIMIT 1) n "
    "                   WHERE n.is_active) s ON true "
    "LEFT JOIN LATERAL (SELECT x.value_text, x.page_number, x.confidence "
    "                   FROM app.contract_fields x "
    "                   JOIN app.contract_documents d ON d.id = x.document_id "
    "                    AND d.is_current AND d.current_run_id = x.extraction_run_id "
    "                   WHERE x.contract_id = c.id AND x.field_name = 'contract_number' "
    "                   ORDER BY x.confidence DESC, x.page_number, x.char_start, x.id "
    "                   LIMIT 1) f ON true "
    "WHERE c.city_id = '00000000-0000-0000-0000-000000000001'::uuid AND NOT c.archived "
    "AND ($1::timestamptz IS NULL OR (c.created_at, c.id) > ($1, $2::uuid)) "
    "ORDER BY c.created_at, c.id LIMIT $3"
)
# Document versions marked for attention (final failure, or no searchable text), oldest first.
# own_access as in repositories ($4: user, $5: holds contract:assign_city, $6: holds
# contract:archive): a row read only through contract:read_all is audited.
_ATTENTION = (
    "SELECT d.id AS document_id, d.version, d.attention, d.attention_at, "
    "c.id AS contract_id, c.contract_number, "
    "ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $4) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $5::boolean))) "
    " OR (c.archived AND $6::boolean)) AS own_access "
    "FROM app.contract_documents d "
    "JOIN app.contracts c ON c.id = d.contract_id "
    "JOIN app.cities ci ON ci.id = c.city_id "
    "WHERE d.attention IS NOT NULL "
    # A marked version below the current one is history: a later version was loaded since.
    "AND d.version >= COALESCE((SELECT o.version FROM app.contract_documents o "
    "                           WHERE o.contract_id = d.contract_id AND o.is_current), 0) "
    "AND ($1::timestamptz IS NULL OR (d.attention_at, d.id) > ($1, $2::uuid)) "
    "ORDER BY d.attention_at, d.id LIMIT $3"
)
_AUDIT_ATTENTION = (
    "INSERT INTO app.audit_log "
    "  (actor_user_id, action, outcome, reason_code, target_type, target_id, detail) "
    "SELECT $1, 'contract.read', 'ok', 'read_all', 'contract', t.id::text, "
    "       jsonb_build_object('operation', 'needs_attention') "
    "FROM unnest($2::uuid[]) AS t(id)"
)
_AUDIT_VERSIONS = (
    "INSERT INTO app.audit_log "
    "  (actor_user_id, action, outcome, reason_code, target_type, target_id, detail) "
    "VALUES ($1, 'contract.read', 'ok', 'read_all', 'contract', $2::text, "
    "        jsonb_build_object('operation', 'versions'))"
)
# The versions of one contract, newest first. Under RLS: none for a contract the caller cannot
# read. No source path, no "modified by" value, no hash. own_access as above ($2: user, $3:
# assign_city, $4: archive), in the statement that reads the versions: a city taken away from
# the caller after the contract was read is seen here, and the read is audited.
_VERSIONS = (
    "SELECT d.version, d.created_at, d.page_count, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $2) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $3::boolean))) "
    " OR (c.archived AND $4::boolean)) AS own_access, "
    "CASE WHEN d.is_current THEN 'current' "
    "     WHEN d.attention IS NOT NULL THEN 'needs_attention' "
    "     WHEN d.version > COALESCE((SELECT o.version FROM app.contract_documents o "
    "                                WHERE o.contract_id = d.contract_id AND o.is_current), 0) "
    "       THEN 'pending' "
    "     ELSE 'previous' END AS state "
    "FROM app.contract_documents d JOIN app.contracts c ON c.id = d.contract_id "
    "WHERE d.contract_id = $1 ORDER BY d.version DESC"
)


async def list_pending(
    tx: UserTransaction, after: tuple[datetime.datetime, UUID] | None, limit: int
) -> list[PendingRow]:
    """Contracts that wait for their city and number, oldest first, after the given position."""
    when, last = (None, None) if after is None else after
    rows = await tx.fetch(_PENDING, when, last, limit)
    return [
        PendingRow(
            id=row["id"],
            contract_number=row["contract_number"],
            received_at=row["created_at"],
            page_count=int(row["page_count"]),
            suggestion=None
            if row["suggestion_city_id"] is None
            else SuggestionRow(
                CityRow(
                    row["suggestion_city_id"],
                    row["suggestion_code"],
                    row["suggestion_name"],
                    row["suggestion_name_ar"],
                ),
                float(row["suggestion_confidence"]),
                row["suggestion_method"],
            ),
            number_reading=None
            if row["reading_value"] is None
            else NumberReadingRow(
                row["reading_value"], int(row["reading_page"]), float(row["reading_confidence"])
            ),
        )
        for row in rows
    ]


async def list_attention(
    tx: UserTransaction,
    principal: Principal,
    after: tuple[datetime.datetime, UUID] | None,
    limit: int,
) -> list[AttentionRow]:
    """Versions marked for attention among the contracts the caller can read."""
    when, last = (None, None) if after is None else after
    rows = await tx.fetch(
        _ATTENTION,
        when,
        last,
        limit,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
        Permission.CONTRACT_ARCHIVE in principal.permissions,
    )
    return [
        AttentionRow(
            document_id=row["document_id"],
            contract_id=row["contract_id"],
            contract_number=row["contract_number"],
            city=CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
            version=int(row["version"]),
            reason=row["attention"],
            since=row["attention_at"],
            own_access=bool(row["own_access"]),
        )
        for row in rows
    ]


async def audit_attention(tx: UserTransaction, rows: list[AttentionRow]) -> None:
    """Audit the returned rows that only contract:read_all let the caller read (OPEN-16)."""
    ids = sorted({row.contract_id for row in rows if not row.own_access})
    if ids:
        await tx.execute(_AUDIT_ATTENTION, tx.user_id, ids)


async def list_versions(
    tx: UserTransaction, contract_id: UUID, *, assign_city: bool, archive: bool
) -> list[VersionRow]:
    """The versions of one contract; read only through contract:read_all, the read is audited."""
    rows = await tx.fetch(_VERSIONS, contract_id, tx.user_id, assign_city, archive)
    if any(not row["own_access"] for row in rows):
        await tx.execute(_AUDIT_VERSIONS, tx.user_id, str(contract_id))
    return [
        VersionRow(
            int(row["version"]),
            row["created_at"],
            None if row["page_count"] is None else int(row["page_count"]),
            row["state"],
        )
        for row in rows
    ]


async def confirm_contract(
    tx: UserTransaction,
    contract_id: UUID,
    city_id: UUID,
    contract_number: str,
    renews_contract_id: UUID | None = None,
) -> str:
    """Confirm a waiting contract; with ``renews_contract_id``, also link it as the renewal of
    that contract, both or neither (authz.confirm_renewal, 0027)."""
    if renews_contract_id is None:
        result: str = await tx.fetchval(
            "SELECT authz.confirm_contract($1, $2, $3)", contract_id, city_id, contract_number
        )
        return result
    linked: str = await tx.fetchval(
        "SELECT authz.confirm_renewal($1, $2, $3, $4)",
        contract_id,
        city_id,
        contract_number,
        renews_contract_id,
    )
    return linked


async def list_active_cities(tx: UserTransaction) -> list[CityRow]:
    """The active cities without the reserved city (migration 0029); none without a permission
    that may read them."""
    rows = await tx.fetch("SELECT id, code, name, name_ar FROM authz.list_active_cities()")
    return [CityRow(row["id"], row["code"], row["name"], row["name_ar"]) for row in rows]


async def list_cities(tx: UserTransaction) -> list[AdminCityRow]:
    """Every city with its spelling variants, the reserved city first."""
    rows = await tx.fetch(
        "SELECT id, code, name, name_ar, is_system, is_active, variants FROM authz.list_cities()"
    )
    return [
        AdminCityRow(
            CityRow(row["id"], row["code"], row["name"], row["name_ar"]),
            bool(row["is_system"]),
            bool(row["is_active"]),
            tuple(row["variants"]),
        )
        for row in rows
    ]


async def add_city(tx: UserTransaction, code: str, name: str, name_ar: str) -> str:
    result: str = await tx.fetchval("SELECT authz.add_city($1, $2, $3)", code, name, name_ar)
    return result


async def update_city(
    tx: UserTransaction,
    city_id: UUID,
    name: str | None,
    name_ar: str | None,
    is_active: bool | None,
    add_variants: list[str],
) -> str:
    result: str = await tx.fetchval(
        "SELECT authz.update_city($1, $2, $3, $4, $5::text[])",
        city_id,
        name,
        name_ar,
        is_active,
        add_variants,
    )
    return result


async def city_catalogue(tx: UserTransaction) -> dict[UUID, CityRow]:
    """Every city by ID, as the runtime role reads the list (public geography, no variants)."""
    rows = await tx.fetch("SELECT id, code, name, name_ar FROM app.cities")
    return {row["id"]: CityRow(row["id"], row["code"], row["name"], row["name_ar"]) for row in rows}


async def list_users(tx: UserTransaction) -> list[AdminUserRow]:
    """The people who can sign in. Service principals are not listed."""
    rows = await tx.fetch(
        "SELECT id, display_name, is_active, city_ids, roles FROM authz.list_users()"
    )
    return [
        AdminUserRow(
            row["id"],
            row["display_name"],
            bool(row["is_active"]),
            tuple(row["city_ids"]),
            tuple(row["roles"]),
        )
        for row in rows
    ]


async def update_user(
    tx: UserTransaction, user_id: UUID, is_active: bool | None, city_ids: list[UUID] | None
) -> str:
    result: str = await tx.fetchval(
        "SELECT authz.update_user($1, $2, $3::uuid[])", user_id, is_active, city_ids
    )
    return result
