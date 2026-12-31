"""Administration: the confirmation queue, contract terms, versions that need attention,
cities and users.

Every route declares its permission; the ``authz`` function behind a change checks it again,
validates, and writes the audit row (who, when, old and new values). Nothing in a request names
the acting user, a role, or a permission, and bodies refuse unknown fields.

An object the caller cannot act on gives one ``404``: unknown, malformed, out of the caller's
scope, already handled, reserved. A refusal that an ``authz`` function already audited is
returned, not raised, so that its audit row is committed with the request's transaction.

Users are provisioned elsewhere (ADR-0012): no route creates one, and access is decided by
permissions, never by a role name (role names in the user list are display data).
"""

import base64
import binascii
import datetime
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from typing import Annotated, Any, Final, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from lease_rag.api.contracts import (
    ContractStatus,
    ContractView,
    RenewedByOut,
    SearchText,
    search_text,
)
from lease_rag.api.deps import RequestContext, require_any_permission, require_permission
from lease_rag.api.errors import error_body, error_response, field_coded
from lease_rag.api.me import CityOut
from lease_rag.domain.permissions import Permission
from lease_rag.domain.showroom import showroom_from_file_name
from lease_rag.infrastructure import admin_repository as store
from lease_rag.infrastructure import contract_table as table
from lease_rag.infrastructure.repositories import CityRow, set_password
from lease_rag.services import passwords
from lease_rag.services.auth import SessionService

router = APIRouter(tags=["admin"])

MAX_PAGE_SIZE: Final = 100
DEFAULT_PAGE_SIZE: Final = 20
MAX_VARIANTS: Final = 50
MAX_USER_CITIES: Final = 200
_MAX_CURSOR_LENGTH: Final = 128
# last_manager: the change would leave no active person who can manage users.
_CONFLICTS: Final = frozenset(
    {
        "duplicate",
        "number_conflict",
        "last_manager",
        "login_name_taken",
        # authz.link_renewal (0027)
        "not_confirmed",
        # authz.confirm_contract_terms (0033): the terms changed, or were read again, since the
        # administrator loaded them.
        "stale",
        "already_links",
        "already_renewed",
        "cycle",
    }
)
# Refused values. authz.confirm_contract_terms (0033): the terms themselves, and a changed
# confirmed value without a reason. The response does not say which.
_INVALID: Final = frozenset(
    {
        "invalid_argument",
        "invalid_terms",
        "invalid_dates",
        "invalid_rent",
        "terms_incomplete",
        "invalid_showroom",
        "reason_required",
    }
)

_Cursor = Annotated[str | None, Query(max_length=_MAX_CURSOR_LENGTH, pattern=r"^[A-Za-z0-9_=-]+$")]
_Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
# No control character: PostgreSQL refuses NUL in text, and a name has no use for the others.
_Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
_ASSIGN = Depends(require_permission(Permission.CONTRACT_ASSIGN_CITY), scope="function")
_TERMS = Depends(require_permission(Permission.CONTRACT_CONFIRM_TERMS), scope="function")
_DETAILS = Depends(require_permission(Permission.CONTRACT_READ_DETAILS), scope="function")
_REPROCESS = Depends(require_permission(Permission.CONTRACT_REPROCESS), scope="function")
_CITIES = Depends(require_permission(Permission.CITY_MANAGE), scope="function")
_USER_MANAGE = Depends(require_permission(Permission.USER_MANAGE), scope="function")
_USERS = Depends(
    require_any_permission(Permission.USER_MANAGE, Permission.USER_MANAGE_CITIES), scope="function"
)
_CITY_LIST = Depends(
    require_any_permission(
        Permission.CONTRACT_ASSIGN_CITY, Permission.CITY_MANAGE, Permission.USER_MANAGE_CITIES
    ),
    scope="function",
)


# ---------------------------------------------------------------------------- shapes
class SuggestionOut(BaseModel):
    city: CityOut
    confidence: float
    method: str


class NumberReadingOut(BaseModel):
    # The contract number as read from the document, for the administrator to confirm or fix.
    value: str
    page: int
    confidence: float


class PendingOut(BaseModel):
    id: UUID
    # The provisional number until the confirmation replaces it.
    contract_number: str
    page_count: int
    received_at: datetime.date
    suggestion: SuggestionOut | None
    number_reading: NumberReadingOut | None


class PendingListOut(BaseModel):
    items: list[PendingOut]
    next_cursor: str | None


