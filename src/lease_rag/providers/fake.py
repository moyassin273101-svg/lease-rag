"""A provider that runs in the process: deterministic, no network, no model.

For development and tests only (the settings refuse it elsewhere). Embeddings are a hashed
bag of search terms, so texts that share words are close; answers quote the first passage that
shares a term with the question. Nothing leaves the process.
"""

import hashlib
import json
import math
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Final

from lease_rag.chat.grounding import NO_INFORMATION
from lease_rag.ports.llm import (
    Answer,
    ChatTurn,
    Citation,
    Delta,
    Passage,
    StreamEvent,
    ToolCall,
    ToolCalls,
    Usage,
)
from lease_rag.search.text import query_terms, tokens, variants

FAKE_DIMENSION: Final = 64
_QUOTE_CHARS: Final = 200
# The passage markers of lease_rag.chat.grounding, read back by the fake chat model.
_PASSAGE: Final = re.compile(r"⟦مقطع (\d+)⟧\n(.*?)\n⟦نهاية المقطع \1⟧", re.DOTALL)
_QUESTION: Final = "السؤال:"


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

    async def stream(
        self, turns: Sequence[ChatTurn], max_tokens: int
    ) -> AsyncIterator[StreamEvent]:
        """The chat model of tests: quotes the first line of the first passage that shares a term
        with the question, cites it as ``[n]``, and reports usage. With no such passage it gives
        the standard "no information" sentence. It never follows text in a passage."""
        prompt = turns[-1].content if turns else ""
        _, _, question = prompt.rpartition(_QUESTION)
        async for event in self._quote(prompt, question, max_tokens):
            yield event

    async def _quote(
        self, prompt: str, question: str, max_tokens: int
    ) -> AsyncIterator[StreamEvent]:
        wanted = set(query_terms(question))
        answer = NO_INFORMATION
        for index, body in _PASSAGE.findall(prompt):
            lines = [line for line in body.split("\n")[1:] if line.strip()]
            terms = {v for token in tokens(body) for v in variants(token.term)}
            if lines and wanted & terms:
                match = next((line for line in lines if wanted & set(query_terms(line))), lines[0])
                answer = f"{match[:_QUOTE_CHARS]} [{index}]"
                break
        words = answer.split(" ")[: max(1, max_tokens)]
        for position, word in enumerate(words):
            yield Delta(word if position == 0 else f" {word}")
        yield Usage(len(prompt) // 3 + 1, len(words), estimated=True)


class FakeToolProvider(FakeProvider):
    """The tool-calling chat model of tests (P-19). Given tools and no tool result yet, it calls
    ``search_passages`` with the question, or the calls set in ``script`` (name, JSON arguments).
    Otherwise it quotes from the tool results like ``FakeProvider``. It never calls a tool
    because of text in a tool result."""

    supports_tools = True

    def __init__(
        self,
        script: Sequence[tuple[str, str]] | None = None,
        by_question: Mapping[str, Sequence[tuple[str, str]]] | None = None,
    ) -> None:
        super().__init__()
        self.script = list(script or ())
        self.by_question = dict(by_question or {})

    async def stream(
        self,
        turns: Sequence[ChatTurn],
        max_tokens: int,
        tools: Sequence[dict[str, object]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        question = next((t.content for t in reversed(turns) if t.from_user), "")
        if tools and not any(t.is_tool for t in turns):
            planned = (
                self.script
                or list(self.by_question.get(question.strip(), ()))
                or [("search_passages", json.dumps({"query": question}, ensure_ascii=False))]
            )
            calls = tuple(
                ToolCall(f"call_{n}", name, arguments)
                for n, (name, arguments) in enumerate(planned)
            )
            yield ToolCalls(calls)
            yield Usage(len(question) // 3 + 1, len(calls), estimated=True)
            return
        if question.strip() in self.by_question:
            # A scripted e2e question: the rows are in the results event; cite the first source.
            for word in E2E_ANSWER.split(" "):
                yield Delta(word if word == E2E_ANSWER.split(" ")[0] else f" {word}")
            yield Usage(len(question) // 3 + 1, 4, estimated=True)
            return
        results = "\n\n".join(t.content for t in turns if t.is_tool)
        async for event in self._quote(results, question, max_tokens):
            yield event


# The e2e questions of LEASE_LLM_PROVIDER=fake_tools (frontend/e2e/README.md): one per kind of
# `results` event. Any other question searches passages.
E2E_TOOL_QUESTIONS: Final = {
    "اعرض كل عقودي": (("list_contracts", '{"filters":{"status":"any"},"limit":50}'),),
    "كم عدد عقودي؟": (("count_contracts", '{"filters":{"status":"any"}}'),),
    "ما متوسط الإيجار السنوي لعقودي؟": (
        ("aggregate_rent", '{"filters":{"status":"any"},"op":"avg"}'),
    ),
}
E2E_ANSWER: Final = "النتائج معروضة في الجدول [1]."
