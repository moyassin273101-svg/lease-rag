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
from dbsupport import ORIGIN, Owner, contract_id, login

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
    # One results event each: a tool error (no event) must not pass as "nothing".
    (listed,) = results(ask(make_client, "nocity", [("list_contracts", {**ALL, "limit": 50})]))
    assert listed["rows"] == []
    (counted,) = results(ask(make_client, "nocity", [("count_contracts", ALL)]))
    assert counted["summary"]["count"] == 0


def test_the_filters_name_every_city_for_read_all_and_only_own_cities_otherwise(
    make_client: Any,
) -> None:
    every = {"filters": {"status": "any", "city": "الدمام"}, "limit": 50}
    (admin,) = results(ask(make_client, "admin", [("list_contracts", every)]))
    assert admin["filters"]["cities"] == ["الدمام"]
    assert admin["rows"]
    (reader,) = results(ask(make_client, "city_a", [("list_contracts", every)]))
    assert reader["filters"]["cities"] == []  # never another city's name
    assert reader["rows"] == []


def test_dates_come_from_the_extracted_fields_when_the_contract_row_has_none(
    make_client: Any, owner: Owner
) -> None:
    """An ingested contract has no dates on its row, only extracted fields (F-136): the list,
    the status and the chat date filters read those."""
    number = "SYN-0005"  # expired by its own row; active by the extracted end date
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET effective_from = NULL, effective_to = NULL "
        "WHERE id = $1 RETURNING 1",
        contract_id(number),
    )
    for name, value in (
        ("start_date_gregorian", "2031-02-01"),
        ("end_date_gregorian", "2032-01-31"),
        ("annual_rent", "not a date"),
    ):
        owner.run(
            ("app.contract_fields",),
            "INSERT INTO app.contract_fields (contract_id, city_id, archived, document_id, "
            "extraction_run_id, field_name, value_text, page_number, char_start, char_end, "
            "confidence, source) "
            "SELECT f.contract_id, f.city_id, f.archived, f.document_id, f.extraction_run_id, "
            "$2, $3, 1, 0, 1, 0.900, f.source FROM app.contract_fields f "
            "WHERE f.contract_id = $1 AND f.field_name = 'contract_number' RETURNING 1",
            contract_id(number),
            name,
            value,
        )
    # A field of an earlier extraction run (kept by a reprocessing) never wins, whatever its
    # confidence: only the document's current run counts.
    owner.run(
        ("app.extraction_runs", "app.contract_fields"),
        "WITH old AS (INSERT INTO app.extraction_runs (contract_id, city_id, archived, job_id, "
        " document_id, stage, status, started_at, finished_at) "
        " SELECT r.contract_id, r.city_id, r.archived, r.job_id, r.document_id, r.stage, "
        " r.status, r.started_at, r.finished_at FROM app.extraction_runs r "
        " JOIN app.contract_documents d ON d.current_run_id = r.id "
        " WHERE r.contract_id = $1 RETURNING id) "
        "INSERT INTO app.contract_fields (contract_id, city_id, archived, document_id, "
        "extraction_run_id, field_name, value_text, page_number, char_start, char_end, "
        "confidence, source) "
        "SELECT f.contract_id, f.city_id, f.archived, f.document_id, old.id, "
        "'start_date_gregorian', '2030-05-05', 1, 0, 1, 0.990, f.source "
        "FROM app.contract_fields f, old "
        "WHERE f.contract_id = $1 AND f.field_name = 'contract_number' RETURNING 1",
        contract_id(number),
    )
    with make_client() as client:
        login(client, "city_a")
        body = client.get("/contracts", params={"limit": 100}).json()
        items = body["items"] if isinstance(body, dict) else body
        (item,) = [i for i in items if i["contract_number"] == number]
        assert (item["effective_from"], item["effective_to"]) == ("2031-02-01", "2032-01-31")
        assert item["status"] == "not_started"  # it starts in 2031
        # Extracted and not verified by a person: marked (F-139).
        assert item["unconfirmed"] == ["effective_from", "effective_to"]
    window = {"filters": {"status": "any", "start_from": "2031-01-01", "start_to": "2031-12-31"}}
    (listed,) = results(ask(make_client, "city_a", [("list_contracts", window)]))
    assert numbers(listed) == {number}
    assert listed["rows"][0]["start_date"] == "2031-02-01"
    assert listed["rows"][0]["end_date"] == "2032-01-31"


# ------------------------------------------------------------------ search_passages: city filter
FIRE: Final = "تأمين المبنى ضد الحريق"  # SYN-0006, DAMMAM (city_b)


def search(make_client: Any, user: str, query: str, city: str) -> tuple[str, list[Any]]:
    seen = ask(make_client, user, [("search_passages", {"query": query, "city": city})])
    (output,) = LAST["model"].outputs
    return output, results(seen)


@pytest.mark.parametrize("name", ["الدمام", "دمام", "Dammam"])
def test_search_with_a_city_reads_only_that_city_for_read_all(make_client: Any, name: str) -> None:
    output, (event,) = search(make_client, "admin", "synthetic chunk", name)
    found = set(re.findall(r"SYN-\d{4}", output))
    assert found
    assert found <= {"SYN-0006", "SYN-0007"}
    assert event == {
        "tool": "search_passages",
        "rows": [],
        "filters": {"status": "active", "cities": ["الدمام"]},
    }


def test_search_with_another_city_excludes_the_match_for_read_all(make_client: Any) -> None:
    output, (event,) = search(make_client, "admin", FIRE, "الرياض")
    assert "SYN-0006" not in output
    assert event["filters"]["cities"] == ["الرياض"]


def test_a_city_reader_naming_another_city_gets_nothing_and_no_name(make_client: Any) -> None:
    unknown, (unknown_event,) = search(make_client, "city_a", FIRE, "مدينة غير موجودة")
    other, (event,) = search(make_client, "city_a", FIRE, "الدمام")
    # A real city outside the caller's reach answers exactly as a city that does not exist.
    assert (other, event) == (unknown, unknown_event)
    assert event["filters"]["cities"] == []
    assert "SYN-" not in other
    assert "الدمام" not in other


def test_search_with_the_readers_own_city_stays_inside_it(make_client: Any) -> None:
    output, (event,) = search(make_client, "city_a", "synthetic chunk", "الرياض")
    found = set(re.findall(r"SYN-\d{4}", output))
    assert found
    assert found < CITY_A  # JEDDAH's contracts are readable but were not asked for
    assert event["filters"]["cities"] == ["الرياض"]


def test_search_without_a_city_sends_no_results_event(make_client: Any) -> None:
    assert results(ask(make_client, "city_a", [("search_passages", {"query": FIRE})])) == []
