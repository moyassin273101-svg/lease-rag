"""Login and logout.

- ``dev_router``: the DEVELOPMENT login (ADR-0012), added only when
  ``LEASE_ENVIRONMENT=development`` and ``LEASE_DEV_AUTH=true``, and not with the password login.
- ``password_router``: the interim username and password login and the own password change
  (P-18, ADR-0012 addendum), added when ``LEASE_PASSWORD_LOGIN=true``.

Logout and the session cookie are the same for every authenticator. No password, hash or login
name is logged.
"""

from http import HTTPStatus
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from lease_rag.api.client_address import client_address
from lease_rag.api.deps import SESSION_COOKIE, RequestContext, require_session
from lease_rag.api.errors import error_response
from lease_rag.config import Settings
from lease_rag.dev.data import USERS
from lease_rag.infrastructure.repositories import change_own_password, own_password_credentials
from lease_rag.services import passwords
from lease_rag.services.auth import Authenticator, SessionService

router = APIRouter(prefix="/auth", tags=["auth"])
dev_router = APIRouter(prefix="/auth", tags=["auth"])
password_router = APIRouter(prefix="/auth", tags=["auth"])


class DevLoginRequest(BaseModel):
    """Only the user name. Unknown fields are rejected, so nothing else can be smuggled in."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=r"^[a-z0-9_]{1,32}$")


class PasswordLoginRequest(BaseModel):
    """Login name and password. The lengths bound the work; the login name's pattern is the
    database's, so anything else is refused before any lookup (with the same 401)."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=passwords.MAX_LENGTH)


class PasswordLoginOut(BaseModel):
    must_change_password: bool


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=passwords.MAX_LENGTH)
    new_password: str = Field(min_length=1, max_length=passwords.MAX_LENGTH)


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

    result = await sessions.login(authenticator, body.username, _source(request, settings))
    if result.retry_after_seconds > 0:
        raise HTTPException(
            HTTPStatus.TOO_MANY_REQUESTS,
            headers={"Retry-After": str(result.retry_after_seconds)},
        )
    if result.session_value is None:
        raise HTTPException(HTTPStatus.UNAUTHORIZED)
    _set_session_cookie(response, settings, result.session_value)


def _source(request: Request, settings: Settings) -> str:
    return client_address(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
        settings.trusted_proxies,
    )


@password_router.post("/login")
async def password_login(
    body: PasswordLoginRequest, request: Request, response: Response
) -> PasswordLoginOut:
    """Start a session with a login name and password. Wrong user, wrong password, inactive user
    and no password set are one and the same 401; a lockout is 429 with Retry-After."""
    sessions: SessionService = request.app.state.sessions
    settings: Settings = request.app.state.settings
    login_name = body.username.strip().lower()
    result = await sessions.password_login(
        login_name,
        body.password,
        _source(request, settings),
        request.cookies.get(SESSION_COOKIE),
    )
    if result.session_value is None:
        if result.retry_after_seconds > 0:
            raise HTTPException(
                HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": str(result.retry_after_seconds)},
            )
        raise HTTPException(HTTPStatus.UNAUTHORIZED)
    _set_session_cookie(response, settings, result.session_value)
    return PasswordLoginOut(must_change_password=result.must_change_password)


@password_router.post("/password", status_code=HTTPStatus.NO_CONTENT, response_model=None)
async def change_password(
    body: PasswordChangeRequest,
    request: Request,
    response: Response,
    context: Annotated[
        RequestContext,
        Depends(require_session(while_password_change_pending=True), scope="function"),
    ],
) -> Any:
    """Replace one's own password: the current one is checked (a wrong one counts as a failed
    login), the new one meets the policy. Every session of the user ends and a new cookie is
    issued. Acts only on the session's user; no user ID is read from the request."""
    sessions: SessionService = request.app.state.sessions
    settings: Settings = request.app.state.settings
    own = await own_password_credentials(context.tx)
    if own is None:
        raise HTTPException(HTTPStatus.FORBIDDEN)
    login_name, stored_hash = own
    wait = await sessions.check_current_password(
        context.tx, login_name, stored_hash, body.current_password, _source(request, settings)
    )
    # Returned, not raised: the failure was counted in this transaction, which must commit.
    if wait is not None:
        if wait > 0:
            return error_response(HTTPStatus.TOO_MANY_REQUESTS, {"Retry-After": str(wait)})
        return error_response(HTTPStatus.UNAUTHORIZED)
    if passwords.policy_refusal(body.new_password, login_name, body.current_password):
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY)
    new_hash = await sessions.hashing.run(passwords.hash_password, body.new_password)
    changed = await change_own_password(context.tx, new_hash, stored_hash)
    if changed == "rejected:password_changed":
        # An administrator reset the password meanwhile: nothing written (audited); sign in again.
        return error_response(HTTPStatus.CONFLICT)
    if changed != "ok":
        raise HTTPException(HTTPStatus.FORBIDDEN)
    # The function ended every session of the user (in this transaction); a new one follows.
    session_value = await sessions.new_session_in(context.tx, context.principal.user_id)
    _set_session_cookie(response, settings, session_value)
    return None


@router.post("/logout", status_code=HTTPStatus.NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    _context: Annotated[
        RequestContext,
        Depends(require_session(while_password_change_pending=True), scope="function"),
    ],
) -> None:
    """End the current session and clear its cookie."""
    sessions: SessionService = request.app.state.sessions
    settings: Settings = request.app.state.settings
    await sessions.logout(request.cookies.get(SESSION_COOKIE))
    _clear_session_cookie(response, settings)
