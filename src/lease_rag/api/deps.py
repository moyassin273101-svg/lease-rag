"""The one place where a request becomes an authenticated, authorized database transaction.

Every route except the public ones declares ``require_permission(...)`` or ``require_session()``
(a test fails otherwise). The order is the one of rbac-authorization.md section 7:

1. authenticate: the session cookie is looked up server-side; the user ID comes from nowhere else;
2. open one transaction and set the user context;
3. load the user's active status and permissions inside it;
4. count the request against the user's rate limit;
5. check the declared permission — before the handler runs any resource query;
6. hand the transaction to the handler.

A route that reads a large body (the upload, P-23) declares ``require_permission_detached``
instead: steps 1 to 5 run in a short transaction that ends before the handler starts, and the
handler opens short transactions of its own, each of which repeats steps 1 to 3 and 5.

A denial or a limit hit is written to the audit log and committed; then the request is refused.
Nothing sent by the client (IDs, roles, permissions, cities) is read here.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from http import HTTPStatus
from typing import Final
from uuid import UUID

from fastapi import HTTPException, Request

from lease_rag.config import Settings
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.db import Database, UserTransaction
from lease_rag.infrastructure.repositories import (
    Principal,
    audit,
    hit_rate_limit,
    load_principal,
    password_change_required,
)
from lease_rag.services.auth import SessionService

SESSION_COOKIE: Final = "lease_session"
_API_LIMIT: Final = "api"
_API_WINDOW_SECONDS: Final = 60


@dataclass(frozen=True)
class RequestContext:
    """What a handler gets: who is asking, and their transaction."""

    principal: Principal
    tx: UserTransaction
    # P-18: the user must replace a temporary password; only the routes declared with
    # ``while_password_change_pending`` are reachable meanwhile.
    password_change_required: bool = False


@dataclass(frozen=True)
class RouteLimit:
    """A per-user limit of one route, on top of the general one (ADR-0010). ``setting`` names
    the ``Settings`` field with the allowed requests per minute."""

    name: str
    setting: str
    reason_code: str


class Requirement:
    """A route's declared access rule, used as a FastAPI dependency.

    ``permission`` is the permission code the caller must hold; a tuple means "any one of
    these"; ``None`` means "a valid session is enough" and is allowed only on the routes listed
    in the permission-declaration test.
    """

    def __init__(
        self,
        permission: Permission | tuple[Permission, ...] | None,
        limit: "RouteLimit | None" = None,
        *,
        while_password_change_pending: bool = False,
    ) -> None:
        self.permission = permission
        self.limit = limit
        self.while_password_change_pending = while_password_change_pending

    def _refuses(self, principal: Principal) -> bool:
        if self.permission is None:
            return False
        needed = self.permission if isinstance(self.permission, tuple) else (self.permission,)
        return not any(permission in principal.permissions for permission in needed)

    @asynccontextmanager
    async def checked(
        self, request: Request, *, count: bool = True
    ) -> AsyncIterator[RequestContext]:
        """The steps of the module text, as one transaction that ends with the ``with`` block.

        ``count=False`` is for a second transaction of one request (``DetachedRequirement``):
        the request was counted against the general limit by its first one."""
        database: Database = request.app.state.database
        sessions: SessionService = request.app.state.sessions
        settings: Settings = request.app.state.settings

        user_id = await sessions.user_for(request.cookies.get(SESSION_COOKIE))
        if user_id is None:
            raise HTTPException(HTTPStatus.UNAUTHORIZED)

        refusal: HTTPException
        async with database.user_transaction(user_id) as tx:
            principal = await load_principal(tx)
            if principal is None:
                # Deactivated between the session lookup and now.
                refusal = HTTPException(HTTPStatus.UNAUTHORIZED)
            else:
                wait = (
                    await hit_rate_limit(
                        tx, _API_LIMIT, settings.rate_limit_api_per_minute, _API_WINDOW_SECONDS
                    )
                    if count
                    else 0
                )
                pending = await password_change_required(tx, user_id)
                if wait > 0:
                    await audit(tx, "request.rate_limited", "denied", "rate_limit")
                    refusal = HTTPException(
                        HTTPStatus.TOO_MANY_REQUESTS, headers={"Retry-After": str(wait)}
                    )
                elif pending and not self.while_password_change_pending:
                    await audit(tx, "request.denied", "denied", "password_change_required")
                    refusal = HTTPException(HTTPStatus.FORBIDDEN)
                elif self._refuses(principal):
                    await audit(tx, "request.denied", "denied", "permission")
                    refusal = HTTPException(HTTPStatus.FORBIDDEN)
                elif (
                    count
                    and self.limit is not None
                    and (
                        wait := await hit_rate_limit(
                            tx,
                            self.limit.name,
                            getattr(settings, self.limit.setting),
                            _API_WINDOW_SECONDS,
                        )
                    )
                ):
                    # The route's own, tighter limit; counted only for callers who may use it.
                    await audit(tx, "request.rate_limited", "denied", self.limit.reason_code)
                    refusal = HTTPException(
                        HTTPStatus.TOO_MANY_REQUESTS, headers={"Retry-After": str(wait)}
                    )
                else:
                    yield RequestContext(principal, tx, password_change_required=pending)
                    return
        # The transaction above is committed here, so the audit row and the counter persist.
        raise refusal

    async def __call__(self, request: Request) -> AsyncIterator[RequestContext]:
        async with self.checked(request) as context:
            yield context


class Detached:
    """What the handler of a ``DetachedRequirement`` gets: who asked, and a way to open a
    short transaction when it needs one. No database connection is held in between."""

    def __init__(self, requirement: "DetachedRequirement", request: Request, user_id: UUID) -> None:
        self._requirement = requirement
        self._request = request
        self.user_id = user_id

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[RequestContext]:
        """One more transaction of this request. Nothing decided before it is trusted: the
        session cookie is resolved again and must give the same user, who must still be
        active, without a pending password change, and hold the declared permission."""
        async with self._requirement.checked(self._request, count=False) as context:
            if context.principal.user_id != self.user_id:
                raise HTTPException(HTTPStatus.UNAUTHORIZED)
            yield context


class DetachedRequirement(Requirement):
    """The second form of a route's access rule (P-23), for a route that reads a large body.

    The same checks as ``Requirement``, in a transaction that is committed and whose
    connection is back in the pool BEFORE the handler runs. The handler opens its own short
    transactions with ``Detached.transaction()``, each of which checks everything again, and
    holds none while it reads the request body."""

    async def __call__(self, request: Request) -> Detached:  # type: ignore[override]
        async with self.checked(request) as context:
            user_id = context.principal.user_id
        return Detached(self, request, user_id)


# Every route binds its Requirement with Depends(..., scope="function"): the transaction then
# commits before the response is sent, so a failed commit is an error response and never a 2xx
# for a change or an audit row that did not persist. tests/unit/test_access_declarations.py
# refuses a route that binds it otherwise.


def require_permission(permission: Permission, limit: "RouteLimit | None" = None) -> Requirement:
    """Declare the permission a route needs, and optionally its own rate limit."""
    return Requirement(permission, limit)


def require_permission_detached(permission: Permission) -> DetachedRequirement:
    """Declare the permission of a route that must hold no transaction while it reads its
    body. See ``DetachedRequirement``."""
    return DetachedRequirement(permission)


def require_any_permission(*permissions: Permission) -> Requirement:
    """Declare that a route needs at least one of the given permissions."""
    if len(permissions) < 2:
        raise ValueError("name at least two permissions, or use require_permission")
    return Requirement(tuple(permissions))


def require_session(*, while_password_change_pending: bool = False) -> Requirement:
    """Declare that a route needs a valid session and no particular permission.

    ``while_password_change_pending`` lets the route answer a user who must still replace a
    temporary password (P-18): only ``/me``, the password change and logout."""
    return Requirement(None, while_password_change_pending=while_password_change_pending)
