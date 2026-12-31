"""P-24: the chat archive through the API, on the real database.

Contract: docs/design/p24-chat-archive-design.md, section 9. Users as in test_api_chat_tools.py:
city_a holds RIYADH and JEDDAH (SYN-0001..0005), city_b holds DAMMAM, reader holds
contract:read_all and no city, admin manages users.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any, Final
from uuid import UUID, uuid4

import pytest
from dbsupport import ORIGIN, Owner, Sql, city_id, contract_id, login, role_id, user_id
from fastapi.testclient import TestClient

from lease_rag.chat.courtesy import GREETING, THANKS
from lease_rag.chat.grounding import OUT_OF_SCOPE
from lease_rag.infrastructure import chat_archive as store
from lease_rag.ports.llm import ChatTurn, Delta, StreamEvent, ToolCall, ToolCalls, Usage

HEAD: Final = {"Origin": ORIGIN}
EVERY: Final = {"filters": {"status": "any"}}
COUNT: Final = [("count_contracts", EVERY)]
COUNTED: Final = "لديك \u0665 عقود [1]."
CHAT_TABLES: Final = (
    "app.chat_conversations",
    "app.chat_messages",
    "app.chat_message_sources",
    "app.chat_message_scope_cities",
)


class Answers:
    """Calls the scripted tools once, then answers with a fixed text. Keeps the prompts."""

    supports_tools = True

    def __init__(self, script: Sequence[tuple[str, dict[str, Any]]], text: str) -> None:
        self.script, self.text = script, text
        self.prompts: list[list[ChatTurn]] = []

    async def stream(
        self, turns: Sequence[ChatTurn], max_tokens: int, tools: Any = None
    ) -> AsyncIterator[StreamEvent]:
        self.prompts.append(list(turns))
        if self.script and tools and not any(t.is_tool for t in turns):
            yield ToolCalls(
                tuple(
                    ToolCall(f"call_{n}", name, json.dumps(args))
                    for n, (name, args) in enumerate(self.script)
                )
            )
        else:
            yield Delta(self.text)
        yield Usage(10, 5)


class Failing(Answers):
    async def stream(
        self, turns: Sequence[ChatTurn], max_tokens: int, tools: Any = None
    ) -> AsyncIterator[StreamEvent]:
        from lease_rag.ports.llm import ChatModelUnavailable

        raise ChatModelUnavailable("status 500")
        yield Delta("")  # pragma: no cover (makes this an async generator)


def ask(client: TestClient, question: str, **more: Any) -> Any:
    payload = {"messages": [{"role": "user", "content": question}], **more}
    return client.post("/chat", json=payload, headers=HEAD)


def events(response: Any) -> list[tuple[str, Any]]:
    found = []
    for block in response.text.split("\n\n"):
        if block.strip():
            lines = dict(line.split(": ", 1) for line in block.split("\n"))
            found.append((lines["event"], json.loads(lines["data"])))
    return found


def done(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    (data,) = [data for name, data in events(response) if name == "done"]
    return dict(data)


def saved(client: TestClient, question: str, conversation: str | None = None) -> str:
    """Ask with save true; the ID of the conversation the turn was stored in."""
    more: dict[str, Any] = {"save": True}
    if conversation is not None:
        more["conversation_id"] = conversation
    data = done(ask(client, question, **more))
    assert data["saved"] is True, data
    return str(data["conversation_id"])


def conversation(client: TestClient, conversation_id: str) -> dict[str, Any]:
    response = client.get(f"/chat/conversations/{conversation_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


def answers(client: TestClient, conversation_id: str) -> list[dict[str, Any]]:
    return [m for m in conversation(client, conversation_id)["messages"] if m["role"] != "user"]


def rows(owner: Owner, table: str) -> int:
    return int(owner.run(CHAT_TABLES, f"SELECT count(*) AS n FROM {table}")[0]["n"])  # noqa: S608


def take_city(owner: Owner, username: str, code: str) -> None:
    owner.run(
        ("app.user_cities",),
        "DELETE FROM app.user_cities WHERE user_id = $1 AND city_id = $2 RETURNING 1",
        user_id(username),
        city_id(code),
    )


def give_city(owner: Owner, username: str, code: str) -> None:
    owner.run(
        ("app.user_cities",),
        "INSERT INTO app.user_cities (user_id, city_id) VALUES ($1, $2) RETURNING 1",
        user_id(username),
        city_id(code),
    )


# ------------------------------------------------------------------ save is off unless asked
def test_a_body_without_save_stores_nothing_and_answers_as_before(
    make_client: Any, owner: Owner
) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        history = [
            {"role": "user", "content": "كم عقدا لدي؟"},
            {"role": "assistant", "content": COUNTED},
            {"role": "user", "content": "وكم منها سار؟"},
        ]
        for body in ({"messages": history}, {"messages": history, "save": False}):
            data = done(client.post("/chat", json=body, headers=HEAD))
            assert set(data) == {"request_id", "ungrounded_numbers"}
        assert client.get("/chat/conversations").json()["items"] == []
    assert rows(owner, "app.chat_conversations") == 0


@pytest.mark.parametrize(
    "body",
    [
        # History of a saved conversation never comes from the client.
        {
            "messages": [
                {"role": "user", "content": "a"},
                {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"},
            ],
            "save": True,
        },
        {"messages": [{"role": "user", "content": "a"}], "conversation_id": str(uuid4())},
        {
            "messages": [{"role": "user", "content": "a"}],
            "save": False,
            "conversation_id": str(uuid4()),
        },
        {"messages": [{"role": "user", "content": "a"}], "save": True, "conversation_id": "x"},
        {"messages": [{"role": "user", "content": "a"}], "save": "yes please"},
    ],
)
def test_the_new_fields_are_validated(make_client: Any, body: dict[str, Any]) -> None:
    model = Answers(COUNT, COUNTED)
    with make_client(chat_model=model) as client:
        login(client, "city_a")
        response = client.post("/chat", json=body, headers=HEAD)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert model.prompts == []


# ------------------------------------------------------------------ storing
def test_a_turn_is_stored_and_reopened_as_it_was_sent(make_client: Any, owner: Owner) -> None:
    model = Answers(
        [("list_contracts", {"limit": 50, **EVERY})], "ينتهي العقد SYN-0002 في 31/12/2034 [2]."
    )
    with make_client(chat_model=model) as client:
        login(client, "city_a")
        response = ask(client, "  متى ينتهي   العقد الساري؟ ", save=True)
        sent = events(response)
        data = done(response)
        found = conversation(client, data["conversation_id"])
        listed = client.get("/chat/conversations").json()
    assert data["saved"] is True and UUID(data["conversation_id"])
    text = "".join(d["text"] for name, d in sent if name == "delta")
    (results,) = [d for name, d in sent if name == "results"]
    (citations,) = [d for name, d in sent if name == "citations"]
    assert found["title"] == "متى ينتهي العقد الساري؟"
    assert found["message_count"] == 2 and found["max_messages"] == 100
    question, answer = found["messages"]
    assert question == {
        "position": 1,
        "role": "user",
        "content": "متى ينتهي   العقد الساري؟",
        "created_at": question["created_at"],
    }
    assert answer["position"] == 2 and answer["hidden"] is False
    assert answer["content"] == text
    assert answer["results"] == [results]
    # A citation is the contract and the page, built now; the passage is not stored.
    assert answer["citations"] == [
        {k: c[k] for k in ("contract_id", "contract_number", "city_name", "page", "status")}
        for c in citations
    ]
    assert all("snippet" not in c for c in answer["citations"])
    assert listed["total"] == 1 and listed["max_conversations"] == 200
    assert listed["next_cursor"] is None
    assert listed["items"] == [
        {
            "id": data["conversation_id"],
            "title": found["title"],
            "last_message_at": found["last_message_at"],
            "expires_at": found["expires_at"],
            "message_count": 2,
        }
    ]
    stored = owner.run(
        CHAT_TABLES,
        "SELECT m.scope, m.scope_city_count, m.source_count, "
        "  (SELECT count(*) FROM app.chat_message_sources s WHERE s.position = m.position) AS n, "
        "  (c.expires_at - c.last_message_at) = interval '90 days' AS ninety "
        "FROM app.chat_messages m JOIN app.chat_conversations c ON c.id = m.conversation_id "
        "WHERE m.speaker = 'assistant'",
    )[0]
    assert stored["scope"] == "cities" and stored["scope_city_count"] == 2
    assert stored["source_count"] == stored["n"] > 0
    assert stored["ninety"]


def test_a_conversation_continues_with_its_stored_turns_as_history(make_client: Any) -> None:
    model = Answers(COUNT, COUNTED)
    with make_client(chat_model=model) as client:
        login(client, "city_a")
        first = saved(client, "كم عقدا لدي؟")
        again = saved(client, "وماذا عن العام الماضي؟", first)
        found = conversation(client, first)
    assert again == first
    assert [(m["position"], m["role"]) for m in found["messages"]] == [
        (1, "user"),
        (2, "assistant"),
        (3, "user"),
        (4, "assistant"),
    ]
    # The second question went to the model with the stored first turn before it.
    # The first turn is the system prompt.
    spoken = [(t.role, t.content) for t in model.prompts[-1][1:]]
    assert [s for s, _ in spoken[:3]] == ["user", "assistant", "user"]
    assert "كم عقدا لدي" in spoken[0][1] and "عقود" in spoken[1][1]


@pytest.mark.parametrize("model", [Failing([], ""), None])
def test_a_request_that_fails_stores_nothing(make_client: Any, owner: Owner, model: Any) -> None:
    with make_client(chat_model=model) as client:
        login(client, "city_a")
        response = ask(client, "كم عقدا لدي؟", save=True)
        if model is None:
            assert response.status_code == 503
        else:
            assert [name for name, _ in events(response)][-1] == "error"
    for table in CHAT_TABLES:
        assert rows(owner, table) == 0


def test_a_rate_limited_request_stores_nothing(make_client: Any, owner: Owner) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED), rate_limit_chat_per_minute=1) as client:
        login(client, "city_a")
        first = saved(client, "كم عقدا لدي؟")
        assert ask(client, "ثانية", save=True, conversation_id=first).status_code == 429
    assert rows(owner, "app.chat_messages") == 2


def test_a_failure_while_storing_says_saved_false(
    make_client: Any, owner: Owner, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("the question was: zzsecretmarker")

    monkeypatch.setattr(store, "store_turn", broken)
    with (
        caplog.at_level(logging.WARNING),
        make_client(chat_model=Answers(COUNT, COUNTED)) as client,
    ):
        login(client, "city_a")
        data = done(ask(client, "كم عقدا لدي؟", save=True))
    assert data["saved"] is False and "conversation_id" not in data
    assert "chat turn not saved: RuntimeError" in caplog.text
    assert "zzsecretmarker" not in caplog.text
    assert rows(owner, "app.chat_conversations") == 0


# ------------------------------------------------------------------ courtesy (correction c)
def test_a_first_courtesy_starts_no_conversation(make_client: Any, owner: Owner) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        data = done(ask(client, "السلام عليكم", save=True))
        assert set(data) == {"request_id", "ungrounded_numbers"}
        assert rows(owner, "app.chat_conversations") == 0
        # Inside a conversation it is a turn like any other, with no scope and no source.
        first = saved(client, "كم عقدا لدي؟")
        assert saved(client, "شكرا", first) == first
        found = conversation(client, first)
    assert found["title"] == "كم عقدا لدي؟"
    thanks = found["messages"][3]
    assert (thanks["content"], thanks["results"], thanks["citations"]) == (THANKS, [], [])
    scopes = owner.run(
        CHAT_TABLES, "SELECT scope FROM app.chat_messages WHERE position IN (2, 4) ORDER BY 1"
    )
    assert [r["scope"] for r in scopes] == ["cities", "none"]


def test_a_fixed_sentence_of_the_model_has_no_scope_and_stays_shown(
    make_client: Any, owner: Owner
) -> None:
    with make_client(chat_model=Answers([], OUT_OF_SCOPE)) as client:
        login(client, "city_a")
        first = saved(client, "ما عاصمة اليابان؟")
        take_city(owner, "city_a", "JEDDAH")
        (answer,) = answers(client, first)
    assert answer["hidden"] is False and answer["content"] == OUT_OF_SCOPE


def test_an_answer_from_the_history_alone_never_repeats_what_it_says(
    make_client: Any, owner: Owner
) -> None:
    # Without a tool there is no source to cite, so the model's own text is dropped. Otherwise
    # a name of an earlier answer could be stored again without a source and without a scope.
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        first = saved(client, "كم عقدا لدي؟")
        client.app.state.chat_model = Answers([], "المستأجر هو شركة zzsecretmarker [1].")
        data = done(ask(client, "من المستأجر؟", save=True, conversation_id=first))
        assert "zzsecretmarker" not in json.dumps(conversation(client, first))
    if data["saved"]:
        scopes = owner.run(CHAT_TABLES, "SELECT content FROM app.chat_messages WHERE position = 4")
        assert "zzsecretmarker" not in scopes[0]["content"]


# ------------------------------------------------------------------ owner only
def test_a_conversation_is_its_owners_alone(make_client: Any) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        mine = saved(client, "كم عقدا لدي؟")
        for other in ("city_b", "reader", "admin"):
            client.cookies.clear()
            login(client, other)
            assert client.get("/chat/conversations").json()["items"] == []
            assert client.get(f"/chat/conversations/{mine}").status_code == 404
            assert client.delete(f"/chat/conversations/{mine}", headers=HEAD).status_code == 404
            refused = ask(client, "وماذا بعد؟", save=True, conversation_id=mine)
            assert refused.status_code == 404
            assert refused.json()["error"]["code"] == "not_found"
            assert client.delete("/chat/conversations", headers=HEAD).json() == {"deleted": 0}
        client.cookies.clear()
        login(client, "city_a")
        assert len(conversation(client, mine)["messages"]) == 2
        # An unknown and a malformed ID answer like a foreign one.
        for unknown in (str(uuid4()), "not-an-id"):
            assert client.get(f"/chat/conversations/{unknown}").status_code == 404
        assert ask(client, "؟", save=True, conversation_id=str(uuid4())).status_code == 404


def test_no_session_is_401_and_no_read_permission_is_refused(
    make_client: Any, owner: Owner
) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        assert client.get("/chat/conversations").status_code == 401
        assert client.get(f"/chat/conversations/{uuid4()}").status_code == 401
        assert client.delete("/chat/conversations", headers=HEAD).status_code == 401
        login(client, "city_a")
        mine = saved(client, "كم عقدا لدي؟")
        owner.run(
            ("app.user_roles",),
            "DELETE FROM app.user_roles WHERE user_id = $1 AND role_id = $2 RETURNING 1",
            user_id("city_a"),
            role_id("city_reader"),
        )
        assert client.get("/chat/conversations").status_code == 403
        assert client.get(f"/chat/conversations/{mine}").status_code == 403


# ------------------------------------------------------------------ the access re-check
def test_a_city_taken_away_hides_an_old_total_whose_rows_are_in_another_city(
    make_client: Any, owner: Owner
) -> None:
    # The list is cut at one row, SYN-0001 in RIYADH; its total and the count were computed
    # over RIYADH and JEDDAH. JEDDAH goes: no shown row is in it, and both answers are hidden.
    listing = Answers([("list_contracts", {"limit": 1, **EVERY})], "العقد الأول معروض [1].")
    with make_client(chat_model=listing) as client:
        login(client, "city_a")
        listed = saved(client, "اعرض عقدا واحدا")
        (shown,) = answers(client, listed)
        assert [r["contract_number"] for r in shown["results"][0]["rows"]] == ["SYN-0001"]
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        counted = saved(client, "كم عقدا لدي؟")
        assert "\u0665" in answers(client, counted)[0]["content"]

        take_city(owner, "city_a", "JEDDAH")
        for conversation_id in (listed, counted):
            (hidden,) = answers(client, conversation_id)
            assert hidden == {
                "position": 2,
                "role": "assistant",
                "hidden": True,
                "created_at": hidden["created_at"],
            }
            # The user's own question stays.
            assert conversation(client, conversation_id)["messages"][0]["content"]
        # A hidden turn is no history for the model: neither the answer nor its question.
        model = Answers(COUNT, "لديك \u0663 عقود [1].")
        client.app.state.chat_model = model
        saved(client, "والآن؟", counted)
        spoken = [t.content for t in model.prompts[-1][1:]]
        assert not any("\u0665" in text or "كم عقدا لدي" in text for text in spoken)

        # The grant comes back: the old answers are shown again. Nothing was deleted.
        give_city(owner, "city_a", "JEDDAH")
        assert all(not a["hidden"] for a in answers(client, counted))
        assert not answers(client, listed)[0]["hidden"]


def test_a_zero_result_is_hidden_with_its_scope(make_client: Any, owner: Owner) -> None:
    nothing = [("count_contracts", {"filters": {"status": "any", "city": "أبها"}})]
    with make_client(chat_model=Answers(nothing, "لا توجد عقود مطابقة [1].")) as client:
        login(client, "city_a")
        first = saved(client, "كم عقدا في أبها؟")
        (answer,) = answers(client, first)
        assert answer["hidden"] is False and answer["citations"] == []
        take_city(owner, "city_a", "RIYADH")
        assert answers(client, first)[0]["hidden"] is True


def test_a_city_given_later_hides_nothing(make_client: Any, owner: Owner) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        first = saved(client, "كم عقدا لدي؟")
        give_city(owner, "city_a", "DAMMAM")
        assert answers(client, first)[0]["hidden"] is False


def test_a_read_all_answer_needs_read_all(make_client: Any, owner: Owner) -> None:
    with make_client(chat_model=Answers(COUNT, "العدد معروض في الجدول [1].")) as client:
        login(client, "reader")
        marker = owner.audit_marker()
        first = saved(client, "كم عقدا؟")
        assert answers(client, first)[0]["hidden"] is False
        assert (
            owner.run(CHAT_TABLES, "SELECT scope FROM app.chat_messages WHERE position = 2")[0][
                "scope"
            ]
            == "all"
        )
        # The permission goes, a city role and every city come instead: "all" covered the
        # contracts without a city too, so the answer stays hidden.
        owner.run(
            ("app.user_roles",),
            "UPDATE app.user_roles SET role_id = $2 WHERE user_id = $1 RETURNING 1",
            user_id("reader"),
            role_id("city_reader"),
        )
        for code in ("RIYADH", "JEDDAH", "DAMMAM"):
            give_city(owner, "reader", code)
        assert answers(client, first)[0]["hidden"] is True
        owner.run(
            ("app.user_roles",),
            "UPDATE app.user_roles SET role_id = $2 WHERE user_id = $1 RETURNING 1",
            user_id("reader"),
            role_id("reader_all"),
        )
        assert answers(client, first)[0]["hidden"] is False
    # No text of the conversation in the audit log.
    assert "كم عقدا" not in repr(owner.audit_since(marker))


def test_a_contract_that_is_no_longer_readable_hides_the_answer_that_shows_it(
    make_client: Any, owner: Owner
) -> None:
    model = Answers([("list_contracts", {"limit": 50, **EVERY})], "العقود معروضة [1].")
    with make_client(chat_model=model) as client:
        login(client, "city_a")
        first = saved(client, "اعرض عقودي")
        assert answers(client, first)[0]["hidden"] is False
        # One shown contract moves to a city the caller does not hold. The caller's own cities
        # did not change, so the scope still passes: the contract check alone hides the answer.
        owner.run(
            ("app.contracts",),
            "UPDATE app.contracts SET city_id = $2 WHERE id = $1 RETURNING 1",
            contract_id("SYN-0003"),
            city_id("DAMMAM"),
        )
        assert answers(client, first)[0]["hidden"] is True


def test_a_read_only_read_all_allowed_is_audited(make_client: Any, owner: Owner) -> None:
    model = Answers([("list_contracts", {"limit": 2, **EVERY})], "العقود معروضة [1].")
    with make_client(chat_model=model) as client:
        login(client, "reader")
        first = saved(client, "اعرض عقدين")
        marker = owner.audit_marker()
        (answer,) = answers(client, first)
    shown = {row["contract_id"] for row in answer["results"][0]["rows"]}
    audited = [r for r in owner.audit_since(marker) if r["action"] == "contract.read"]
    assert {r["target_id"] for r in audited} == shown and len(shown) == 2
    assert {r["detail"]["operation"] for r in audited} == {"chat_archive"}


def test_a_contract_of_an_earlier_answer_counts_for_the_next_one(
    make_client: Any, owner: Owner
) -> None:
    # A result without any contract, but the text may repeat a name of the list before it.
    nothing = [("count_contracts", {"filters": {"status": "any", "city": "أبها"}})]
    listing = Answers([("list_contracts", {"limit": 50, **EVERY})], "العقود معروضة [1].")
    with make_client(chat_model=listing) as client:
        login(client, "city_a")
        first = saved(client, "اعرض عقودي")
        for question in ("وفي أبها؟", "متأكد؟"):
            client.app.state.chat_model = Answers(nothing, "لا توجد عقود مطابقة [1].")
            saved(client, question, first)
        shown = answers(client, first)
        assert [a["hidden"] for a in shown] == [False] * 3
        assert shown[1]["citations"] == shown[2]["citations"] == []
        # The contract goes; the caller's cities, and with them the scope, stay as they were.
        owner.run(
            ("app.contracts",),
            "UPDATE app.contracts SET city_id = $2 WHERE id = $1 RETURNING 1",
            contract_id("SYN-0003"),
            city_id("DAMMAM"),
        )
        assert [a["hidden"] for a in answers(client, first)] == [True] * 3


def test_earlier_answers_with_too_many_contracts_are_no_history(
    make_client: Any, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = Answers([("list_contracts", {"limit": 50, **EVERY})], "العقود معروضة [1].")
    with make_client(chat_model=listing) as client:
        login(client, "city_a")
        first = saved(client, "اعرض عقودي")
        monkeypatch.setattr(store, "MAX_CARRIED", 2)
        model = Answers(COUNT, COUNTED)
        client.app.state.chat_model = model
        saved(client, "كم عقدا لدي؟", first)
        assert not any("اعرض عقودي" in t.content for t in model.prompts[-1][1:])


def test_continuing_a_conversation_audits_what_only_read_all_allowed(
    make_client: Any, owner: Owner
) -> None:
    listing = Answers([("list_contracts", {"limit": 2, **EVERY})], "العقود معروضة [1].")
    with make_client(chat_model=listing) as client:
        login(client, "reader")
        first = saved(client, "اعرض عقدين")
        shown = {r["contract_id"] for r in answers(client, first)[0]["results"][0]["rows"]}
        client.app.state.chat_model = Answers([], OUT_OF_SCOPE)
        marker = owner.audit_marker()
        # A courtesy gives the model nothing: no row.
        saved(client, "شكرا", first)
        assert not [r for r in owner.audit_since(marker) if r["action"] == "contract.read"]
        saved(client, "ما عاصمة اليابان؟", first)
    audited = [r for r in owner.audit_since(marker) if r["action"] == "contract.read"]
    assert {r["target_id"] for r in audited} == shown and len(audited) == 2
    assert {r["detail"]["operation"] for r in audited} == {"chat_archive"}


# ------------------------------------------------------------------ limits and parallel turns
def _fill(owner: Owner, username: str, conversations: int, messages: int = 0) -> str:
    """Conversations written directly, each with ``messages`` messages; the last one's ID."""
    found = owner.run(
        CHAT_TABLES,
        "WITH made AS (INSERT INTO app.chat_conversations (owner_user_id, title, message_count) "
        "SELECT $1, 'filled ' || n, $3 FROM generate_series(1, $2) AS n RETURNING id), "
        "written AS (INSERT INTO app.chat_messages "
        "  (conversation_id, owner_user_id, position, speaker, content) "
        "  SELECT made.id, $1, p, CASE WHEN p % 2 = 1 THEN 'user' ELSE 'assistant' END, 'x' "
        "  FROM made, generate_series(1, $3) AS p RETURNING 1) "
        "SELECT (SELECT id FROM made LIMIT 1) AS id, (SELECT count(*) FROM written) AS n",
        user_id(username),
        conversations,
        messages,
    )
    return str(found[0]["id"])


