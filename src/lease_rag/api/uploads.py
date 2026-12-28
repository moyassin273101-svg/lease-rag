"""Uploads (P-23): a user uploads a contract PDF and watches its state; an administrator
decides what an upload brought. Contract: docs/design/frontend-api-needs.md.

- ``POST /uploads`` holds no database connection while it reads the body (design 2.2): one
  short transaction for what can be refused without the file, the body straight into the
  quarantine, one short transaction that checks everything again and records the upload.
- A user sees their own uploads only; someone else's and an unknown ID are the same ``404``.
- The administrator's routes need ``contract:assign_city``; an upload whose target the caller
  cannot read does not exist for them. What an uploaded version reads and its page pictures
  are read under RLS and audited as reads of the contract.

Nothing of a file name, a hash or a job is sent to a browser, and nothing of a request is
repeated in an answer.
"""

import asyncio
import base64
import binascii
import datetime
import os
import shutil
import time
from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any, Final, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from lease_rag.api.admin import (
    PersonOut,
    ReadingOut,
    ReadingsOut,
    ShowroomOut,
    TermsOut,
)
from lease_rag.api.deps import (
    Detached,
    RequestContext,
    require_permission,
    require_permission_detached,
)
from lease_rag.api.errors import error_body, error_response
from lease_rag.api.me import CityOut
from lease_rag.api.upload_body import (
    ReceivedUpload,
    UploadRefused,
    discard,
    final_path,
    part_path,
    receive_upload,
)
from lease_rag.config import Settings
from lease_rag.domain.permissions import Permission
from lease_rag.domain.showroom import showroom_from_file_name
from lease_rag.infrastructure import upload_repository as store
from lease_rag.infrastructure.admin_repository import ReadingRow
from lease_rag.infrastructure.repositories import CityRow

router = APIRouter(tags=["uploads"])

MAX_PAGE_SIZE: Final = 100
DEFAULT_PAGE_SIZE: Final = 20
_MAX_CURSOR_LENGTH: Final = 160
_MAX_PAGE_NUMBER: Final = 100
_GIB: Final = 1024**3
# Seconds before the same request is worth sending again, by the limit that refused it. The
# body never says which limit it was.
_RETRY_DISK: Final = 3600
_RETRY_IN_FLIGHT: Final = 5
_RETRY_LIMIT: Final = 60
# The pause before the next poll of the list: short while something of the page is still
# moving, long when nothing is.
_POLL_ACTIVE: Final = 5
_POLL_IDLE: Final = 30
_MOVING: Final = frozenset({"queued", "processing"})

_Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
_Cursor = Annotated[str | None, Query(max_length=_MAX_CURSOR_LENGTH, pattern=r"^[A-Za-z0-9_=-]+$")]
_UPLOAD = Depends(require_permission(Permission.CONTRACT_UPLOAD), scope="function")
_UPLOAD_DETACHED = Depends(
    require_permission_detached(Permission.CONTRACT_UPLOAD), scope="function"
)
_ASSIGN = Depends(require_permission(Permission.CONTRACT_ASSIGN_CITY), scope="function")


# ---------------------------------------------------------------------------- process limits
class UploadSlots:
    """Bodies being read at once in this process: in all, and for one user (design 2.2). With
    more than one API process it is a limit per process."""

    def __init__(self, total: int, per_user: int) -> None:
        self._total = total
        self._per_user = per_user
        self._held: dict[UUID, int] = {}

    def take(self, user_id: UUID) -> bool:
        mine = self._held.get(user_id, 0)
        if mine >= self._per_user or sum(self._held.values()) >= self._total:
            return False
        self._held[user_id] = mine + 1
        return True

    def release(self, user_id: UUID) -> None:
        mine = self._held.get(user_id, 0) - 1
        if mine > 0:
            self._held[user_id] = mine
        else:
            self._held.pop(user_id, None)


class FreeSpace:
    """Whether the file system of the quarantine has the room uploads need (design 4.2). Asked
    of the operating system at most once every ten seconds; a question that fails is "no"."""

    _MAX_AGE_SECONDS: Final = 10.0

    def __init__(self, directory: Path, min_free_bytes: int) -> None:
        self._directory = directory
        self._min_free = min_free_bytes
        self._asked_at: float | None = None
        self._enough = False

    def enough(self) -> bool:
        now = time.monotonic()
        if self._asked_at is None or now - self._asked_at >= self._MAX_AGE_SECONDS:
            try:
                self._enough = shutil.disk_usage(self._directory).free >= self._min_free
            except OSError:
                self._enough = False
            self._asked_at = now
        return self._enough


