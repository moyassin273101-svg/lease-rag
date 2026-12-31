"""Grounded chat (P-17, docs/design/phase7-plan.md sections 4 and 5, ADR-0014).

``POST /chat`` answers the last user message from passages of the contracts the caller may read,
and streams the answer as Server-Sent Events. Everything that touches data runs in the caller's
transaction under RLS: the limits, the hybrid search (with the ``contract:read_all`` audit of
``/search``) and the audit of refusals. That transaction commits before the first event; the
model is never called inside it. Nothing of the conversation is stored: the client sends the
recent turns, and only audit rows and limit counters are written.

Grounding: the model gets the system prompt of ``lease_rag.chat.grounding``, the retrieved
passages as delimited data, and the recent turns; or, for a model with ``supports_tools`` (P-19),
the fixed tools of ``lease_rag.chat.tools``, each run in the caller's own transaction. It never
gets SQL, credentials or a contract the caller may not read. Its answer passes
``CitationStream``: nothing is sent before the first valid citation, citations outside the
retrieved passages are removed, and an answer with none becomes the "no information" sentence.

Events (``text/event-stream``, ``Cache-Control: no-store``):

- ``delta``      ``{"text": "..."}`` — a piece of the answer;
- ``citations``  ``[{"contract_id", "contract_number", "city_name", "page", "snippet",
  "status"}]``;
- ``results``    (agentic path) the rows and summary of a list, count or aggregate tool;
- ``done``       ``{"request_id": "..."}``, plus ``ungrounded_numbers`` on the agentic path;
- ``error``      ``{"code", "message", "request_id"}`` — neutral; the stream ends.

Courtesy (``lease_rag.chat.courtesy``): when the last message as a whole is a known courtesy
phrase («السلام عليكم», «شكرا», "hi"), the answer is that module's fixed sentence. The session, the
permission check and the request limit apply as for every question; no model, tool or search is
called, no token is counted, and it is answered also when no chat model is configured.

No prompt, passage, answer or question is logged or audited (CLAUDE.md rule 11).
"""

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import AsyncIterator, Sequence
from http import HTTPStatus
from typing import Annotated, Any, Final, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from lease_rag.api.chat_archive import (
    Recorder,
    archived,
    audit_given,
    carried_contracts,
    conversation_refused,
    held_at_start,
    stored_turns,
)
from lease_rag.api.deps import RequestContext, require_any_permission
from lease_rag.api.errors import error_response
from lease_rag.api.search import query_vector, tuning
from lease_rag.chat.courtesy import courtesy_answer
from lease_rag.chat.grounding import (
    NO_INFORMATION,
    OLD_PASSAGES,
    SYSTEM_PROMPT,
    TOOLS_SYSTEM_PROMPT,
    CitationStream,
    Source,
    neutralize,
    renewal_note,
    trim_passage,
    user_message,
)
from lease_rag.chat.tools import TOOL_SPECS, ToolSession
from lease_rag.config import Settings
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.db import Database
from lease_rag.infrastructure.repositories import (
    ChunkHit,
    acquire_chat_slot,
    add_chat_tokens,
    audit,
    chat_tokens_used,
    hit_chat_requests,
    number_words,
    release_chat_slot,
    search_chunks,
)
from lease_rag.log import request_id_var
from lease_rag.ports.llm import (
    ChatModel,
    ChatModelUnavailable,
    ChatTurn,
    Delta,
    StreamEvent,
    ToolCalls,
    Usage,
)
from lease_rag.search.text import query_terms, snippet

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])

MAX_TURNS: Final = 10
MAX_TURN_CHARS: Final = 2_000
MAX_TOTAL_CHARS: Final = 8_000
# The search query: the last user message, and the one before it when the last is short.
_QUERY_CHARS: Final = 500
_SHORT_QUERY_TERMS: Final = 3
# The estimate of tokens when the provider reported no usage (as the adapter's, ADR-0014).
_CHARS_PER_TOKEN: Final = 3

_ACCESS = Depends(
    require_any_permission(Permission.CONTRACT_READ, Permission.CONTRACT_READ_ALL),
    scope="function",
)


class TurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "role" in JSON. The attribute is named for what it is (who spoke), not an access role.
    speaker: Literal["user", "assistant"] = Field(alias="role")
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TURN_CHARS)
    ]


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[TurnIn] = Field(min_length=1, max_length=MAX_TURNS)
    # P-24: true writes the turn to a saved conversation. Missing or false: nothing is written,
    # the chat of before the archive. "On by default" is the frontend's default.
    save: bool = False
    # Continue this saved conversation; only with save true.
    conversation_id: UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> "ChatIn":
        if self.messages[-1].speaker != "user":
            msg = "the last message must be the user's"
            raise ValueError(msg)
        if self.save and len(self.messages) != 1:
            # The history of a saved conversation comes from the database, never the client.
            msg = "a saved turn is one user message"
            raise ValueError(msg)
        if self.conversation_id is not None and not self.save:
            msg = "conversation_id needs save"
            raise ValueError(msg)
        if sum(len(turn.content) for turn in self.messages) > MAX_TOTAL_CHARS:
            msg = "the messages are too long together"
            raise ValueError(msg)
        return self


def sse(event: str, data: Any) -> bytes:
    """One Server-Sent Event. The data is JSON on one line (``ensure_ascii`` off: Arabic stays
    readable; JSON escapes every newline, so no data line can end the event early)."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n".encode()


def _too_many(wait: int) -> JSONResponse:
    # Returned, not raised: the audit row and the counters commit with the transaction.
    return error_response(HTTPStatus.TOO_MANY_REQUESTS, {"Retry-After": str(max(1, wait))})


def search_query(messages: Sequence[TurnIn]) -> str:
    """The text searched for: the last user message; with fewer than three terms (a follow-up
    such as «وماذا عن التأمين؟») the user message before it is put in front."""
    last = messages[-1].content
    if len(query_terms(last)) >= _SHORT_QUERY_TERMS:
        return last[:_QUERY_CHARS]
    earlier = [t.content for t in messages[:-1] if t.speaker == "user"]
    if not earlier:
        return last[:_QUERY_CHARS]
    return f"{earlier[-1]} {last}"[-_QUERY_CHARS:]


def build_turns(
    messages: Sequence[TurnIn], sources: Sequence[Source], history: int
) -> list[ChatTurn]:
    """System prompt, up to ``history`` earlier turns (neutralized like passages), then the last
    user message with the passages as data."""
    earlier = messages[:-1][-history:] if history else []
    turns = [ChatTurn("system", SYSTEM_PROMPT)]
    turns += [ChatTurn(t.speaker, neutralize(t.content)) for t in earlier]
    turns.append(ChatTurn("user", user_message(messages[-1].content, sources)))
    return turns


def _sources(hits: Sequence[ChunkHit], terms: list[str], words: list[str]) -> list[Source]:
    return [
        Source(
            index=index,
            contract_id=hit.contract_id,
            contract_number=hit.contract_number,
            city_name=hit.city_name_ar,
            page=hit.page,
            text=trim_passage(hit.text, [*words, *terms]),
            status=hit.status,
            renewal=renewal_note(hit.status, hit.renewal_confirmed, hit.renewal_starts_on),
        )
        for index, hit in enumerate(hits, start=1)
    ]


def _previous_assistant(messages: Sequence[TurnIn]) -> str | None:
    """The assistant's turn right before the last user message, if that is what precedes it."""
    if len(messages) > 1 and messages[-2].speaker == "assistant":
        return messages[-2].content
    return None


async def _fixed(text: str, request_id: str, agentic: bool) -> AsyncIterator[bytes]:
    """A fixed sentence as the events of an answer with no source, in the shape of the path the
    configured model would have taken."""
    yield sse("delta", {"text": text})
    yield sse("citations", [])
    done: dict[str, Any] = {"request_id": request_id}
    if agentic:
        done["ungrounded_numbers"] = 0
    yield sse("done", done)


