"""The admin contracts table (P-23, GET /api/admin/contracts).

Read in the caller's transaction: which contracts exist for the caller is decided by RLS, as in
``repositories``; the statements here add filters, an order and a page, never an access rule.
Each statement is a constant: the eight orders are built once at import time from fixed
fragments, and nothing of a request is ever put into the SQL text (CLAUDE.md rule 9).

The derived values follow the rules written beside ``_LIST_CONTRACTS`` and ``_TERMS_QUEUE``
(dates, showroom name, status, own_access, needs_review). They are repeated here because the
table filters and sorts by them; a test compares the table with those lists.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import Final
from uuid import UUID

from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.db import Row, UserTransaction
from lease_rag.infrastructure.repositories import (
    CityRow,
    Principal,
    RenewalRow,
    audit_read_all,
)

SortKey = str | datetime.date | Decimal | datetime.datetime | None

# Sort name of the API -> (column of the filtered rows, its SQL type).
SORTS: Final[dict[str, tuple[str, str]]] = {
    "contract_number": ("f.contract_number", "text"),
    "effective_to": ("f.effective_to", "date"),
    "annual_rent": ("f.annual_rent", "numeric"),
    "created_at": ("f.created_at", "timestamptz"),
}

# $1: user, $2: holds contract:assign_city, $3: holds contract:archive (own_access, as in
# repositories). $4: city, $5: status, $6: confirmation, $7: text looked for (NULL: no filter).
# $8: a cursor was given, $9: its sort value, $10: its contract ID, $11: rows to return.
# cur: the contract's current document version, when it has one (at most one is current).
_TEMPLATE: Final = (
    "WITH base AS ("
    " SELECT c.id, c.contract_number, c.city_id, c.archived, c.created_at, "
    "  COALESCE(c.effective_from, fs.day) AS effective_from, "
    "  COALESCE(c.effective_to, fe.day) AS effective_to, "
    "  (c.effective_from IS NULL AND fs.day IS NOT NULL AND NOT fs.verified) "
    "    AS from_unconfirmed, "
    "  (c.effective_to IS NULL AND fe.day IS NOT NULL AND NOT fe.verified) AS to_unconfirmed, "
    "  COALESCE(c.showroom_name, cur.showroom_suggested) AS showroom_name, "
    "  (c.showroom_name IS NULL AND cur.showroom_suggested IS NOT NULL) "
    "    AS showroom_unconfirmed, "
    "  CASE WHEN c.id IN (SELECT authz.renewed_contracts()) THEN 'renewed' "
    "       WHEN COALESCE(c.effective_to, fe.day) < CURRENT_DATE THEN 'expired' "
    "       ELSE 'active' END AS status, "
    # Confirmed values only: nothing of an extraction is shown as a term here.
    "  c.start_hijri, c.end_hijri, "
    "  CASE WHEN c.terms_confirmed_at IS NOT NULL THEN c.annual_rent END AS annual_rent, "
    "  c.end_not_stated, c.rent_not_stated, c.number_confirmed_at, c.terms_confirmed_at, "
    "  CASE WHEN c.number_confirmed_at IS NULL THEN 'pending' "
    "       WHEN c.terms_confirmed_at IS NULL THEN 'terms_unconfirmed' "
    # needs_review, the rule of _TERMS_QUEUE: a later run read a different value, or the
    # current version came under another file name than the one the terms were confirmed beside.
    "       WHEN (cur.current_run_id IS DISTINCT FROM c.terms_confirmed_run_id AND EXISTS ("
    "              SELECT 1 FROM app.contract_fields x "
    "              WHERE x.document_id = cur.id AND x.extraction_run_id = cur.current_run_id "
    "                AND CASE x.field_name "
    "                  WHEN 'start_date_gregorian' THEN x.value_text IS DISTINCT FROM "
    "                    to_char(c.effective_from, 'YYYY-MM-DD') "
    "                  WHEN 'end_date_gregorian' THEN x.value_text IS DISTINCT FROM "
    "                    to_char(c.effective_to, 'YYYY-MM-DD') "
    "                  WHEN 'start_date_hijri' THEN x.value_text IS DISTINCT FROM c.start_hijri "
    "                  WHEN 'end_date_hijri' THEN x.value_text IS DISTINCT FROM c.end_hijri "
    "                  WHEN 'annual_rent' THEN CASE "
    "                    WHEN x.value_text ~ '^[0-9]{1,12}(\\.[0-9]{1,2})?$' "
    "                    THEN x.value_text::numeric IS DISTINCT FROM c.annual_rent "
    "                    ELSE false END "
    "                  ELSE false END)) "
    "            OR (cur.showroom_suggested IS NOT NULL "
    "                AND cur.showroom_suggested IS DISTINCT FROM c.showroom_name "
    "                AND cur.showroom_suggested IS DISTINCT FROM c.showroom_seen) "
    "         THEN 'needs_review' "
    "       ELSE 'confirmed' END AS confirmation, "
    "  cur.id AS cur_id, cur.current_run_id AS cur_run, COALESCE(cur.version, 0) AS version, "
    "  ((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                      WHERE uc.user_id = $1) "
    "                        OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                            AND $2::boolean))) "
    "   OR (c.archived AND $3::boolean)) AS own_access "
    " FROM app.contracts c "
    " LEFT JOIN app.contract_documents cur ON cur.contract_id = c.id AND cur.is_current "
    " LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "   FROM app.contract_fields ef "
    "   WHERE ef.contract_id = c.id AND ef.document_id = cur.id "
    "     AND ef.extraction_run_id = cur.current_run_id "
    "     AND ef.field_name = 'start_date_gregorian' AND c.terms_confirmed_at IS NULL "
    "     AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "   ORDER BY ef.confidence DESC, ef.id LIMIT 1) fs ON true "
    " LEFT JOIN LATERAL (SELECT ef.value_text::date AS day, ef.verified "
    "   FROM app.contract_fields ef "
    "   WHERE ef.contract_id = c.id AND ef.document_id = cur.id "
    "     AND ef.extraction_run_id = cur.current_run_id "
    "     AND ef.field_name = 'end_date_gregorian' AND c.terms_confirmed_at IS NULL "
    "     AND ef.value_text ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' "
    "   ORDER BY ef.confidence DESC, ef.id LIMIT 1) fe ON true), "
    "f AS ("
    " SELECT b.* FROM base b "
    " WHERE ($4::uuid IS NULL OR b.city_id = $4) "
    "   AND ($5::text IS NULL OR b.status = $5) "
    "   AND ($6::text IS NULL OR b.confirmation = $6) "
    # Both sides folded by authz.fold_search; position() reads the text as plain characters;
    # a text that folds to nothing matches nothing.
    "   AND ($7::text IS NULL OR (authz.fold_search($7) <> '' AND ("
    "     position(authz.fold_search($7) IN authz.fold_search(b.contract_number)) > 0 "
    "     OR position(authz.fold_search($7) IN authz.fold_search(b.showroom_name)) > 0)))) "
    # One row at least: the total is returned also when the page is empty.
    "SELECT t.total, p.* FROM (SELECT count(*) AS total FROM f) t LEFT JOIN LATERAL ("
    " SELECT f.*, {sort} AS sort_value, "
    "  ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    "  r.id AS renewed_by_id, r.contract_number AS renewed_by_number, "
    "  r.own_access AS renewed_by_own, "
    # As read from the current version: the best reading, checked by no person.
    "  (SELECT x.value_text FROM app.contract_fields x "
    "   WHERE x.contract_id = f.id AND x.document_id = f.cur_id "
    "     AND x.extraction_run_id = f.cur_run AND x.field_name = 'lessee_name' "
    "   ORDER BY x.confidence DESC, x.page_number, x.char_start, x.id LIMIT 1) AS lessee_name, "
    "  (SELECT x.value_text FROM app.contract_fields x "
    "   WHERE x.contract_id = f.id AND x.document_id = f.cur_id "
    "     AND x.extraction_run_id = f.cur_run AND x.field_name = 'unit_number' "
    "   ORDER BY x.confidence DESC, x.page_number, x.char_start, x.id LIMIT 1) AS unit_number, "
    "  (SELECT count(*) FROM app.contract_documents d WHERE d.contract_id = f.id) "
    "    AS version_count, "
    # A rejected version never raises it; one that waits for a decision does (0037).
    "  EXISTS (SELECT 1 FROM app.contract_documents n "
    "          WHERE n.contract_id = f.id AND n.rejected_at IS NULL "
    "            AND n.version > f.version) AS newer_version_pending, "
    "  (SELECT count(*) FROM app.contract_pages pg "
    "   WHERE pg.contract_id = f.id AND pg.document_id = f.cur_id) AS page_count "
    " FROM f "
    # No city while the contract waits in the reserved one.
    " LEFT JOIN app.cities ci ON ci.id = f.city_id "
    "   AND f.city_id <> '00000000-0000-0000-0000-000000000001'::uuid "
    " LEFT JOIN LATERAL (SELECT n.id, n.contract_number, "
    "                      (n.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                     WHERE uc.user_id = $1) "
    "                       OR (n.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                           AND $2::boolean)) AS own_access "
    "                    FROM app.contracts n "
    "                    WHERE n.renews_contract_id = f.id "
    "                      AND n.number_confirmed_at IS NOT NULL AND NOT n.archived "
    "                    ORDER BY n.created_at DESC, n.id LIMIT 1) r ON true "
    # After the cursor's row. Empty values come last in both directions; ties follow the ID.
    " WHERE (NOT $8::boolean OR CASE WHEN $9::{type} IS NULL "
    "          THEN ({sort} IS NULL AND f.id > $10::uuid) "
    "          ELSE ({sort} {after} $9::{type} "
    "                OR ({sort} = $9::{type} AND f.id > $10::uuid) OR {sort} IS NULL) END) "
    " ORDER BY {sort} {direction} NULLS LAST, f.id LIMIT $11) p ON true"
)


def _statement(column: str, sql_type: str, descending: bool) -> str:
    # Plain replacement of the four marks (the text holds regular expressions with braces).
    return (
        _TEMPLATE.replace("{sort}", column)
        .replace("{type}", sql_type)
        .replace("{after}", "<" if descending else ">")
        .replace("{direction}", "DESC" if descending else "ASC")
    )


_STATEMENTS: Final[dict[tuple[str, bool], str]] = {
    (name, descending): _statement(column, sql_type, descending)
    for name, (column, sql_type) in SORTS.items()
    for descending in (False, True)
}


@dataclass(frozen=True)
class Person:
    id: UUID
    display_name: str


@dataclass(frozen=True)
class TableRow:
    id: UUID
    contract_number: str
    showroom_name: str | None
    unconfirmed: tuple[str, ...]
    # None while the contract waits for its city.
    city: CityRow | None
    status: str
    renewed_by: RenewalRow | None
    effective_from: datetime.date | None
    effective_to: datetime.date | None
    start_hijri: str | None
    end_hijri: str | None
    annual_rent: Decimal | None
    end_not_stated: bool
    rent_not_stated: bool
    lessee_name: str | None
    unit_number: str | None
    confirmation: str
    number_confirmed_at: datetime.datetime | None
    terms_confirmed_at: datetime.datetime | None
    version: int
    version_count: int
    newer_version_pending: bool
    page_count: int
    archived: bool
    created_at: datetime.datetime
    # False when the caller reads this contract only through contract:read_all (OPEN-16).
    own_access: bool
    # The value this row has in the requested order (for the cursor).
    sort_value: SortKey


def _row(row: Row) -> TableRow:
    return TableRow(
        id=row["id"],
        contract_number=row["contract_number"],
        showroom_name=row["showroom_name"],
        unconfirmed=tuple(
            name
            for name, key in (
                ("effective_from", "from_unconfirmed"),
                ("effective_to", "to_unconfirmed"),
                ("showroom_name", "showroom_unconfirmed"),
            )
            if row[key]
        ),
        city=None
        if row["city_code"] is None
        else CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
        status=row["status"],
        renewed_by=None
        if row["renewed_by_id"] is None
        else RenewalRow(
            row["renewed_by_id"], row["renewed_by_number"], bool(row["renewed_by_own"])
        ),
        effective_from=row["effective_from"],
        effective_to=row["effective_to"],
        start_hijri=row["start_hijri"],
        end_hijri=row["end_hijri"],
        annual_rent=row["annual_rent"],
        end_not_stated=bool(row["end_not_stated"]),
        rent_not_stated=bool(row["rent_not_stated"]),
        lessee_name=row["lessee_name"],
        unit_number=row["unit_number"],
        confirmation=row["confirmation"],
        number_confirmed_at=row["number_confirmed_at"],
        terms_confirmed_at=row["terms_confirmed_at"],
        version=int(row["version"]),
        version_count=int(row["version_count"]),
        newer_version_pending=bool(row["newer_version_pending"]),
        page_count=int(row["page_count"]),
        archived=bool(row["archived"]),
        created_at=row["created_at"],
        own_access=bool(row["own_access"]),
        sort_value=row["sort_value"],
    )


async def contract_table(
    tx: UserTransaction,
    principal: Principal,
    *,
    sort: str,
    descending: bool,
    city_id: UUID | None,
    status: str | None,
    confirmation: str | None,
    query: str | None,
    after: tuple[SortKey, UUID] | None,
    limit: int,
) -> tuple[int, list[TableRow]]:
    """The number of contracts that match, and up to ``limit`` of them after ``after``.

    Writes no audit row: the caller passes the page it returns to ``audit_table``."""
    rows = await tx.fetch(
        _STATEMENTS[sort, descending],
        tx.user_id,
        Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
        Permission.CONTRACT_ARCHIVE in principal.permissions,
        city_id,
        status,
        confirmation,
        query,
        after is not None,
        None if after is None else after[0],
        None if after is None else after[1],
        limit,
    )
    total = int(rows[0]["total"]) if rows else 0
    return total, [_row(row) for row in rows if row["id"] is not None]


async def audit_table(tx: UserTransaction, page: list[TableRow]) -> None:
    """Audit the rows of a returned page that only contract:read_all allowed (OPEN-16), and
    the renewing contracts they name."""
    ids = [row.id for row in page if not row.own_access]
    for row in page:
        renewal = row.renewed_by
        if renewal is not None and not renewal.own_access and renewal.contract_id not in ids:
            ids.append(renewal.contract_id)
    await audit_read_all(tx, ids, "table")


async def confirmers(
    tx: UserTransaction, contract_ids: list[UUID]
) -> dict[UUID, tuple[Person | None, Person | None]]:
    """Who confirmed the number and the terms of each contract of a page (at most 100):
    ID and display name. ``authz.contract_confirmers`` answers only for contracts the caller
    can read, and only to a holder of contract:read_details."""
    if not contract_ids:
        return {}
    rows = await tx.fetch(
        "SELECT contract_id, number_confirmed_by, number_confirmed_by_name, "
        "       terms_confirmed_by, terms_confirmed_by_name "
        "FROM authz.contract_confirmers($1::uuid[])",
        contract_ids,
    )
    return {
        row["contract_id"]: (
            None
            if row["number_confirmed_by"] is None
            else Person(row["number_confirmed_by"], row["number_confirmed_by_name"]),
            None
            if row["terms_confirmed_by"] is None
            else Person(row["terms_confirmed_by"], row["terms_confirmed_by_name"]),
        )
        for row in rows
    }