def test_the_limits_refuse_before_the_model_is_called(make_client: Any, owner: Owner) -> None:
    model = Answers(COUNT, COUNTED)
    with make_client(chat_model=model) as client:
        login(client, "city_a")
        full = _fill(owner, "city_a", 1, 99)
        refused = ask(client, "سؤال", save=True, conversation_id=full)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "conversation_full"
        _fill(owner, "city_a", 199)
        refused = ask(client, "سؤال جديد", save=True)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "conversation_limit"
        assert model.prompts == []
        # Not saving still works at the limit, and so does a first courtesy.
        assert set(done(ask(client, "سؤال جديد"))) == {"request_id", "ungrounded_numbers"}
        assert done(ask(client, "مرحبا", save=True)).get("saved") is None
        listed = client.get("/chat/conversations?limit=50").json()
        assert listed["total"] == 200 and len(listed["items"]) == 50
        assert listed["next_cursor"]
        following = client.get(f"/chat/conversations?limit=50&cursor={listed['next_cursor']}")
        ids = {c["id"] for c in listed["items"]} | {c["id"] for c in following.json()["items"]}
        assert len(ids) == 100


class Gate(Answers):
    """Answers only after the test has opened the gate: the answer runs while the test acts."""

    def __init__(self, script: Sequence[tuple[str, dict[str, Any]]], text: str) -> None:
        super().__init__(script, text)
        self.reached = asyncio.Event()
        self.opened = asyncio.Event()

    async def stream(
        self, turns: Sequence[ChatTurn], max_tokens: int, tools: Any = None
    ) -> AsyncIterator[StreamEvent]:
        self.reached.set()
        await self.opened.wait()
        async for event in super().stream(turns, max_tokens, tools=tools):
            yield event


