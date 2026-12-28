"""Queries of the API. Every function takes a ``UserTransaction``: there is no unscoped lookup.

The statements carry no access condition of their own. Which rows exist for the caller is
decided by the RLS policies under the user context of the transaction; a row the user may not
see is simply not there (so "missing" and "forbidden" cannot differ).
"""

import datetime
from collections.abc import Awaitable
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID

from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.db import Row, UserTransaction
from lease_rag.search.fusion import Ranking, fuse


@dataclass(frozen=True)
class Principal:
    """The authenticated user as the database knows them now."""

    user_id: UUID
    display_name: str
    permissions: frozenset[str]


@dataclass(frozen=True)
class CityRow:
    id: UUID
    code: str
    name: str
    name_ar: str


@dataclass(frozen=True)
class ContractRow:
    id: UUID
    contract_number: str
    status: str
    effective_from: datetime.date | None
    effective_to: datetime.date | None
    city: CityRow
    archived: bool
    # False when the caller sees this contract only through contract:read_all (OPEN-16).
    own_access: bool
    page_count: int | None = None
    newer_version_pending: bool = False
    # The contract that renews this one, when the caller can read it too.
    renewed_by: "RenewalRow | None" = None
    # Values that no person verified: extracted dates (F-139), a suggested showroom name (P-22).
    unconfirmed: tuple[str, ...] = ()
    showroom_name: str | None = None


@dataclass(frozen=True)
class RenewalRow:
    contract_id: UUID
    contract_number: str
    # False when the caller reads the renewing contract only through contract:read_all.
    own_access: bool


async def load_principal(tx: UserTransaction) -> Principal | None:
    """Active status and permissions of the current user; None when inactive or gone.

    Runs inside the user's transaction: RLS shows ``users`` and ``user_roles`` own rows only.
    """
    row = await tx.fetchrow(
        "SELECT u.id, u.display_name, "
        "  COALESCE((SELECT pg_catalog.array_agg(DISTINCT p.code) "
        "            FROM app.user_roles ur "
        "            JOIN app.role_permissions rp ON rp.role_id = ur.role_id "
        "            JOIN app.permissions p ON p.id = rp.permission_id "
        "            WHERE ur.user_id = u.id), '{}') AS permissions "
        "FROM app.users u WHERE u.id = $1 AND u.is_active",
        tx.user_id,
    )
    if row is None:
        return None
    return Principal(row["id"], row["display_name"], frozenset(row["permissions"]))


async def list_user_cities(tx: UserTransaction) -> list[CityRow]:
    rows = await tx.fetch(
        "SELECT c.id, c.code, c.name, c.name_ar "
        "FROM app.user_cities uc JOIN app.cities c ON c.id = uc.city_id "
        "WHERE uc.user_id = $1 ORDER BY c.code",
        tx.user_id,
    )
    return [CityRow(row["id"], row["code"], row["name"], row["name_ar"]) for row in rows]


async def hit_rate_limit(tx: UserTransaction, limit_name: str, limit: int, window: int) -> int:
    """Count one request in the user's fixed window. Returns 0, or the seconds to wait.

    The state is one row per user and limit in PostgreSQL, so every API instance sees the same
    count. The key is the session's user, never a value from the request.
    """
    row = await tx.fetchrow(
        "INSERT INTO app.rate_limit_state AS r "
        "  (user_id, limit_name, window_start, request_count, updated_at) "
        "VALUES ($1, $2, now(), 1, now()) "
        "ON CONFLICT (user_id, limit_name) DO UPDATE SET "
        "  window_start = CASE WHEN r.window_start <= now() - make_interval(secs => $3) "
        "                      THEN now() ELSE r.window_start END, "
        "  request_count = CASE WHEN r.window_start <= now() - make_interval(secs => $3) "
        "                       THEN 1 ELSE r.request_count + 1 END, "
        "  updated_at = now() "
        "RETURNING request_count, "
        "  ceil(extract(epoch FROM window_start + make_interval(secs => $3) - now()))::integer "
        "    AS seconds_left",
        tx.user_id,
        limit_name,
        float(window),
    )
    if row is None or int(row["request_count"]) <= limit:
        return 0
    return max(1, int(row["seconds_left"]))


# ---------------------------------------------------------------- chat limits (P-17, 0028)
# One row per user and kind in app.chat_limit_state (own rows only, RLS). The key is always the
# session's user (tx.user_id), never a value from the request.
CHAT_IN_FLIGHT_STALE_SECONDS: Final = 120
_DAY_SECONDS: Final = 86_400


async def hit_chat_requests(tx: UserTransaction, limit: int, window: int = 60) -> int:
    """Count one chat request in the user's fixed window. Returns 0, or the seconds to wait."""
    row = await tx.fetchrow(
        "INSERT INTO app.chat_limit_state AS r (user_id, kind, window_start, amount, updated_at) "
        "VALUES ($1, 'requests', now(), 1, now()) "
        "ON CONFLICT (user_id, kind) DO UPDATE SET "
        "  window_start = CASE WHEN r.window_start <= now() - make_interval(secs => $2) "
        "                      THEN now() ELSE r.window_start END, "
        "  amount = CASE WHEN r.window_start <= now() - make_interval(secs => $2) "
        "                THEN 1 ELSE r.amount + 1 END, "
        "  updated_at = now() "
        "RETURNING amount, "
        "  ceil(extract(epoch FROM window_start + make_interval(secs => $2) - now()))::integer "
        "    AS seconds_left",
        tx.user_id,
        float(window),
    )
    if row is None or int(row["amount"]) <= limit:
        return 0
    return max(1, int(row["seconds_left"]))


async def acquire_chat_slot(tx: UserTransaction, maximum: int) -> bool:
    """Take one of the user's ``maximum`` concurrent answers; False when all are taken.

    The count is reset when the row was not touched for 120 s: an answer lasts at most 60 s, so
    an older count can only be left over by an instance that died before releasing it."""
    row = await tx.fetchrow(
        "INSERT INTO app.chat_limit_state AS r (user_id, kind, window_start, amount, updated_at) "
        "VALUES ($1, 'in_flight', now(), 1, now()) "
        "ON CONFLICT (user_id, kind) DO UPDATE SET "
        "  amount = CASE WHEN r.updated_at <= now() - make_interval(secs => $3) "
        "                THEN 1 ELSE r.amount + 1 END, "
        "  window_start = now(), updated_at = now() "
        "  WHERE r.updated_at <= now() - make_interval(secs => $3) OR r.amount < $2 "
        "RETURNING amount",
        tx.user_id,
        maximum,
        float(CHAT_IN_FLIGHT_STALE_SECONDS),
    )
    return row is not None


