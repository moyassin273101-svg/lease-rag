"""Queries of the API. Every function takes a ``UserTransaction``: there is no unscoped lookup.

The statements carry no access condition of their own. Which rows exist for the caller is
decided by the RLS policies under the user context of the transaction; a row the user may not
see is simply not there (so "missing" and "forbidden" cannot differ).
"""

import datetime
from dataclasses import dataclass
from uuid import UUID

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
    page_count: int | None = None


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


_LIST_CONTRACTS = (
    "SELECT c.id, c.contract_number, c.status, c.effective_from, c.effective_to, "
    "ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar "
    "FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
    "WHERE ($1::text IS NULL OR c.contract_number > $1) "
    "ORDER BY c.contract_number LIMIT $2"
)
_GET_CONTRACT = (
    "SELECT c.id, c.contract_number, c.status, c.effective_from, c.effective_to, "
    "ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    "(SELECT count(*) FROM app.contract_pages p WHERE p.contract_id = c.id) AS page_count "
    "FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id WHERE c.id = $1"
)


def _contract(row: Row, page_count: int | None = None) -> ContractRow:
    return ContractRow(
        id=row["id"],
        contract_number=row["contract_number"],
        status=row["status"],
        effective_from=row["effective_from"],
        effective_to=row["effective_to"],
        city=CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
        page_count=page_count,
    )


async def list_contracts(
    tx: UserTransaction, after_number: str | None, limit: int
) -> list[ContractRow]:
    """Contracts visible to the current user, by contract number, after the given one."""
    rows = await tx.fetch(_LIST_CONTRACTS, after_number, limit)
    return [_contract(row) for row in rows]


async def get_contract(tx: UserTransaction, contract_id: UUID) -> ContractRow | None:
    """One contract if the current user may see it; otherwise None, whatever the reason."""
    row = await tx.fetchrow(_GET_CONTRACT, contract_id)
    return None if row is None else _contract(row, int(row["page_count"]))
