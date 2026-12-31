"""The chat archive in the API (P-24): storing a completed turn of ``POST /chat``, and reading
and deleting the caller's saved conversations.

Contract: docs/design/p24-chat-archive-design.md, section 9. Owner only: every route reads
through the caller's transaction (row level security) and names the owner in the statement; a
foreign and an unknown ID both answer ``404``. Nothing of a conversation is logged or audited:
no title, no question, no answer (CLAUDE.md rule 11).
"""

import asyncio
import base64
import binascii
import contextlib
import datetime
import json
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from lease_rag.api.deps import RequestContext, require_any_permission
from lease_rag.api.errors import error_body
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure import chat_archive as store
from lease_rag.infrastructure.db import Database, UserTransaction
from lease_rag.infrastructure.repositories import Principal, audit_read_all, load_principal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat/conversations", tags=["chat"])

_ACCESS = Depends(
    require_any_permission(Permission.CONTRACT_READ, Permission.CONTRACT_READ_ALL),
    scope="function",
)
DEFAULT_PAGE_SIZE: Final = 20
MAX_PAGE_SIZE: Final = 50
# Stored turns given to the model: as many as a request may carry, within its character limit.
_HISTORY_MESSAGES: Final = 10
_HISTORY_TURN_CHARS: Final = 2_000
_HISTORY_TOTAL_CHARS: Final = 6_000
# Storing happens after the answer was sent; it must not hold the last event for long.
_STORE_SECONDS: Final = 5.0


def _rights(principal: Principal) -> dict[str, bool]:
    """What the scope check needs, from the session's principal (never from the request)."""
    return {
        "read_all": Permission.CONTRACT_READ_ALL in principal.permissions,
        "assign_city": Permission.CONTRACT_ASSIGN_CITY in principal.permissions,
    }


# ------------------------------------------------------------------ POST /chat: before the model
@dataclass(frozen=True)
class StoredTurns:
    """The saved conversation a request continues, as the caller may see it now."""

    message_count: int
    # Oldest first, cut to what a request may carry.
    turns: list[store.HistoryTurn]

    def given(self, limit: int) -> list[store.HistoryTurn]:
        """The turns the model gets when at most ``limit`` are allowed."""
        return self.turns[-limit:] if limit else []


def carried_contracts(given: list[store.HistoryTurn]) -> frozenset[UUID]:
    """The contracts the given earlier answers rest on."""
    return frozenset().union(*(turn.contracts for turn in given))


async def audit_given(tx: UserTransaction, given: list[store.HistoryTurn]) -> None:
    """As reading the conversation: contracts that only contract:read_all shows."""
    only = frozenset[UUID]().union(*(turn.read_all_only for turn in given))
    await audit_read_all(tx, sorted(only), "chat_archive")


async def stored_turns(
    tx: UserTransaction, principal: Principal, conversation_id: UUID
) -> StoredTurns | None:
    """None for a conversation that is not the caller's or does not exist."""
    count = await store.message_count(tx, conversation_id)
    if count is None:
        return None
    shown = await store.history(tx, conversation_id, _HISTORY_MESSAGES, **_rights(principal))
    turns: list[store.HistoryTurn] = []
    total = 0
    carried: frozenset[UUID] = frozenset()
    for turn in reversed(shown):
        text = turn.text[:_HISTORY_TURN_CHARS]
        carried |= turn.contracts
        if total + len(text) > _HISTORY_TOTAL_CHARS or len(carried) > store.MAX_CARRIED:
            break
        total += len(text)
        turns.append(replace(turn, text=text))
    turns.reverse()
    return StoredTurns(count, turns)


def _conflict(code: str, message: str) -> JSONResponse:
    return JSONResponse(error_body(code, message), status_code=HTTPStatus.CONFLICT)


async def held_at_start(tx: UserTransaction, principal: Principal) -> store.Held:
    """What the caller can read in the request's first transaction, before the model runs."""
    return await store.held_scope(tx, **_rights(principal))


async def conversation_refused(
    tx: UserTransaction, conversation_id: UUID | None, stored: StoredTurns | None
) -> JSONResponse | None:
    """The refusals of a saved turn before the model is called; None when it may go on."""
    if conversation_id is None:
        if await store.conversation_count(tx) >= store.MAX_CONVERSATIONS:
            return _conflict("conversation_limit", "The limit of saved conversations is reached")
        return None
    if stored is None:
        return JSONResponse(
            error_body("not_found", HTTPStatus.NOT_FOUND.phrase), status_code=HTTPStatus.NOT_FOUND
        )
    if stored.message_count + 2 > store.MAX_MESSAGES:
        return _conflict("conversation_full", "The conversation is full")
    return None


