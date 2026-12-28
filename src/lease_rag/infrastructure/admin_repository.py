"""Queries of the administration routes. Every function takes a ``UserTransaction``.

Reads of contract data are plain statements under RLS, as in ``repositories``: a contract the
caller may not see is not there. Lists that RLS does not open to the runtime role (all users,
spelling variants) and every change go through an ``authz`` function, which checks the
permission again, validates, and writes the audit row. Those functions answer ``ok``,
``denied:<reason>`` or ``rejected:<reason>``.
"""

import datetime
import json
from dataclasses import dataclass
from decimal import Decimal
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
class Terms:
    """A contract's terms as an administrator confirms them (P-21). Hijri dates: YYYY-MM-DD."""

    start_date: datetime.date
    end_date: datetime.date | None
    annual_rent: Decimal | None
    start_hijri: str | None
    end_hijri: str | None
    end_not_stated: bool
    rent_not_stated: bool
    # P-22. names_showroom: the confirmation names the showroom (None then clears it); without
    # it the contract's showroom name stays as it is.
    showroom_name: str | None = None
    names_showroom: bool = False


@dataclass(frozen=True)
class ReadingRow:
    """A value as extraction read it from the current version, with the page it is on."""

    value: str
    page: int
    confidence: float


@dataclass(frozen=True)
class ContractTermsRow:
    contract_number: str
    # None until an administrator confirmed the terms.
    confirmed: Terms | None
    confirmed_at: datetime.datetime | None
    needs_review: bool
    # Opaque: the state shown (current run, last confirmation); sent back with a confirmation.
    version: str
    # By name: start_date, end_date, annual_rent, start_hijri, end_hijri.
    readings: dict[str, ReadingRow]
    # P-22: the contract's showroom name, and the one the current version's file name suggests.
    showroom_name: str | None = None
    showroom_suggested: str | None = None


@dataclass(frozen=True)
class TermsQueueRow:
    id: UUID
    contract_number: str
    city: CityRow
    confirmed_number_at: datetime.datetime
    # "unconfirmed" or "needs_review".
    state: str
    own_access: bool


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
    # Holds the contract_uploader role (0036): what `can_upload` gives and takes.
    can_upload: bool = False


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
    # P-23 (0037): an uploaded version an administrator rejected, or one that waits for the
    # decision, is named as such; neither is "pending" or "previous".
    "CASE WHEN d.is_current THEN 'current' "
    "     WHEN d.rejected_at IS NOT NULL THEN 'rejected' "
    "     WHEN d.awaiting_decision THEN 'awaiting_decision' "
    "     WHEN d.attention IS NOT NULL THEN 'needs_attention' "
    "     WHEN d.version > COALESCE((SELECT o.version FROM app.contract_documents o "
    "                                WHERE o.contract_id = d.contract_id AND o.is_current), 0) "
    "       THEN 'pending' "
    "     ELSE 'previous' END AS state "
    "FROM app.contract_documents d JOIN app.contracts c ON c.id = d.contract_id "
    "WHERE d.contract_id = $1 ORDER BY d.version DESC"
)