_Hijri = Annotated[
    str, StringConstraints(pattern=r"^1[3-5][0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|30)$")
]
# P-22: the length the column allows; the characters are checked by the validator below.
_Showroom = Annotated[str, StringConstraints(min_length=1, max_length=120)]
_MIN_YEAR: Final = 1950
_MAX_YEAR: Final = 2100


def _rule(field: str, message: str) -> PydanticCustomError:
    """A refused rule over several values, with the field the screen marks. The type stays
    ``value_error``, as for a plain ``ValueError``; the message is never sent."""
    return PydanticCustomError("value_error", message, {"field": field})


class TermsIn(BaseModel):
    """The terms an administrator confirms (P-21, OPEN-26). An end date or a rent is either
    given or explicitly marked as not stated in the contract: never silently empty."""

    model_config = ConfigDict(extra="forbid")

    start_date: datetime.date
    end_date: datetime.date | None
    annual_rent: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)] | None
    # Hijri dates as YYYY-MM-DD, when the document has them.
    start_hijri: _Hijri | None = None
    end_hijri: _Hijri | None = None
    end_not_stated: StrictBool
    rent_not_stated: StrictBool
    # P-22, optional: left out, the contract's showroom name stays as it is; null clears it.
    showroom_name: _Showroom | None = None

    @field_validator("showroom_name")
    @classmethod
    def _clean_showroom(cls, value: str | None) -> str | None:
        # The rule of the file-name suggestion; a control or format character or a path
        # separator is refused, never repaired.
        if value is None:
            return None
        name = None if "/" in value or "\\" in value else showroom_from_file_name(value + ".pdf")
        if name is None:
            raise ValueError("not a showroom name")
        # NFC, no tatweel, single spaces: the form the suggestion has.
        return name

    @model_validator(mode="after")
    def _complete(self) -> Self:
        # Each rule names the field it is about (P-23): the 422 carries it as ``field``.
        if not _MIN_YEAR <= self.start_date.year <= _MAX_YEAR:
            raise _rule("start_date", "start date out of range")
        if self.end_date is not None and (
            self.end_date < self.start_date or self.end_date.year > _MAX_YEAR
        ):
            raise _rule("end_date", "end date out of range")
        if (self.end_date is None) != self.end_not_stated:
            raise _rule("end_date", "an end date or its mark, not both")
        if (self.annual_rent is None) != self.rent_not_stated:
            raise _rule("annual_rent", "a rent or its mark, not both")
        return self

    def row(self) -> store.Terms:
        return store.Terms(
            start_date=self.start_date,
            end_date=self.end_date,
            annual_rent=self.annual_rent,
            start_hijri=self.start_hijri,
            end_hijri=self.end_hijri,
            end_not_stated=self.end_not_stated,
            rent_not_stated=self.rent_not_stated,
            showroom_name=self.showroom_name,
            names_showroom="showroom_name" in self.model_fields_set,
        )


_Reason = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


# The token of GET /admin/contracts/{id}/terms, sent back unchanged.
_Version = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class TermsUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    terms: TermsIn
    # What the administrator saw: refused with 409 when the terms were confirmed by someone
    # else, or the document was read again, since.
    version: _Version
    # Required when a confirmed value changes (OPEN-26, decision 1); stored in the audit row.
    reason: _Reason | None = None


class TermsOut(BaseModel):
    start_date: datetime.date
    end_date: datetime.date | None
    annual_rent: float | None
    start_hijri: str | None
    end_hijri: str | None
    end_not_stated: bool
    rent_not_stated: bool


class ReadingOut(BaseModel):
    # A value as read from the current document version, and the page to show beside it.
    value: str
    page: int
    confidence: float


class ReadingsOut(BaseModel):
    start_date: ReadingOut | None
    end_date: ReadingOut | None
    annual_rent: ReadingOut | None
    start_hijri: ReadingOut | None
    end_hijri: ReadingOut | None


class ShowroomOut(BaseModel):
    # P-22. name: the contract's showroom name (null until an administrator set it).
    # suggested: what the file name of the current version suggests (null when it suggests none).
    name: str | None
    suggested: str | None


class ContractTermsOut(BaseModel):
    contract_number: str
    # Null until an administrator confirmed the terms.
    confirmed: TermsOut | None
    confirmed_at: datetime.datetime | None
    # A later processing read a value that differs from the confirmed one; the confirmed
    # value stays in effect until an administrator decides.
    needs_review: bool
    readings: ReadingsOut
    # Opaque; send it back with the confirmation of what is shown here.
    version: str
    showroom: ShowroomOut


