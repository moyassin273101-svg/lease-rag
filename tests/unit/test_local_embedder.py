"""P-16: the client adapter of the embedder service, against a local stand-in server."""

import asyncio
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from lease_rag.ports.llm import EmbeddingProvider
from lease_rag.providers.local_embedder import (
    KEY_HEADER,
    MAX_CHARS,
    EmbedderUnavailable,
    LocalEmbedder,
)

KEY = "s" * 40


class Handler(BaseHTTPRequestHandler):
    requests: ClassVar[list[dict[str, Any]]] = []
    reply: ClassVar[Any] = None
    status: ClassVar[int] = 200

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.requests.append({"key": self.headers.get(KEY_HEADER), **body})
        reply = Handler.reply
        if reply is None:
            reply = {"model": "m", "dimension": 2, "vectors": [[0.6, 0.8] for _ in body["texts"]]}
        payload = json.dumps(reply).encode()
        self.send_response(Handler.status)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_: object) -> None:
        return


@pytest.fixture
def server() -> Iterator[str]:
    Handler.requests, Handler.reply, Handler.status = [], None, 200
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def embedder(url: str) -> LocalEmbedder:
    return LocalEmbedder(url, KEY, name="m", dimension=2, timeout_seconds=5)


def test_it_implements_the_port(server: str) -> None:
    assert isinstance(embedder(server), EmbeddingProvider)


def test_passages_go_in_batches_of_64_with_the_key(server: str) -> None:
    vectors = asyncio.run(embedder(server).embed([f"t{i}" for i in range(130)]))
    assert len(vectors) == 130
    assert [len(r["texts"]) for r in Handler.requests] == [64, 64, 2]
    assert {(r["kind"], r["key"]) for r in Handler.requests} == {("passage", KEY)}


def test_a_query_is_embedded_as_a_query_and_cut_to_the_limit(server: str) -> None:
    assert asyncio.run(embedder(server).embed_query("x" * (MAX_CHARS + 10))) == [0.6, 0.8]
    (request,) = Handler.requests
    assert request["kind"] == "query"
    assert len(request["texts"][0]) == MAX_CHARS


@pytest.mark.parametrize(
    ("status", "reply"),
    [
        (401, {}),
        (500, {}),
        (200, {"model": "other", "vectors": [[0.6, 0.8]]}),
        (200, {"model": "m", "vectors": [[0.6]]}),
        (200, {"model": "m", "vectors": [[0.6, "x"]]}),
        (200, {"model": "m", "vectors": []}),
        (200, ["not", "an", "object"]),
    ],
)
def test_an_unexpected_reply_is_embedder_unavailable(server: str, status: int, reply: Any) -> None:
    Handler.status, Handler.reply = status, reply
    with pytest.raises(EmbedderUnavailable) as raised:
        asyncio.run(embedder(server).embed_query("نص سري"))
    assert "نص سري" not in str(raised.value)


def test_an_unreachable_embedder_is_embedder_unavailable() -> None:
    with pytest.raises(EmbedderUnavailable):
        asyncio.run(
            LocalEmbedder("http://127.0.0.1:9", KEY, "m", 2, timeout_seconds=1).embed(["x"])
        )


@pytest.mark.parametrize("url", ["https://embedder:8090", "ftp://x", "embedder:8090"])
def test_only_a_plain_internal_url_is_accepted(url: str) -> None:
    with pytest.raises(ValueError, match="internal network"):
        LocalEmbedder(url, KEY, "m", 2)
