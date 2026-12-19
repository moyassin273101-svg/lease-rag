"""``EmbeddingProvider`` over the local embedder service (P-16, docs/design/phase6-plan.md 3).

The embedder runs in its own container on an internal network; no text leaves the machine. This
client uses the standard library only (no new runtime dependency) and runs the blocking request
in a worker thread. The key goes in a header and is never logged; neither are texts or vectors.
"""

import asyncio
import http.client
import json
import math
from collections.abc import Sequence
from typing import Final, Literal
from urllib.parse import urlsplit

MAX_TEXTS: Final = 64
MAX_CHARS: Final = 2_000
KEY_HEADER: Final = "X-Embedder-Key"


class EmbedderUnavailable(RuntimeError):
    """The embedder did not answer with vectors (down, refused, or an unexpected reply).

    The message names the failure class only, never a text."""


class LocalEmbedder:
    def __init__(
        self, url: str, key: str, name: str, dimension: int, timeout_seconds: float = 30.0
    ) -> None:
        parts = urlsplit(url)
        if parts.scheme != "http" or not parts.hostname:
            msg = "the embedder URL must be http://host:port on the internal network"
            raise ValueError(msg)
        self._host = parts.hostname
        self._port = parts.port or 80
        self._key = key
        self._timeout = timeout_seconds
        self.name = name
        self.dimension = dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Passage vectors, in batches of at most 64; each text cut to 2,000 characters."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), MAX_TEXTS):
            batch = [text[:MAX_CHARS] for text in texts[start : start + MAX_TEXTS]]
            vectors += await asyncio.to_thread(self._post, "passage", batch)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        (vector,) = await asyncio.to_thread(self._post, "query", [text[:MAX_CHARS]])
        return vector

    def _post(self, kind: Literal["query", "passage"], texts: list[str]) -> list[list[float]]:
        body = json.dumps({"kind": kind, "texts": texts}, ensure_ascii=False).encode("utf-8")
        connection = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
        try:
            connection.request(
                "POST",
                "/embed",
                body=body,
                headers={"Content-Type": "application/json", KEY_HEADER: self._key},
            )
            response = connection.getresponse()
            payload = response.read()
            status = response.status
        except (OSError, http.client.HTTPException) as error:
            raise EmbedderUnavailable(type(error).__name__) from None
        finally:
            connection.close()
        if status != 200:
            raise EmbedderUnavailable(f"status {status}")
        return self._vectors(payload, len(texts))

    def _vectors(self, payload: bytes, count: int) -> list[list[float]]:
        try:
            data = json.loads(payload)
            vectors = data["vectors"]
            model = data["model"]
        except (ValueError, KeyError, TypeError):
            raise EmbedderUnavailable("malformed reply") from None
        if model != self.name:
            raise EmbedderUnavailable("unexpected model")
        if not isinstance(vectors, list) or len(vectors) != count:
            raise EmbedderUnavailable("wrong number of vectors")
        out: list[list[float]] = []
        for vector in vectors:
            if (
                not isinstance(vector, list)
                or len(vector) != self.dimension
                or not all(isinstance(v, int | float) and math.isfinite(v) for v in vector)
            ):
                raise EmbedderUnavailable("malformed vector")
            out.append([float(v) for v in vector])
        return out