class GateAfterTools(Gate):
    """Holds the answer AFTER the tools ran, so the total is computed before ``act``."""

    async def stream(
        self, turns: Sequence[ChatTurn], max_tokens: int, tools: Any = None
    ) -> AsyncIterator[StreamEvent]:
        if any(t.is_tool for t in turns):
            self.reached.set()
            await self.opened.wait()
        async for event in Answers.stream(self, turns, max_tokens, tools=tools):
            yield event


def _while_the_answer_runs(
    make_client: Any, username: str, body: dict[str, Any], act: Any, model: Any = None
) -> Any:
    """Send ``body``; when the model was reached, run ``act(client)``, then let it answer."""
    import threading

    model = model or Gate([], OUT_OF_SCOPE)
    with make_client(chat_model=model) as client:
        login(client, username)
        prepared = act(client, None)
        payload = {**body, **(prepared or {})}
        result: list[Any] = []
        thread = threading.Thread(
            target=lambda: result.append(client.post("/chat", json=payload, headers=HEAD))
        )
        thread.start()
        loop = client.portal.call(asyncio.get_running_loop)  # type: ignore[union-attr]
        asyncio.run_coroutine_threadsafe(model.reached.wait(), loop).result(20)
        act(client, payload)
        loop.call_soon_threadsafe(model.opened.set)
        thread.join(30)
        return result[0]


