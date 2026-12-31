"""The chat archive (P-24, migration 0038): a user's saved conversations.

Every statement runs in the caller's transaction (``Database.user_transaction``): row level
security shows a user their own conversations and nobody else's, and every statement names the
owner as well. Constant statements, values as parameters (CLAUDE.md rule 9).

An archived answer is contract-derived data. It is returned, and given to the model as
history, only while the caller can still read every contract it shows (``source_count``) and
still holds the whole scope it was computed over (``scope``): docs/design
/p24-chat-archive-design.md, section 5.
"""

import datetime
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal
from uuid import UUID

from lease_rag.infrastructure.contract_status import fill
from lease_rag.infrastructure.db import UserTransaction

MAX_CONVERSATIONS: Final = 200
MAX_MESSAGES: Final = 100
TITLE_CHARS: Final = 80
CONTENT_CHARS: Final = 8000
MAX_SOURCES: Final = 400
# The contracts of earlier answers a request may carry on (HistoryTurn.contracts). Together with
# the rows and passages of its own tool calls an answer stays under MAX_SOURCES.
MAX_CARRIED: Final = 150
# The city of contracts that wait for a city (migration 0003); read through
# contract:assign_city, not through a city grant.
UNASSIGNED_CITY: Final = UUID("00000000-0000-0000-0000-000000000001")

Scope = Literal["none", "cities", "all"]


@dataclass(frozen=True)
class SourceRef:
    """A contract an answer shows: cited (with its page) or in a row of a results event."""

    kind: Literal["citation", "result_row"]
    contract_id: UUID
    page: int | None = None


@dataclass(frozen=True)
class Held:
    """What the contracts' policy lets a caller read at one moment."""

    read_all: bool
    cities: frozenset[UUID]

    def __or__(self, other: "Held") -> "Held":
        return Held(self.read_all or other.read_all, self.cities | other.cities)


@dataclass(frozen=True)
class Turn:
    """A question and its answer, as they were sent."""

    question: str
    answer: str
    results: list[dict[str, Any]] | None
    sources: tuple[SourceRef, ...]
    # False when no tool and no search ran (a courtesy, a fixed sentence).
    computed: bool


@dataclass(frozen=True)
class ConversationRow:
    id: UUID
    title: str
    created_at: datetime.datetime
    last_message_at: datetime.datetime
    expires_at: datetime.datetime
    message_count: int


@dataclass(frozen=True)
class CitationRow:
    contract_id: UUID
    contract_number: str
    city_name: str
    page: int | None
    # Read now, not stored: the status can have changed since the answer.
    status: str


@dataclass(frozen=True)
class MessageRow:
    position: int
    speaker: str
    created_at: datetime.datetime
    # None for a hidden answer: nothing of it leaves this module.
    content: str | None
    results: list[dict[str, Any]] | None = None
    citations: tuple[CitationRow, ...] = ()

    @property
    def hidden(self) -> bool:
        return self.content is None


@dataclass(frozen=True)
class HistoryTurn:
    """A stored message the caller may still see, for the model."""

    speaker: str
    text: str
    # Every contract the answer rests on, and those of them that only contract:read_all shows.
    contracts: frozenset[UUID] = frozenset()
    read_all_only: frozenset[UUID] = frozenset()


def title_of(question: str) -> str:
    """The first question, spaces collapsed, cut at the title length."""
    return " ".join(question.split())[:TITLE_CHARS] or "?"


_LOCK: Final = "SELECT pg_catalog.pg_advisory_xact_lock(5038, pg_catalog.hashtext($1::text))"
_COUNT: Final = "SELECT count(*) FROM app.chat_conversations WHERE owner_user_id = $1"
_HEAD: Final = (
    "SELECT message_count FROM app.chat_conversations WHERE id = $1 AND owner_user_id = $2"
)
_HEAD_LOCKED: Final = (
    "SELECT message_count FROM app.chat_conversations WHERE id = $1 AND owner_user_id = "
    "$2 FOR UPDATE"
)
_CREATE: Final = (
    "INSERT INTO app.chat_conversations (owner_user_id, title) VALUES ($1, $2) RETURNING id"
)
_MESSAGE: Final = (
    "INSERT INTO app.chat_messages (conversation_id, owner_user_id, position, speaker, content, "
    "results, source_count, scope, scope_city_count) "
    "VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9)"
)
_SOURCES: Final = (
    "INSERT INTO app.chat_message_sources "
    "(conversation_id, position, owner_user_id, ordinal, kind, contract_id, page_number) "
    "SELECT $1, $2, $3, s.ordinal, s.kind, s.contract_id, s.page "
    "FROM unnest($4::integer[], $5::text[], $6::uuid[], $7::integer[]) "
    "AS s (ordinal, kind, contract_id, page)"
)
# The cities granted to the caller now (row level security shows a user their own rows).
_MY_CITIES: Final = "SELECT uc.city_id FROM app.user_cities uc WHERE uc.user_id = $1"
_SCOPE_CITIES: Final = (
    "INSERT INTO app.chat_message_scope_cities (conversation_id, position, owner_user_id, city_id) "
    "SELECT $1, $2, $3, c.city_id FROM unnest($4::uuid[]) AS c (city_id)"
)
_TOUCH: Final = (
    "UPDATE app.chat_conversations SET message_count = message_count + 2, "
    "last_message_at = now(), expires_at = now() + interval '90 days' "
    "WHERE id = $1 AND owner_user_id = $2"
)