class TermsQueueOut(BaseModel):
    id: UUID
    contract_number: str
    city: CityOut
    state: Literal["unconfirmed", "needs_review"]


class TermsQueueListOut(BaseModel):
    items: list[TermsQueueOut]
    next_cursor: str | None


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city_id: UUID
    # "DOC-" starts provisional numbers and is refused; no control characters.
    contract_number: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=64,
            pattern=r"^[^\x00-\x1f\x7f]+$",
        ),
    ]

    @field_validator("contract_number")
    @classmethod
    def _not_provisional(cls, value: str) -> str:
        if value.startswith("DOC-"):
            raise ValueError("a provisional number")
        return value

    # The confirmed contract this one renews (ADR-0006, F-105): linked in the same transaction,
    # or nothing is confirmed. Unreadable, missing or malformed: the same 404 (a string here,
    # parsed by the route, so a value that is not a UUID is not a 422 with details: review of
    # #26); a conflict: a neutral 409.
    renews_contract_id: str | None = None
    # The terms (P-21). Without them the contract is confirmed as before and waits in the terms
    # queue; its dates stay marked as unconfirmed.
    terms: TermsIn | None = None
    # Required with ``terms``: the ``version`` of GET /admin/contracts/{id}/terms.
    terms_version: _Version | None = None

    @model_validator(mode="after")
    def _terms_with_their_version(self) -> Self:
        if (self.terms is None) != (self.terms_version is None):
            raise ValueError("terms and terms_version go together")
        return self


class AttentionOut(BaseModel):
    contract_id: UUID
    contract_number: str
    city: CityOut
    version: int
    # A code: the error class of the last attempt, or "no_searchable_text".
    reason: str
    since: datetime.datetime


class AttentionListOut(BaseModel):
    items: list[AttentionOut]
    next_cursor: str | None


class CityListOut(BaseModel):
    items: list[CityOut]


class AdminCityOut(CityOut):
    is_system: bool
    is_active: bool
    variants: list[str]


class AdminCityListOut(BaseModel):
    items: list[AdminCityOut]


class CityCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$")]
    name: _Name
    name_ar: _Name


class CityPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: _Name | None = None
    name_ar: _Name | None = None
    is_active: StrictBool | None = None
    # Spelling variants are only added; none is removed (OPEN-5).
    add_variants: list[_Name] = Field(default_factory=list, max_length=MAX_VARIANTS)

    @model_validator(mode="after")
    def _changes_something(self) -> "CityPatchIn":
        # {"name": null} or {"add_variants": []} changes nothing: refused like an empty body.
        if (
            self.name is None
            and self.name_ar is None
            and self.is_active is None
            and not self.add_variants
        ):
            raise ValueError("no field given")
        return self


class AdminUserOut(BaseModel):
    id: UUID
    display_name: str
    is_active: bool
    cities: list[CityOut]
    # Display data. Access is decided by permissions.
    roles: list[str]
    # Holds the uploader role (P-23): what ``can_upload`` of the PATCH gives and takes.
    can_upload: bool


class AdminUserListOut(BaseModel):
    items: list[AdminUserOut]


class UserPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: StrictBool | None = None
    # The full set of the user's cities after the change.
    city_ids: list[UUID] | None = Field(default=None, max_length=MAX_USER_CITIES)
    # P-23: true gives the uploader role, false takes it away (needs user:manage).
    can_upload: StrictBool | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> "UserPatchIn":
        if self.is_active is None and self.city_ids is None and self.can_upload is None:
            raise ValueError("no field given")
        return self


# ---------------------------------------------------------------------------- helpers
def _encode_cursor(when: datetime.datetime, row_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{when.isoformat()}|{row_id}".encode("ascii")).decode("ascii")


def _decode_cursor(cursor: str | None) -> tuple[datetime.datetime, UUID] | None:
    """The position to continue after. Anything malformed is a validation error."""
    if cursor is None:
        return None
    try:
        when, _, row_id = (
            base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii").partition("|")
        )
        parsed = datetime.datetime.fromisoformat(when)
        if parsed.tzinfo is None:
            raise ValueError("no time zone")
        # In UTC here: a value that leaves the years 1 to 9999 there is malformed, not an error
        # of the database driver later.
        return parsed.astimezone(datetime.UTC), UUID(row_id)
    except (ValueError, OverflowError, binascii.Error) as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY) from error


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None