# ------------------------------------------------------------------ POST /chat: after the answer
@dataclass
class Recorder:
    """What ``archived`` needs to store one turn, in a transaction of the caller.

    ``started`` is what the caller could read when the request began. The stored scope is that
    together with what the caller can read when the answer is stored: a right taken away or
    given while the answer ran is in it, because the answer may have been computed with it."""

    database: Database
    user_id: UUID
    started: store.Held
    conversation_id: UUID | None
    question: str
    # The contracts of the earlier answers given to the model with the question.
    carried: frozenset[UUID] = frozenset()

    async def store(self, turn: store.Turn) -> UUID | None:
        async with self.database.user_transaction(self.user_id) as tx:
            await store.lock_owner(tx)  # before the check: see migration 0038, the trigger
            principal = await load_principal(tx)
            if principal is None:
                return None  # deactivated while the answer ran: nothing is kept for them
            now = await store.held_scope(tx, **_rights(principal))
            return await store.store_turn(tx, self.conversation_id, turn, self.started | now)


def _event(name: str, data: Any) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {name}\ndata: {payload}\n\n".encode()


def _parse(chunk: bytes) -> tuple[str, Any]:
    head, _, data = chunk.decode("utf-8").partition("\ndata: ")
    return head.removeprefix("event: "), json.loads(data)


async def archived(
    stream: AsyncIterator[bytes], recorder: Recorder | None, computed: Callable[[], bool]
) -> AsyncIterator[bytes]:
    """The events of an answer, unchanged; with a recorder, the completed turn is stored just
    before ``done``, which then says whether it was (``saved``, ``conversation_id``).

    Only a complete answer is stored: after an ``error`` event, or when the client went away,
    ``done`` never comes. ``computed`` says, at the end, whether a tool or the search ran."""
    if recorder is None:
        async for chunk in stream:
            yield chunk
        return
    text: list[str] = []
    citations: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    async with contextlib.aclosing(stream) as events:  # type: ignore[type-var]
        async for chunk in events:
            name, data = _parse(chunk)
            if name == "delta":
                text.append(data["text"])
            elif name == "citations":
                citations = data
            elif name == "results":
                results.append(data)
            elif name == "done":
                saved = await _stored(recorder, "".join(text), citations, results, computed())
                extra: dict[str, Any] = {"saved": saved is not None}
                if saved is not None:
                    extra["conversation_id"] = str(saved)
                chunk = _event("done", {**data, **extra})
            yield chunk


async def _stored(
    recorder: Recorder,
    answer: str,
    citations: list[dict[str, Any]],
    results: list[dict[str, Any]],
    computed: bool,
) -> UUID | None:
    if not answer.strip() or len(answer) > store.CONTENT_CHARS:
        return None
    try:
        computed = computed or bool(results) or bool(citations)
        sources = store.sources_of(citations, results)
        turn = store.Turn(
            question=recorder.question,
            answer=answer,
            results=results or None,
            # Without a tool only a fixed sentence is left of the text: it rests on nothing.
            sources=store.with_carried(sources, recorder.carried) if computed else sources,
            computed=computed,
        )
        async with asyncio.timeout(_STORE_SECONDS):
            return await recorder.store(turn)
    except Exception as error:
        logger.warning("chat turn not saved: %s", type(error).__name__)
        return None


# ------------------------------------------------------------------ reading and deleting
class ConversationOut(BaseModel):
    id: UUID
    title: str
    last_message_at: datetime.datetime
    expires_at: datetime.datetime
    message_count: int


class ConversationListOut(BaseModel):
    items: list[ConversationOut]
    next_cursor: str | None
    total: int
    max_conversations: int


class DeletedOut(BaseModel):
    deleted: int


_Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
_Cursor = Annotated[str | None, Query(max_length=200, pattern=r"^[A-Za-z0-9_=-]+$")]


def _encode_cursor(when: datetime.datetime, row_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"c|{when.isoformat()}|{row_id}".encode("ascii")).decode(
        "ascii"
    )


