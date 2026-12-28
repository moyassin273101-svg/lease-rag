"""Queries of the upload routes (P-23, migration 0037). Every function takes a
``UserTransaction``.

Everything about an upload goes through an ``authz`` function, which checks the permission
again, as the user and from the database only, and writes the audit row. The two reads of
contract content that an administrator gets beside an upload (what the uploaded version reads,
and the picture of one of its pages) are plain statements under RLS, as in ``repositories``:
a contract the caller may not read is not there.
"""

import datetime
import json
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from lease_rag.infrastructure.admin_repository import _TERM_FIELDS, ReadingRow, Terms
from lease_rag.infrastructure.db import Row, UserTransaction
from lease_rag.infrastructure.repositories import CityRow


@dataclass(frozen=True)
class UploadRow:
    """An upload as its uploader sees it."""

    id: UUID
    kind: str
    state: str
    reason_code: str | None
    showroom_suggested: str | None
    created_at: datetime.datetime
    city: CityRow
    target_contract_number: str | None
    contract_id: UUID | None


@dataclass(frozen=True)
class DecisionRow:
    """An upload as the administrator who decides it sees it."""

    id: UUID
    kind: str
    state: str
    reason_code: str | None
    showroom_suggested: str | None
    created_at: datetime.datetime
    uploader_id: UUID
    uploader_name: str
    city: CityRow
    target_id: UUID | None
    target_number: str | None
    contract_id: UUID | None
    # For the API only (it reads the document's pictures and readings as the caller, under
    # RLS); never sent to the browser.
    document_id: UUID | None
    document_version: int | None
    # None until the document is loaded.
    page_count: int | None
    has_page_images: bool
    current_version: int | None
    decision_reason: str | None
    decided_by: UUID | None
    decided_by_name: str | None
    decided_at: datetime.datetime | None


@dataclass(frozen=True)
class VersionReadings:
    """What an uploaded version reads, beside the confirmed terms of its contract."""

    readings: dict[str, ReadingRow]
    confirmed: Terms | None
    showroom_name: str | None
    showroom_suggested: str | None


async def upload_admission(
    tx: UserTransaction, declared_size: int | None, local: str | None
) -> str:
    """What can be refused before the body is read: ``ok``, ``denied:…`` or
    ``rejected:upload_limit``. ``local`` is a refusal this process decided itself
    (``disk_space``, ``in_flight``), passed only to have it audited."""
    return str(await tx.fetchval("SELECT authz.upload_admission($1, $2)", declared_size, local))


async def submit_upload(
    tx: UserTransaction,
    upload_id: UUID,
    kind: str,
    city_id: UUID | None,
    contract_id: UUID | None,
    sha256: bytes,
    size: int,
    showroom: str | None,
) -> str:
    """Record a file that is in the quarantine: ``ok``, ``existing:<upload id>``, ``denied:…``
    or ``rejected:<reason>``."""
    return str(
        await tx.fetchval(
            "SELECT authz.submit_upload($1, $2, $3, $4, $5, $6, $7)",
            upload_id,
            kind,
            city_id,
            contract_id,
            sha256,
            size,
            showroom,
        )
    )


# Each statement is one constant: nothing is put together at run time (CLAUDE.md rule 9), so the
# column list is written out in both.
_LIST_UPLOADS: Final = (
    "SELECT "
    "id, kind, state, reason_code, showroom_suggested, created_at, city_id, city_code, "
    "city_name, city_name_ar, target_contract_number, contract_id "
    "FROM authz.list_uploads($1, $2, $3)"
)
_GET_UPLOAD: Final = (
    "SELECT "
    "id, kind, state, reason_code, showroom_suggested, created_at, city_id, city_code, "
    "city_name, city_name_ar, target_contract_number, contract_id "
    "FROM authz.get_upload($1)"
)


def _upload(row: Row) -> UploadRow:
    return UploadRow(
        id=row["id"],
        kind=row["kind"],
        state=row["state"],
        reason_code=row["reason_code"],
        showroom_suggested=row["showroom_suggested"],
        created_at=row["created_at"],
        city=CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
        target_contract_number=row["target_contract_number"],
        contract_id=row["contract_id"],
    )