# One row per message with the two checks of the design, section 5:
#   5.1 every source row still joins a contract the caller can read (the contracts' own RLS);
#   5.2 the scope is still held: $3 = the caller holds contract:read_all now, $4 = holds
#       contract:assign_city now (both from the session's principal).
_MESSAGES: Final = (
    "SELECT m.position, m.speaker, m.created_at, v.visible, CASE WHEN v.visible THEN "
    "m.content END AS content, CASE WHEN v.visible THEN m.results END AS results FROM "
    "app.chat_messages m CROSS JOIN LATERAL (SELECT m.speaker = 'user' OR (m.source_count "
    "= (SELECT count(*) FROM app.chat_message_sources s JOIN app.contracts c ON c.id = "
    "s.contract_id WHERE s.conversation_id = m.conversation_id AND s.position = "
    "m.position) AND (m.scope = 'none' OR $3::boolean OR (m.scope = 'cities' AND "
    "m.scope_city_count = (SELECT count(*) FROM app.chat_message_scope_cities sc WHERE "
    "sc.conversation_id = m.conversation_id AND sc.position = m.position) AND NOT EXISTS "
    "(SELECT 1 FROM app.chat_message_scope_cities sc WHERE sc.conversation_id = "
    "m.conversation_id AND sc.position = m.position AND NOT CASE WHEN sc.city_id = "
    "$5::uuid THEN $4::boolean ELSE EXISTS (SELECT 1 FROM app.user_cities uc WHERE "
    "uc.user_id = $2 AND uc.city_id = sc.city_id) END)))) AS visible) v WHERE "
    "m.conversation_id = $1 AND m.owner_user_id = $2 ORDER BY m.position"
)
_CITATIONS: Final = fill(
    "SELECT s.position, s.contract_id, c.contract_number, ci.name_ar AS city_name, s.page_number, "
    "       s.kind, {status} AS status, "
    "       EXISTS (SELECT 1 FROM app.user_cities uc "
    "               WHERE uc.user_id = $2 AND uc.city_id = c.city_id) AS own_access "
    "FROM app.chat_message_sources s "
    "JOIN app.contracts c ON c.id = s.contract_id "
    "JOIN app.cities ci ON ci.id = c.city_id {status_joins}"
    "WHERE s.conversation_id = $1 AND s.owner_user_id = $2 AND s.position = ANY($3::integer[]) "
    "ORDER BY s.position, s.ordinal"
)
_CONVERSATION: Final = (
    "SELECT id, title, created_at, last_message_at, expires_at, message_count "
    "FROM app.chat_conversations WHERE id = $1 AND owner_user_id = $2"
)
_LIST: Final = (
    "SELECT id, title, created_at, last_message_at, expires_at, message_count "
    "FROM app.chat_conversations WHERE owner_user_id = $1 "
    "AND ($2::timestamptz IS NULL OR (last_message_at, id) < ($2::timestamptz, $3::uuid)) "
    "ORDER BY last_message_at DESC, id DESC LIMIT $4"
)
_DELETE: Final = (
    "WITH gone AS (DELETE FROM app.chat_conversations WHERE id = $1 AND owner_user_id = $2 "
    "RETURNING message_count) SELECT message_count FROM gone"
)
_DELETE_ALL: Final = (
    "WITH gone AS (DELETE FROM app.chat_conversations WHERE owner_user_id = $1 RETURNING 1) "
    "SELECT count(*) FROM gone"
)
_AUDIT: Final = (
    "INSERT INTO app.audit_log (actor_user_id, action, outcome, target_type, target_id, detail) "
    "VALUES ($1, $2, 'ok', $3, $4, $5::jsonb)"
)


async def conversation_count(tx: UserTransaction) -> int:
    return int(await tx.fetchval(_COUNT, tx.user_id))


async def message_count(tx: UserTransaction, conversation_id: UUID) -> int | None:
    """The number of messages of the caller's conversation; None for a foreign or unknown ID."""
    count = await tx.fetchval(_HEAD, conversation_id, tx.user_id)
    return None if count is None else int(count)