# P-21. needs_review (OPEN-26, decision 4), written out in both statements (c is the contract):
# the terms are confirmed, the current version was extracted by another run than the one they
# were confirmed against, and that run read a value that differs from the confirmed one. A
# value the run did not read is not a different value. The confirmed values stay in effect.
# Under RLS: none for a contract the caller cannot read.
# The queue: contracts with a confirmed number whose terms are not confirmed or need review,
# oldest confirmation of the number first ($4: user, own_access as above; a contract with a
# confirmed number is never in the reserved city).
_TERMS_QUEUE = (
    "SELECT q.* FROM ("
    " SELECT c.id, c.contract_number, c.number_confirmed_at, c.terms_confirmed_at, "
    " ci.id AS city_id, ci.code AS city_code, ci.name AS city_name, ci.name_ar AS city_name_ar, "
    " (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = $4)) "
    "   AS own_access, "
    " (c.terms_confirmed_at IS NOT NULL AND EXISTS ("
    "   SELECT 1 FROM app.contract_documents d JOIN app.contract_fields x "
    "     ON x.document_id = d.id AND x.extraction_run_id = d.current_run_id "
    "   WHERE d.contract_id = c.id AND d.is_current "
    "     AND d.current_run_id IS DISTINCT FROM c.terms_confirmed_run_id "
    "     AND CASE x.field_name "
    "       WHEN 'start_date_gregorian' "
    "         THEN x.value_text IS DISTINCT FROM to_char(c.effective_from, 'YYYY-MM-DD') "
    "       WHEN 'end_date_gregorian' "
    "         THEN x.value_text IS DISTINCT FROM to_char(c.effective_to, 'YYYY-MM-DD') "
    "       WHEN 'start_date_hijri' THEN x.value_text IS DISTINCT FROM c.start_hijri "
    "       WHEN 'end_date_hijri' THEN x.value_text IS DISTINCT FROM c.end_hijri "
    "       WHEN 'annual_rent' THEN CASE "
    "         WHEN x.value_text ~ '^[0-9]{1,12}(\\.[0-9]{1,2})?$' "
    "         THEN x.value_text::numeric IS DISTINCT FROM c.annual_rent ELSE false END "
    "       ELSE false END) "
    # P-22 (OPEN-27, 3): the current version came under another file name than the one the
    # terms were confirmed beside (showroom_seen, written by every confirmation). The
    # confirmed name stays; the contract asks for review until someone decides.
    "  OR c.terms_confirmed_at IS NOT NULL AND EXISTS ("
    "   SELECT 1 FROM app.contract_documents d "
    "   WHERE d.contract_id = c.id AND d.is_current AND d.showroom_suggested IS NOT NULL "
    "     AND d.showroom_suggested IS DISTINCT FROM c.showroom_name "
    "     AND d.showroom_suggested IS DISTINCT FROM c.showroom_seen)) AS needs_review "
    " FROM app.contracts c JOIN app.cities ci ON ci.id = c.city_id "
    " WHERE c.number_confirmed_at IS NOT NULL AND NOT c.archived) q "
    "WHERE (q.terms_confirmed_at IS NULL OR q.needs_review) "
    "AND ($1::timestamptz IS NULL OR (q.number_confirmed_at, q.id) > ($1, $2::uuid)) "
    "ORDER BY q.number_confirmed_at, q.id LIMIT $3"
)
# One contract's terms ($2: user, $3: assign_city, $4: archive, own_access as _VERSIONS).
_TERMS = (
    "SELECT c.contract_number, c.effective_from, c.effective_to, c.annual_rent, c.start_hijri, "
    "c.end_hijri, c.end_not_stated, c.rent_not_stated, c.terms_confirmed_at, "
    "authz.terms_version(c.id) AS version, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $2) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $3::boolean))) "
    " OR (c.archived AND $4::boolean)) AS own_access, "
    "(c.terms_confirmed_at IS NOT NULL AND EXISTS ("
    "  SELECT 1 FROM app.contract_documents d JOIN app.contract_fields x "
    "    ON x.document_id = d.id AND x.extraction_run_id = d.current_run_id "
    "  WHERE d.contract_id = c.id AND d.is_current "
    "    AND d.current_run_id IS DISTINCT FROM c.terms_confirmed_run_id "
    "    AND CASE x.field_name "
    "      WHEN 'start_date_gregorian' "
    "        THEN x.value_text IS DISTINCT FROM to_char(c.effective_from, 'YYYY-MM-DD') "
    "      WHEN 'end_date_gregorian' "
    "        THEN x.value_text IS DISTINCT FROM to_char(c.effective_to, 'YYYY-MM-DD') "
    "      WHEN 'start_date_hijri' THEN x.value_text IS DISTINCT FROM c.start_hijri "
    "      WHEN 'end_date_hijri' THEN x.value_text IS DISTINCT FROM c.end_hijri "
    "      WHEN 'annual_rent' THEN CASE "
    "        WHEN x.value_text ~ '^[0-9]{1,12}(\\.[0-9]{1,2})?$' "
    "        THEN x.value_text::numeric IS DISTINCT FROM c.annual_rent ELSE false END "
    "      ELSE false END) "
    # The showroom rule of the queue above, word for word.
    " OR c.terms_confirmed_at IS NOT NULL AND EXISTS ("
    "  SELECT 1 FROM app.contract_documents d "
    "  WHERE d.contract_id = c.id AND d.is_current AND d.showroom_suggested IS NOT NULL "
    "    AND d.showroom_suggested IS DISTINCT FROM c.showroom_name "
    "    AND d.showroom_suggested IS DISTINCT FROM c.showroom_seen)) AS needs_review, "
    "c.showroom_name, "
    "(SELECT d.showroom_suggested FROM app.contract_documents d "
    " WHERE d.contract_id = c.id AND d.is_current) AS showroom_suggested, "
    # What the current run read for the terms: the best reading of each field, with its page,
    # for the administrator to compare with the document. No other contract text is read. In
    # this statement, not a second one: the token, the review flag and the readings are then of
    # one snapshot, also when a reprocessing ends meanwhile (review of #68).
    "COALESCE((SELECT jsonb_agg(jsonb_build_object("
    "  'field', r.field_name, 'value', r.value_text, "
    "  'page', r.page_number, 'confidence', r.confidence)) "
    " FROM (SELECT DISTINCT ON (x.field_name) "
    "              x.field_name, x.value_text, x.page_number, x.confidence "
    "       FROM app.contract_fields x "
    "       JOIN app.contract_documents d ON d.id = x.document_id "
    "        AND d.is_current AND d.current_run_id = x.extraction_run_id "
    "       WHERE x.contract_id = c.id AND x.field_name = ANY ($5::text[]) "
    "       ORDER BY x.field_name, x.confidence DESC, x.page_number, x.char_start, x.id"
    "      ) r), '[]'::jsonb)::text AS readings "
    "FROM app.contracts c WHERE c.id = $1"
)
_AUDIT_TERMS = (
    "INSERT INTO app.audit_log "
    "  (actor_user_id, action, outcome, reason_code, target_type, target_id, detail) "
    "SELECT $1, 'contract.read', 'ok', 'read_all', 'contract', t.id::text, "
    "       jsonb_build_object('operation', 'terms') "
    "FROM unnest($2::uuid[]) AS t(id)"
)
# Field name of a reading -> its name among the terms.
_TERM_FIELDS = {
    "start_date_gregorian": "start_date",
    "end_date_gregorian": "end_date",
    "annual_rent": "annual_rent",
    "start_date_hijri": "start_hijri",
    "end_date_hijri": "end_hijri",
}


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


