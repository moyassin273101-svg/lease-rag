"""Ports of the language-model services (ADR-0003, ADR-0011): embeddings and answers.

Application code depends on these interfaces only. Which implementation runs is chosen by
configuration (``LEASE_LLM_PROVIDER``); today that is the fake provider for development and
tests, or none. Embeddings come from the local embedder service (P-16,
``providers.local_embedder``), chosen by ``LEASE_EMBEDDING_PROVIDER``. A hosted provider is
a later, separately approved adapter (OPEN-7): contract text may reach it only through these
calls, and it never receives database access or credentials (CLAUDE.md rule 10).
"""

from collections.abc import AsyncIterator, Sequence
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
    """Turns texts into normalized vectors of one fixed dimension. Passages (stored chunks) and
    queries are embedded separately: some models mark the two kinds differently."""

    name: str
    dimension: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


@dataclass(frozen=True)
class ChatTurn:
    """One message given to a chat model. The system turn is built in code (P-17)."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class Delta:
    """A piece of the answer text, as the model produces it."""

    text: str


@dataclass(frozen=True)
class Usage:
    """Token counts of one generation, reported once at the end of the stream. ``estimated``:
    the provider gave no counts and the adapter counted them itself."""

    prompt_tokens: int
    completion_tokens: int
    estimated: bool = False


StreamEvent = Delta | Usage


@runtime_checkable
class ChatModel(Protocol):
    """A chat model behind the LLM port (P-17, ADR-0014): turns in, a stream of text out.

    It gets no tools, no database access and no credentials (CLAUDE.md rule 10). Grounding
    (which passages it sees, what it may answer) is done by the caller, ``lease_rag.chat``.
    Cancelling the iteration stops the generation. A hosted model (Azure OpenAI, after OPEN-7)
    is a second adapter of this protocol."""

    name: str

    def stream(self, turns: Sequence[ChatTurn], max_tokens: int) -> AsyncIterator[StreamEvent]:
        """Deltas, then exactly one ``Usage``; raises ``ChatModelUnavailable`` on failure."""
        ...


class ChatModelUnavailable(RuntimeError):
    """The model did not answer (down, refused, timed out or malformed). The message names the
    failure class only, never a prompt or an answer."""


@runtime_checkable
class AnswerProvider(Protocol):
    """Answers a question from the given passages only, citing them."""

    name: str

    async def answer(self, question: str, passages: Sequence[Passage]) -> Answer: ...