def test_a_conversation_deleted_while_its_answer_runs_is_not_created_again(
    make_client: Any, owner: Owner
) -> None:
    def act(client: TestClient, payload: dict[str, Any] | None) -> dict[str, Any] | None:
        if payload is None:
            return {"conversation_id": _fill(owner, "city_a", 1, 2)}
        gone = client.delete(f"/chat/conversations/{payload['conversation_id']}", headers=HEAD)
        assert gone.status_code == 204
        return None

    body = {"messages": [{"role": "user", "content": "ما عاصمة اليابان؟"}], "save": True}
    data = done(_while_the_answer_runs(make_client, "city_a", body, act))
    assert data["saved"] is False and "conversation_id" not in data
    for table in CHAT_TABLES:
        assert rows(owner, table) == 0


def _set_role(owner: Owner, username: str, role: str) -> None:
    owner.run(
        ("app.user_roles",),
        "UPDATE app.user_roles SET role_id = $2 WHERE user_id = $1 RETURNING 1",
        user_id(username),
        role_id(role),
    )


def _scope(owner: Owner) -> tuple[str, set[UUID]]:
    """The scope of the one stored answer, and its cities."""
    (answer,) = owner.run(
        CHAT_TABLES, "SELECT scope FROM app.chat_messages WHERE speaker = 'assistant'"
    )
    cities = owner.run(CHAT_TABLES, "SELECT city_id FROM app.chat_message_scope_cities")
    return answer["scope"], {row["city_id"] for row in cities}