async def list_uploads(
    tx: UserTransaction, limit: int, before: tuple[datetime.datetime, UUID] | None
) -> list[UploadRow]:
    """The caller's own uploads, newest first, before the cursor."""
    when, row_id = before or (None, None)
    rows = await tx.fetch(_LIST_UPLOADS, limit, when, row_id)
    return [_upload(row) for row in rows]


async def get_upload(tx: UserTransaction, upload_id: UUID) -> UploadRow | None:
    """One upload of the caller; None for someone else's and for an unknown ID alike."""
    row = await tx.fetchrow(_GET_UPLOAD, upload_id)
    return None if row is None else _upload(row)


_LIST_DECISIONS: Final = (
    "SELECT "
    "id, kind, state, reason_code, showroom_suggested, created_at, uploader_id, uploader_name, "
    "city_id, city_code, city_name, city_name_ar, target_id, target_number, contract_id, "
    "document_id, document_version, page_count, has_page_images, current_version, "
    "decision_reason, decided_by, decided_by_name, decided_at "
    "FROM authz.list_upload_decisions($1, $2, $3, $4)"
)
_GET_DECISION: Final = (
    "SELECT "
    "id, kind, state, reason_code, showroom_suggested, created_at, uploader_id, uploader_name, "
    "city_id, city_code, city_name, city_name_ar, target_id, target_number, contract_id, "
    "document_id, document_version, page_count, has_page_images, current_version, "
    "decision_reason, decided_by, decided_by_name, decided_at "
    "FROM authz.get_upload_decision($1)"
)


def _decision(row: Row) -> DecisionRow:
    return DecisionRow(
        id=row["id"],
        kind=row["kind"],
        state=row["state"],
        reason_code=row["reason_code"],
        showroom_suggested=row["showroom_suggested"],
        created_at=row["created_at"],
        uploader_id=row["uploader_id"],
        uploader_name=row["uploader_name"],
        city=CityRow(row["city_id"], row["city_code"], row["city_name"], row["city_name_ar"]),
        target_id=row["target_id"],
        target_number=row["target_number"],
        contract_id=row["contract_id"],
        document_id=row["document_id"],
        document_version=row["document_version"],
        page_count=row["page_count"],
        has_page_images=bool(row["has_page_images"]),
        current_version=row["current_version"],
        decision_reason=row["decision_reason"],
        decided_by=row["decided_by"],
        decided_by_name=row["decided_by_name"],
        decided_at=row["decided_at"],
    )


async def list_decisions(
    tx: UserTransaction, state: str, limit: int, cursor: tuple[datetime.datetime, UUID] | None
) -> list[DecisionRow]:
    """``awaiting_confirmation``: oldest first, after the cursor. ``all``: newest first, before
    it. No row without ``contract:assign_city``."""
    when, row_id = cursor or (None, None)
    rows = await tx.fetch(_LIST_DECISIONS, state, limit, when, row_id)
    return [_decision(row) for row in rows]


async def get_decision(tx: UserTransaction, upload_id: UUID) -> DecisionRow | None:
    """One upload for the administrator; None for an unknown ID and for an upload whose target
    the caller cannot read alike."""
    row = await tx.fetchrow(_GET_DECISION, upload_id)
    return None if row is None else _decision(row)


async def accept_upload(tx: UserTransaction, upload_id: UUID, current_version: int) -> str:
    return str(await tx.fetchval("SELECT authz.accept_upload($1, $2)", upload_id, current_version))


async def reject_upload(tx: UserTransaction, upload_id: UUID, reason: str) -> str:
    return str(await tx.fetchval("SELECT authz.reject_upload($1, $2)", upload_id, reason))


