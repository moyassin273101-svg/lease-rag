"""A provider that runs in the process: deterministic, no network, no model.

For development and tests only (the settings refuse it elsewhere). Embeddings are a hashed
bag of search terms, so texts that share words are close; answers quote the first passage that
shares a term with the question. Nothing leaves the process.
"""

import hashlib
import math
from collections.abc import Sequence
from typing import Final

from lease_rag.ports.llm import Answer, Citation, Passage
from lease_rag.search.text import query_terms, tokens, variants

FAKE_DIMENSION: Final = 64
_QUOTE_CHARS: Final = 200


class FakeProvider:
    name: str = "fake"

    def __init__(self, dimension: int = FAKE_DIMENSION) -> None:
        # The database column has the dimension of the real model; tests that store vectors
        # build the fake with that dimension.
        self.dimension = dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for token in tokens(text):
            digest = hashlib.sha256(variants(token.term)[-1].encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            vector[index] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(value * value for value in vector))
        return [value / norm for value in vector] if norm else vector

    async def answer(self, question: str, passages: Sequence[Passage]) -> Answer:
        wanted = set(query_terms(question))
        for passage in passages:
            terms = {v for token in tokens(passage.text) for v in variants(token.term)}
            if wanted & terms:
                return Answer(
                    text=passage.text[:_QUOTE_CHARS],
                    citations=(Citation(passage.contract_number, passage.page),),
                    status="answered",
                )
        return Answer(text="", citations=(), status="no_evidence")