async def request_page_image_backfill(tx: UserTransaction, limit: int) -> int | None:
    """Queue reprocess jobs for documents without page images (authz, 0035). ``None`` when the
    caller may not."""
    queued: int | None = await tx.fetchval("SELECT authz.request_page_image_backfill($1)", limit)
    return queued


async def count_without_page_images(tx: UserTransaction) -> int:
    """Current documents, readable by the caller (RLS), without an image for every page."""
    count: int = await tx.fetchval(
        "SELECT count(*) FROM app.contract_documents d "
        "WHERE d.is_current AND NOT d.archived AND coalesce(d.page_count, 0) <> "
        "  (SELECT count(*) FROM app.page_images i WHERE i.document_id = d.id)"
    )
    return count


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


def _terms_json(terms: Terms) -> str:
    """The object the authz functions take: every key, dates as ISO text, the rent a number."""
    rent = terms.annual_rent
    return json.dumps(
        {
            "start_date": terms.start_date.isoformat(),
            "end_date": None if terms.end_date is None else terms.end_date.isoformat(),
            # Two decimals at most and below 10^12 (validated by the route): exact as a float.
            "annual_rent": None if rent is None else float(rent),
            "start_hijri": terms.start_hijri,
            "end_hijri": terms.end_hijri,
            "end_not_stated": terms.end_not_stated,
            "rent_not_stated": terms.rent_not_stated,
            # Present only when the confirmation names the showroom (0034).
            **({"showroom_name": terms.showroom_name} if terms.names_showroom else {}),
        }
    )


async def confirm_contract_with_terms(
    tx: UserTransaction,
    contract_id: UUID,
    city_id: UUID,
    contract_number: str,
    renews_contract_id: UUID | None,
    terms: Terms,
    version: str,
) -> str:
    """Confirm a waiting contract's city, number, optional renewal link and terms: all or
    nothing (authz.confirm_contract_with_terms, 0033). ``version``: the token of the readings
    the administrator saw; a stale one is refused."""
    result: str = await tx.fetchval(
        "SELECT authz.confirm_contract_with_terms($1, $2, $3, $4, $5::jsonb, $6)",
        contract_id,
        city_id,
        contract_number,
        renews_contract_id,
        _terms_json(terms),
        version,
    )
    return result