# own_access, in both statements below, as in repositories._GET_CONTRACT ($3: user,
# $4: assign_city, $5: archive). Written out in each: the statements are constants.
# What ONE document version reads for the terms (the best reading of each field, with its
# page), beside the confirmed terms of its contract. Under RLS; the document need not be the
# current one. As _TERMS of admin_repository, for a document that is named.
_VERSION_READINGS: Final = (
    "SELECT c.effective_from, c.effective_to, c.annual_rent, c.start_hijri, c.end_hijri, "
    "c.end_not_stated, c.rent_not_stated, c.terms_confirmed_at, c.showroom_name, "
    "d.showroom_suggested, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $3) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $4::boolean))) "
    " OR (c.archived AND $5::boolean)) AS own_access, "
    "COALESCE((SELECT jsonb_agg(jsonb_build_object("
    "  'field', r.field_name, 'value', r.value_text, "
    "  'page', r.page_number, 'confidence', r.confidence)) "
    " FROM (SELECT DISTINCT ON (x.field_name) "
    "              x.field_name, x.value_text, x.page_number, x.confidence "
    "       FROM app.contract_fields x "
    "       WHERE x.document_id = d.id AND x.contract_id = c.id "
    "         AND x.extraction_run_id = d.current_run_id "
    "         AND x.field_name = ANY ($6::text[]) "
    "       ORDER BY x.field_name, x.confidence DESC, x.page_number, x.char_start, x.id"
    "      ) r), '[]'::jsonb)::text AS readings "
    "FROM app.contract_documents d JOIN app.contracts c ON c.id = d.contract_id "
    "WHERE d.id = $1 AND d.contract_id = $2"
)
# The picture of one page of ONE document version, current or not, under RLS.
_UPLOAD_PAGE_IMAGE: Final = (
    "SELECT i.image, "
    "((NOT c.archived AND (c.city_id IN (SELECT uc.city_id FROM app.user_cities uc "
    "                                    WHERE uc.user_id = $3) "
    "                      OR (c.city_id = '00000000-0000-0000-0000-000000000001'::uuid "
    "                          AND $4::boolean))) "
    " OR (c.archived AND $5::boolean)) AS own_access "
    "FROM app.page_images i "
    "JOIN app.contracts c ON c.id = i.contract_id "
    "WHERE i.document_id = $1 AND i.contract_id = $2 AND i.page_number = $6"
)
# A read of contract content through an upload: one row each, naming the upload.
_AUDIT_UPLOAD_READ: Final = (
    "INSERT INTO app.audit_log "
    "  (actor_user_id, action, outcome, reason_code, target_type, target_id, detail) "
    "VALUES ($1, 'contract.read', 'ok', $2, 'contract', $3, $4::jsonb)"
)


async def _audit_read(
    tx: UserTransaction, contract_id: UUID, own_access: bool, detail: dict[str, object]
) -> None:
    await tx.execute(
        _AUDIT_UPLOAD_READ,
        tx.user_id,
        None if own_access else "read_all",
        str(contract_id),
        json.dumps(detail),
    )


async def version_readings(
    tx: UserTransaction,
    upload_id: UUID,
    document_id: UUID,
    contract_id: UUID,
    *,
    assign_city: bool,
    archive: bool,
) -> VersionReadings | None:
    """What the uploaded version reads and the contract's confirmed terms; None when the
    caller cannot read the contract. Audited as a read of the contract."""
    row = await tx.fetchrow(
        _VERSION_READINGS,
        document_id,
        contract_id,
        tx.user_id,
        assign_city,
        archive,
        list(_TERM_FIELDS),
    )
    if row is None:
        return None
    await _audit_read(
        tx,
        contract_id,
        bool(row["own_access"]),
        {"operation": "upload_readings", "upload": str(upload_id)},
    )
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
    return VersionReadings(
        readings={
            _TERM_FIELDS[reading["field"]]: ReadingRow(
                reading["value"], int(reading["page"]), float(reading["confidence"])
            )
            for reading in json.loads(row["readings"])
        },
        confirmed=confirmed,
        showroom_name=row["showroom_name"],
        showroom_suggested=row["showroom_suggested"],
    )


async def upload_page_image(
    tx: UserTransaction,
    upload_id: UUID,
    document_id: UUID,
    contract_id: UUID,
    page_number: int,
    *,
    assign_city: bool,
    archive: bool,
) -> bytes | None:
    """The stored PNG of that page of the uploaded document, as far as the caller may read
    its contract; None otherwise, for every reason alike. Audits the read."""
    row = await tx.fetchrow(
        _UPLOAD_PAGE_IMAGE,
        document_id,
        contract_id,
        tx.user_id,
        assign_city,
        archive,
        page_number,
    )
    if row is None:
        return None
    await _audit_read(
        tx,
        contract_id,
        bool(row["own_access"]),
        {"operation": "upload_page_image", "page": page_number, "upload": str(upload_id)},
    )
    return bytes(row["image"])
