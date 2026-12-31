"""Contracts the current user may see.

Which contracts those are is decided by the database (RLS under the user's context), not here.
A contract the user may not see does not exist for this code: a forbidden ID, an unknown ID, an
unassigned contract, and a malformed ID all give the same ``404`` (CLAUDE.md rule 4).

Response fields are an allow-list. ``renews_contract_id`` is not among them: it could name a
contract the user may not see. ``status`` is derived (OPEN-24); ``renewed_by`` names the renewing
contract only when the caller can read it as well.

``GET /contracts/{id}/versions`` lists the document versions for holders of
``contract:assign_city``: numbers, dates and states, no source path and no person.

``GET /contracts/{id}/pages/{n}/image`` serves the stored picture of a page of the current
document (F-141): the bytes as the loader stored them, never parsed or decoded here.
"""

import base64
import binascii
import datetime
from http import HTTPStatus
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from lease_rag.api.deps import RequestContext, require_permission
from lease_rag.api.errors import error_response
from lease_rag.api.me import CityOut
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.admin_repository import list_versions
from lease_rag.infrastructure.repositories import (
    ContractRow,
    audit,
    audit_listed,
    get_contract,
    list_contracts,
    page_image,
)

router = APIRouter(prefix="/contracts", tags=["contracts"])

MAX_PAGE_SIZE: Final = 100
DEFAULT_PAGE_SIZE: Final = 20
_MAX_CURSOR_LENGTH: Final = 128
_MAX_PAGE_NUMBER: Final = 100
# P-23: the text looked for in a contract list, 1 to 80 characters after trimming. The raw
# value may be longer by its surrounding spaces only.
MAX_SEARCH_TEXT: Final = 80
SearchText = Annotated[str | None, Query(max_length=4 * MAX_SEARCH_TEXT)]


def search_text(q: str | None) -> str | None:
    """The trimmed text to look for, or None when none was given. Empty, longer than 80
    characters, or with a control character: a validation error. The folding (letter forms,
    diacritics, case) is done by the database on both sides; the text is never sent back."""
    if q is None:
        return None
    text = q.strip()
    if not 1 <= len(text) <= MAX_SEARCH_TEXT or any(
        ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text
    ):
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY)
    return text


ContractStatus = Literal["active", "expired", "renewed", "not_started"]
ContractView = Literal["current", "upcoming", "archive"]


class RenewedByOut(BaseModel):
    contract_id: UUID
    contract_number: str
    # The confirmed start date of that contract; null while no person confirmed its terms.
    starts_on: datetime.date | None


class ContractOut(BaseModel):
    id: UUID
    contract_number: str
    # Derived (OPEN-24), never set by hand. "renewed" only once the renewal has started;
    # "expired" with renewal_confirmed is a gap: the renewal starts later.
    status: ContractStatus
    # A confirmed renewal exists, also one the caller cannot read (renewed_by is null then).
    renewal_confirmed: bool
    # The contract that renews this one; null also when the caller cannot read that contract.
    renewed_by: RenewedByOut | None
    effective_from: datetime.date | None
    effective_to: datetime.date | None
    # P-22: the showroom name; null when the contract has none. Until an administrator
    # confirmed the terms it is the name the file name suggests, and is listed in unconfirmed.
    showroom_name: str | None
    # Which of the values above were not verified by a person (F-139): shown as read from the
    # document or its file name, not as confirmed contract data.
    unconfirmed: list[Literal["effective_from", "effective_to", "showroom_name"]]
    city: CityOut
    # Visible only to holders of contract:archive or contract:read_all.
    archived: bool


class ContractDetailOut(ContractOut):
    # Pages of the current document version; 0 while no version has been processed.
    page_count: int
    # A newer version is registered and is not the current one (not processed yet, or failed).
    newer_version_pending: bool


class VersionOut(BaseModel):
    version: int
    received_at: datetime.datetime
    # Null until the version has been processed.
    page_count: int | None
    # "current": the one answers and search use. "previous": an earlier one. "pending": newer
    # than the current one and not processed yet. "needs_attention": its processing failed.
    # "awaiting_decision": an uploaded version that waits for an administrator. "rejected": an
    # administrator rejected it (P-23).
    state: Literal[
        "current", "previous", "pending", "needs_attention", "awaiting_decision", "rejected"
    ]


class VersionListOut(BaseModel):
    items: list[VersionOut]


class ContractListOut(BaseModel):
    items: list[ContractOut]
    # Opaque. Pass it back as "cursor" to get the next page; absent on the last page.
    next_cursor: str | None


def _encode_cursor(contract_number: str) -> str:
    return base64.urlsafe_b64encode(contract_number.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> str:
    """The contract number to continue after. Anything malformed is a validation error."""
    try:
        return base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
    except (ValueError, binascii.Error) as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY) from error


def _city(row: ContractRow) -> CityOut:
    return CityOut(id=row.city.id, code=row.city.code, name=row.city.name, name_ar=row.city.name_ar)


