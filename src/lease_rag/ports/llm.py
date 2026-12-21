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
class ToolCall:
    """One call of a tool, as the model asked for it (P-19). ``arguments`` is the model's JSON
    text, validated by the server before anything runs. ``extra`` is the provider's opaque
    per-call data (JSON text; Gemini's ``extra_content`` with its thought signature), sent back
    unchanged with the call and never read."""

    id: str
    name: str
    arguments: str
    extra: str | None = None


@dataclass(frozen=True)
class ChatTurn:
    """One message given to a chat model. The system turn is built in code (P-17).

    P-19: an assistant turn may carry the tool calls the model made (``tool_calls``); a ``tool``
    turn carries the result of one call (``tool_call_id``), as delimited data."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None

    # The speaker of a message, not an access role (CLAUDE.md rule 6 is about access roles).
    @property
    def is_tool(self) -> bool:
        match self.role:
            case "tool":
                return True
            case _:
                return False

    @property
    def from_user(self) -> bool:
        match self.role:
            case "user":
                return True
            case _:
                return False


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


@dataclass(frozen=True)
class ToolCalls:
    """The model asks for these tool calls instead of (or after) text (P-19)."""

    calls: tuple[ToolCall, ...]


StreamEvent = Delta | Usage | ToolCalls


@runtime_checkable
class ChatModel(Protocol):
    """A chat model behind the LLM port (P-17, ADR-0014): turns in, a stream of text out.

    It gets no database access and no credentials (CLAUDE.md rule 10). Grounding (which passages
    it sees, what it may answer) is done by the caller, ``lease_rag.chat``. A model with
    ``supports_tools = True`` may be offered the fixed, typed tools of ``lease_rag.chat.tools``
    (P-19): it can only ASK for a call (``ToolCalls``); the server validates the arguments and
    runs the tool in the requesting user's transaction.
    Cancelling the iteration stops the generation. A hosted model (Azure OpenAI, after OPEN-7)
    is a second adapter of this protocol."""

    name: str

    def stream(self, turns: Sequence[ChatTurn], max_tokens: int) -> AsyncIterator[StreamEvent]:
        """Deltas, then exactly one ``Usage``; raises ``ChatModelUnavailable`` on failure.

        A model with ``supports_tools`` also accepts ``tools=`` (JSON schemas) and may yield one
        ``ToolCalls`` before its ``Usage``."""
        ...


class ChatModelUnavailable(RuntimeError):
    """The model did not answer (down, refused, timed out or malformed). The message names the
    failure class only, never a prompt or an answer."""


@runtime_checkable
class AnswerProvider(Protocol):
    """Answers a question from the given passages only, citing them."""

    name: str

    async def answer(self, question: str, passages: Sequence[Passage]) -> Answer: ...