# P-23: the field a refused terms request is about, for the two routes whose 422 carries
# ``field``. A reason that names no single value is about the terms as a whole.
_REASON_FIELDS: Final = {
    "reason_required": "reason",
    "invalid_rent": "annual_rent",
    "invalid_showroom": "showroom_name",
}


def _refusal(result: str, *, fields: bool = False) -> JSONResponse | None:
    """The response for an ``authz`` answer other than ``ok``. The reason itself is not sent;
    with ``fields`` a 422 names the field it is about (a closed list, never the input)."""
    if result == "ok":
        return None
    kind, _, reason = result.partition(":")
    # exceeds_actor: the actor would give a permission the actor does not hold.
    if kind == "denied" or reason in {"self", "exceeds_actor"}:
        return error_response(HTTPStatus.FORBIDDEN)
    if reason in _INVALID:
        if fields:
            status = HTTPStatus.UNPROCESSABLE_ENTITY
            return JSONResponse(
                error_body(
                    status.name.lower(),
                    status.phrase,
                    [{"field": _REASON_FIELDS.get(reason, "terms")}],
                ),
                status_code=status,
            )
        return error_response(HTTPStatus.UNPROCESSABLE_ENTITY)
    if reason == "no_page_images":
        # F-141 (0035): the current document has no picture of every page, so nothing can be
        # compared with it. A code of its own: the screen must not treat it as a stale form.
        return JSONResponse(
            error_body("no_page_images", "Conflict"), status_code=HTTPStatus.CONFLICT
        )
    if reason in _CONFLICTS:
        # Neutral: nothing about the other contract or city, readable by the caller or not.
        return error_response(HTTPStatus.CONFLICT)
    return error_response(HTTPStatus.NOT_FOUND)


def _city(row: CityRow) -> CityOut:
    return CityOut(id=row.id, code=row.code, name=row.name, name_ar=row.name_ar)


def _admin_city(row: store.AdminCityRow) -> AdminCityOut:
    return AdminCityOut(
        **_city(row.city).model_dump(),
        is_system=row.is_system,
        is_active=row.is_active,
        variants=list(row.variants),
    )


def _admin_user(row: store.AdminUserRow, cities: dict[UUID, CityRow]) -> AdminUserOut:
    held = sorted((cities[city] for city in row.city_ids if city in cities), key=lambda c: c.code)
    return AdminUserOut(
        id=row.id,
        display_name=row.display_name,
        is_active=row.is_active,
        cities=[_city(city) for city in held],
        roles=list(row.roles),
        can_upload=row.can_upload,
    )


# ---------------------------------------------------------------------------- confirmation queue
@router.get("/admin/pending")
async def list_pending_contracts(
    context: Annotated[RequestContext, _ASSIGN],
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _Cursor = None,
) -> PendingListOut:
    """Contracts that wait for their city and number, oldest first. No total is returned."""
    rows = await store.list_pending(context.tx, _decode_cursor(cursor), limit + 1)
    page = rows[:limit]
    return PendingListOut(
        items=[
            PendingOut(
                id=row.id,
                contract_number=row.contract_number,
                page_count=row.page_count,
                received_at=row.received_at.date(),
                suggestion=None
                if row.suggestion is None
                else SuggestionOut(
                    city=_city(row.suggestion.city),
                    confidence=row.suggestion.confidence,
                    method=row.suggestion.method,
                ),
                number_reading=None
                if row.number_reading is None
                else NumberReadingOut(
                    value=row.number_reading.value,
                    page=row.number_reading.page,
                    confidence=row.number_reading.confidence,
                ),
            )
            for row in page
        ],
        next_cursor=_encode_cursor(page[-1].received_at, page[-1].id)
        if len(rows) > limit
        else None,
    )


@router.post(
    "/admin/pending/{contract_id}/confirm",
    status_code=HTTPStatus.NO_CONTENT,
    response_model=None,
)
@field_coded
async def confirm_pending_contract(
    contract_id: str, body: ConfirmIn, context: Annotated[RequestContext, _ASSIGN]
) -> Response:
    """Confirm or correct the city and the number of a waiting contract, in one transaction."""
    parsed = _uuid(contract_id)
    renews = None if body.renews_contract_id is None else _uuid(body.renews_contract_id)
    if parsed is None or (body.renews_contract_id is not None and renews is None):
        raise HTTPException(HTTPStatus.NOT_FOUND)
    if body.terms is None or body.terms_version is None:
        result = await store.confirm_contract(
            context.tx, parsed, body.city_id, body.contract_number, renews
        )
    else:
        result = await store.confirm_contract_with_terms(
            context.tx,
            parsed,
            body.city_id,
            body.contract_number,
            renews,
            body.terms.row(),
            body.terms_version,
        )
    return _refusal(result, fields=True) or Response(status_code=HTTPStatus.NO_CONTENT)


