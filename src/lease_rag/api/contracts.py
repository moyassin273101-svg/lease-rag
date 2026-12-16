"""Contracts the current user may see.

Which contracts those are is decided by the database (RLS under the user's context), not here.
A contract the user may not see does not exist for this code: a forbidden ID, an unknown ID, an
unassigned contract, and a malformed ID all give the same ``404`` (CLAUDE.md rule 4).

Response fields are an allow-list. ``renews_contract_id`` is not among them: it could name a
contract the user may not see.
"""

import base64
import binascii
import datetime
from http import HTTPStatus
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from lease_rag.api.deps import RequestContext, require_permission
from lease_rag.api.me import CityOut
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.repositories import (
    ContractRow,
    audit_listed,
    get_contract,
    list_contracts,
)

router = APIRouter(prefix="/contracts", tags=["contracts"])

MAX_PAGE_SIZE: Final = 100
DEFAULT_PAGE_SIZE: Final = 20
_MAX_CURSOR_LENGTH: Final = 128


class ContractOut(BaseModel):
    id: UUID
    contract_number: str
    status: str
    effective_from: datetime.date | None
    effective_to: datetime.date | None
    city: CityOut
    # Visible only to holders of contract:archive or contract:read_all.
    archived: bool


class ContractDetailOut(ContractOut):
    # Pages of the current document version; 0 while no version has been processed.
    page_count: int
    # A newer version is registered and is not the current one (not processed yet, or failed).
    newer_version_pending: bool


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
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        city=_city(row),
        archived=row.archived,
    )


@router.get("")
async def list_visible_contracts(
    context: Annotated[RequestContext, Depends(require_permission(Permission.CONTRACT_READ))],
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[
        str | None, Query(max_length=_MAX_CURSOR_LENGTH, pattern=r"^[A-Za-z0-9_=-]+$")
    ] = None,
) -> ContractListOut:
    """One page of the caller's contracts, ordered by contract number. No total is returned."""
    after = None if cursor is None else _decode_cursor(cursor)
    rows = await list_contracts(context.tx, context.principal, after, limit + 1)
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
    context: Annotated[RequestContext, Depends(require_permission(Permission.CONTRACT_READ))],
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