async def release_chat_slot(tx: UserTransaction) -> None:
    await tx.execute(
        "UPDATE app.chat_limit_state SET amount = greatest(amount - 1, 0), updated_at = now() "
        "WHERE user_id = $1 AND kind = 'in_flight'",
        tx.user_id,
    )


async def chat_tokens_used(tx: UserTransaction) -> int:
    """The user's model tokens in the current day (0 when the day's window has passed)."""
    value = await tx.fetchval(
        "SELECT CASE WHEN window_start > now() - make_interval(secs => $2) THEN amount ELSE 0 END "
        "FROM app.chat_limit_state WHERE user_id = $1 AND kind = 'tokens'",
        tx.user_id,
        float(_DAY_SECONDS),
    )
    return int(value or 0)


async def add_chat_tokens(tx: UserTransaction, tokens: int) -> None:
    """Add the tokens of one answer to the user's day (a new day starts a new window)."""
    await tx.execute(
        "INSERT INTO app.chat_limit_state AS r (user_id, kind, window_start, amount, updated_at) "
        "VALUES ($1, 'tokens', now(), least($2, 2147483647), now()) "
        "ON CONFLICT (user_id, kind) DO UPDATE SET "
        "  window_start = CASE WHEN r.window_start <= now() - make_interval(secs => $3) "
        "                      THEN now() ELSE r.window_start END, "
        "  amount = least(CASE WHEN r.window_start <= now() - make_interval(secs => $3) "
        "                      THEN $2 ELSE r.amount::bigint + $2 END, 2147483647), "
        "  updated_at = now()",
        tx.user_id,
        max(0, tokens),
        float(_DAY_SECONDS),
    )