def _limits(
    request: Request, settings: Settings, quarantine: Path
) -> tuple[UploadSlots, FreeSpace]:
    """The two process-wide gauges, made on first use and kept on the application."""
    state = request.app.state
    if not hasattr(state, "upload_slots"):
        state.upload_slots = UploadSlots(
            settings.upload_max_in_flight, settings.upload_max_in_flight_per_user
        )
        state.upload_free_space = FreeSpace(quarantine, settings.upload_min_free_gb * _GIB)
    return state.upload_slots, state.upload_free_space


# ---------------------------------------------------------------------------- shapes
class UploadOut(BaseModel):
    id: UUID
    kind: Literal["new", "version", "renewal"]
    # The city named at upload, or the target's city. A suggestion until confirmed.
    city: CityOut
    state: Literal["queued", "processing", "awaiting_confirmation", "confirmed", "rejected"]
    # Set only when state is "rejected": one code of the closed list.
    reason_code: str | None
    showroom_suggested: str | None
    created_at: datetime.datetime
    # Only while the caller can read the target.
    target_contract_number: str | None
    # Only after the confirmation, and only while the caller can read the contract.
    contract_id: UUID | None


class UploadListOut(BaseModel):
    items: list[UploadOut]
    next_cursor: str | None


class TargetOut(BaseModel):
    contract_id: UUID
    contract_number: str
    city: CityOut


class DocumentOut(BaseModel):
    version: int
    page_count: int
    # Every page has its picture.
    has_page_images: bool


class DecisionMadeOut(BaseModel):
    by: PersonOut
    at: datetime.datetime
    # None after an accept; the code sent after a reject.
    reason: str | None


class DecisionOut(BaseModel):
    id: UUID
    kind: Literal["new", "version", "renewal"]
    state: Literal["queued", "processing", "awaiting_confirmation", "confirmed", "rejected"]
    reason_code: str | None
    created_at: datetime.datetime
    uploader: PersonOut
    city: CityOut
    showroom_suggested: str | None
    target: TargetOut | None
    # The contract that holds the uploaded document, once it is loaded.
    contract_id: UUID | None
    document: DocumentOut | None
    # "version" only: the version of the target that is current now (0 while none).
    current_version: int | None
    decision: DecisionMadeOut | None


class DecisionItemOut(DecisionOut):
    # Single item, "version" only, once loaded: what the uploaded version reads, the target's
    # confirmed terms, and the two showroom names.
    readings: ReadingsOut | None
    confirmed: TermsOut | None
    showroom: ShowroomOut | None


class DecisionListOut(BaseModel):
    items: list[DecisionOut]
    next_cursor: str | None


class AcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # The current version of the target as the item showed it.
    current_version: int = Field(ge=0, le=100_000)


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reason: Literal[
        "wrong_document", "wrong_target", "wrong_kind", "unreadable", "superseded", "other"
    ]


# ---------------------------------------------------------------------------- helpers
def _city(row: CityRow) -> CityOut:
    return CityOut(id=row.id, code=row.code, name=row.name, name_ar=row.name_ar)


def _upload(row: store.UploadRow) -> UploadOut:
    return UploadOut(
        id=row.id,
        kind=row.kind,
        city=_city(row.city),
        state=row.state,
        reason_code=row.reason_code,
        showroom_suggested=row.showroom_suggested,
        created_at=row.created_at,
        target_contract_number=row.target_contract_number,
        contract_id=row.contract_id,
    )


def _decision_fields(row: store.DecisionRow) -> dict[str, Any]:
    loaded = row.page_count is not None and row.document_version is not None
    return {
        "id": row.id,
        "kind": row.kind,
        "state": row.state,
        "reason_code": row.reason_code,
        "created_at": row.created_at,
        "uploader": PersonOut(id=row.uploader_id, display_name=row.uploader_name),
        "city": _city(row.city),
        "showroom_suggested": row.showroom_suggested,
        "target": None
        if row.target_id is None or row.target_number is None
        else TargetOut(
            contract_id=row.target_id, contract_number=row.target_number, city=_city(row.city)
        ),
        "contract_id": row.contract_id if loaded else None,
        "document": DocumentOut(
            version=row.document_version or 0,
            page_count=row.page_count or 0,
            has_page_images=row.has_page_images,
        )
        if loaded
        else None,
        "current_version": row.current_version,
        "decision": None
        if row.decided_by is None or row.decided_at is None
        else DecisionMadeOut(
            by=PersonOut(id=row.decided_by, display_name=row.decided_by_name or ""),
            at=row.decided_at,
            reason=row.decision_reason,
        ),
    }


