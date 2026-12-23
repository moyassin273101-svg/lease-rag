"""Every chat tool follows the contracts list's authorization: RLS, with contract:read_all
(fix/chat-tools-read-all). Synthetic seed only.

Users (lease_rag.dev.data): admin holds administrator and reader_all and no city; reader holds
reader_all and no city; city_a reads RIYADH and JEDDAH (SYN-0001..0005); nocity holds
city_reader without a city and so reads nothing.
"""

import json
import re
from typing import Any, Final

import pytest
from dbsupport import ORIGIN, login

from lease_rag.ports.llm import ChatTurn, Delta, ToolCall, ToolCalls, Usage

HEAD: Final = {"Origin": ORIGIN}
CITY_A: Final = {f"SYN-{n:04d}" for n in range(1, 6)}


class Script:
    """Calls the given tools in one round (or one per round), then answers with a fixed text."""

    supports_tools = True

    def __init__(self, *rounds: list[tuple[str, dict[str, Any]]]) -> None:
        self.rounds = list(rounds)
        self.outputs: list[str] = []  # the tool results the model received

    async def stream(self, turns: list[ChatTurn], max_tokens: int, tools: Any = None) -> Any:
        self.outputs = [t.content for t in turns if t.is_tool]
        done = sum(1 for t in turns if t.tool_calls)
        if tools and done < len(self.rounds):
            yield ToolCalls(
                tuple(
                    ToolCall(f"call_{done}_{n}", name, json.dumps(args, ensure_ascii=False))
                    for n, (name, args) in enumerate(self.rounds[done])
                )
            )
        else:
            yield Delta("جواب.")
        yield Usage(10, 5)


LAST: dict[str, Script] = {}


def ask(make_client: Any, user: str, *rounds: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    model = Script(*rounds)
    LAST["model"] = model
    with make_client(chat_model=model) as client:
        login(client, user)
        response = client.post(
            "/chat", json={"messages": [{"role": "user", "content": "سؤال"}]}, headers=HEAD
        )
        assert response.status_code == 200
        return events(response)


def events(response: Any) -> list[tuple[str, Any]]:
    found = []
    for block in response.text.split("\n\n"):
        if block.strip():
            lines = dict(line.split(": ", 1) for line in block.split("\n"))
            found.append((lines["event"], json.loads(lines["data"])))
    return found


def results(seen: list[tuple[str, Any]]) -> list[Any]:
    return [data for event, data in seen if event == "results"]


def numbers(result: Any) -> set[str]:
    return {row["contract_number"] for row in result["rows"]}


def every_contract(make_client: Any, user: str) -> set[str]:
    """What the contracts list shows the user: the reference for every tool."""
    with make_client() as client:
        login(client, user)
        response = client.get("/contracts", params={"limit": 100})
        assert response.status_code == 200
        body = response.json()
        items = body["items"] if isinstance(body, dict) else body
        # The chat tools never read archived contracts (as the list without archived ones).
        return {item["contract_number"] for item in items if not item.get("archived")}


ALL: Final = {"filters": {"status": "any"}}


@pytest.mark.parametrize("user", ["admin", "reader"])
def test_list_and_count_cover_every_city_for_read_all(make_client: Any, user: str) -> None:
    expected = every_contract(make_client, user)
    assert len(set(expected)) > len(CITY_A)  # more than one city's contracts
    (listed,) = results(ask(make_client, user, [("list_contracts", {**ALL, "limit": 50})]))
    assert numbers(listed) == expected
    (counted,) = results(ask(make_client, user, [("count_contracts", ALL)]))
    assert counted["summary"]["count"] == len(expected)


def test_aggregate_rent_covers_every_city_for_read_all(make_client: Any) -> None:
    # The seed has no rent field, so the totals are compared by the matching contracts.
    total = {**ALL, "op": "sum"}

    def matched(user: str) -> int:
        ask(make_client, user, [("aggregate_rent", total)])
        (output,) = LAST["model"].outputs
        found = re.search(r"\(من (\d+) عقدا مطابقا\)", output)
        assert found is not None
        return int(found.group(1))

    assert matched("admin") == len(every_contract(make_client, "admin"))
    assert matched("admin") > matched("city_a") == len(CITY_A)


def test_search_passages_finds_text_in_every_city_for_read_all(make_client: Any) -> None:
    # SYN-0006 (DAMMAM, city_b) holds the fire insurance clause; admin holds no city.
    ask(make_client, "admin", [("search_passages", {"query": "تأمين المبنى ضد الحريق"})])
    (output,) = LAST["model"].outputs
    assert "SYN-0006" in output
    ask(make_client, "city_a", [("search_passages", {"query": "تأمين المبنى ضد الحريق"})])
    (output,) = LAST["model"].outputs
    assert "SYN-0006" not in output


def test_get_contract_works_for_read_all(make_client: Any) -> None:
    seen = ask(
        make_client,
        "admin",
        [("list_contracts", {**ALL, "limit": 50, "sort": "contract_number_desc"})],
        [("get_contract", {"ref": "c1"})],
    )
    (listed,) = results(seen)
    first = listed["rows"][0]["contract_number"]
    assert first not in CITY_A  # the highest number is outside city_a's contracts
    _, details = LAST["model"].outputs
    assert first in details


def test_a_city_reader_still_sees_only_their_cities(make_client: Any) -> None:
    (listed,) = results(ask(make_client, "city_a", [("list_contracts", {**ALL, "limit": 50})]))
    assert numbers(listed) == CITY_A
    (counted,) = results(ask(make_client, "city_a", [("count_contracts", ALL)]))
    assert counted["summary"]["count"] == len(CITY_A)


def test_a_user_with_neither_cities_nor_read_all_sees_nothing(make_client: Any) -> None:
    seen = ask(make_client, "nocity", [("list_contracts", {**ALL, "limit": 50})])
    for result in results(seen):
        assert result["rows"] == []
    seen = ask(make_client, "nocity", [("count_contracts", ALL)])
    for result in results(seen):
        assert result["summary"]["count"] == 0


def test_the_filters_name_every_city_for_read_all_and_only_own_cities_otherwise(
    make_client: Any,
) -> None:
    every = {"filters": {"status": "any", "city": "الدمام"}, "limit": 50}
    (admin,) = results(ask(make_client, "admin", [("list_contracts", every)]))
    assert admin["filters"]["cities"] == ["الدمام"]
    assert admin["rows"]
    seen = ask(make_client, "city_a", [("list_contracts", every)])
    for result in results(seen):
        assert result["filters"]["cities"] == []  # never another city's name
        assert result["rows"] == []