async def audit(
    tx: UserTransaction,
    action: str,
    outcome: str,
    reason_code: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> None:
    """One audit row for the current user: identifiers and codes only (CLAUDE.md rule 11)."""
    await tx.execute(
        "INSERT INTO app.audit_log "
        "  (actor_user_id, action, outcome, reason_code, target_type, target_id) "
        "VALUES ($1, $2, $3, $4, $5, $6)",
        tx.user_id,
        action,
        outcome,
        reason_code,
        target_type,
        target_id,
    )


# Dates (F-136): the row's own date when it has one, else the date extracted from the current
# document version (fs / fe: ingestion stores start_date_gregorian / end_date_gregorian as ISO
# text; the pattern guards the cast; only the document's current extraction run counts, as a
# reprocessing keeps the fields of earlier runs). Read under RLS: the fields follow the
# contract's policy.
# from_unconfirmed / to_unconfirmed: the date shown is an extracted one that no person verified.
# Confirmed terms (P-21, 0033): once an administrator confirmed the terms
# (c.terms_confirmed_at), only the row's values count: the extracted dates are not read at all,
# so an end date confirmed as "not stated" stays empty and nothing is marked unconfirmed.
# Written out in each statement (c is the contract).
# status is derived, never stored (OPEN-24): renewed when a contract with a confirmed number
# renews this one (authz.is_renewed answers that also when the caller cannot read the renewing
# contract), else expired when the end date has passed, else active. The stored column
# contracts.status is not read. A list asks authz.renewed_contracts() once a statement (0037):
# the same answer, with the caller's permissions read once and not once a row.
# renewed_by_*: the renewing contract, read here under RLS, so it is NULL for a caller who
# cannot read it. Written out in both statements (c is the contract).
# own_access: whether the caller could read the contract without contract:read_all, i.e. the
# other branches of the ARCHIVE_AWARE_SELECT policy (0014) over the caller's own rows ($3: user,
# $4: holds contract:assign_city, $5: holds contract:archive, from the loaded principal). RLS
# already decided that the row is visible; this column only decides whether the read is audited.
_LIST_CONTRACTS = (
    "SELECT c.id, c.contract_number, COALESCE(c.effective_from, fs.day) AS effective_from, "
    "COALESCE(c.effective_to, fe.day) AS effective_to, c.archived, "
    # P-22: the showroom name. While the contract has none, the name the current version's
    # file suggests is shown, marked unconfirmed. Also after the terms are confirmed (review of
    # #73): a confirmation that does not name the showroom leaves the name empty, and the
    # suggestion must not disappear with it.
    "COALESCE(c.showroom_name, (SELECT sd.showroom_suggested "
    "  FROM app.contract_documents sd WHERE sd.contract_id = c.id AND sd.is_current)) "
    "  AS showroom_name, "
    "(c.showroom_name IS NULL AND EXISTS ("
    "  SELECT 1 FROM app.contract_documents sd WHERE sd.contract_id = c.id AND sd.is_current "
    "    AND sd.showroom_suggested IS NOT NULL)) AS showroom_unconfirmed, "
    "(c.effective_from IS NULL AND fs.day IS NOT NULL AND NOT fs.verified) AS from_unconfirmed, "
    "(c.effective_to IS NULL AND fe.day IS NOT NULL AND NOT fe.verified) AS to_unconfirmed, "
    "CASE WHEN c.id IN (SELECT authz.renewed_contracts()) THEN 'renewed' "
    "     WHEN COALESCE(c.effective_to, fe.day) < CURRENT_DATE THEN 'expired' "
    "     ELSE 'active' END AS status, "
    "r.id AS renewed_by_id, r.contract_number AS renewed_by_number, "
    "r.own_access AS renewed_by_own, "
    "ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $3) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $4::boolean))) "
    " OR (c.archived AND $5::boolean)) AS own_access "
    "FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
    "LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "  FROM app.contract_fields ef "
    "  JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "    AND ef.extraction_run_id = ed.current_run_id "
    "  WHERE ef.contract_id = c.id AND ef.field_name = 'start_date_gregorian' "
    "    AND c.terms_confirmed_at IS NULL "
    "    AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "  ORDER BY ef.confidence DESC, ef.id LIMIT 1) fs ON true "
    "LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "  FROM app.contract_fields ef "
    "  JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "    AND ef.extraction_run_id = ed.current_run_id "
    "  WHERE ef.contract_id = c.id AND ef.field_name = 'end_date_gregorian' "
    "    AND c.terms_confirmed_at IS NULL "
    "    AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "  ORDER BY ef.confidence DESC, ef.id LIMIT 1) fe ON true "
    "LEFT JOIN LATERAL (SELECT n.id, n.contract_number, "
    "                     (n.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $3) "
    "                      OR (n.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $4::boolean)) AS own_access "
    "                   FROM app.contracts n "
    "                   WHERE n.renews_contract_id = c.id AND n.number_confirmed_at IS NOT NULL "
    "                     AND NOT n.archived "
    "                   ORDER BY n.created_at DESC, n.id LIMIT 1) r ON true "
    "WHERE ($1::text IS NULL OR c.contract_number > $1) "
    # P-23 (0036). $6, the text looked for: the contract number or the showroom name shown
    # contains it, both sides folded by authz.fold_search; position() takes it as plain text
    # (no pattern characters); a text that folds to nothing matches nothing.
    "AND ($6::text IS NULL OR (authz.fold_search($6) <> '' AND ("
    "  position(authz.fold_search($6) IN authz.fold_search(c.contract_number)) > 0 "
    "  OR position(authz.fold_search($6) IN authz.fold_search("
    "       COALESCE(c.showroom_name, (SELECT sd.showroom_suggested "
    "         FROM app.contract_documents sd "
    "         WHERE sd.contract_id = c.id AND sd.is_current)))) > 0))) "
    # $7, the target list of an upload (OPEN-31): number confirmed, not archived, and in one of
    # the caller's own cities unless the caller also assigns cities ($4). contract:read_all
    # widens nothing here.
    "AND (NOT $7::boolean OR (c.number_confirmed_at IS NOT NULL AND NOT c.archived "
    "     AND ($4::boolean OR c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                       WHERE uc.user_id = $3)))) "
    "ORDER BY c.contract_number LIMIT $2"
)
# newer_version_pending: a version with a higher number than the contract's current one exists
# (or any version, while none is current) and was not rejected by an administrator (P-23,
# 0037): a version that waits for a decision raises it, a rejected one never does. Read under
# RLS: the documents of a contract follow the contract's policy. The same condition in the
# four statements that derive it (here, _CHUNK_DETAILS, the admin table, the version list).
# Same own_access rule ($2: user, $3: assign_city, $4: archive). Pages belong to a document
# version; the count is the current version's (F-88), zero while no version is current.
_GET_CONTRACT = (
    "SELECT c.id, c.contract_number, COALESCE(c.effective_from, fs.day) AS effective_from, "
    "COALESCE(c.effective_to, fe.day) AS effective_to, c.archived, "
    # P-22: the showroom name. While the contract has none, the name the current version's
    # file suggests is shown, marked unconfirmed. Also after the terms are confirmed (review of
    # #73): a confirmation that does not name the showroom leaves the name empty, and the
    # suggestion must not disappear with it.
    "COALESCE(c.showroom_name, (SELECT sd.showroom_suggested "
    "  FROM app.contract_documents sd WHERE sd.contract_id = c.id AND sd.is_current)) "
    "  AS showroom_name, "
    "(c.showroom_name IS NULL AND EXISTS ("
    "  SELECT 1 FROM app.contract_documents sd WHERE sd.contract_id = c.id AND sd.is_current "
    "    AND sd.showroom_suggested IS NOT NULL)) AS showroom_unconfirmed, "
    "(c.effective_from IS NULL AND fs.day IS NOT NULL AND NOT fs.verified) AS from_unconfirmed, "
    "(c.effective_to IS NULL AND fe.day IS NOT NULL AND NOT fe.verified) AS to_unconfirmed, "
    "CASE WHEN authz.is_renewed(c.id) THEN 'renewed' "
    "     WHEN COALESCE(c.effective_to, fe.day) < CURRENT_DATE THEN 'expired' "
    "     ELSE 'active' END AS status, "
    "r.id AS renewed_by_id, r.contract_number AS renewed_by_number, "
    "r.own_access AS renewed_by_own, "
    "ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $2) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $3::boolean))) "
    " OR (c.archived AND $4::boolean)) AS own_access, "
    "(SELECT count(*) FROM app.contract_pages p "
    " WHERE p.contract_id = c.id AND p.document_id = "
    "   (SELECT d.id FROM app.contract_documents d "
    "    WHERE d.contract_id = c.id AND d.is_current)) AS page_count, "
    "EXISTS (SELECT 1 FROM app.contract_documents n WHERE n.contract_id = c.id "
    "        AND n.rejected_at IS NULL "
    "        AND n.version > COALESCE((SELECT o.version FROM app.contract_documents o "
    "                                  WHERE o.contract_id = c.id AND o.is_current), 0)) "
    "  AS newer_version_pending "
    "FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
    "LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "  FROM app.contract_fields ef "
    "  JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "    AND ef.extraction_run_id = ed.current_run_id "
    "  WHERE ef.contract_id = c.id AND ef.field_name = 'start_date_gregorian' "
    "    AND c.terms_confirmed_at IS NULL "
    "    AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "  ORDER BY ef.confidence DESC, ef.id LIMIT 1) fs ON true "
    "LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "  FROM app.contract_fields ef "
    "  JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "    AND ef.extraction_run_id = ed.current_run_id "
    "  WHERE ef.contract_id = c.id AND ef.field_name = 'end_date_gregorian' "
    "    AND c.terms_confirmed_at IS NULL "
    "    AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "  ORDER BY ef.confidence DESC, ef.id LIMIT 1) fe ON true "
    "LEFT JOIN LATERAL (SELECT n.id, n.contract_number, "
    "                     (n.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $2) "
    "                      OR (n.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $3::boolean)) AS own_access "
    "                   FROM app.contracts n "
    "                   WHERE n.renews_contract_id = c.id AND n.number_confirmed_at IS NOT NULL "
    "                     AND NOT n.archived "
    "                   ORDER BY n.created_at DESC, n.id LIMIT 1) r ON true "
    "WHERE c.id = $1"
)
# One row per contract read only through contract:read_all: identifiers only, no content.
_AUDIT_READ_ALL = (
    "INSERT INTO app.audit_log "
    "  (actor_user_id, action, outcome, reason_code, target_type, target_id, detail) "
    "SELECT $1, 'contract.read', 'ok', 'read_all', 'contract', t.id::text, "
    "       jsonb_build_object('operation', $3::text) "
    "FROM unnest($2::uuid[]) AS t(id)"
)