@router.post("", response_model=None)
async def chat(
    body: ChatIn, request: Request, context: Annotated[RequestContext, _ACCESS]
) -> StreamingResponse | JSONResponse:
    """A grounded answer to the last user message, streamed as Server-Sent Events."""
    settings: Settings = request.app.state.settings
    model: ChatModel | None = request.app.state.chat_model
    tx = context.tx
    messages: Sequence[TurnIn] = body.messages
    stored = None
    if body.conversation_id is not None:
        # P-24: the earlier turns of a saved conversation are the stored ones that the caller
        # may still see (the access re-check), never turns sent by the client.
        stored = await stored_turns(tx, context.principal, body.conversation_id)
        if stored is not None:
            earlier_turns = [
                TurnIn.model_construct(speaker=cast("Any", turn.speaker), content=turn.text)
                for turn in stored.turns
            ]
            messages = [*earlier_turns, body.messages[-1]]
    given = stored.given(settings.chat_history_turns) if stored is not None else []
    courtesy = courtesy_answer(messages[-1].content, _previous_assistant(messages))
    if model is None and courtesy is None:
        return error_response(HTTPStatus.SERVICE_UNAVAILABLE)

    wait = await hit_chat_requests(tx, settings.rate_limit_chat_per_minute)
    if wait:
        await audit(tx, "request.rate_limited", "denied", "chat_rate_limit")
        return _too_many(wait)
    recorder: Recorder | None = None
    if body.save:
        # A courtesy with no conversation yet starts none: nothing to record or to refuse.
        starts_none = courtesy is not None and body.conversation_id is None
        if not starts_none:
            refused = await conversation_refused(tx, body.conversation_id, stored)
            if refused is not None:
                return refused
            recorder = Recorder(
                request.app.state.database,
                context.principal.user_id,
                await held_at_start(tx, context.principal),
                body.conversation_id,
                body.messages[-1].content,
                carried_contracts(given),
            )
    if courtesy is not None:
        # Answered here: no model, so no token budget, no answer slot and nothing to settle.
        return StreamingResponse(
            archived(
                _fixed(courtesy, request_id_var.get(), getattr(model, "supports_tools", False)),
                recorder,
                lambda: False,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    assert model is not None  # noqa: S101 (refused above when there is no courtesy)
    if await chat_tokens_used(tx) >= settings.chat_daily_token_budget:
        await audit(tx, "request.rate_limited", "denied", "chat_token_budget")
        return _too_many(3600)
    if not await acquire_chat_slot(tx, settings.chat_max_in_flight):
        await audit(tx, "request.rate_limited", "denied", "chat_in_flight")
        return _too_many(5)
    await audit_given(tx, given)

    if getattr(model, "supports_tools", False):
        # P-19: the model chooses the tools; each runs in its own transaction of the caller.
        embedder = request.app.state.embedder
        embed_timeout = settings.search_embed_timeout_seconds

        async def embed(text: str) -> str | None:
            return await query_vector(embedder, text, embed_timeout)

        session = ToolSession(
            request.app.state.database,
            context.principal,
            embed,
            tuning(settings),
            settings.chat_passages,
            question=messages[-1].content,
        )
        earlier = messages[:-1][-settings.chat_history_turns :]
        if not settings.chat_history_turns:
            earlier = []
        question = messages[-1].content
        agent_turns = [ChatTurn("system", TOOLS_SYSTEM_PROMPT)]
        agent_turns += [ChatTurn(t.speaker, neutralize(t.content)) for t in earlier]
        agent_turns.append(ChatTurn("user", neutralize(question)))
        return StreamingResponse(
            archived(
                _agent_answer(
                    request.app.state.database,
                    context.principal.user_id,
                    model,
                    agent_turns,
                    session,
                    question,
                    settings.chat_answer_timeout_seconds,
                    request.app.state.chat_max_tokens,
                    request_id_var.get(),
                ),
                recorder,
                # A scope is stored when a tool ran: its result was computed over what the
                # caller could read.
                lambda: bool(session.outputs),
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    query = search_query(messages)
    terms = query_terms(query)
    vector = asyncio.ensure_future(
        query_vector(request.app.state.embedder, query, settings.search_embed_timeout_seconds)
    )
    try:
        hits = await search_chunks(
            tx,
            context.principal,
            terms,
            settings.chat_passages,
            tuning(settings),
            vector,
            statuses=("active",),
            named=number_words(messages[-1].content, query),
            old_passages=OLD_PASSAGES,
        )
    finally:
        if not vector.done():
            vector.cancel()
    words = query.replace("؟", " ").split()
    sources = _sources(hits, terms, words)
    citations = {
        s.index: {
            "contract_id": str(s.contract_id),
            "contract_number": s.contract_number,
            "city_name": s.city_name,
            "page": s.page,
            "snippet": snippet(hit.text, terms).text,
            "status": s.status,
        }
        for s, hit in zip(sources, hits, strict=True)
    }
    turns = build_turns(messages, sources, settings.chat_history_turns) if sources else []
    stream = _answer(
        request.app.state.database,
        context.principal.user_id,
        model,
        turns,
        sources,
        citations,
        settings.chat_answer_timeout_seconds,
        request.app.state.chat_max_tokens,
        request_id_var.get(),
    )
    # The request transaction commits when this handler returns, before the first event.
    return StreamingResponse(
        # The search ran over what the caller could read: the answer always has a scope.
        archived(stream, recorder, lambda: True),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _answer(
    database: Database,
    user_id: UUID,
    model: ChatModel,
    turns: list[ChatTurn],
    sources: list[Source],
    citations: dict[int, dict[str, Any]],
    timeout: float,
    max_tokens: int,
    request_id: str,
) -> AsyncIterator[bytes]:
    tokens: int | None = None  # from the provider's usage report
    sent_chars = 0
    stream: AsyncIterator[StreamEvent] | None = None
    try:
        if not sources:
            # Nothing the caller may read matches: no model call.
            yield sse("delta", {"text": NO_INFORMATION})
            yield sse("citations", [])
            yield sse("done", {"request_id": request_id})
            return
        check = CitationStream(sources)
        stream = model.stream(turns, max_tokens)
        # One deadline for the whole answer, applied to each wait for the model only: a timeout
        # scope must not span a yield of this generator.
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            while True:
                async with asyncio.timeout_at(deadline):
                    event = await anext(stream, None)
                if event is None:
                    break
                if isinstance(event, Delta):
                    sent_chars += len(event.text)
                    text = check.feed(event.text)
                    if text:
                        yield sse("delta", {"text": text})
                elif isinstance(event, Usage):
                    tokens = event.prompt_tokens + event.completion_tokens
        except (ChatModelUnavailable, TimeoutError) as error:
            code = _failure_code(error)
            yield sse(
                "error",
                {
                    "code": code,
                    "message": "The answer could not be completed",
                    "request_id": request_id,
                },
            )
            return
        rest, cited = check.finish()
        if rest:
            yield sse("delta", {"text": rest})
        yield sse("citations", [citations[s.index] for s in cited])
        yield sse("done", {"request_id": request_id})
    finally:
        # Also on a client disconnect (Starlette cancels this task): stop the generation, which
        # closes the provider's request, then release the slot and count the tokens. Without a
        # usage report (cut short) they are estimated, so a disconnect does not spend for free.
        # The settlement is scheduled as its own task BEFORE any await: the cancel scope of a
        # disconnect re-delivers the cancellation at every await in this block, and an await that
        # raises must not skip the release (CodeRabbit CLI review of #29).
        if tokens is None:
            prompt_chars = sum(len(turn.content) for turn in turns) if stream is not None else 0
            tokens = (prompt_chars + sent_chars) // _CHARS_PER_TOKEN
        settle = asyncio.ensure_future(_settle(database, user_id, tokens))
        _SETTLING.add(settle)
        settle.add_done_callback(_SETTLING.discard)
        if stream is not None:
            await _close(stream)
        await asyncio.shield(settle)


def _citation(source: Source, terms: list[str]) -> dict[str, Any]:
    return {
        "contract_id": str(source.contract_id),
        "contract_number": source.contract_number,
        "city_name": source.city_name,
        "page": source.page if source.page else None,
        "snippet": snippet(source.text, terms).text,
        "status": source.status,
    }


# What a provider may say about a failure, as it is logged: a status ("status 429"), the name
# of an exception class, or a short fixed phrase. Anything else is logged as "other".
_FAILURE_CLASS: Final = re.compile(r"[A-Za-z0-9_ ]{1,40}")


def _failure_code(error: Exception) -> str:
    """The code the client gets, logged with the class of the failure. The client's code stays
    one word for every cause; the log tells a provider's limit (``status 429``) from a network
    error or a broken stream. The class never holds text of a question or an answer."""
    code = "timeout" if isinstance(error, TimeoutError) else "model_unavailable"
    reason = str(error)
    shown = reason if _FAILURE_CLASS.fullmatch(reason) else "other"
    logger.warning("chat answer failed: %s (%s)", code, shown if code != "timeout" else "timeout")
    return code


def _failed(error: Exception, request_id: str) -> bytes:
    code = _failure_code(error)
    return sse(
        "error",
        {"code": code, "message": "The answer could not be completed", "request_id": request_id},
    )


async def _agent_answer(
    database: Database,
    user_id: UUID,
    model: ChatModel,
    turns: list[ChatTurn],
    session: ToolSession,
    question: str,
    timeout: float,
    max_tokens: int,
    request_id: str,
) -> AsyncIterator[bytes]:
    """The agentic answer (P-19): rounds of model output; a round that ends in tool calls runs
    them (at most ``MAX_TOOL_CALLS`` per question) and appends their results as tool turns; the
    last round is the answer, checked by ``CitationStream`` over every source the tools gave."""
    tokens = 0  # reported by the provider, or estimated, per finished round
    # The round in progress: its estimate in characters until it reports Usage (then None),
    # so a round cut short is still counted and a reported one never twice (CodeRabbit #41).
    open_chars: int | None = None
    stream: AsyncIterator[StreamEvent] | None = None
    try:
        # Tool results only, not the question (Architect, #41): "هل الإيجار 50,000؟" must not
        # ground a 50,000 the contract does not hold. Filters are echoed in the results instead.
        known: list[str] = session.outputs
        check = CitationStream(session.sources, known)
        deadline = asyncio.get_running_loop().time() + timeout
        shown_results = 0
        try:
            while True:
                tools = None if session.exhausted else TOOL_SPECS
                open_chars = sum(len(turn.content) for turn in turns)
                stream = model.stream(turns, max_tokens, tools=tools)  # type: ignore[call-arg]
                calls: ToolCalls | None = None
                while True:
                    async with asyncio.timeout_at(deadline):
                        event = await anext(stream, None)
                    if event is None:
                        break
                    if isinstance(event, Delta):
                        if open_chars is not None:
                            open_chars += len(event.text)
                        text = check.feed(event.text)
                        if text:
                            yield sse("delta", {"text": text})
                    elif isinstance(event, ToolCalls):
                        calls = event
                        if open_chars is not None:
                            open_chars += sum(len(c.arguments) for c in event.calls)
                    elif isinstance(event, Usage):
                        open_chars = None
                        tokens += event.prompt_tokens + event.completion_tokens
                await _close(stream)
                stream = None
                if open_chars is not None:
                    tokens += open_chars // _CHARS_PER_TOKEN
                    open_chars = None
                if calls is None or not calls.calls:
                    break
                # Text before a tool call is not the answer: start the check again unless a
                # sentence was already sent.
                if not check.released:
                    check = CitationStream(session.sources, known)
                turns.append(ChatTurn("assistant", "", tool_calls=calls.calls))
                for call in calls.calls:
                    async with asyncio.timeout_at(deadline):
                        output = await session.run(call.name, call.arguments)
                    turns.append(ChatTurn("tool", output, tool_call_id=call.id))
                for result in session.results[shown_results:]:
                    yield sse("results", result)
                shown_results = len(session.results)
        except (ChatModelUnavailable, TimeoutError) as error:
            yield _failed(error, request_id)
            return
        rest, cited = check.finish()
        if rest:
            yield sse("delta", {"text": rest})
        terms = query_terms(question)
        yield sse("citations", [_citation(s, terms) for s in cited if s.contract_id is not None])
        # A count only (no values): sentences dropped for a number found in no tool result.
        yield sse("done", {"request_id": request_id, "ungrounded_numbers": check.ungrounded})
    finally:
        # As in _answer: the settlement is scheduled before any await.
        if open_chars is not None:
            tokens += open_chars // _CHARS_PER_TOKEN
        settle = asyncio.ensure_future(_settle(database, user_id, tokens))
        _SETTLING.add(settle)
        settle.add_done_callback(_SETTLING.discard)
        if stream is not None:
            await _close(stream)
        await asyncio.shield(settle)


# Settlement tasks in progress: a reference keeps each task alive until it is done.
_SETTLING: set[asyncio.Future[None]] = set()


async def _close(stream: AsyncIterator[StreamEvent]) -> None:
    close = getattr(stream, "aclose", None)
    if close is not None:
        with contextlib.suppress(Exception):
            await asyncio.shield(close())


async def _settle(database: Database, user_id: UUID, tokens: int) -> None:
    with contextlib.suppress(Exception):
        async with database.user_transaction(user_id) as tx:
            await release_chat_slot(tx)
            if tokens:
                await add_chat_tokens(tx, tokens)
            return
    logger.warning("chat limits not settled")
