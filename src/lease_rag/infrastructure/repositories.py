"""Queries of the API. Every function takes a ``UserTransaction``: there is no unscoped lookup.

The statements carry no access condition of their own. Which rows exist for the caller is
decided by the RLS policies under the user context of the transaction; a row the user may not
see is simply not there (so "missing" and "forbidden" cannot differ).
"""

import datetime
from dataclasses import dataclass
from uuid import UUID

from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.db import Row, UserTransaction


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


# status is derived, never stored (OPEN-24): renewed when a contract with a confirmed number
# renews this one (authz.is_renewed answers that also when the caller cannot read the renewing
# contract), else expired when the end date has passed, else active. The stored column
# contracts.status is not read.
# renewed_by_*: the renewing contract, read here under RLS, so it is NULL for a caller who
# cannot read it. Written out in both statements (c is the contract).
# own_access: whether the caller could read the contract without contract:read_all, i.e. the
# other branches of the ARCHIVE_AWARE_SELECT policy (0014) over the caller's own rows ($3: user,
# $4: holds contract:assign_city, $5: holds contract:archive, from the loaded principal). RLS
# already decided that the row is visible; this column only decides whether the read is audited.
_LIST_CONTRACTS = (
    "SELECT c.id, c.contract_number, c.effective_from, c.effective_to, c.archived, "
    "CASE WHEN authz.is_renewed(c.id) THEN 'renewed' "
    "     WHEN c.effective_to < CURRENT_DATE THEN 'expired' ELSE 'active' END AS status, "
    "r.id AS renewed_by_id, r.contract_number AS renewed_by_number, "
    "r.own_access AS renewed_by_own, "
    "ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $3) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $4::boolean))) "
    " OR (c.archived AND $5::boolean)) AS own_access "
    "FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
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
    "ORDER BY c.contract_number LIMIT $2"
)
# newer_version_pending: a version with a higher number than the contract's current one exists
# (or any version, while none is current). Read under RLS: the documents of a contract follow
# the contract's policy. Written out in both statements (c is the contract).
# Same own_access rule ($2: user, $3: assign_city, $4: archive). Pages belong to a document
# version; the count is the current version's (F-88), zero while no version is current.
_GET_CONTRACT = (
    "SELECT c.id, c.contract_number, c.effective_from, c.effective_to, c.archived, "
    "CASE WHEN authz.is_renewed(c.id) THEN 'renewed' "
    "     WHEN c.effective_to < CURRENT_DATE THEN 'expired' ELSE 'active' END AS status, "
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
    "        AND n.version > COALESCE((SELECT o.version FROM app.contract_documents o "
    "                                  WHERE o.contract_id = c.id AND o.is_current), 0)) "
    "  AS newer_version_pending "
    "FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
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
        renewed_by=None
        if row["renewed_by_id"] is None
        else RenewalRow(
            row["renewed_by_id"], row["renewed_by_number"], bool(row["renewed_by_own"])
        ),
    )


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