def _contract(row: Row, page_count: int | None = None, newer: bool = False) -> ContractRow:
    return ContractRow(
        id=row["id"],
        contract_number=row["contract_number"],
        status=row["status"],
        effective_from=row["effective_from"],
        effective_to=row["effective_to"],
        city=CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
        archived=row["archived"],
        own_access=row["own_access"],
        page_count=page_count,
        newer_version_pending=newer,
        unconfirmed=tuple(
            name
            for name, key in (
                ("effective_from", "from_unconfirmed"),
                ("effective_to", "to_unconfirmed"),
                ("showroom_name", "showroom_unconfirmed"),
            )
            if row[key]
        ),
        showroom_name=row["showroom_name"],
        renewed_by=None
        if row["renewed_by_id"] is None
        else RenewalRow(
            row["renewed_by_id"], row["renewed_by_number"], bool(row["renewed_by_own"])
        ),
    )


# The picture of one page of a contract's CURRENT document (0035), under RLS: no row for an
# unknown contract, one the caller cannot read, a page the document does not have, or an image
# that is not stored. own_access as in _GET_CONTRACT ($3: user, $4: assign_city, $5: archive).
_PAGE_IMAGE: Final = (
    "SELECT i.image, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $3) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $4::boolean))) "
    " OR (c.archived AND $5::boolean)) AS own_access "
    "FROM app.page_images i "
    "JOIN app.contract_documents d ON d.id = i.document_id AND d.is_current "
    "JOIN app.contracts c ON c.id = i.contract_id "
    "WHERE i.contract_id = $1 AND i.page_number = $2"
)
# Every served page image is a read of contract content: one row each, with the page.
_AUDIT_PAGE_IMAGE: Final = (
    "INSERT INTO app.audit_log "
    "  (actor_user_id, action, outcome, reason_code, target_type, target_id, detail) "
    "VALUES ($1, 'contract.read', 'ok', $2, 'contract', $3, "
    "        jsonb_build_object('operation', 'page_image', 'page', $4::integer))"
)


async def page_image(
    tx: UserTransaction, principal: Principal, contract_id: UUID, page_number: int
) -> bytes | None:
    """The stored PNG of that page of the contract's current document, as far as the current
    user may read the contract; ``None`` otherwise, for every reason alike. Audits the read."""
    row = await tx.fetchrow(
        _PAGE_IMAGE,
        contract_id,
        page_number,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
        Permission.CONTRACT_ARCHIVE in principal.permissions,
    )
    if row is None:
        return None
    await tx.execute(
        _AUDIT_PAGE_IMAGE,
        tx.user_id,
        None if row["own_access"] else "read_all",
        str(contract_id),
        page_number,
    )
    return bytes(row["image"])


async def _audit_read_all(
    tx: UserTransaction, contracts: list[ContractRow], operation: str
) -> None:
    """Audit the reads that only contract:read_all allowed, in the request's transaction."""
    ids = [contract.id for contract in contracts if not contract.own_access]
    # The renewing contract named in a row is read too (its ID and number).
    for contract in contracts:
        renewal = contract.renewed_by
        if renewal is not None and not renewal.own_access and renewal.contract_id not in ids:
            ids.append(renewal.contract_id)
    if ids:
        await tx.execute(_AUDIT_READ_ALL, tx.user_id, ids, operation)


async def audit_read_all(tx: UserTransaction, contract_ids: list[UUID], operation: str) -> None:
    """One audit row per contract that the caller read only through contract:read_all."""
    if contract_ids:
        await tx.execute(_AUDIT_READ_ALL, tx.user_id, contract_ids, operation)


async def list_contracts(
    tx: UserTransaction,
    principal: Principal,
    after_number: str | None,
    limit: int,
    *,
    query: str | None = None,
    upload_target: bool = False,
) -> list[ContractRow]:
    """Contracts visible to the current user, by contract number, after the given one.

    ``query`` narrows them to a contract number or showroom name that contains it;
    ``upload_target`` to the contracts the caller may add a version or a renewal to.

    Writes no audit row: the caller passes the page it actually returns to ``audit_listed``
    (a look-ahead row used for the cursor is not a read).
    """
    rows = await tx.fetch(
        _LIST_CONTRACTS,
        after_number,
        limit,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
        Permission.CONTRACT_ARCHIVE in principal.permissions,
        query,
        upload_target,
    )
    return [_contract(row) for row in rows]


async def audit_listed(tx: UserTransaction, contracts: list[ContractRow]) -> None:
    """Audit the returned page of a list request."""
    await _audit_read_all(tx, contracts, "list")


async def get_contract(
    tx: UserTransaction, principal: Principal, contract_id: UUID, operation: str = "get"
) -> ContractRow | None:
    """One contract if the current user may see it; otherwise None, whatever the reason."""
    row = await tx.fetchrow(
        _GET_CONTRACT,
        contract_id,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
        Permission.CONTRACT_ARCHIVE in principal.permissions,
    )
    if row is None:
        return None
    contract = _contract(row, int(row["page_count"]), bool(row["newer_version_pending"]))
    await _audit_read_all(tx, [contract], operation)
    return contract


@dataclass(frozen=True)
class ChunkHit:
    contract_id: UUID
    contract_number: str
    city_name_ar: str
    page: int
    text: str
    own_access: bool
    newer_version_pending: bool


@dataclass(frozen=True)
class SearchTuning:
    """How many candidates each arm brings and how they are fused (settings, phase6-plan 5)."""

    keyword_candidates: int  # chunks ranked by the tsvector after the cheap scan (F-108)
    depth: int  # length of each ranked list given to the fusion
    rrf_k: int
    keyword_weight: float
    vector_weight: float
    ef_search: int


