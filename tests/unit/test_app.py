"""Behaviour of the application shell: health, headers, CORS, errors, request ID, logging."""

import json
import logging
import sys

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from lease_rag.api.middleware import CONTENT_SECURITY_POLICY
from lease_rag.config import Settings
from lease_rag.log import JsonFormatter, configure_logging, request_id_var
from lease_rag.main import create_app

TRUSTED_ORIGIN = "https://ui.example"
INTERNAL_DETAIL = "SELECT * FROM app.contracts -- internal detail 4711"


class Item(BaseModel):
    count: int


@pytest.mark.parametrize("path", ["/health/live", "/health/ready"])
def test_health_endpoints(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_only_health_routes_exist(app: FastAPI) -> None:
    assert sorted(app.openapi()["paths"]) == ["/health/live", "/health/ready"]


@pytest.mark.parametrize("path", ["/health/live", "/no-such-path"])
def test_security_headers_and_no_store(client: TestClient, path: str) -> None:
    headers = client.get(path).headers
    assert headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
    for directive in (
        "default-src 'self'",
        "frame-ancestors 'none'",
        "object-src 'none'",
        "base-uri 'none'",
    ):
        assert directive in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "camera=()" in headers["Permissions-Policy"]
    assert headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in headers


def test_hsts_only_when_configured() -> None:
    settings = Settings(environment="test", hsts_enabled=True, hsts_max_age_seconds=600)
    with TestClient(create_app(settings)) as client:
        value = client.get("/health/live").headers["Strict-Transport-Security"]
    assert value == "max-age=600; includeSubDomains"


def test_cors_is_off_by_default(client: TestClient) -> None:
    origin = "https://unknown.example"
    simple = client.get("/health/live", headers={"Origin": origin})
    assert "access-control-allow-origin" not in simple.headers
    preflight = client.options(
        "/health/live",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert preflight.status_code == 405
    assert "access-control-allow-origin" not in preflight.headers


def test_cors_allow_list_denies_unknown_origin() -> None:
    allowed = "https://ui.example"
    settings = Settings(environment="test", cors_allowed_origins=(allowed,))
    with TestClient(create_app(settings)) as client:
        known = client.get("/health/live", headers={"Origin": allowed})
        unknown = client.get("/health/live", headers={"Origin": "https://unknown.example"})
        preflight = client.options(
            "/health/live",
            headers={
                "Origin": "https://unknown.example",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert known.headers["access-control-allow-origin"] == allowed
    assert "access-control-allow-credentials" not in known.headers
    assert "access-control-allow-origin" not in unknown.headers
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers


def test_request_id_generated_and_echoed(client: TestClient) -> None:
    first = client.get("/health/live").headers["X-Request-ID"]
    second = client.get("/health/live").headers["X-Request-ID"]
    assert len(first) == 32
    assert first != second
    assert request_id_var.get() == "-"


def test_safe_incoming_request_id_is_kept(client: TestClient) -> None:
    response = client.get("/health/live", headers={"X-Request-ID": "trace-1234.abcd_EF"})
    assert response.headers["X-Request-ID"] == "trace-1234.abcd_EF"


@pytest.mark.parametrize("bad", ["short", "a" * 65, "has space 123", "<script>alert(1)</script>"])
def test_unsafe_incoming_request_id_is_replaced(client: TestClient, bad: str) -> None:
    response = client.get("/health/live", headers={"X-Request-ID": bad})
    assert response.headers["X-Request-ID"] != bad
    assert len(response.headers["X-Request-ID"]) == 32


def _app_with_test_routes() -> FastAPI:
    """Routes that exist only in this test module, never in the application."""
    app = create_app(Settings(environment="test", trusted_origins=(TRUSTED_ORIGIN,)))

    async def boom() -> None:
        raise RuntimeError(INTERNAL_DETAIL)

    async def forbidden() -> None:
        raise HTTPException(status_code=403, detail=INTERNAL_DETAIL)

    async def create_item(item: Item) -> Item:
        return item

    async def cacheable() -> JSONResponse:
        return JSONResponse({"ok": True}, headers={"Cache-Control": "public, max-age=600"})

    app.add_api_route("/cacheable", cacheable, methods=["GET"])
    app.add_api_route("/boom", boom, methods=["GET"])
    app.add_api_route("/forbidden", forbidden, methods=["GET"])
    app.add_api_route("/items", create_item, methods=["POST"])
    return app


def test_unhandled_exception_gives_generic_body(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with TestClient(_app_with_test_routes()) as client:
        response = client.get("/boom", headers={"X-Request-ID": "request-0001"})

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "Internal server error",
            "request_id": "request-0001",
        }
    }
    assert response.headers["X-Request-ID"] == "request-0001"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    for leaked in (INTERNAL_DETAIL, "Traceback", "RuntimeError", "SELECT", ".py"):
        assert leaked not in response.text

    # The log names the exception class and where it happened, never its message.
    formatted = [JsonFormatter().format(record) for record in caplog.records]
    assert all(INTERNAL_DETAIL not in line for line in formatted)
    error_line = next(json.loads(line) for line in formatted if '"unhandled exception"' in line)
    assert error_line["error_type"] == "RuntimeError"
    assert any(location.endswith(":boom") for location in error_line["stack"])


def test_no_store_overrides_a_handler_value() -> None:
    with TestClient(_app_with_test_routes()) as client:
        response = client.get("/cacheable")
    assert response.status_code == 200
    assert response.headers.get_list("Cache-Control") == ["no-store"]


def test_http_exception_detail_is_not_sent() -> None:
    with TestClient(_app_with_test_routes()) as client:
        response = client.get("/forbidden")
    assert response.status_code == 403
    body = response.json()["error"]
    assert body["code"] == "forbidden"
    assert body["message"] == "Forbidden"
    assert body["request_id"] == response.headers["X-Request-ID"]
    assert INTERNAL_DETAIL not in response.text


def test_not_found_and_method_not_allowed_share_the_shape() -> None:
    with TestClient(_app_with_test_routes()) as client:
        not_found = client.get("/no-such-path")
        not_allowed = client.post("/health/live", headers={"Origin": TRUSTED_ORIGIN})
    assert not_found.status_code == 404
    assert not_allowed.status_code == 405
    assert not_allowed.headers["Allow"] == "GET"
    for response, code in ((not_found, "not_found"), (not_allowed, "method_not_allowed")):
        error = response.json()["error"]
        assert set(error) == {"code", "message", "request_id"}
        assert error["code"] == code
        assert error["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
@pytest.mark.parametrize(
    "headers",
    [{}, {"Origin": "https://evil.example"}, {"Origin": "null"}, {"Referer": TRUSTED_ORIGIN + "/"}],
)
def test_unsafe_method_without_a_trusted_origin_is_refused(
    method: str, headers: dict[str, str]
) -> None:
    """CSRF: refused before routing, whatever the path, with the generic body."""
    with TestClient(_app_with_test_routes()) as client:
        response = client.request(method, "/items", json={"count": 1}, headers=headers)
    assert response.status_code == 403
    error = response.json()["error"]
    assert (error["code"], error["message"]) == ("forbidden", "Forbidden")
    assert response.headers["Cache-Control"] == "no-store"


def test_no_origin_is_trusted_by_default(client: TestClient) -> None:
    response = client.post("/health/live", headers={"Origin": "http://testserver"})
    assert response.status_code == 403


def test_validation_error_does_not_echo_input() -> None:
    with TestClient(_app_with_test_routes()) as client:
        response = client.post(
            "/items", json={"count": "sensitive-value-999"}, headers={"Origin": TRUSTED_ORIGIN}
        )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["message"] == "Invalid request"
    assert error["details"] == [{"loc": ["body", "count"], "type": "int_parsing"}]
    assert "sensitive-value-999" not in response.text


def test_openapi_is_off_by_default_and_on_in_development(client: TestClient) -> None:
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404
    settings = Settings(environment="development", enable_openapi=True)
    with TestClient(create_app(settings)) as dev_client:
        assert dev_client.get("/openapi.json").status_code == 200
        assert dev_client.get("/docs").status_code == 404


def test_access_log_line_has_no_query_string_or_headers(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    client.get(
        "/health/live?q=query-marker-123",
        headers={"Authorization": "Bearer header-marker-456", "Cookie": "sid=cookie-marker-789"},
    )
    lines = [JsonFormatter().format(record) for record in caplog.records]
    access = next(json.loads(line) for line in lines if json.loads(line)["message"] == "request")
    assert access["method"] == "GET"
    assert access["path"] == "/health/live"
    assert access["status"] == 200
    assert access["request_id"] == "-"  # formatted after the request ended
    joined = "\n".join(lines)
    for marker in ("query-marker-123", "header-marker-456", "cookie-marker-789"):
        assert marker not in joined


def test_log_lines_carry_the_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    with TestClient(create_app(Settings(environment="test"))) as client:
        client.get("/health/live", headers={"X-Request-ID": "request-0002"})
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    access = next(line for line in lines if line["message"] == "request")
    assert access["request_id"] == "request-0002"


def test_json_formatter_ignores_exception_text_and_unknown_fields() -> None:
    try:
        raise ValueError(INTERNAL_DETAIL)
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    record.body = "request-body-marker"
    line = json.loads(JsonFormatter().format(record))
    assert set(line) == {"ts", "level", "logger", "message", "request_id"}
    assert line["message"] == "failed"


def test_configure_logging_is_idempotent_and_silences_server_access_log() -> None:
    configure_logging("INFO")
    configure_logging("INFO")
    marked = [h for h in logging.getLogger().handlers if getattr(h, "_lease_rag_handler", False)]
    assert len(marked) == 1
    assert logging.getLogger("uvicorn.access").disabled