def _encode_cursor(prefix: str, when: datetime.datetime, row_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{prefix}|{when.isoformat()}|{row_id}".encode("ascii")).decode(
        "ascii"
    )


def _decode_cursor(cursor: str | None, prefix: str) -> tuple[datetime.datetime, UUID] | None:
    """The position to continue from. A malformed cursor, and one of another list or another
    ``state``, is a validation error."""
    if cursor is None:
        return None
    try:
        found, when, row_id = (
            base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii").split("|")
        )
        parsed = datetime.datetime.fromisoformat(when)
        if found != prefix or parsed.tzinfo is None:
            raise ValueError("not a cursor of this list")
        return parsed.astimezone(datetime.UTC), UUID(row_id)
    except (ValueError, OverflowError, binascii.Error) as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY) from error


def _uuid(value: str | None) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


def _coded(status: HTTPStatus, code: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    """An error with a code of the contract instead of the status name."""
    return JSONResponse(error_body(code, status.phrase), status_code=status, headers=headers)


def _invalid(field: str) -> JSONResponse:
    return JSONResponse(
        error_body("validation_error", "Invalid request", [{"field": field}]),
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
    )


def _upload_limit(seconds: int) -> JSONResponse:
    return _coded(HTTPStatus.TOO_MANY_REQUESTS, "upload_limit", {"Retry-After": str(seconds)})


def _parts(body: ReceivedUpload) -> tuple[str, UUID | None, UUID | None] | JSONResponse:
    """The values beside the file, by form only; what they name is checked by the database."""
    if body.kind not in ("new", "version", "renewal"):
        return _invalid("kind")
    city, contract = _uuid(body.city_id), _uuid(body.contract_id)
    if body.kind == "new":
        if city is None:
            return _invalid("city_id")
        if body.contract_id is not None:
            return _invalid("contract_id")
    else:
        if contract is None:
            return _invalid("contract_id")
        if body.city_id is not None:
            return _invalid("city_id")
    return body.kind, city, contract


# ---------------------------------------------------------------------------- the uploader
@router.post("/uploads", status_code=HTTPStatus.ACCEPTED, response_model=UploadOut)
async def create_upload(
    request: Request, gate: Annotated[Detached, _UPLOAD_DETACHED]
) -> UploadOut | JSONResponse:
    """Take one PDF into the quarantine and record it. ``202`` with the upload, ``200`` with
    the caller's own earlier upload of the same file, kind and target that still counts."""
    settings: Settings = request.app.state.settings
    quarantine = settings.upload_quarantine_dir
    if quarantine is None:
        return error_response(HTTPStatus.SERVICE_UNAVAILABLE)
    slots, space = _limits(request, settings, quarantine)
    declared = request.headers.get("content-length", "")
    declared_size = int(declared) if declared.isascii() and declared.isdigit() else None

    local = None if space.enough() else "disk_space"
    holds_slot = local is None and slots.take(gate.user_id)
    if local is None and not holds_slot:
        local = "in_flight"
    upload_id = uuid4()
    part = part_path(quarantine, upload_id)
    kept = False
    try:
        # Transaction A: everything that can be refused before a byte of the file is read.
        async with gate.transaction() as context:
            admitted = await store.upload_admission(context.tx, declared_size, local)
        if admitted != "ok":
            if admitted.startswith("denied"):
                return error_response(HTTPStatus.FORBIDDEN)
            if admitted != "rejected:upload_limit":
                return error_response(HTTPStatus.UNPROCESSABLE_ENTITY)
            return _upload_limit(
                {"disk_space": _RETRY_DISK, "in_flight": _RETRY_IN_FLIGHT}.get(
                    local or "", _RETRY_LIMIT
                )
            )
        # The body, with no connection held.
        try:
            body = await receive_upload(
                request, quarantine, upload_id, settings.upload_body_timeout_seconds
            )
        except UploadRefused as refused:
            if refused.field is not None:
                return _invalid(refused.field)
            return _coded(refused.status, refused.code)
        parts = _parts(body)
        if isinstance(parts, JSONResponse):
            return parts
        kind, city, contract = parts
        # Transaction B: nothing decided in A is trusted; the database checks it all again.
        async with gate.transaction() as context:
            result = await store.submit_upload(
                context.tx,
                upload_id,
                kind,
                city,
                contract,
                body.sha256,
                body.size,
                showroom_from_file_name(body.file_name),
            )
            shown = (
                upload_id
                if result == "ok"
                else _uuid(result.removeprefix("existing:"))
                if result.startswith("existing:")
                else None
            )
            row = None if shown is None else await store.get_upload(context.tx, shown)
        if result == "ok":
            # Only now, after the commit, does the file get its final name: the mover never
            # sees a file whose upload is not recorded. From here the file belongs to that
            # upload, whatever happens to this request: it is not removed if the request is
            # cancelled while the rename runs (the rename's thread finishes anyway), and not
            # if the row cannot be shown (the right to upload was taken away between the two
            # statements): the upload is recorded, so its file is kept for the mover.
            kept = True
            await asyncio.to_thread(os.replace, part, final_path(quarantine, upload_id))
            if row is None:
                return error_response(HTTPStatus.NOT_FOUND)
            return _upload(row)
        if result.startswith("existing:") and row is not None:
            return JSONResponse(_upload(row).model_dump(mode="json"), status_code=HTTPStatus.OK)
        if result.startswith("denied"):
            return error_response(HTTPStatus.FORBIDDEN)
        if result == "rejected:upload_limit":
            return _upload_limit(_RETRY_LIMIT)
        if result == "rejected:invalid_argument":
            return _invalid("file")
        return error_response(HTTPStatus.NOT_FOUND)
    finally:
        if holds_slot:
            slots.release(gate.user_id)
        if not kept:
            await asyncio.to_thread(discard, part)


@router.get("/uploads")
async def list_own_uploads(
    request: Request,
    response: Response,
    context: Annotated[RequestContext, _UPLOAD],
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _Cursor = None,
) -> UploadListOut:
    """The caller's own uploads, newest first. ``Retry-After``: the pause before the next
    poll."""
    if not {"limit", "cursor"}.issuperset(request.query_params.keys()):
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY)
    rows = await store.list_uploads(context.tx, limit + 1, _decode_cursor(cursor, "u"))
    page = rows[:limit]
    moving = any(row.state in _MOVING for row in page)
    response.headers["Retry-After"] = str(_POLL_ACTIVE if moving else _POLL_IDLE)
    return UploadListOut(
        items=[_upload(row) for row in page],
        next_cursor=_encode_cursor("u", page[-1].created_at, page[-1].id)
        if len(rows) > limit
        else None,
    )