# Keyword candidates (F-108). RLS decides which chunks exist for the caller; archived contracts
# are left out for everyone. $1: search terms (letters and digits only, from
# lease_rag.search.text.query_terms); quote_literal makes each a quoted tsquery word. Only the
# chunks of a contract's current version and run are searched (phase5b-plan 3), so a re-processed
# contract is not listed twice.
#
# Why two steps: under RLS the text-match operator is not leakproof, so its GIN index is never
# used (F-93) and every visible row is read. search_tsv is stored out of line (TOAST), and
# reading it for 50,000 rows alone costs about 250 ms. search_keys (migration 0026) is the
# chunk's lexemes as 32-bit hashes, small and stored in the row. Step 1 scans it once: for each
# visible current chunk, a bit mask of the query terms it holds. A chunk's score depends only on
# its mask, and a query has few distinct masks, so the term frequencies, the weights and the
# scores are computed per mask, not per (chunk, term) pair (at 50,000 chunks and six common words
# those pairs alone cost more than the target). Step 2 reads search_tsv for the best $3
# candidates only: it confirms the match (a hash can collide) and adds ts_rank_cd as the
# tie-break. At most 16 distinct terms count, in the order given: the mask is written out as
# one CASE per term slot, each slot's hashes an uncorrelated subquery computed once. That costs
# a few array tests per row; a per-row subquery over the terms cost about 3 microseconds a row.
#
# Ranking (unchanged from P-15): the sum over the matched query terms of
# ln(1 + matched chunks / chunks with the term), so a rare term (a contract number, a name)
# outweighs words every contract has; the rarest terms decide which chunks become candidates.
# The counts are taken over the rows the user may read (RLS), so the order tells nothing about
# other cities. Returns chunk IDs, best first, at most $2.
_KEYWORD_CANDIDATES = (
    "WITH given AS (SELECT t.term, min(t.ord) AS ord "
    "               FROM unnest($1::text[]) WITH ORDINALITY AS t(term, ord) GROUP BY t.term), "
    "hashed AS (SELECT g.term, g.ord, "
    "                  ARRAY(SELECT hashtext(l) FROM unnest(tsvector_to_array("
    "                          to_tsvector('simple'::regconfig, g.term))) AS l) AS keys "
    "           FROM given g), "
    "numbered AS (SELECT h.term, h.keys, (row_number() OVER (ORDER BY h.ord) - 1)::integer AS slot "
    "             FROM hashed h WHERE cardinality(h.keys) > 0), "
    "usable AS (SELECT term, keys, slot, (1::bigint << slot) AS bit "
    "           FROM numbered WHERE slot < 16), "
    "query AS (SELECT to_tsquery('simple'::regconfig, string_agg(quote_literal(term), ' | ')) "
    "                   AS q, "
    "                 (SELECT array_agg(DISTINCT k) FROM usable, unnest(usable.keys) AS k) AS keys "
    "          FROM usable), "
    # The current runs are one uncorrelated subquery: with "IS TRUE" around it the planner keeps
    # it as a hashed set built once, instead of a probe of contract_documents per chunk (that
    # probe cost more than the scan) or a join whose row estimate under RLS is far too low (it
    # chose a nested loop that ran past the statement timeout).
    "marked AS MATERIALIZED ("
    "  SELECT ch.id, NULLIF("
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 0) "
    "      THEN 1 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 1) "
    "      THEN 2 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 2) "
    "      THEN 4 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 3) "
    "      THEN 8 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 4) "
    "      THEN 16 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 5) "
    "      THEN 32 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 6) "
    "      THEN 64 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 7) "
    "      THEN 128 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 8) "
    "      THEN 256 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 9) "
    "      THEN 512 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 10) "
    "      THEN 1024 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 11) "
    "      THEN 2048 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 12) "
    "      THEN 4096 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 13) "
    "      THEN 8192 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 14) "
    "      THEN 16384 ELSE 0 END | "
    "    CASE WHEN ch.search_keys @> (SELECT keys FROM usable WHERE slot = 15) "
    "      THEN 32768 ELSE 0 END "
    "  , 0) AS mask "
    "  FROM app.contract_chunks ch "
    "  WHERE ch.search_keys && (SELECT keys FROM query) AND NOT ch.archived "
    # Narrows what RLS already allows, never widens it; NULL means every readable city.
    "    AND ($4::uuid[] IS NULL OR ch.city_id = ANY ($4)) "
    "    AND ((ch.document_id, ch.extraction_run_id) IN ("
    "           SELECT d.id, d.current_run_id FROM app.contract_documents d "
    "           WHERE d.is_current)) IS TRUE), "
    "masks AS (SELECT mask, count(*) AS n FROM marked WHERE mask IS NOT NULL GROUP BY mask), "
    "weights AS (SELECT u.bit, "
    "                   ln(1 + (SELECT sum(n) FROM masks)::float8 / sum(m.n)) AS weight "
    "            FROM usable u JOIN masks m ON m.mask & u.bit <> 0 GROUP BY u.bit), "
    "scores AS (SELECT m.mask, sum(w.weight) AS score "
    "           FROM masks m JOIN weights w ON m.mask & w.bit <> 0 GROUP BY m.mask), "
    "candidates AS (SELECT k.id, s.score FROM marked k JOIN scores s ON s.mask = k.mask "
    "               ORDER BY s.score DESC, k.id LIMIT $3) "
    "SELECT c.id "
    "FROM candidates c "
    "JOIN app.contract_chunks ch ON ch.id = c.id "
    "JOIN app.contracts co ON co.id = ch.contract_id "
    "CROSS JOIN query "
    "WHERE ch.search_tsv @@ query.q "
    "ORDER BY c.score DESC, ts_rank_cd(ch.search_tsv, query.q) DESC, co.contract_number, "
    "         ch.chunk_index "
    "LIMIT $2"
)

# Vector candidates: the nearest current chunks by cosine distance, under the same RLS policy as
# the chunks (migration 0025). The HNSW index yields rows in distance order and the policy
# filters them; hnsw.iterative_scan (set for this transaction only) keeps scanning until $2 rows
# have passed. $1: the query vector as a pgvector literal (lease_rag.infrastructure.vectors).
_VECTOR_CANDIDATES = (
    "SELECT e.chunk_id "
    "FROM app.chunk_embeddings e "
    "WHERE NOT e.archived "
    "  AND ($3::uuid[] IS NULL OR e.city_id = ANY ($3)) "
    "  AND EXISTS (SELECT 1 FROM app.contract_documents d "
    "              WHERE d.id = e.document_id AND d.is_current "
    "                AND d.current_run_id = e.extraction_run_id) "
    "ORDER BY e.embedding OPERATOR(ext.<=>) $1::ext.vector "
    "LIMIT $2"
)
# Transaction-local (third argument true): the next transaction on the pooled connection starts
# from the server defaults again.
_VECTOR_SCAN_SETTINGS = (
    "SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true), "
    "       set_config('hnsw.ef_search', $1::text, true)"
)

