"""The server never logs a query string, including for a WebSocket upgrade request.

These tests start a real uvicorn server on a loopback socket, because the log line in question is
written by the server itself, before the application is called.
"""

import base64
import json
import logging
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import pytest
import uvicorn

from lease_rag.config import Settings
from lease_rag.log import JsonFormatter, QueryStringFilter, configure_logging
from lease_rag.main import create_app

MARKER = "synthetic-marker"
# The handshake nonce is random bytes, generated per run: it is not a credential, and a literal
# here would look like one to the secret scanner.
HANDSHAKE_NONCE = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
UPGRADE_REQUEST = (
    f"GET /health/live?token={MARKER} HTTP/1.1\r\n"
    "Host: 127.0.0.1\r\n"
    "Connection: Upgrade\r\n"
    "Upgrade: websocket\r\n"
    "Sec-WebSocket-Version: 13\r\n"
    f"Sec-WebSocket-Key: {HANDSHAKE_NONCE}\r\n"
    "\r\n"
).encode("ascii")


@contextmanager
def running_server(ws: Literal["auto", "none"]) -> Iterator[int]:
    """Run the application under uvicorn in a thread; yield the port."""
    app = create_app(Settings(environment="test"))
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = int(listener.getsockname()[1])
    # log_config=None: keep the application's logging setup, as create_app() leaves it.
    config = uvicorn.Config(app, ws=ws, access_log=False, log_config=None, lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "server did not start"
            time.sleep(0.01)
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def send_upgrade_request(port: int) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.sendall(UPGRADE_REQUEST)
        connection.settimeout(2)
        received = b""
        try:
            while chunk := connection.recv(4096):
                received += chunk
                if b"\r\n\r\n" in received and received.rstrip().endswith(b"}"):
                    break
        except TimeoutError:
            pass
    return received


def formatted(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(JsonFormatter().format(record) for record in caplog.records)


def test_upgrade_request_is_plain_http_when_websockets_are_off(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with running_server(ws="none") as port:
        response = send_upgrade_request(port)
    status_line = response.split(b"\r\n", 1)[0]
    # Handled by the application like any other GET: its headers are on the response.
    assert status_line == b"HTTP/1.1 200 OK"
    assert b"cache-control: no-store" in response.lower()
    lines = formatted(caplog)
    assert MARKER not in lines
    access = [json.loads(line) for line in lines.splitlines() if '"request"' in line]
    assert [entry["path"] for entry in access] == ["/health/live"]


def test_filter_removes_the_query_string_when_the_server_rejects_an_upgrade(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Second layer: with WebSocket support left on, the server logs the rejection itself."""
    caplog.set_level(logging.DEBUG)
    with running_server(ws="auto") as port:
        response = send_upgrade_request(port)
    assert response.split(b"\r\n", 1)[0] == b"HTTP/1.1 403 Forbidden"
    lines = formatted(caplog)
    assert "WebSocket /health/live" in lines  # the server did write its rejection line
    assert MARKER not in lines
    assert "?" not in lines


@pytest.mark.parametrize(
    ("message", "args", "expected"),
    [
        ('%s - "WebSocket %s" 403', ("127.0.0.1:1", "/a/b?token=x&y=z"), '- "WebSocket /a/b" 403'),
        ("GET /path?q=secret HTTP/1.1", None, "GET /path HTTP/1.1"),
        ("Started server process [%d]", (7,), "Started server process [7]"),
    ],
)
def test_query_string_filter(message: str, args: tuple[object, ...] | None, expected: str) -> None:
    record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, message, args, None)
    assert QueryStringFilter().filter(record)
    assert record.getMessage().endswith(expected)
    assert "?" not in record.getMessage()


def test_filter_is_installed_once_on_every_server_logger() -> None:
    configure_logging("INFO")
    configure_logging("INFO")
    for name in ("uvicorn", "uvicorn.error", "uvicorn.asgi"):
        installed = [f for f in logging.getLogger(name).filters if isinstance(f, QueryStringFilter)]
        assert len(installed) == 1


def test_image_and_readme_start_the_server_without_websockets() -> None:
    root = Path(__file__).resolve().parents[2]
    assert '"--ws", "none"' in (root / "Dockerfile").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    commands = [line for line in readme.splitlines() if "uvicorn lease_rag.main" in line]
    assert commands
    assert all("--ws none" in line for line in commands)
