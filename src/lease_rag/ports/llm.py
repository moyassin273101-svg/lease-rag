"""Ports of the language-model services (ADR-0003, ADR-0011): embeddings and answers.

Application code depends on these interfaces only. Which implementation runs is chosen by
configuration (``LEASE_LLM_PROVIDER``); today that is the fake provider for development and
tests, or none. A hosted provider is a later, separately approved adapter (OPEN-7): contract text
may reach it only through these calls, and it never receives database access or credentials
(CLAUDE.md rule 10).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable


@dataclass(frozen=True)
class Passage:
    """One retrieved passage given to the model, with its lineage for the citation."""

    contract_number: str
    page: int
    text: str


@dataclass(frozen=True)
class Citation:
    contract_number: str
    page: int


@dataclass(frozen=True)
class Answer:
    text: str
    citations: tuple[Citation, ...]
    # "no_evidence": the passages do not answer the question; the text says so.
    status: Literal["answered", "no_evidence"]


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Turns texts into vectors of one fixed dimension."""

    name: str
    dimension: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@runtime_checkable
class AnswerProvider(Protocol):
    """Answers a question from the given passages only, citing them."""

    name: str

    async def answer(self, question: str, passages: Sequence[Passage]) -> Answer: ...
