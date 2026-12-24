"""ASGI middleware: security headers, request ID, access log, and the last-resort error handler.

Written as plain ASGI callables (not ``BaseHTTPMiddleware``) so that context variables set here
are visible to the handlers, and so that a failure in a handler still gets a complete response.
"""

import logging
import re
import time
import traceback
import uuid
from typing import Final

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lease_rag.api.errors import error_body, internal_error_response
from lease_rag.log import request_id_var

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER: Final = "X-Request-ID"
# An incoming ID is accepted only in this shape; anything else is replaced, never logged.
_SAFE_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9._-]{8,64}")

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
)
PERMISSIONS_POLICY: Final = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
    "microphone=(), payment=(), usb=()"
)


class SecurityHeadersMiddleware:
    """Adds the security headers and ``Cache-Control: no-store`` to every HTTP response."""

    def __init__(self, app: ASGIApp, *, hsts_max_age_seconds: int | None = None) -> None:
        self._app = app
        self._hsts = (
            None
            if hsts_max_age_seconds is None
            else f"max-age={hsts_max_age_seconds}; includeSubDomains"
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = PERMISSIONS_POLICY
                if self._hsts is not None:
                    headers["Strict-Transport-Security"] = self._hsts
                # Always, for every response of this application (ADR-0010): a value set by a
                # handler is overwritten. The application serves no static files; if it ever
                # does, they are excluded here explicitly by path prefix.
                # One exception: "private, no-store", set by the page-image route, is kept.
                if headers.get("Cache-Control") != "private, no-store":
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self._app(scope, receive, send_with_headers)


class OriginCheckMiddleware:
    """CSRF defence: a state-changing request must come from a trusted origin.

    Browsers send ``Origin`` with every cross-site request that can change state and with
    same-origin ``POST``. A request with an unsafe method is accepted only when its ``Origin``
    header is one of the configured origins; a missing header is refused too. The session
    cookie is ``SameSite=Strict`` as well; this check does not depend on that.
    """

    _UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})

    def __init__(self, app: ASGIApp, *, trusted_origins: tuple[str, ...]) -> None:
        self._app = app
        self._trusted = frozenset(trusted_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in self._UNSAFE_METHODS:
            origin = Headers(scope=scope).get("origin")
            if origin is None or origin not in self._trusted:
                response = JSONResponse(error_body("forbidden", "Forbidden"), status_code=403)
                await response(scope, receive, send)
                return
        await self._app(scope, receive, send)


def _stack_locations(exc: BaseException) -> list[str]:
    """Where the exception travelled: file, line, function. No source text, no message."""
    return [
        f"{frame.filename}:{frame.lineno}:{frame.name}"
        for frame in traceback.extract_tb(exc.__traceback__)
    ]


class RequestContextMiddleware:
    """Gives each request an ID, writes one access line, and turns any unhandled exception into
    the generic 500 response.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get(REQUEST_ID_HEADER, "")
        request_id = incoming if _SAFE_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        context_reset = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 0

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            try:
                await self._app(scope, receive, send_with_request_id)
            except Exception as exc:
                logger.error(  # the traceback text is deliberately not logged
                    "unhandled exception",
                    extra={"error_type": type(exc).__name__, "stack": _stack_locations(exc)},
                )
                if status_code:
                    # The response has already started; it cannot be replaced.
                    raise
                await internal_error_response()(scope, receive, send_with_request_id)
        finally:
            logger.info(
                "request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],  # path only: the query string is never logged
                    "status": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(context_reset)
