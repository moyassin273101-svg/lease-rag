"""The current user: who the server says you are, with your cities and permissions."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from lease_rag.api.deps import RequestContext, require_session
from lease_rag.infrastructure.repositories import list_user_cities

router = APIRouter(tags=["me"])


class CityOut(BaseModel):
    id: UUID
    code: str
    name: str
    name_ar: str


class MeOut(BaseModel):
    id: UUID
    display_name: str
    cities: list[CityOut]
    permissions: list[str]
    # P-18: a temporary password must be replaced before anything else is allowed.
    must_change_password: bool = False


@router.get("/me")
async def me(
    context: Annotated[
        RequestContext,
        Depends(require_session(while_password_change_pending=True), scope="function"),
    ],
) -> MeOut:
    cities = await list_user_cities(context.tx)
    return MeOut(
        id=context.principal.user_id,
        display_name=context.principal.display_name,
        cities=[
            CityOut(id=city.id, code=city.code, name=city.name, name_ar=city.name_ar)
            for city in cities
        ],
        # Shown so the UI can hide what the user cannot do. The server decides again each time.
        permissions=sorted(context.principal.permissions),
        must_change_password=context.password_change_required,
    )