SAVE_COUNT: Final = {"messages": [{"role": "user", "content": "كم عقدا لدي؟"}], "save": True}


def test_a_city_taken_away_while_the_answer_runs_is_in_its_scope(
    make_client: Any, owner: Owner
) -> None:
    # The count is computed over RIYADH and JEDDAH; JEDDAH goes before the answer is stored.
    def act(client: TestClient, payload: dict[str, Any] | None) -> None:
        if payload is not None:
            take_city(owner, "city_a", "JEDDAH")

    model = GateAfterTools(COUNT, COUNTED)
    data = done(_while_the_answer_runs(make_client, "city_a", SAVE_COUNT, act, model))
    assert data["saved"] is True
    assert _scope(owner) == ("cities", {city_id("RIYADH"), city_id("JEDDAH")})
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        (hidden,) = answers(client, data["conversation_id"])
        assert hidden["hidden"] is True and "content" not in hidden
        give_city(owner, "city_a", "JEDDAH")
        assert answers(client, data["conversation_id"])[0]["hidden"] is False


def test_a_city_given_while_the_answer_runs_is_in_its_scope(make_client: Any, owner: Owner) -> None:
    def act(client: TestClient, payload: dict[str, Any] | None) -> None:
        if payload is not None:
            give_city(owner, "city_a", "DAMMAM")

    model = GateAfterTools(COUNT, COUNTED)
    data = done(_while_the_answer_runs(make_client, "city_a", SAVE_COUNT, act, model))
    assert data["saved"] is True
    assert _scope(owner) == (
        "cities",
        {city_id("RIYADH"), city_id("JEDDAH"), city_id("DAMMAM")},
    )


