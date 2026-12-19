"""The embedder service (P-16, docs/design/phase6-plan.md section 3): texts in, vectors out.

Runs in its own image with the model files baked in; it has no route out of its internal network.
This module does not import torch: the model is injected as an ``Encoder`` (``model.py`` loads
the real one), so the HTTP surface is tested without it.

- ``POST /embed`` ``{"kind": "query" | "passage", "texts": [...]}``: at most 64 texts, each
  1 to 2,000 characters; unknown fields are refused (422). Answers ``{"model", "dimension",
  "vectors"}``.
- Every request carries ``X-Embedder-Key``, compared in constant time with the key from the
  environment; a missing or wrong key is 401 with no detail.
- Logs carry counts and durations only, never a text, a vector or the key.
"""

import hmac
import logging
import time
from collections.abc import Sequence
from typing import Annotated, Final, Literal, Protocol

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_TEXTS: Final = 64
MAX_CHARS: Final = 2_000
KEY_HEADER: Final = "X-Embedder-Key"

logger = logging.getLogger(__name__)

Kind = Literal["query", "passage"]


class Encoder(Protocol):
    """A loaded model: normalized vectors of one fixed dimension."""

    name: str
    dimension: int

    def encode(self, kind: Kind, texts: Sequence[str]) -> list[list[float]]: ...


_Text = Annotated[str, StringConstraints(min_length=1, max_length=MAX_CHARS)]


class EmbedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Kind
    texts: list[_Text] = Field(min_length=1, max_length=MAX_TEXTS)


class EmbedOut(BaseModel):
    model: str
    dimension: int
    vectors: list[list[float]]


def create_app(encoder: Encoder, key: str) -> FastAPI:
    if len(key) < 32:
        msg = "the embedder key must have at least 32 characters"
        raise ValueError(msg)
    expected = key.encode("utf-8")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def check(given: str | None) -> None:
        if given is None or not hmac.compare_digest(given.encode("utf-8"), expected):
            raise HTTPException(status_code=401)

    @app.get("/health")
    def health() -> dict[str, str | int]:
        return {"model": encoder.name, "dimension": encoder.dimension}

    # A plain def: FastAPI runs it in a worker thread, so encoding does not block the loop.
    @app.post("/embed")
    def embed(
        body: EmbedIn,
        x_embedder_key: Annotated[str | None, Header(alias=KEY_HEADER)] = None,
    ) -> EmbedOut:
        check(x_embedder_key)
        start = time.perf_counter()
        vectors = encoder.encode(body.kind, body.texts)
        logger.info(
            "embedded",
            extra={
                "kind": body.kind,
                "count": len(body.texts),
                "duration_ms": round((time.perf_counter() - start) * 1000),
            },
        )
        return EmbedOut(model=encoder.name, dimension=encoder.dimension, vectors=vectors)

    return app