async def list_contracts(
    tx: UserTransaction, principal: Principal, after_number: str | None, limit: int
) -> list[ContractRow]:
    """Contracts visible to the current user, by contract number, after the given one.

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
    )
    return [_contract(row) for row in rows]


async def audit_listed(tx: UserTransaction, contracts: list[ContractRow]) -> None:
    """Audit the returned page of a list request."""
    await _audit_read_all(tx, contracts, "list")


async def get_contract(
    tx: UserTransaction, principal: Principal, contract_id: UUID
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
    await _audit_read_all(tx, [contract], "get")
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


# Keyword search over chunks. RLS decides which chunks exist for the caller; archived contracts
# are left out for everyone. $1: search terms (letters and digits only, from
# lease_rag.search.text.query_terms) joined into one OR query; quote_literal makes each a quoted
# tsquery word. Only the chunks of a contract's current version and run are searched, so a
# re-processed contract is not listed twice. own_access as in _LIST_CONTRACTS ($3 user, $4
# assign_city); archived rows never reach it. newer_version_pending: a version with a higher
# number than the current one is registered (queued, failed, or without text).
# Ranking: the sum over the matched query terms of ln(1 + matched chunks / chunks with the term),
# so a rare term (a contract number, a name) outweighs words every contract has; ts_rank_cd
# (frequency and proximity) breaks ties. The counts are taken over the rows the user may read
# (RLS), so the order tells nothing about other cities.
_SEARCH_CHUNKS = (
    "WITH terms AS (SELECT DISTINCT t.term, to_tsquery('simple'::regconfig, quote_literal(t.term)) "
    "                 AS q FROM unnest($1::text[]) AS t(term)), "
    "query AS (SELECT to_tsquery('simple'::regconfig, string_agg(quote_literal(term), ' | ')) "
    "            AS q FROM terms), "
    "matched AS (SELECT ch.id, ch.contract_id, ch.chunk_index, "
    "                   ts_rank_cd(ch.search_tsv, query.q) AS density, ch.search_tsv "
    "            FROM query, app.contract_chunks ch "
    # A scalar subquery, so the GIN index takes the query as its condition.
    "            WHERE ch.search_tsv @@ (SELECT q FROM query) AND NOT ch.archived "
    # The current passages (phase5b-plan 3): the chunks of the current run of the contract's
    # current document version, as the loader recorded them. Chunks of other versions and runs
    # stay stored and are never returned.
    "              AND EXISTS ("
    "                SELECT 1 FROM app.contract_documents d "
    "                WHERE d.id = ch.document_id AND d.is_current "
    "                  AND d.current_run_id = ch.extraction_run_id)), "
    # One pass over the matched chunks (F-93): each (chunk, term) pair carries what the ranking
    # needs, the weight of a term comes from a window over its pairs, and the passage text is
    # read for the returned rows only. Joining the matched chunks to their scores made the
    # statement quadratic in the number of matched chunks.
    "pairs AS (SELECT m.id, m.contract_id, m.chunk_index, m.density, terms.term "
    "          FROM matched m JOIN terms ON m.search_tsv @@ terms.q), "
    "weighted AS (SELECT p.id, p.contract_id, p.chunk_index, p.density, "
    "                    ln(1 + (SELECT count(*) FROM matched)::float8 "
    "                           / count(*) OVER (PARTITION BY p.term)) AS weight "
    "             FROM pairs p), "
    "scores AS (SELECT w.id, w.contract_id, w.chunk_index, w.density, sum(w.weight) AS score "
    "           FROM weighted w GROUP BY w.id, w.contract_id, w.chunk_index, w.density), "
    "best AS (SELECT s.id, s.contract_id, s.chunk_index, s.density, s.score, "
    "                c.contract_number, c.city_id "
    "         FROM scores s JOIN app.contracts c ON c.id = s.contract_id "
    "         ORDER BY s.score DESC, s.density DESC, c.contract_number, s.chunk_index "
    "         LIMIT $2) "
    "SELECT b.contract_id, b.contract_number, ci.name_ar AS city_name_ar, ch.page_from, ch.text, "
    "(b.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = $3) "
    " OR (b.city_id = '00000000-0000-0000-0000-000000000001'::uuid AND $4::boolean)) "
    "  AS own_access, "
    "EXISTS (SELECT 1 FROM app.contract_documents n WHERE n.contract_id = b.contract_id "
    "        AND n.version > COALESCE((SELECT o.version FROM app.contract_documents o "
    "                                  WHERE o.contract_id = b.contract_id AND o.is_current), 0)) "
    "  AS newer_version_pending "
    "FROM best b "
    "JOIN app.contract_chunks ch ON ch.id = b.id "
    "JOIN app.cities ci ON ci.id = b.city_id "
    "ORDER BY b.score DESC, b.density DESC, b.contract_number, b.chunk_index"
)


async def search_chunks(
    tx: UserTransaction, principal: Principal, terms: list[str], limit: int
) -> list[ChunkHit]:
    """The best-matching chunks the current user may read. Audits reads that only
    contract:read_all allowed (OPEN-16), once per contract."""
    if not terms:
        return []
    rows = await tx.fetch(
        _SEARCH_CHUNKS,
        terms,
        limit,
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
    )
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
        for row in rows
    ]
    only_read_all = sorted({hit.contract_id for hit in hits if not hit.own_access})
    if only_read_all:
        await tx.execute(_AUDIT_READ_ALL, tx.user_id, only_read_all, "search")
    return hits