async def lock_owner(tx: UserTransaction) -> None:
    """One turn of the caller is stored at a time. The deactivation of the user takes the same
    lock (migration 0038), so this comes before the check that the user is active."""
    await tx.execute(_LOCK, str(tx.user_id))


async def held_scope(tx: UserTransaction, *, read_all: bool, assign_city: bool) -> Held:
    """What the caller can read now: the granted cities, and the city of waiting contracts for
    a holder of contract:assign_city. The two permissions come from the session's principal."""
    cities = {row["city_id"] for row in await tx.fetch(_MY_CITIES, tx.user_id)}
    if assign_city:
        cities.add(UNASSIGNED_CITY)
    return Held(read_all, frozenset(cities))


async def store_turn(
    tx: UserTransaction, conversation_id: UUID | None, turn: Turn, held: Held
) -> UUID | None:
    """Store a completed turn; the conversation's ID, or None when nothing was stored: the
    caller has the most conversations allowed, the conversation is full, or it was deleted
    while the answer ran (it is never created again).

    The caller's turns are stored one after another (``lock_owner``), so a question and its
    answer take two adjacent positions and the turns of a conversation are in the order their
    answers were completed.

    ``held`` is what the answer may have been computed over: what the caller could read when
    the request began, together with what the caller can read now."""
    owner = tx.user_id
    if len(turn.sources) > MAX_SOURCES:
        return None  # more contracts than the re-check could cover: not stored
    await lock_owner(tx)
    if conversation_id is None:
        if await conversation_count(tx) >= MAX_CONVERSATIONS:
            return None
        conversation_id = await tx.fetchval(_CREATE, owner, title_of(turn.question))
        count = 0
    else:
        found = await tx.fetchval(_HEAD_LOCKED, conversation_id, owner)
        if found is None or int(found) + 2 > MAX_MESSAGES:
            return None
        count = int(found)
    assert conversation_id is not None  # noqa: S101 (created or found above)
    sources = turn.sources
    scope: Scope = "none" if not turn.computed else ("all" if held.read_all else "cities")
    cities = sorted(held.cities) if scope == "cities" else []
    results = None if turn.results is None else json.dumps(turn.results, ensure_ascii=False)
    await tx.execute(
        _MESSAGE, conversation_id, owner, count + 1, "user", turn.question[:CONTENT_CHARS],
        None, 0, "none", 0,
    )  # fmt: skip
    await tx.execute(
        _MESSAGE, conversation_id, owner, count + 2, "assistant", turn.answer[:CONTENT_CHARS],
        results, len(sources), scope, len(cities),
    )  # fmt: skip
    if sources:
        await tx.execute(
            _SOURCES,
            conversation_id,
            count + 2,
            owner,
            list(range(1, len(sources) + 1)),
            [source.kind for source in sources],
            [source.contract_id for source in sources],
            [source.page for source in sources],
        )
    if cities:
        await tx.execute(_SCOPE_CITIES, conversation_id, count + 2, owner, cities)
    await tx.execute(_TOUCH, conversation_id, owner)
    return conversation_id


async def _messages(
    tx: UserTransaction, conversation_id: UUID, *, read_all: bool, assign_city: bool
) -> list[MessageRow]:
    rows = await tx.fetch(
        _MESSAGES, conversation_id, tx.user_id, read_all, assign_city, UNASSIGNED_CITY
    )
    return [
        MessageRow(
            position=row["position"],
            speaker=row["speaker"],
            created_at=row["created_at"],
            content=row["content"],
            results=None if row["results"] is None else json.loads(row["results"]),
        )
        for row in rows
    ]


async def history(
    tx: UserTransaction, conversation_id: UUID, turns: int, *, read_all: bool, assign_city: bool
) -> list[HistoryTurn]:
    """The last ``turns`` messages of the conversation for the model. A hidden answer and the
    question before it are left out."""
    messages = await _messages(tx, conversation_id, read_all=read_all, assign_city=assign_city)
    shown: list[MessageRow] = []
    for index, message in enumerate(messages):
        following = messages[index + 1] if index + 1 < len(messages) else None
        if message.content is None:
            continue
        if message.speaker == "user" and following is not None and following.hidden:
            continue
        shown.append(message)
    kept = shown[-turns:] if turns else []
    contracts: dict[int, set[UUID]] = {}
    read_all_only: dict[int, set[UUID]] = {}
    positions = [message.position for message in kept if message.speaker == "assistant"]
    if positions:
        for row in await tx.fetch(_CITATIONS, conversation_id, tx.user_id, positions):
            contracts.setdefault(row["position"], set()).add(row["contract_id"])
            if not row["own_access"]:
                read_all_only.setdefault(row["position"], set()).add(row["contract_id"])
    return [
        HistoryTurn(
            message.speaker,
            message.content or "",
            frozenset(contracts.get(message.position, ())),
            frozenset(read_all_only.get(message.position, ())),
        )
        for message in kept
    ]