# ---------------------------------------------------------------------------- page images
class BackfillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: Annotated[int, Field(ge=1, le=500)] = 50


class BackfillOut(BaseModel):
    # Jobs queued by this call.
    queued: int
    # Current documents the caller can read that still lack page images (queued ones too).
    missing: int


@router.post("/admin/page-images/backfill", response_model=BackfillOut)
async def backfill_page_images(
    body: BackfillIn, context: Annotated[RequestContext, _REPROCESS]
) -> BackfillOut | JSONResponse:
    """Queue the rendering of page images for documents loaded before they existed: one
    reprocess job per document, oldest first, at most ``limit`` per call."""
    queued = await store.request_page_image_backfill(context.tx, body.limit)
    if queued is None:
        # Returned, not raised: the function audited the refusal in this transaction, and a
        # raised error would roll that row back.
        return error_response(HTTPStatus.FORBIDDEN)
    return BackfillOut(queued=queued, missing=await store.count_without_page_images(context.tx))


# ---------------------------------------------------------------------------- contract terms
@router.get("/admin/terms")
async def list_terms_queue(
    context: Annotated[RequestContext, _TERMS],
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _Cursor = None,
) -> TermsQueueListOut:
    """Contracts with a confirmed number whose terms are not confirmed, or that a later
    processing put up for review. One contract at a time: there is no bulk confirmation."""
    rows = await store.list_terms_queue(context.tx, _decode_cursor(cursor), limit + 1)
    page = rows[:limit]
    await store.audit_terms_queue(context.tx, page)
    return TermsQueueListOut(
        items=[
            TermsQueueOut(
                id=row.id,
                contract_number=row.contract_number,
                city=_city(row.city),
                state="unconfirmed" if row.state == "unconfirmed" else "needs_review",
            )
            for row in page
        ],
        next_cursor=_encode_cursor(page[-1].confirmed_number_at, page[-1].id)
        if len(rows) > limit
        else None,
    )


def _reading(row: store.ReadingRow | None) -> ReadingOut | None:
    if row is None:
        return None
    return ReadingOut(value=row.value, page=row.page, confidence=row.confidence)


@router.get("/admin/contracts/{contract_id}/terms")
async def get_contract_terms(
    contract_id: str, context: Annotated[RequestContext, _TERMS]
) -> ContractTermsOut:
    """The confirmed terms of one contract and what the current version's extraction read,
    with page numbers, for a waiting contract as well as a confirmed one."""
    parsed = _uuid(contract_id)
    held = context.principal.permissions
    row = (
        None
        if parsed is None
        else await store.get_terms(
            context.tx,
            parsed,
            assign_city=Permission.CONTRACT_ASSIGN_CITY in held,
            archive=Permission.CONTRACT_ARCHIVE in held,
        )
    )
    if row is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    terms = row.confirmed
    return ContractTermsOut(
        contract_number=row.contract_number,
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
        confirmed_at=row.confirmed_at,
        needs_review=row.needs_review,
        version=row.version,
        readings=ReadingsOut(
            start_date=_reading(row.readings.get("start_date")),
            end_date=_reading(row.readings.get("end_date")),
            annual_rent=_reading(row.readings.get("annual_rent")),
            start_hijri=_reading(row.readings.get("start_hijri")),
            end_hijri=_reading(row.readings.get("end_hijri")),
        ),
        showroom=ShowroomOut(name=row.showroom_name, suggested=row.showroom_suggested),
    )


@router.put(
    "/admin/contracts/{contract_id}/terms",
    status_code=HTTPStatus.NO_CONTENT,
    response_model=None,
)
@field_coded
async def confirm_contract_terms(
    contract_id: str, body: TermsUpdateIn, context: Annotated[RequestContext, _TERMS]
) -> Response:
    """Confirm or correct the terms of a contract whose number is confirmed. Changing a
    confirmed value needs a reason; old and new values are audited."""
    parsed = _uuid(contract_id)
    if parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    result = await store.confirm_terms(
        context.tx, parsed, body.terms.row(), body.reason, body.version
    )
    return _refusal(result, fields=True) or Response(status_code=HTTPStatus.NO_CONTENT)