async def confirm_terms(
    tx: UserTransaction, contract_id: UUID, terms: Terms, reason: str | None, version: str
) -> str:
    """Confirm or correct the terms of a contract whose number is confirmed
    (authz.confirm_contract_terms, 0033)."""
    result: str = await tx.fetchval(
        "SELECT authz.confirm_contract_terms($1, $2::jsonb, $3, $4)",
        contract_id,
        _terms_json(terms),
        reason,
        version,
    )
    return result


async def list_terms_queue(
    tx: UserTransaction, after: tuple[datetime.datetime, UUID] | None, limit: int
) -> list[TermsQueueRow]:
    """Confirmed contracts whose terms wait for an administrator, after the given position."""
    when, last = (None, None) if after is None else after
    rows = await tx.fetch(_TERMS_QUEUE, when, last, limit, tx.user_id)
    return [
        TermsQueueRow(
            id=row["id"],
            contract_number=row["contract_number"],
            city=CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
            confirmed_number_at=row["number_confirmed_at"],
            state="unconfirmed" if row["terms_confirmed_at"] is None else "needs_review",
            own_access=bool(row["own_access"]),
        )
        for row in rows
    ]


async def audit_terms_queue(tx: UserTransaction, rows: list[TermsQueueRow]) -> None:
    """Audit the returned rows that only contract:read_all let the caller read (OPEN-16)."""
    ids = sorted({row.id for row in rows if not row.own_access})
    if ids:
        await tx.execute(_AUDIT_TERMS, tx.user_id, ids)


async def get_terms(
    tx: UserTransaction, contract_id: UUID, *, assign_city: bool, archive: bool
) -> ContractTermsRow | None:
    """The confirmed terms of one contract and what the current run read; None when the
    caller cannot read the contract, whatever the reason."""
    row = await tx.fetchrow(
        _TERMS, contract_id, tx.user_id, assign_city, archive, list(_TERM_FIELDS)
    )
    if row is None:
        return None
    if not row["own_access"]:
        await tx.execute(_AUDIT_TERMS, tx.user_id, [contract_id])
    readings = json.loads(row["readings"])
    confirmed = None
    if row["terms_confirmed_at"] is not None:
        confirmed = Terms(
            start_date=row["effective_from"],
            end_date=row["effective_to"],
            annual_rent=row["annual_rent"],
            start_hijri=row["start_hijri"],
            end_hijri=row["end_hijri"],
            end_not_stated=bool(row["end_not_stated"]),
            rent_not_stated=bool(row["rent_not_stated"]),
        )
    return ContractTermsRow(
        contract_number=row["contract_number"],
        confirmed=confirmed,
        confirmed_at=row["terms_confirmed_at"],
        needs_review=bool(row["needs_review"]),
        version=row["version"],
        readings={
            _TERM_FIELDS[reading["field"]]: ReadingRow(
                reading["value"], int(reading["page"]), float(reading["confidence"])
            )
            for reading in readings
        },
        showroom_name=row["showroom_name"],
        showroom_suggested=row["showroom_suggested"],
    )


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
        "SELECT u.id, u.display_name, u.is_active, u.city_ids, u.roles, "
        "       (u.id IN (SELECT authz.list_uploaders())) AS can_upload "
        "FROM authz.list_users() u"
    )
    return [
        AdminUserRow(
            row["id"],
            row["display_name"],
            bool(row["is_active"]),
            tuple(row["city_ids"]),
            tuple(row["roles"]),
            bool(row["can_upload"]),
        )
        for row in rows
    ]


async def update_user(
    tx: UserTransaction,
    user_id: UUID,
    is_active: bool | None,
    city_ids: list[UUID] | None,
    can_upload: bool | None = None,
) -> str:
    """``None`` leaves a value as it is. ``can_upload`` gives or takes the uploader role
    (0036); the function checks everything before it changes anything."""
    result: str = await tx.fetchval(
        "SELECT authz.update_user($1, $2, $3::uuid[], $4)",
        user_id,
        is_active,
        city_ids,
        can_upload,
    )
    return result