@pytest.mark.parametrize(
    ("before", "after"), [("reader_all", "city_reader"), ("city_reader", "reader_all")]
)
def test_read_all_held_at_either_end_of_the_answer_makes_the_scope_all(
    make_client: Any, owner: Owner, before: str, after: str
) -> None:
    def act(client: TestClient, payload: dict[str, Any] | None) -> None:
        _set_role(owner, "reader", before if payload is None else after)

    model = GateAfterTools(COUNT, "العدد معروض في الجدول [1].")
    data = done(_while_the_answer_runs(make_client, "reader", SAVE_COUNT, act, model))
    assert data["saved"] is True
    assert _scope(owner) == ("all", set())
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "reader")
        (answer,) = answers(client, data["conversation_id"])
        assert answer["hidden"] is (after == "city_reader")


def test_a_user_deactivated_while_the_answer_runs_keeps_nothing(
    make_client: Any, owner: Owner
) -> None:
    def act(client: TestClient, payload: dict[str, Any] | None) -> None:
        if payload is not None:
            owner.run(
                ("app.users",),
                "UPDATE app.users SET is_active = false WHERE id = $1 RETURNING 1",
                user_id("city_a"),
            )

    model = GateAfterTools(COUNT, COUNTED)
    data = done(_while_the_answer_runs(make_client, "city_a", SAVE_COUNT, act, model))
    assert data["saved"] is False and "conversation_id" not in data
    for table in CHAT_TABLES:
        assert rows(owner, table) == 0