# ---------------------------------------------------------------------------- contracts table
class PersonOut(BaseModel):
    id: UUID
    display_name: str


class AdminContractOut(BaseModel):
    """One row of the admin contracts table (P-23). An allow-list: no source path, no file
    name, no renewal target, nothing of the document's text but the two readings named below."""

    id: UUID
    # Provisional ("DOC-…") while ``confirmation`` is "pending".
    contract_number: str
    showroom_name: str | None
    unconfirmed: list[Literal["effective_from", "effective_to", "showroom_name"]]
    # Null while the contract waits for its city.
    city: CityOut | None
    status: ContractStatus
    renewal_confirmed: bool
    renewed_by: RenewedByOut | None
    effective_from: datetime.date | None
    effective_to: datetime.date | None
    # Confirmed values only.
    start_hijri: str | None
    end_hijri: str | None
    annual_rent: float | None
    end_not_stated: bool
    rent_not_stated: bool
    # As read from the current version; no person confirmed them.
    lessee_name: str | None
    unit_number: str | None
    confirmation: Literal["pending", "terms_unconfirmed", "needs_review", "confirmed"]
    number_confirmed_at: datetime.datetime | None
    terms_confirmed_at: datetime.datetime | None
    number_confirmed_by: PersonOut | None
    terms_confirmed_by: PersonOut | None
    # The current document version; 0 while none is processed.
    version: int
    version_count: int
    newer_version_pending: bool
    page_count: int
    archived: bool
    created_at: datetime.datetime


class AdminContractListOut(BaseModel):
    items: list[AdminContractOut]
    next_cursor: str | None
    # The contracts that match the filters and that the caller can read, on every page.
    total: int


_TABLE_PARAMETERS: Final = frozenset(
    {"limit", "cursor", "city_id", "status", "confirmation", "q", "sort", "view", "end_unknown"}
)
_MAX_TABLE_CURSOR_LENGTH: Final = 512
_TableCursor = Annotated[
    str | None, Query(max_length=_MAX_TABLE_CURSOR_LENGTH, pattern=r"^[A-Za-z0-9_=-]+$")
]
_TableSort = Literal[
    "contract_number",
    "-contract_number",
    "effective_to",
    "-effective_to",
    "annual_rent",
    "-annual_rent",
    "created_at",
    "-created_at",
]
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")
_RENT_KEY: Final = re.compile(r"[0-9]{1,12}(\.[0-9]{1,2})?")