def _decode_cursor(cursor: str | None) -> tuple[datetime.datetime, UUID] | None:
    if cursor is None:
        return None
    try:
        found, when, row_id = (
            base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii").split("|")
        )
        parsed = datetime.datetime.fromisoformat(when)
        if found != "c" or parsed.tzinfo is None:
            raise ValueError("not a cursor of this list")
        return parsed.astimezone(datetime.UTC), UUID(row_id)
    except (ValueError, OverflowError, binascii.Error) as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY) from error


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as error:
        # A malformed ID names nothing: the answer of an unknown one.
        raise HTTPException(HTTPStatus.NOT_FOUND) from error


def _summary(row: store.ConversationRow) -> ConversationOut:
    return ConversationOut(
        id=row.id,
        title=row.title,
        last_message_at=row.last_message_at,
        expires_at=row.expires_at,
        message_count=row.message_count,
    )


@router.get("", response_model=ConversationListOut)
async def list_conversations(
    request: Request,
    context: Annotated[RequestContext, _ACCESS],
    limit: _Limit = DEFAULT_PAGE_SIZE,
    cursor: _Cursor = None,
) -> ConversationListOut:
    """The caller's saved conversations, newest message first."""
    if not {"limit", "cursor"}.issuperset(request.query_params.keys()):
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY)
    rows = await store.list_conversations(context.tx, _decode_cursor(cursor), limit)
    page = rows[:limit]
    return ConversationListOut(
        items=[_summary(row) for row in page],
        next_cursor=(
            _encode_cursor(page[-1].last_message_at, page[-1].id) if len(rows) > limit else None
        ),
        total=await store.conversation_count(context.tx),
        max_conversations=store.MAX_CONVERSATIONS,
    )


def _utc(when: datetime.datetime) -> str:
    """A time as the other routes write it (UTC, ``Z``)."""
    return when.astimezone(datetime.UTC).isoformat().replace("+00:00", "Z")


def _message(message: store.MessageRow) -> dict[str, Any]:
    """A message as the client gets it. A hidden answer has no content, results or citations."""
    out: dict[str, Any] = {
        "position": message.position,
        "role": message.speaker,
        "created_at": _utc(message.created_at),
    }
    if message.speaker == "user":
        out["content"] = message.content
        return out
    out["hidden"] = message.hidden
    if not message.hidden:
        out["content"] = message.content
        out["results"] = message.results or []
        out["citations"] = [
            {
                "contract_id": str(citation.contract_id),
                "contract_number": citation.contract_number,
                "city_name": citation.city_name,
                "page": citation.page,
                "status": citation.status,
            }
            for citation in message.citations
        ]
    return out


@router.get("/{conversation_id}", response_model=None)
async def get_conversation(
    conversation_id: str, context: Annotated[RequestContext, _ACCESS]
) -> dict[str, Any]:
    """One saved conversation of the caller. An answer is returned only while the caller can
    read every contract it shows and still holds the scope it was computed over."""
    found = await store.get_conversation(
        context.tx, _uuid(conversation_id), **_rights(context.principal)
    )
    if found is None:
        raise HTTPException(HTTPStatus.NOT_FOUND)
    head, messages, read_all_only = found
    # As POST /chat audits its passages: a read that only contract:read_all allowed.
    await audit_read_all(context.tx, read_all_only, "chat_archive")
    return {
        "id": str(head.id),
        "title": head.title,
        "created_at": _utc(head.created_at),
        "last_message_at": _utc(head.last_message_at),
        "expires_at": _utc(head.expires_at),
        "message_count": head.message_count,
        "max_messages": store.MAX_MESSAGES,
        "messages": [_message(message) for message in messages],
    }


@router.delete("/{conversation_id}", status_code=HTTPStatus.NO_CONTENT)
async def delete_conversation(
    conversation_id: str, context: Annotated[RequestContext, _ACCESS]
) -> Response:
    """Delete one saved conversation of the caller, with its messages."""
    if not await store.delete_conversation(context.tx, _uuid(conversation_id)):
        raise HTTPException(HTTPStatus.NOT_FOUND)
    return Response(status_code=HTTPStatus.NO_CONTENT)


@router.delete("", response_model=DeletedOut)
async def delete_all_conversations(context: Annotated[RequestContext, _ACCESS]) -> DeletedOut:
    """Delete all saved conversations of the caller."""
    return DeletedOut(deleted=await store.delete_all(context.tx))