def _contract(row: ContractRow) -> ContractOut:
    return ContractOut(
        id=row.id,
        contract_number=row.contract_number,
        status=row.status,
        renewed_by=None
        if row.renewed_by is None
        else RenewedByOut(
            contract_id=row.renewed_by.contract_id,
            contract_number=row.renewed_by.contract_number,
            starts_on=row.renewed_by.starts_on,
        ),
        renewal_confirmed=row.renewal_confirmed,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        showroom_name=row.showroom_name,
        unconfirmed=list(row.unconfirmed),
        city=_city(row),
        archived=row.archived,
    )


@router.get("", response_model=ContractListOut)
async def list_visible_contracts(
    context: Annotated[
        RequestContext, Depends(require_permission(Permission.CONTRACT_READ), scope="function")
    ],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[
        str | None, Query(max_length=_MAX_CURSOR_LENGTH, pattern=r"^[A-Za-z0-9_=-]+$")
    ] = None,
    q: SearchText = None,
    scope: Literal["upload_target"] | None = None,
    view: ContractView | None = None,
    end_unknown: bool = False,
) -> ContractListOut | JSONResponse:
    """One page of the caller's contracts, ordered by contract number. No total is returned.

    ``q`` narrows the list to a contract number or showroom name that contains it.
    ``scope=upload_target`` (P-23, OPEN-31) is the target list of a new version or a renewal:
    it needs ``contract:upload`` as well, and gives only contracts with a confirmed number
    that are not archived, in the caller's own cities unless the caller also holds
    ``contract:assign_city``. ``contract:read_all`` widens nothing there.
    ``view``: ``current`` (active), ``upcoming`` (not started yet) or ``archive`` (expired and
    renewed); every contract is in exactly one. ``end_unknown=true``: only contracts without a
    known end date, except those confirmed as "end not stated"."""
    text = search_text(q)
    if scope is not None and Permission.CONTRACT_UPLOAD not in context.principal.permissions:
        # Returned, not raised: the audit row is committed with the request's transaction.
        await audit(context.tx, "request.denied", "denied", "permission")
        return error_response(HTTPStatus.FORBIDDEN)
    after = None if cursor is None else _decode_cursor(cursor)
    rows = await list_contracts(
        context.tx,
        context.principal,
        after,
        limit + 1,
        query=text,
        upload_target=scope is not None,
        view=view,
        end_unknown=end_unknown,
    )
    page = rows[:limit]
    # Only the returned page counts as read (OPEN-16); the look-ahead row is not returned.
    await audit_listed(context.tx, page)
    return ContractListOut(
        items=[_contract(row) for row in page],
        next_cursor=_encode_cursor(page[-1].contract_number) if len(rows) > limit else None,
    )


@router.get("/{contract_id}")
async def get_visible_contract(
    contract_id: str,
    context: Annotated[
        RequestContext, Depends(require_permission(Permission.CONTRACT_READ), scope="function")
    ],
) -> ContractDetailOut:
    """One contract. Missing, forbidden, and malformed IDs are the same ``404``."""
    try:
        parsed = UUID(contract_id)
    except ValueError:
        parsed = None
    row = None if parsed is None else await get_contract(context.tx, context.principal, parsed)
    if row is None or row.page_count is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return ContractDetailOut(
        **_contract(row).model_dump(),
        page_count=row.page_count,
        newer_version_pending=row.newer_version_pending,
    )


@router.get("/{contract_id}/versions")
async def list_contract_versions(
    contract_id: str,
    context: Annotated[
        RequestContext,
        Depends(require_permission(Permission.CONTRACT_ASSIGN_CITY), scope="function"),
    ],
) -> VersionListOut:
    """The document versions of one contract, newest first, for the administrator. A contract
    the caller cannot read gives the same ``404`` as an unknown one."""
    try:
        parsed = UUID(contract_id)
    except ValueError:
        parsed = None
    row = None if parsed is None else await get_contract(context.tx, context.principal, parsed)
    if row is None or parsed is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return VersionListOut(
        items=[
            VersionOut(
                version=version.version,
                received_at=version.received_at,
                page_count=version.page_count,
                state=version.state,
            )
            for version in await list_versions(
                context.tx,
                parsed,
                assign_city=Permission.CONTRACT_ASSIGN_CITY in context.principal.permissions,
                archive=Permission.CONTRACT_ARCHIVE in context.principal.permissions,
            )
        ]
    )


@router.get("/{contract_id}/pages/{page_number}/image", response_class=Response)
async def get_page_image(
    contract_id: str,
    page_number: str,
    context: Annotated[
        RequestContext, Depends(require_permission(Permission.CONTRACT_READ), scope="function")
    ],
) -> Response:
    """The picture of one page of the contract's current document, as a PNG.

    One ``404`` for a malformed ID or page number, an unknown contract, one the caller cannot
    read, a page the document does not have, and an image that is not stored yet. The content
    type is fixed; nothing of the response comes from the request or from the source file's
    name. Each served image is audited as a read of the contract.
    """
    try:
        parsed = UUID(contract_id)
    except ValueError:
        parsed = None
    number = (
        int(page_number)
        if page_number.isascii() and page_number.isdigit() and len(page_number) <= 3
        else 0
    )
    image = (
        None
        if parsed is None or not 1 <= number <= _MAX_PAGE_NUMBER
        else await page_image(context.tx, context.principal, parsed, number)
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