def _table_fingerprint(*parts: str | None) -> str:
    """What a cursor of the table is bound to: the order and every filter. Not a secret and
    not a protection: a changed cursor only moves the caller inside their own rows."""
    text = json.dumps(parts, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _encode_table_cursor(fingerprint: str, value: table.SortKey, row_id: UUID) -> str:
    if value is None:
        key = None
    elif isinstance(value, datetime.date):  # a date-time too
        key = value.isoformat()
    else:
        key = str(value)
    raw = json.dumps([fingerprint, key, str(row_id)], ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_table_cursor(
    cursor: str, fingerprint: str, sql_type: str
) -> tuple[table.SortKey, UUID]:
    """The position to continue after. A cursor of another order or filter, and anything
    malformed, is a validation error; the sort value is parsed here, never by the database."""
    try:
        parts = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8"))
        if not isinstance(parts, list) or len(parts) != 3 or parts[0] != fingerprint:
            raise ValueError("not a cursor of this request")
        key, row_id = parts[1], UUID(parts[2])
        if key is None:
            return None, row_id
        # The rule of a confirmed contract number: no control character (a no-break space,
        # which the confirmation accepts, is not one).
        if not isinstance(key, str) or len(key) > 64 or _CONTROL.search(key):
            raise ValueError("not a sort value")
        if sql_type == "date":
            return datetime.date.fromisoformat(key), row_id
        if sql_type == "numeric":
            if _RENT_KEY.fullmatch(key) is None:
                raise ValueError("not an amount")
            return Decimal(key), row_id
        if sql_type == "timestamptz":
            moment = datetime.datetime.fromisoformat(key)
            if moment.tzinfo is None:
                raise ValueError("no time zone")
            return moment.astimezone(datetime.UTC), row_id
        return key, row_id
    except (ValueError, TypeError, AttributeError, OverflowError, InvalidOperation) as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY) from error


@router.get("/admin/contracts")
async def list_contract_table(
    request: Request,
    context: Annotated[RequestContext, _DETAILS],
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _TableCursor = None,
    city_id: UUID | None = None,
    status: ContractStatus | None = None,
    confirmation: Literal["pending", "terms_unconfirmed", "needs_review", "confirmed"]
    | None = None,
    q: SearchText = None,
    sort: _TableSort = "contract_number",
    view: ContractView | None = None,
    end_unknown: bool = False,
) -> AdminContractListOut:
    """The full contracts table: the contracts the caller can read (RLS decides), the waiting
    ones included, filtered, ordered and counted. The permission opens the table, not a row."""
    if not _TABLE_PARAMETERS.issuperset(request.query_params.keys()):
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY)
    text = search_text(q)
    name = sort.removeprefix("-")
    fingerprint = _table_fingerprint(
        sort,
        None if city_id is None else str(city_id),
        status,
        confirmation,
        text,
        view,
        "end_unknown" if end_unknown else None,
    )
    after = (
        None if cursor is None else _decode_table_cursor(cursor, fingerprint, table.SORTS[name][1])
    )
    total, rows = await table.contract_table(
        context.tx,
        context.principal,
        sort=name,
        descending=sort.startswith("-"),
        city_id=city_id,
        status=status,
        confirmation=confirmation,
        query=text,
        after=after,
        limit=limit + 1,
        view=view,
        end_unknown=end_unknown,
    )
    page = rows[:limit]
    # Only the returned page counts as read (OPEN-16); the look-ahead row is not returned.
    await table.audit_table(context.tx, page)
    people = await table.confirmers(context.tx, [row.id for row in page])
    items = []
    for row in page:
        number_by, terms_by = people.get(row.id, (None, None))
        items.append(
            AdminContractOut(
                id=row.id,
                contract_number=row.contract_number,
                showroom_name=row.showroom_name,
                unconfirmed=list(row.unconfirmed),
                city=None if row.city is None else _city(row.city),
                status=row.status,
                renewal_confirmed=row.renewal_confirmed,
                renewed_by=None
                if row.renewed_by is None
                else RenewedByOut(
                    contract_id=row.renewed_by.contract_id,
                    contract_number=row.renewed_by.contract_number,
                    starts_on=row.renewed_by.starts_on,
                ),
                effective_from=row.effective_from,
                effective_to=row.effective_to,
                start_hijri=row.start_hijri,
                end_hijri=row.end_hijri,
                annual_rent=None if row.annual_rent is None else float(row.annual_rent),
                end_not_stated=row.end_not_stated,
                rent_not_stated=row.rent_not_stated,
                lessee_name=row.lessee_name,
                unit_number=row.unit_number,
                confirmation=row.confirmation,
                number_confirmed_at=row.number_confirmed_at,
                terms_confirmed_at=row.terms_confirmed_at,
                number_confirmed_by=None
                if number_by is None
                else PersonOut(id=number_by.id, display_name=number_by.display_name),
                terms_confirmed_by=None
                if terms_by is None
                else PersonOut(id=terms_by.id, display_name=terms_by.display_name),
                version=row.version,
                version_count=row.version_count,
                newer_version_pending=row.newer_version_pending,
                page_count=row.page_count,
                archived=row.archived,
                created_at=row.created_at,
            )
        )
    return AdminContractListOut(
        items=items,
        next_cursor=_encode_table_cursor(fingerprint, page[-1].sort_value, page[-1].id)
        if len(rows) > limit
        else None,
        total=total,
    )


@router.get("/admin/needs-attention")
async def list_versions_needing_attention(
    context: Annotated[RequestContext, _ASSIGN],
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _Cursor = None,
) -> AttentionListOut:
    """Document versions whose processing failed for good or produced no searchable text."""
    rows = await store.list_attention(
        context.tx, context.principal, _decode_cursor(cursor), limit + 1
    )
    page = rows[:limit]
    await store.audit_attention(context.tx, page)
    return AttentionListOut(
        items=[
            AttentionOut(
                contract_id=row.contract_id,
                contract_number=row.contract_number,
                city=_city(row.city),
                version=row.version,
                reason=row.reason,
                since=row.since,
            )
            for row in page
        ],
        next_cursor=_encode_cursor(page[-1].since, page[-1].document_id)
        if len(rows) > limit
        else None,
    )