@router.get("/uploads/{upload_id}")
async def get_own_upload(upload_id: str, context: Annotated[RequestContext, _UPLOAD]) -> UploadOut:
    """One upload of the caller. One ``404`` for someone else's, an unknown and a malformed
    ID."""
    parsed = _uuid(upload_id)
    row = None if parsed is None else await store.get_upload(context.tx, parsed)
    if row is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return _upload(row)


# ---------------------------------------------------------------------------- the administrator
@router.get("/admin/uploads")
async def list_upload_decisions(
    request: Request,
    context: Annotated[RequestContext, _ASSIGN],
    state: Literal["awaiting_confirmation", "all"] = "awaiting_confirmation",
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _Cursor = None,
) -> DecisionListOut:
    """The uploads to decide (oldest first), or all of them (newest first)."""
    if not {"state", "limit", "cursor"}.issuperset(request.query_params.keys()):
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY)
    prefix = "w" if state == "awaiting_confirmation" else "a"
    rows = await store.list_decisions(context.tx, state, limit + 1, _decode_cursor(cursor, prefix))
    page = rows[:limit]
    return DecisionListOut(
        items=[DecisionOut(**_decision_fields(row)) for row in page],
        next_cursor=_encode_cursor(prefix, page[-1].created_at, page[-1].id)
        if len(rows) > limit
        else None,
    )


def _reading(row: ReadingRow | None) -> ReadingOut | None:
    if row is None:
        return None
    return ReadingOut(value=row.value, page=row.page, confidence=row.confidence)