# What the response shows for the chosen chunks, read again under RLS. own_access as in
# _LIST_CONTRACTS ($2 user, $3 assign_city); archived rows never reach it.
# newer_version_pending: a version with a higher number than the current one is registered
# (queued, failed, without text, or waiting for a decision) and was not rejected.
_CHUNK_DETAILS = (
    "SELECT ch.id, ch.contract_id, c.contract_number, ci.name_ar AS city_name_ar, ch.page_from, "
    "       ch.text, "
    "(c.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = $2) "
    " OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid AND $3::boolean)) "
    "  AS own_access, "
    "EXISTS (SELECT 1 FROM app.contract_documents n WHERE n.contract_id = ch.contract_id "
    "        AND n.rejected_at IS NULL "
    "        AND n.version > COALESCE((SELECT o.version FROM app.contract_documents o "
    "                                  WHERE o.contract_id = ch.contract_id AND o.is_current), 0)) "
    "  AS newer_version_pending "
    "FROM app.contract_chunks ch "
    "JOIN app.contracts c ON c.id = ch.contract_id "
    "JOIN app.cities ci ON ci.id = c.city_id "
    "WHERE ch.id = ANY($1::uuid[]) AND NOT ch.archived "
    # Read again: a version promoted between the candidate statements and this one must not
    # bring back a chunk of the version it replaced (review of #25).
    "  AND EXISTS (SELECT 1 FROM app.contract_documents d WHERE d.id = ch.document_id "
    "              AND d.is_current AND d.current_run_id = ch.extraction_run_id)"
)


async def keyword_candidates(
    tx: UserTransaction,
    terms: list[str],
    depth: int,
    candidates: int,
    city_ids: list[UUID] | None = None,
) -> list[UUID]:
    """The best keyword matches the current user may read, best first."""
    if not terms:
        return []
    rows = await tx.fetch(_KEYWORD_CANDIDATES, terms, depth, max(depth, candidates), city_ids)
    return [row["id"] for row in rows]


async def vector_candidates(
    tx: UserTransaction,
    vector_literal: str,
    depth: int,
    ef_search: int,
    city_ids: list[UUID] | None = None,
) -> list[UUID]:
    """The nearest chunks the current user may read, nearest first."""
    await tx.execute(_VECTOR_SCAN_SETTINGS, str(max(ef_search, depth)))
    rows = await tx.fetch(_VECTOR_CANDIDATES, vector_literal, depth, city_ids)
    return [row["chunk_id"] for row in rows]


async def chunk_hits(
    tx: UserTransaction, principal: Principal, chunk_ids: list[UUID]
) -> list[ChunkHit]:
    """The chunks in the given order, as far as the current user may read them. Audits reads
    that only contract:read_all allowed (OPEN-16), once per contract."""
    if not chunk_ids:
        return []
    rows = await tx.fetch(
        _CHUNK_DETAILS,
        chunk_ids,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
    )
    by_id = {row["id"]: row for row in rows}
    hits = [
        ChunkHit(
            row["contract_id"],
            row["contract_number"],
            row["city_name_ar"],
            row["page_from"],
            row["text"],
            row["own_access"],
            row["newer_version_pending"],
        )
        for row in (by_id[chunk_id] for chunk_id in chunk_ids if chunk_id in by_id)
    ]
    only_read_all = sorted({hit.contract_id for hit in hits if not hit.own_access})
    if only_read_all:
        await tx.execute(_AUDIT_READ_ALL, tx.user_id, only_read_all, "search")
    return hits


async def search_chunks(
    tx: UserTransaction,
    principal: Principal,
    terms: list[str],
    limit: int,
    tuning: SearchTuning,
    vector_literal: str | Awaitable[str | None] | None = None,
    city_ids: list[UUID] | None = None,
) -> list[ChunkHit]:
    """The best-matching chunks the current user may read: keyword candidates alone, or fused
    with vector candidates when a query vector is given (Reciprocal Rank Fusion).

    ``vector_literal`` may be a pending task (F-118): the query embedding then runs while the
    keyword statement runs, and is awaited only after it.

    ``city_ids`` narrows the search to those cities inside RLS (None: every readable city)."""
    keyword = await keyword_candidates(
        tx, terms, max(limit, tuning.depth), tuning.keyword_candidates, city_ids
    )
    if vector_literal is not None and not isinstance(vector_literal, str):
        vector_literal = await vector_literal
    if vector_literal is None:
        return await chunk_hits(tx, principal, keyword[:limit])
    vector = await vector_candidates(
        tx, vector_literal, max(limit, tuning.depth), tuning.ef_search, city_ids
    )
    chosen = fuse(
        [Ranking(keyword, tuning.keyword_weight), Ranking(vector, tuning.vector_weight)],
        tuning.rrf_k,
        limit,
    )
    return await chunk_hits(tx, principal, chosen)


# ---------------------------------------------------------------- passwords (P-18)
# The actor comes from the transaction context (authz._actor), never from an argument.


async def password_change_required(tx: UserTransaction, user_id: UUID) -> bool:
    return bool(await tx.fetchval("SELECT authz.password_change_required($1)", user_id))


async def own_password_credentials(tx: UserTransaction) -> tuple[str, str] | None:
    """The actor's login name and stored hash; None without a password. Never logged."""
    row = await tx.fetchrow(
        "SELECT login_name, password_hash FROM authz.own_password_credentials()"
    )
    return None if row is None else (row["login_name"], row["password_hash"])


async def change_own_password(tx: UserTransaction, password_hash: str, verified_hash: str) -> str:
    """Written only while ``verified_hash`` (the hash the current password was checked
    against) is still stored; else 'rejected:password_changed'."""
    return str(
        await tx.fetchval("SELECT authz.change_own_password($1, $2)", password_hash, verified_hash)
    )


async def set_password(
    tx: UserTransaction, user_id: UUID, login_name: str, password_hash: str
) -> str:
    return str(
        await tx.fetchval(
            "SELECT authz.set_password($1, $2, $3)", user_id, login_name, password_hash
        )
    )


