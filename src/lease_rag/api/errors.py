"""Error responses: one generic JSON shape, with the request ID and nothing internal.

The client never receives a stack trace, an exception message, SQL, or an internal detail string.
"""

from collections.abc import Callable, Mapping
from http import HTTPStatus
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from lease_rag.log import request_id_var
from lease_rag.services.passwords import HashingBusy


def error_body(
    code: str, message: str, details: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Build the body used by every error response."""
    error: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": request_id_var.get(),
    }
    if details is not None:
        error["details"] = details
    return {"error": error}


def _status_code_name(status_code: int) -> tuple[str, str]:
    try:
        status = HTTPStatus(status_code)
    except ValueError:
        return "error", "Error"
    return status.name.lower(), status.phrase


def error_response(status_code: int, headers: Mapping[str, str] | None = None) -> JSONResponse:
    """The response of an HTTP error: the standard phrase of the status and nothing else.

    A handler returns it (instead of raising) when the refusal was already written to the audit
    log in the request's transaction: a raised error rolls that transaction back.
    """
    code, phrase = _status_code_name(status_code)
    return JSONResponse(error_body(code, phrase), status_code=status_code, headers=headers)


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return internal_error_response()
    # exc.detail is not sent: it may be an internal message. The standard phrase is enough.
    return error_response(exc.status_code, exc.headers)


# P-23: the closed list of field codes of the terms routes (docs/design/frontend-api-needs.md).
# "terms" stands for the object as a whole and for a field the list does not name.
FIELD_CODES: Final = frozenset(
    {
        "start_date",
        "end_date",
        "annual_rent",
        "start_hijri",
        "end_hijri",
        "end_not_stated",
        "rent_not_stated",
        "showroom_name",
        "reason",
        "version",
        "city_id",
        "contract_number",
        "renews_contract_id",
        "terms",
    }
)
# Keys of a request body that carry one of the codes under another name.
_FIELD_ALIASES: Final = {"terms_version": "version"}
_FIELD_CODED: Final[set[Callable[..., Any]]] = set()


def field_coded[F: Callable[..., Any]](endpoint: F) -> F:
    """Mark a route: every item of the details of its 422 carries ``field``."""
    _FIELD_CODED.add(endpoint)
    return endpoint


def _field_code(error: Mapping[str, Any]) -> str:
    """One code of the closed list for a validation error: the field a rule named itself,
    else the innermost named part of the location, else the terms as a whole. A key the
    client invented is never repeated."""
    context = error.get("ctx")
    named = context.get("field") if isinstance(context, Mapping) else None
    if isinstance(named, str) and named in FIELD_CODES:
        return named
    for part in reversed(error.get("loc", ())):
        code = _FIELD_ALIASES.get(part, part) if isinstance(part, str) else None
        if code in FIELD_CODES:
            return str(code)
    return "terms"


async def _validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return internal_error_response()
    coded = request.scope.get("endpoint") in _FIELD_CODED
    # Location and error type only. The rejected input value is never echoed back.
    details = [
        {
            "loc": [str(part) for part in error.get("loc", ())],
            "type": str(error.get("type", "")),
            **({"field": _field_code(error)} if coded else {}),
        }
        for error in exc.errors()
    ]
    return JSONResponse(
        error_body("validation_error", "Invalid request", details),
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
    )


def internal_error_response() -> JSONResponse:
    """The response for any unhandled exception."""
    return JSONResponse(
        error_body("internal_error", "Internal server error"),
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
    )


async def _hashing_busy_handler(request: Request, exc: Exception) -> JSONResponse:
    # Neutral: the same answer for every user and every outcome, so it says nothing about the
    # account. The request's transaction is rolled back; nothing was decided.
    return error_response(HTTPStatus.SERVICE_UNAVAILABLE, {"Retry-After": "1"})


def register_exception_handlers(app: FastAPI) -> None:
    """Attach the handlers for HTTP errors and request validation errors."""
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(HashingBusy, _hashing_busy_handler)