async def get_conversation(
    tx: UserTransaction, conversation_id: UUID, *, read_all: bool, assign_city: bool
) -> tuple[ConversationRow, list[MessageRow], list[UUID]] | None:
    """The caller's conversation with the answers that pass the re-check; None for a foreign
    or unknown ID. The third value: the contracts of shown answers that the caller reads only
    through contract:read_all (for the audit)."""
    head = await tx.fetchrow(_CONVERSATION, conversation_id, tx.user_id)
    if head is None:
        return None
    messages = await _messages(tx, conversation_id, read_all=read_all, assign_city=assign_city)
    shown = [m.position for m in messages if m.speaker == "assistant" and not m.hidden]
    cited: dict[int, list[CitationRow]] = {}
    read_all_only: set[UUID] = set()
    if shown:
        for row in await tx.fetch(_CITATIONS, conversation_id, tx.user_id, shown):
            if not row["own_access"]:
                read_all_only.add(row["contract_id"])
            if row["kind"] == "citation":
                cited.setdefault(row["position"], []).append(
                    CitationRow(
                        row["contract_id"],
                        row["contract_number"],
                        row["city_name"],
                        row["page_number"],
                        row["status"],
                    )
                )
    complete = [
        message
        if message.speaker == "user" or message.hidden
        else MessageRow(
            message.position,
            message.speaker,
            message.created_at,
            message.content,
            message.results or [],
            tuple(cited.get(message.position, ())),
        )
        for message in messages
    ]
    return _conversation(head), complete, sorted(read_all_only)


def _conversation(row: Any) -> ConversationRow:
    return ConversationRow(
        row["id"],
        row["title"],
        row["created_at"],
        row["last_message_at"],
        row["expires_at"],
        row["message_count"],
    )


async def list_conversations(
    tx: UserTransaction, after: tuple[datetime.datetime, UUID] | None, limit: int
) -> list[ConversationRow]:
    """The caller's conversations, newest message first; one more than ``limit`` when there is
    a next page."""
    rows = await tx.fetch(
        _LIST, tx.user_id, after[0] if after else None, after[1] if after else None, limit + 1
    )
    return [_conversation(row) for row in rows]


async def delete_conversation(tx: UserTransaction, conversation_id: UUID) -> bool:
    """Delete the caller's conversation with its messages; False for a foreign or unknown ID.
    Audited with the number of messages, no text."""
    messages = await tx.fetchval(_DELETE, conversation_id, tx.user_id)
    if messages is None:
        return False
    await tx.execute(
        _AUDIT,
        tx.user_id,
        "chat.conversation_delete",
        "chat_conversation",
        str(conversation_id),
        json.dumps({"messages": int(messages)}),
    )
    return True


async def delete_all(tx: UserTransaction) -> int:
    """Delete all of the caller's conversations; audited with the count."""
    deleted = int(await tx.fetchval(_DELETE_ALL, tx.user_id))
    await tx.execute(
        _AUDIT,
        tx.user_id,
        "chat.conversation_delete_all",
        "user",
        str(tx.user_id),
        json.dumps({"conversations": deleted}),
    )
    return deleted


def sources_of(
    citations: Sequence[dict[str, Any]], results: Sequence[dict[str, Any]]
) -> tuple[SourceRef, ...]:
    """The source rows of an answer from its events: every citation (contract and page), then
    every contract in a row of a results event, each contract once."""
    refs: list[SourceRef] = []
    seen: set[tuple[str, UUID, int | None]] = set()
    for citation in citations:
        key = ("citation", UUID(str(citation["contract_id"])), citation.get("page") or None)
        if key not in seen:
            seen.add(key)
            refs.append(SourceRef("citation", key[1], key[2]))
    for result in results:
        for row in result.get("rows", ()):
            if row.get("contract_id") is None:
                continue
            key = ("result_row", UUID(str(row["contract_id"])), None)
            if key not in seen:
                seen.add(key)
                refs.append(SourceRef("result_row", key[1]))
    return tuple(refs)


def with_carried(refs: tuple[SourceRef, ...], carried: frozenset[UUID]) -> tuple[SourceRef, ...]:
    """The sources of an answer and the contracts of the earlier answers the model was given
    with it: a name from one of them may be in the text. They are no citation: the client does
    not see them, but the answer is hidden when one of them is no longer readable."""
    known = {ref.contract_id for ref in refs}
    return refs + tuple(SourceRef("result_row", one) for one in sorted(carried - known))