def test_a_user_deactivated_between_the_check_and_the_storing_keeps_nothing(
    make_client: Any, owner: Owner, app_sql: Sql, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import time

    from lease_rag.api import chat_archive as archive_api

    def deactivate() -> None:
        with app_sql.transaction(user_id("admin"), commit=True):
            answer = app_sql.fetchval(
                "SELECT authz.update_user($1, false, NULL::uuid[])", user_id("city_a")
            )
            assert answer == "ok"

    started = threading.Thread(target=deactivate)
    real = archive_api.load_principal

    async def loaded_then_deactivated(tx: Any) -> Any:
        principal = await real(tx)
        started.start()
        # Time enough to finish, were it not waiting for the turn that is being stored.
        await asyncio.to_thread(time.sleep, 1)
        return principal

    monkeypatch.setattr(archive_api, "load_principal", loaded_then_deactivated)
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        done(ask(client, "كم عقدا لدي؟", save=True))
        started.join(20)
        assert not started.is_alive()
    for table in CHAT_TABLES:
        assert rows(owner, table) == 0


def test_a_limit_reached_while_the_answer_runs_says_saved_false(
    make_client: Any, owner: Owner
) -> None:
    def full(client: TestClient, payload: dict[str, Any] | None) -> dict[str, Any] | None:
        if payload is None:
            return {"conversation_id": _fill(owner, "city_a", 1, 98)}
        owner.run(
            CHAT_TABLES,
            "WITH a AS (INSERT INTO app.chat_messages "
            "  (conversation_id, owner_user_id, position, speaker, content) "
            "  SELECT $1, $2, p, CASE WHEN p = 99 THEN 'user' ELSE 'assistant' END, 'x' "
            "  FROM generate_series(99, 100) AS p RETURNING 1) "
            "UPDATE app.chat_conversations SET message_count = 100 WHERE id = $1 RETURNING 1",
            UUID(payload["conversation_id"]),
            user_id("city_a"),
        )
        return None

    def many(client: TestClient, payload: dict[str, Any] | None) -> dict[str, Any] | None:
        if payload is None:
            _fill(owner, "city_a", 199)
        else:
            _fill(owner, "city_a", 1)
        return None

    body = {"messages": [{"role": "user", "content": "ما عاصمة اليابان؟"}], "save": True}
    for act, total in ((full, 100), (many, 200)):
        owner.reset()
        response = _while_the_answer_runs(make_client, "city_a", body, act)
        data = done(response)
        assert data["saved"] is False and "conversation_id" not in data
        table = "app.chat_messages" if total == 100 else "app.chat_conversations"
        assert rows(owner, table) == total


def test_two_turns_of_one_conversation_take_adjacent_pairs_in_completion_order(
    owner: Owner, make_client: Any
) -> None:
    # Stored through the module, as the endpoint does after each answer: the turn asked
    # second is completed first.
    async def scenario(database: Any) -> list[tuple[int, str, str]]:
        owner_id = user_id("city_a")

        def turn(text: str) -> store.Turn:
            return store.Turn(f"q {text}", f"a {text}", None, (), computed=False)

        held = store.Held(False, frozenset())

        async with database.user_transaction(owner_id) as tx:
            first = await store.store_turn(tx, None, turn("0"), held)

        async def one(text: str, delay: float) -> None:
            await asyncio.sleep(delay)
            async with database.user_transaction(owner_id) as tx:
                await store.store_turn(tx, first, turn(text), held)

        await asyncio.gather(one("asked first", 0.2), one("asked second", 0.0), one("third", 0.1))
        async with database.user_transaction(owner_id) as tx:
            found = await tx.fetch(
                "SELECT position, speaker, content FROM app.chat_messages "
                "WHERE conversation_id = $1 ORDER BY position",
                first,
            )
        return [(r["position"], r["speaker"], r["content"]) for r in found]

    with make_client() as client:
        database = client.app.state.database
        found = client.portal.call(scenario, database)  # type: ignore[union-attr]
    assert [content for _, _, content in found] == [
        "q 0", "a 0",
        "q asked second", "a asked second",
        "q third", "a third",
        "q asked first", "a asked first",
    ]  # fmt: skip
    assert [position for position, _, _ in found] == list(range(1, 9))
    assert [speaker for _, speaker, _ in found] == ["user", "assistant"] * 4


# ------------------------------------------------------------------ deleting
def test_delete_one_and_delete_all_are_audited_without_text(make_client: Any, owner: Owner) -> None:
    with make_client(chat_model=Answers(COUNT, COUNTED)) as client:
        login(client, "city_a")
        ids = [saved(client, f"كم عقدا لدي؟ {n}") for n in range(3)]
        client.cookies.clear()
        login(client, "city_b")
        other = saved(client, "كم عقدا لدي؟")
        client.cookies.clear()
        login(client, "city_a")
        marker = owner.audit_marker()
        assert client.delete(f"/chat/conversations/{ids[0]}", headers=HEAD).status_code == 204
        assert client.get(f"/chat/conversations/{ids[0]}").status_code == 404
        assert client.delete(f"/chat/conversations/{ids[0]}", headers=HEAD).status_code == 404
        assert client.delete("/chat/conversations", headers=HEAD).json() == {"deleted": 2}
        assert client.get("/chat/conversations").json()["total"] == 0
    audit = [r for r in owner.audit_since(marker) if r["action"].startswith("chat.")]
    assert [(r["action"], r["target_id"], r["detail"]) for r in audit] == [
        ("chat.conversation_delete", ids[0], {"messages": 2}),
        ("chat.conversation_delete_all", str(user_id("city_a")), {"conversations": 2}),
    ]
    assert "عقدا" not in repr(audit)
    # The other user's conversation is untouched, with its messages.
    left = owner.run(CHAT_TABLES, "SELECT conversation_id FROM app.chat_messages")
    assert {str(r["conversation_id"]) for r in left} == {other}


def test_nothing_of_a_conversation_reaches_the_logs_or_the_audit(
    make_client: Any, owner: Owner, caplog: Any, capsys: Any
) -> None:
    model = Answers([("list_contracts", {"limit": 50, **EVERY})], "العقود معروضة zzanswer [1].")
    with caplog.at_level(logging.DEBUG), make_client(chat_model=model) as client:
        login(client, "city_a")
        marker = owner.audit_marker()
        first = saved(client, "اعرض عقودي zzquestion")
        saved(client, "شكرا", first)
        conversation(client, first)
        client.get("/chat/conversations")
        client.delete(f"/chat/conversations/{first}", headers=HEAD)
    everything = repr(owner.audit_since(marker)) + caplog.text + "".join(capsys.readouterr())
    for text in ("zzquestion", "zzanswer", "اعرض عقودي", GREETING, THANKS):
        assert text not in everything