# ---------------------------------------------------------------- chat tools (P-19)
# The facts the chat tools filter on: one row per contract the caller may read (RLS), not
# archived, with the derived status (as _LIST_CONTRACTS), the city, the term, and three fields of
# the CURRENT document version: annual rent (parsed to a number), lessee, unit number. Every
# filter is a parameter ($1-$10); NULL means "no filter". own_access as _LIST_CONTRACTS ($11:
# user, $12: holds contract:assign_city). No SQL text depends on the request.
# One statement: the matching rows (sorted by $14 among fixed CASE branches, unknown values by
# number; at most $13) and, as window aggregates computed before the LIMIT, the count and rent
# totals over EVERY matching row.
# The rent is the confirmed one (c.annual_rent, empty when confirmed as "not stated") once the
# terms are confirmed (P-21); before that, the rent extracted by the current run.
_FACTS = (
    "WITH f AS ("
    " SELECT c.id, c.contract_number, COALESCE(c.effective_from, fs.day) AS effective_from, "
    "  COALESCE(c.effective_to, fe.day) AS effective_to, "
    "  ci.id AS city_id, ci.name_ar AS city_name_ar, "
    "  CASE WHEN c.id IN (SELECT authz.renewed_contracts()) THEN 'renewed' "
    "       WHEN COALESCE(c.effective_to, fe.day) < CURRENT_DATE THEN 'expired' "
    "       ELSE 'active' END AS status, "
    "  (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = $11) "
    "   OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid AND $12::boolean)) "
    "    AS own_access, "
    "  CASE WHEN c.terms_confirmed_at IS NOT NULL THEN c.annual_rent ELSE "
    "  (SELECT substring(translate(replace(replace(cf.value_text, ',', ''), '٬', ''), "
    "                              '٠١٢٣٤٥٦٧٨٩', '0123456789') "
    "                    FROM '[0-9]+(?:\\.[0-9]+)?')::numeric "
    "   FROM app.contract_fields cf JOIN app.contract_documents d "
    "     ON d.id = cf.document_id AND d.is_current "
    "     AND cf.extraction_run_id = d.current_run_id "
    "   WHERE cf.contract_id = c.id AND cf.field_name = 'annual_rent' "
    "   ORDER BY cf.confidence DESC, cf.id LIMIT 1) END AS annual_rent, "
    "  (SELECT cf.value_text FROM app.contract_fields cf JOIN app.contract_documents d "
    "     ON d.id = cf.document_id AND d.is_current "
    "   WHERE cf.contract_id = c.id AND cf.field_name = 'lessee_name' "
    "   ORDER BY cf.confidence DESC, cf.id LIMIT 1) AS lessee_name, "
    "  (SELECT cf.value_text FROM app.contract_fields cf JOIN app.contract_documents d "
    "     ON d.id = cf.document_id AND d.is_current "
    "   WHERE cf.contract_id = c.id AND cf.field_name = 'unit_number' "
    "   ORDER BY cf.confidence DESC, cf.id LIMIT 1) AS unit_number, "
    # P-22: the name the contracts list shows (the suggestion while the contract has none).
    "  COALESCE(c.showroom_name, (SELECT sd.showroom_suggested "
    "    FROM app.contract_documents sd WHERE sd.contract_id = c.id AND sd.is_current)) "
    "    AS showroom_name "
    " FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
    " LEFT JOIN LATERAL (SELECT ef.value_text::date AS day FROM app.contract_fields ef "
    "   JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "     AND ef.extraction_run_id = ed.current_run_id "
    "   WHERE ef.contract_id = c.id AND ef.field_name = 'start_date_gregorian' "
    "     AND c.terms_confirmed_at IS NULL "
    "     AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "   ORDER BY ef.confidence DESC, ef.id LIMIT 1) fs ON true "
    " LEFT JOIN LATERAL (SELECT ef.value_text::date AS day FROM app.contract_fields ef "
    "   JOIN app.contract_documents ed ON ed.id = ef.document_id AND ed.is_current "
    "     AND ef.extraction_run_id = ed.current_run_id "
    "   WHERE ef.contract_id = c.id AND ef.field_name = 'end_date_gregorian' "
    "     AND c.terms_confirmed_at IS NULL "
    "     AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "   ORDER BY ef.confidence DESC, ef.id LIMIT 1) fe ON true "
    " WHERE NOT c.archived"
    "), m AS ("
    " SELECT * FROM f "
    # $1: the statuses asked for (a closed list, validated by the caller); NULL is every one.
    " WHERE ($1::text[] IS NULL OR f.status = ANY ($1)) "
    "   AND ($2::uuid[] IS NULL OR f.city_id = ANY ($2)) "
    "   AND ($3::date IS NULL OR f.effective_from >= $3) "
    "   AND ($4::date IS NULL OR f.effective_from <= $4) "
    "   AND ($5::date IS NULL OR f.effective_to >= $5) "
    "   AND ($6::date IS NULL OR f.effective_to <= $6) "
    "   AND ($7::numeric IS NULL OR f.annual_rent >= $7) "
    "   AND ($8::numeric IS NULL OR f.annual_rent <= $8) "
    "   AND ($9::text IS NULL OR f.lessee_name ILIKE '%' || $9 || '%' ESCAPE '\\') "
    "   AND ($10::text IS NULL OR f.unit_number ILIKE '%' || $10 || '%' ESCAPE '\\')"
    # P-22: "contains", on both sides folded as city names are (0007: lower case, alef forms,
    # alef maqsura, ta marbuta, no diacritics or tatweel, single spaces). The typed text is
    # folded first and its LIKE wildcards escaped after; a text that folds to nothing matches
    # nothing. Under RLS like the rest: a showroom of a city the caller cannot read is not found.
    "   AND ($15::text IS NULL OR (SELECT q.k <> '' AND "
    "     btrim(regexp_replace(regexp_replace(translate(lower(f.showroom_name), "
    "       'أإآىة', 'ااايه'), '[\\u064B-\\u0652\\u0640]', '', 'g'), '\\s+', ' ', 'g')) "
    "     LIKE '%' || replace(replace(replace(q.k, '\\', '\\\\'), '%', '\\%'), '_', '\\_') "
    "          || '%' ESCAPE '\\' "
    "     FROM (SELECT btrim(regexp_replace(regexp_replace(translate(lower($15::text), "
    "       'أإآىة', 'ااايه'), '[\\u064B-\\u0652\\u0640]', '', 'g'), '\\s+', ' ', 'g')) "
    "       AS k) q))"
    ") "
    "SELECT m.*, count(*) OVER () AS total_n, count(m.annual_rent) OVER () AS total_with_rent, "
    "  min(m.annual_rent) OVER () AS total_min, max(m.annual_rent) OVER () AS total_max, "
    "  round(avg(m.annual_rent) OVER (), 2) AS total_avg, sum(m.annual_rent) OVER () AS total_sum, "
    # The count per status comes from this statement too: the total is never a sum made
    # elsewhere (Architect, 2026-12-27).
    "  count(*) FILTER (WHERE m.status = 'active') OVER () AS total_active, "
    "  count(*) FILTER (WHERE m.status = 'expired') OVER () AS total_expired, "
    "  count(*) FILTER (WHERE m.status = 'renewed') OVER () AS total_renewed, "
    "  array_agg(m.id) FILTER (WHERE NOT m.own_access) OVER () AS read_all_ids "
    "FROM m ORDER BY "
    "  CASE WHEN $14 = 'end_date_asc' THEN m.effective_to END ASC NULLS LAST, "
    "  CASE WHEN $14 = 'end_date_desc' THEN m.effective_to END DESC NULLS LAST, "
    "  CASE WHEN $14 = 'start_date_asc' THEN m.effective_from END ASC NULLS LAST, "
    "  CASE WHEN $14 = 'start_date_desc' THEN m.effective_from END DESC NULLS LAST, "
    "  CASE WHEN $14 = 'rent_asc' THEN m.annual_rent END ASC NULLS LAST, "
    "  CASE WHEN $14 = 'rent_desc' THEN m.annual_rent END DESC NULLS LAST, "
    "  CASE WHEN $14 = 'contract_number_desc' THEN m.contract_number END DESC, "
    "  m.contract_number ASC "
    "LIMIT $13"
)
FACT_ROWS_CAP: Final = 50
# The statuses the statement derives, in the order they are shown.
FACT_STATUSES: Final = ("active", "expired", "renewed")