# ---------------------------------------------------------------------------- cities
@router.get("/cities")
async def list_assignable_cities(context: Annotated[RequestContext, _CITY_LIST]) -> CityListOut:
    """The active cities without the reserved city: those a contract can be confirmed into, and
    those a user can be granted (``user:manage_cities``, HANDOFF §4 2026-12-20)."""
    return CityListOut(items=[_city(row) for row in await store.list_active_cities(context.tx)])


def _only[T](rows: list[T]) -> T:
    """The row a write just changed. If the readback does not see it, the answer is the same 404
    as for a missing object (and the request transaction rolls back), never an IndexError."""
    if len(rows) != 1:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return rows[0]


@router.get("/admin/cities")
async def list_cities(context: Annotated[RequestContext, _CITIES]) -> AdminCityListOut:
    """Every city with its spelling variants. The reserved city is listed and read-only."""
    return AdminCityListOut(items=[_admin_city(row) for row in await store.list_cities(context.tx)])


@router.post("/admin/cities", status_code=HTTPStatus.CREATED, response_model=AdminCityOut)
async def create_city(body: CityCreateIn, context: Annotated[RequestContext, _CITIES]) -> Any:
    refused = _refusal(await store.add_city(context.tx, body.code, body.name, body.name_ar))
    if refused is not None:
        return refused
    created = [row for row in await store.list_cities(context.tx) if row.city.code == body.code]
    return _admin_city(_only(created))


@router.patch("/admin/cities/{city_id}", response_model=AdminCityOut)
async def update_city(
    city_id: str, body: CityPatchIn, context: Annotated[RequestContext, _CITIES]
) -> Any:
    """Change names or the active flag, or add spelling variants. Not for the reserved city."""
    parsed = _uuid(city_id)
    if parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    refused = _refusal(
        await store.update_city(
            context.tx, parsed, body.name, body.name_ar, body.is_active, body.add_variants
        )
    )
    if refused is not None:
        return refused
    updated = [row for row in await store.list_cities(context.tx) if row.city.id == parsed]
    return _admin_city(_only(updated))


# ---------------------------------------------------------------------------- users
@router.get("/admin/users")
async def list_users(context: Annotated[RequestContext, _USERS]) -> AdminUserListOut:
    """The people who can sign in, with their cities. No address and no login subject."""
    cities = await store.city_catalogue(context.tx)
    return AdminUserListOut(
        items=[_admin_user(row, cities) for row in await store.list_users(context.tx)]
    )


@router.patch("/admin/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: str, body: UserPatchIn, context: Annotated[RequestContext, _USERS]
) -> Any:
    """Switch another person on or off, give or take the right to upload (``user:manage``),
    or set their cities (``user:manage_cities``). The function checks the permission of each
    given field, and everything before it changes anything."""
    parsed = _uuid(user_id)
    if parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    refused = _refusal(
        await store.update_user(context.tx, parsed, body.is_active, body.city_ids, body.can_upload)
    )
    if refused is not None:
        return refused
    cities = await store.city_catalogue(context.tx)
    updated = [row for row in await store.list_users(context.tx) if row.id == parsed]
    return _admin_user(_only(updated), cities)


class PasswordSetIn(BaseModel):
    """The login name the person will use. The temporary password is made by the server."""

    model_config = ConfigDict(extra="forbid")

    login_name: Annotated[str, StringConstraints(pattern=passwords.LOGIN_NAME_PATTERN)]

    @field_validator("login_name", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> object:
        # Trimmed and lower case before the pattern is checked ("  User.B " is "user.b").
        return value.strip().lower() if isinstance(value, str) else value


class PasswordSetOut(BaseModel):
    login_name: str
    temporary_password: str


@router.post("/admin/users/{user_id}/password", response_model=PasswordSetOut)
async def set_user_password(
    user_id: str,
    body: PasswordSetIn,
    request: Request,
    response: Response,
    context: Annotated[RequestContext, _USER_MANAGE],
) -> Any:
    """Give another person a login name and a temporary password (P-18, ``user:manage``). The
    password is shown once, here, and must be changed at the next login; every session of that
    person ends. Not stored or logged in clear anywhere."""
    parsed = _uuid(user_id)
    if parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    temporary = passwords.temporary_password()
    sessions: SessionService = request.app.state.sessions
    hashed = await sessions.hashing.run(passwords.hash_password, temporary)
    refused = _refusal(await set_password(context.tx, parsed, body.login_name, hashed))
    if refused is not None:
        return refused
    response.headers["Cache-Control"] = "no-store"
    return PasswordSetOut(login_name=body.login_name, temporary_password=temporary)
