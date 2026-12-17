"""Login and logout.

The login routes here are the DEVELOPMENT login (ADR-0012): they are added to the application
only when ``LEASE_ENVIRONMENT=development`` and ``LEASE_DEV_AUTH=true``. Logout and the session
cookie are the same for every authenticator.
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from lease_rag.api.client_address import client_address
from lease_rag.api.deps import SESSION_COOKIE, RequestContext, require_session
from lease_rag.config import Settings
from lease_rag.dev.data import USERS
from lease_rag.services.auth import Authenticator, SessionService

router = APIRouter(prefix="/auth", tags=["auth"])
dev_router = APIRouter(prefix="/auth", tags=["auth"])


class DevLoginRequest(BaseModel):
    """Only the user name. Unknown fields are rejected, so nothing else can be smuggled in."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=r"^[a-z0-9_]{1,32}$")


class DevUserOut(BaseModel):
    username: str
    display_name: str


class DevUsersOut(BaseModel):
    users: list[DevUserOut]


def _set_session_cookie(response: Response, settings: Settings, value: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=settings.session_absolute_seconds,
        path=settings.session_cookie_path,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE,
        path=settings.session_cookie_path,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="strict",
    )


@dev_router.get("/dev-users")
async def dev_users() -> DevUsersOut:
    """The seeded development users, for the login screen. A static list; no database read."""
    return DevUsersOut(
        users=[DevUserOut(username=user.username, display_name=user.display_name) for user in USERS]
    )


@dev_router.post("/dev-login", status_code=HTTPStatus.NO_CONTENT)
async def dev_login(body: DevLoginRequest, request: Request, response: Response) -> None:
    """Start a session as a seeded user. One generic failure for every reason."""
    sessions: SessionService = request.app.state.sessions
    authenticator: Authenticator = request.app.state.authenticator
    settings: Settings = request.app.state.settings

    source = client_address(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
        settings.trusted_proxies,
    )
    result = await sessions.login(authenticator, body.username, source)
    if result.retry_after_seconds > 0:
        raise HTTPException(
            HTTPStatus.TOO_MANY_REQUESTS,
            headers={"Retry-After": str(result.retry_after_seconds)},
        )
    if result.session_value is None:
        raise HTTPException(HTTPStatus.UNAUTHORIZED)
    _set_session_cookie(response, settings, result.session_value)


@router.post("/logout", status_code=HTTPStatus.NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    _context: Annotated[RequestContext, Depends(require_session(), scope="function")],
) -> None:
    """End the current session and clear its cookie."""
    sessions: SessionService = request.app.state.sessions
    settings: Settings = request.app.state.settings
    await sessions.logout(request.cookies.get(SESSION_COOKIE))
    _clear_session_cookie(response, settings)