@dataclass(frozen=True)
class FactFilters:
    """Validated, normalized filters of the chat tools (``lease_rag.chat.tools``)."""

    # A subset of FACT_STATUSES, in that order; None is every status.
    statuses: tuple[str, ...] | None = None
    city_ids: list[UUID] | None = None
    start_from: datetime.date | None = None
    start_to: datetime.date | None = None
    end_from: datetime.date | None = None
    end_to: datetime.date | None = None
    rent_min: float | None = None
    rent_max: float | None = None
    tenant: str | None = None  # already escaped for ILIKE
    property: str | None = None  # already escaped for ILIKE
    showroom: str | None = None  # as typed; folded and escaped in the statement


@dataclass(frozen=True)
class FactRow:
    contract_id: UUID
    contract_number: str
    city_name_ar: str
    status: str
    effective_from: datetime.date | None
    effective_to: datetime.date | None
    annual_rent: float | None
    lessee_name: str | None
    unit_number: str | None
    own_access: bool
    showroom_name: str | None = None


def _fact_arguments(
    tx: UserTransaction, principal: Principal, filters: FactFilters
) -> tuple[object, ...]:
    return (
        None if filters.statuses is None else list(filters.statuses),
        filters.city_ids,
        filters.start_from,
        filters.start_to,
        filters.end_from,
        filters.end_to,
        filters.rent_min,
        filters.rent_max,
        filters.tenant,
        filters.property,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
    )


@dataclass(frozen=True)
class FactTotals:
    """Over every matching contract the caller may read, not only the rows returned."""

    count: int
    with_rent: int
    min: float | None
    max: float | None
    avg: float | None
    sum: float | None
    # Every status of FACT_STATUSES, from the same statement as ``count`` (they add up to it).
    by_status: dict[str, int] = field(default_factory=dict)


async def contract_facts(
    tx: UserTransaction,
    principal: Principal,
    filters: FactFilters,
    sort: str,
    limit: int,
    *,
    audit_totals: bool = True,
) -> tuple[list[FactRow], FactTotals]:
    """Up to ``limit`` (at most 50) contracts the caller may read that match the filters, and
    the totals over all matching ones. Audits (operation ``chat``) every contract that only
    contract:read_all allowed and that was read: the returned rows, and with ``audit_totals``
    every contract counted in the totals too, beyond the row limit (CodeRabbit #41)."""
    rows = await tx.fetch(
        _FACTS,
        *_fact_arguments(tx, principal, filters),
        min(limit, FACT_ROWS_CAP),
        sort,
        filters.showroom,
    )
    facts = [
        FactRow(
            row["id"],
            row["contract_number"],
            row["city_name_ar"],
            row["status"],
            row["effective_from"],
            row["effective_to"],
            None if row["annual_rent"] is None else float(row["annual_rent"]),
            row["lessee_name"],
            row["unit_number"],
            row["own_access"],
            row["showroom_name"],
        )
        for row in rows
    ]
    only_read_all = sorted({f.contract_id for f in facts if not f.own_access})
    if audit_totals and rows and rows[0]["read_all_ids"]:
        only_read_all = sorted(set(rows[0]["read_all_ids"]))
    if only_read_all:
        await tx.execute(_AUDIT_READ_ALL, tx.user_id, only_read_all, "chat")
    if not rows:
        return facts, FactTotals(0, 0, None, None, None, None, dict.fromkeys(FACT_STATUSES, 0))
    first = rows[0]

    def number(key: str) -> float | None:
        return None if first[key] is None else float(first[key])

    totals = FactTotals(
        int(first["total_n"]),
        int(first["total_with_rent"]),
        number("total_min"),
        number("total_max"),
        number("total_avg"),
        number("total_sum"),
        {status: int(first[f"total_{status}"]) for status in FACT_STATUSES},
    )
    return facts, totals


async def contract_field_values(
    tx: UserTransaction, principal: Principal, contract_id: UUID
) -> list[tuple[str, str, int]]:
    """The extracted fields (name, value, page) of the current version of one contract the
    caller may read; empty when it may not (or has none). Audited like get_contract. When the
    contract has fields and a showroom name (P-22), the name comes first as ``showroom_name``
    with page 0: it is the name the contracts list shows, not a value read from a page."""
    contract = await get_contract(tx, principal, contract_id, "chat")
    if contract is None or contract.archived:
        return []
    rows = await tx.fetch(
        "SELECT DISTINCT ON (cf.field_name) cf.field_name, cf.value_text, cf.page_number "
        "FROM app.contract_fields cf JOIN app.contract_documents d "
        "  ON d.id = cf.document_id AND d.is_current "
        "WHERE cf.contract_id = $1 "
        "ORDER BY cf.field_name, cf.confidence DESC, cf.id",
        contract_id,
    )
    fields = [(row["field_name"], row["value_text"], int(row["page_number"])) for row in rows]
    if fields and contract.showroom_name:
        fields.insert(0, ("showroom_name", contract.showroom_name, 0))
    return fields