@router.get("/admin/uploads/{upload_id}")
async def get_upload_decision(
    upload_id: str, context: Annotated[RequestContext, _ASSIGN]
) -> DecisionItemOut:
    """One upload, and for a loaded version what it reads beside the target's confirmed
    terms. Reading those is audited as a read of the contract."""
    parsed = _uuid(upload_id)
    row = None if parsed is None else await store.get_decision(context.tx, parsed)
    if row is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    held = context.principal.permissions
    beside = None
    if (
        row.kind == "version"
        and row.page_count is not None
        and row.document_id is not None
        and row.contract_id is not None
    ):
        beside = await store.version_readings(
            context.tx,
            row.id,
            row.document_id,
            row.contract_id,
            assign_city=Permission.CONTRACT_ASSIGN_CITY in held,
            archive=Permission.CONTRACT_ARCHIVE in held,
        )
    terms = None if beside is None else beside.confirmed
    return DecisionItemOut(
        **_decision_fields(row),
        readings=None
        if beside is None
        else ReadingsOut(
            start_date=_reading(beside.readings.get("start_date")),
            end_date=_reading(beside.readings.get("end_date")),
            annual_rent=_reading(beside.readings.get("annual_rent")),
            start_hijri=_reading(beside.readings.get("start_hijri")),
            end_hijri=_reading(beside.readings.get("end_hijri")),
        ),
        confirmed=None
        if terms is None
        else TermsOut(
            start_date=terms.start_date,
            end_date=terms.end_date,
            annual_rent=None if terms.annual_rent is None else float(terms.annual_rent),
            start_hijri=terms.start_hijri,
            end_hijri=terms.end_hijri,
            end_not_stated=terms.end_not_stated,
            rent_not_stated=terms.rent_not_stated,
        ),
        showroom=None
        if beside is None
        else ShowroomOut(name=beside.showroom_name, suggested=beside.showroom_suggested),
    )


@router.get("/admin/uploads/{upload_id}/pages/{page_number}/image", response_class=Response)
async def get_upload_page_image(
    upload_id: str, page_number: str, context: Annotated[RequestContext, _ASSIGN]
) -> Response:
    """The picture of one page of the UPLOADED document, current or not, as a PNG.

    One ``404`` for a malformed or unknown upload or page, a target the caller cannot read, a
    document that is not loaded yet, and a picture that is not stored. Each served picture is
    audited as a read of the contract."""
    parsed = _uuid(upload_id)
    number = (
        int(page_number)
        if page_number.isascii() and page_number.isdigit() and len(page_number) <= 3
        else 0
    )
    row = (
        None
        if parsed is None or not 1 <= number <= _MAX_PAGE_NUMBER
        else await store.get_decision(context.tx, parsed)
    )
    held = context.principal.permissions
    image = (
        None
        if row is None
        or row.document_id is None
        or row.contract_id is None
        or row.page_count is None
        or number > row.page_count
        else await store.upload_page_image(
            context.tx,
            row.id,
            row.document_id,
            row.contract_id,
            number,
            assign_city=Permission.CONTRACT_ASSIGN_CITY in held,
            archive=Permission.CONTRACT_ARCHIVE in held,
        )
    )
    if image is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return Response(
        content=image,
        media_type="image/png",
        headers={
            # The middleware keeps exactly this value; it sets nosniff and the other headers.
            "Cache-Control": "private, no-store",
            "Content-Disposition": "inline",
        },
    )


_CONFLICTS: Final = frozenset({"not_waiting", "stale", "not_newer"})


def _decided(result: str) -> Response:
    """The answer for a code of ``authz.accept_upload`` or ``authz.reject_upload``. Returned,
    never raised: the function's audit row is committed with the request's transaction."""
    if result == "ok":
        return Response(status_code=HTTPStatus.NO_CONTENT)
    kind, _, reason = result.partition(":")
    if kind == "denied":
        return error_response(HTTPStatus.FORBIDDEN)
    if reason == "no_page_images":
        # A code of its own: the screen must not treat it as a stale form.
        return _coded(HTTPStatus.CONFLICT, "no_page_images")
    if reason in _CONFLICTS:
        return error_response(HTTPStatus.CONFLICT)
    if reason == "invalid_argument":
        return error_response(HTTPStatus.UNPROCESSABLE_ENTITY)
    return error_response(HTTPStatus.NOT_FOUND)


@router.post("/admin/uploads/{upload_id}/accept", status_code=HTTPStatus.NO_CONTENT)
async def accept_upload(
    upload_id: str, body: AcceptIn, context: Annotated[RequestContext, _ASSIGN]
) -> Response:
    """Make an uploaded version the current one of its contract."""
    parsed = _uuid(upload_id)
    if parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return _decided(await store.accept_upload(context.tx, parsed, body.current_version))


@router.post("/admin/uploads/{upload_id}/reject", status_code=HTTPStatus.NO_CONTENT)
async def reject_upload(
    upload_id: str, body: RejectIn, context: Annotated[RequestContext, _ASSIGN]
) -> Response:
    """Reject an upload that waits for a decision, of any kind."""
    parsed = _uuid(upload_id)
    if parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return _decided(await store.reject_upload(context.tx, parsed, body.reason))
