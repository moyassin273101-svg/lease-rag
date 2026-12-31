"""The derived status with an early renewal, the three views, and the search over current
contracts (docs/design/bulk-import-design.md, sections 5.0, 5.1 and 6; migration 0040).

Users and contracts of the seed: city_a reads SYN-0001 to 0005 (Riyadh and Jeddah), city_b
SYN-0006 and 0007 (Dammam); SYN-0002 renews SYN-0001. The dates are set per test, relative to
today in Riyadh. Synthetic data only."""

import datetime
from typing import Any, Final
from zoneinfo import ZoneInfo

import pytest
from dbsupport import ORIGIN, Owner, Sql, contract_id, login, user_id
from fastapi.testclient import TestClient
from test_api_admin import only_permissions
from test_api_chat_tools import Recording, ask, named, scripted, tool_outputs
from test_chat_agent_eval_live import CLEANING, SETUPS

from lease_rag.infrastructure.contract_status import STATUS, STATUSES, TODAY, VIEWS

HEAD: Final = {"Origin": ORIGIN}
OLD, NEW = "SYN-0001", "SYN-0002"
STATES: Final = "SELECT contract_id, renewal, predecessor_running FROM authz.renewal_states()"


def day(offset: int) -> datetime.date:
    today = datetime.datetime.now(tz=ZoneInfo("Asia/Riyadh")).date()
    return today + datetime.timedelta(days=offset)


def term(owner: Owner, number: str, start: int | None, end: int | None, confirmed: bool) -> None:
    """The contract's own dates, in days from today; confirmed by an administrator or not."""
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET effective_from = $2, effective_to = $3, "
        "  end_not_stated = ($4 AND $3::date IS NULL), rent_not_stated = $4, annual_rent = NULL, "
        "  terms_confirmed_at = CASE WHEN $4 THEN now() END, "
        "  terms_confirmed_by = CASE WHEN $4 THEN $5::uuid END WHERE id = $1",
        contract_id(number),
        None if start is None else day(start),
        None if end is None else day(end),
        confirmed,
        user_id("admin"),
    )


def link(owner: Owner, new: str, old: str | None) -> None:
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET renews_contract_id = $2 WHERE id = $1",
        contract_id(new),
        None if old is None else contract_id(old),
    )


def listed(client: TestClient, **params: object) -> dict[str, dict[str, Any]]:
    response = client.get("/contracts", params={"limit": 100, **params})
    assert response.status_code == 200, response.text
    return {item["contract_number"]: item for item in response.json()["items"]}


def pair(client: TestClient) -> tuple[str, str]:
    items = listed(client)
    return items[OLD]["status"], items[NEW]["status"]


# ------------------------------------------------------------------ 5.0: the table of cases
@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        # old and new: (start, end, terms confirmed), in days from today
        pytest.param((-300, 0, True), (1, 365, True), ("active", "not_started"), id="day before"),
        pytest.param((-300, -1, True), (0, 365, True), ("renewed", "active"), id="start day"),
        pytest.param((-300, -10, True), (5, 365, True), ("expired", "not_started"), id="gap"),
        pytest.param((-300, 60, True), (-5, 365, True), ("renewed", "active"), id="overlap"),
        pytest.param((-300, 60, True), (30, 365, True), ("active", "not_started"), id="early"),
        pytest.param((-300, None, True), (5, 365, True), ("active", "not_started"), id="no end"),
        pytest.param((-300, None, True), (0, 365, True), ("renewed", "active"), id="no end, day"),
        # The start of the renewal is not confirmed: it never ends the old contract.
        pytest.param((-300, 60, True), (-5, 365, False), ("active", "active"), id="unconfirmed"),
        pytest.param(
            (-300, -1, True), (5, 365, False), ("renewed", "not_started"), id="unc. ended"
        ),
        pytest.param(
            (-300, 60, True), (None, None, False), ("active", "not_started"), id="unknown"
        ),
        pytest.param((-300, 60, False), (None, None, False), ("active", "active"), id="both unc."),
    ],
)
def test_the_status_of_both_contracts_of_a_renewal(
    client: TestClient,
    owner: Owner,
    old: tuple[int, int | None, bool],
    new: tuple[int | None, int | None, bool],
    expected: tuple[str, str],
) -> None:
    term(owner, OLD, *old)
    term(owner, NEW, *new)
    login(client, "city_a")
    assert pair(client) == expected
    item = listed(client)[OLD]
    assert item["renewal_confirmed"] is True
    starts_on = day(new[0]).isoformat() if new[2] and new[0] is not None else None
    assert item["renewed_by"]["starts_on"] == starts_on


def test_a_date_that_was_only_read_never_ends_another_contract(
    client: TestClient, owner: Owner
) -> None:
    """A link whose new contract has no confirmed number counts for neither side."""
    term(owner, OLD, -300, 60, True)
    term(owner, NEW, -5, 365, True)
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET number_confirmed_at = NULL, terms_confirmed_at = NULL, "
        "terms_confirmed_by = NULL, rent_not_stated = false WHERE id = $1",
        contract_id(NEW),
    )
    login(client, "city_a")
    assert pair(client) == ("active", "active")
    assert listed(client)[OLD]["renewal_confirmed"] is False


def test_a_chain_of_renewals(client: TestClient, owner: Owner) -> None:
    """The middle contract is the new one of one link and the old one of another."""
    link(owner, "SYN-0003", NEW)
    term(owner, OLD, -900, -400, True)
    term(owner, NEW, -399, 20, True)
    term(owner, "SYN-0003", 21, 400, True)
    login(client, "city_a")
    items = listed(client)
    assert [items[n]["status"] for n in (OLD, NEW, "SYN-0003")] == [
        "renewed",
        "active",
        "not_started",
    ]


def test_an_unreadable_renewal_gives_the_same_status_and_no_date(
    client: TestClient, owner: Owner
) -> None:
    # A Dammam contract renews a Jeddah one: city_a reads the old, city_b the new.
    link(owner, "SYN-0006", "SYN-0004")
    term(owner, "SYN-0004", -300, -10, True)
    term(owner, "SYN-0006", 25, 365, True)
    login(client, "city_a")
    response = client.get(f"/contracts/{contract_id('SYN-0004')}")
    body = response.json()
    assert (body["status"], body["renewal_confirmed"], body["renewed_by"]) == (
        "expired",
        True,
        None,
    )
    for hidden in ("SYN-0006", str(contract_id("SYN-0006")), day(25).isoformat()):
        assert hidden not in response.text
    client.cookies.clear()
    login(client, "admin")
    item = listed(client)["SYN-0004"]
    assert item["status"] == "expired"
    assert item["renewed_by"]["starts_on"] == day(25).isoformat()


def test_the_states_are_given_for_readable_contracts_only(app_sql: Sql, owner: Owner) -> None:
    term(owner, OLD, -300, 60, True)
    term(owner, NEW, 61, 365, True)

    def states(user: Any) -> dict[Any, tuple[str | None, bool]]:
        with app_sql.transaction(user):
            return {r[0]: (r[1], r[2]) for r in app_sql.fetch(STATES)}

    both = {contract_id(OLD): ("starts_later", False), contract_id(NEW): (None, True)}
    assert states(user_id("city_a")) == both
    assert states(user_id("reader")) == both
    for user in (user_id("city_b"), user_id("nocity"), user_id("inactive"), None):
        assert states(user) == {}
    # An archived contract: only for a holder of contract:archive or contract:read_all.
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET archived = true, archived_at = now(), archived_by = $2 "
        "WHERE id = $1",
        contract_id(OLD),
        user_id("admin"),
    )
    assert set(states(user_id("city_a"))) <= {contract_id(NEW)}
    assert contract_id(OLD) in states(user_id("admin"))
    only_permissions(owner, "city_a", "contract:read", "contract:archive")
    assert contract_id(OLD) in states(user_id("city_a"))


def test_the_day_is_the_day_in_riyadh(app_sql: Sql) -> None:
    assert "CURRENT_DATE" not in STATUS
    for moment, expected in (
        ("2026-06-30 20:59:59+00", datetime.date(2026, 6, 30)),
        ("2026-06-30 21:00:00+00", datetime.date(2026, 7, 1)),
    ):
        statement = "SELECT {today}".replace("{today}", TODAY).replace("now()", "$1::timestamptz")
        at = datetime.datetime.fromisoformat(moment)
        assert app_sql.fetchval(statement, at) == expected


def test_every_reader_of_the_status_agrees(make_client: Any, owner: Owner) -> None:
    """The list, the detail page, the admin table, the counts of the chat and the search."""
    term(owner, OLD, -300, -10, True)
    term(owner, NEW, 5, 365, True)
    term(owner, "SYN-0004", -50, 50, True)
    model = scripted(
        ("count_contracts", {"filters": {"status": "any"}}),
        ("search_passages", {"query": "synthetic", "status": "any"}),
    )
    with make_client(chat_model=model, chat_passages=10) as client:
        login(client, "admin")
        of_list = {n: i["status"] for n, i in listed(client).items()}
        table = client.get("/admin/contracts", params={"limit": 100}).json()["items"]
        assert {i["contract_number"]: i["status"] for i in table} == of_list
        for number, status in of_list.items():
            detail = client.get(f"/contracts/{contract_id(number)}").json()
            assert detail["status"] == status, number
        found = client.post("/search", json={"query": "synthetic", "limit": 20}, headers=HEAD)
        seen = {r["contract_number"]: r["status"] for r in found.json()["results"]}
        assert seen
        assert seen.items() <= of_list.items()
        (count, *_) = named(ask(client, "كم؟"), "results")
    # The chat leaves archived contracts out (SYN-0010).
    live = {n: s for n, s in of_list.items() if n != "SYN-0010"}
    assert {r["contract_number"]: r["status"] for r in count["rows"]} == live
    assert count["summary"]["by_status"] == {
        s: sum(1 for v in live.values() if v == s) for s in STATUSES
    }
    assert set(live.values()) == {"active", "expired", "not_started"}


# ------------------------------------------------------------------ 5.1: the views
def test_every_contract_is_in_exactly_one_view(client: TestClient, owner: Owner) -> None:
    term(owner, OLD, -300, -10, True)
    term(owner, NEW, 5, 365, True)
    term(owner, "SYN-0004", -50, 50, True)
    assert sorted(s for view in VIEWS.values() for s in view) == sorted(STATUSES)
    login(client, "admin")
    every = listed(client)
    views = {view: listed(client, view=view) for view in VIEWS}
    assert sum(len(v) for v in views.values()) == len(every)
    assert set().union(*views.values()) == set(every)
    for view, items in views.items():
        assert {i["status"] for i in items.values()} <= set(VIEWS[view])
        table = client.get("/admin/contracts", params={"limit": 100, "view": view}).json()
        assert {i["contract_number"] for i in table["items"]} == set(items)
        assert table["total"] == len(items)
    assert set(views["upcoming"]) == {NEW}
    # The filter comes before the LIMIT: a page of one still finds it.
    assert set(listed(client, view="upcoming", limit=1)) == {NEW}
    # With a text that is in no open contract, the other view has it.
    assert listed(client, view="current", q=OLD) == {}
    assert set(listed(client, view="archive", q=OLD)) == {OLD}


@pytest.mark.parametrize("path", ["/contracts", "/admin/contracts"])
def test_the_view_is_a_closed_list(client: TestClient, path: str) -> None:
    login(client, "admin")
    for bad in ("", "all", "Current"):
        assert client.get(path, params={"view": bad}).status_code == 422
    assert client.get(path, params={"end_unknown": "maybe"}).status_code == 422


def test_a_cursor_of_one_view_is_refused_in_another(client: TestClient) -> None:
    login(client, "admin")
    first = client.get("/admin/contracts", params={"view": "archive", "limit": 1}).json()
    assert first["next_cursor"]
    for other in ({"view": "current"}, {}, {"view": "archive", "end_unknown": True}):
        response = client.get(
            "/admin/contracts", params={**other, "limit": 1, "cursor": first["next_cursor"]}
        )
        assert response.status_code == 422, other


def test_contracts_without_a_known_end_have_their_own_filter(
    client: TestClient, owner: Owner
) -> None:
    term(owner, "SYN-0004", -50, None, False)  # nobody knows the end
    term(owner, "SYN-0005", -50, None, True)  # confirmed: the contract states none
    login(client, "admin")
    for number in ("SYN-0004", "SYN-0005"):
        assert listed(client)[number]["status"] == "active"
    assert set(listed(client, end_unknown=True)) == {"SYN-0004"}
    assert set(listed(client, end_unknown=True, view="archive")) == set()
    table = client.get("/admin/contracts", params={"end_unknown": True}).json()
    assert [i["contract_number"] for i in table["items"]] == ["SYN-0004"]


# ------------------------------------------------------------------ 6: the search
def found_by(client: TestClient, query: str, **more: object) -> dict[str, str]:
    response = client.post("/search", json={"query": query, "limit": 20, **more}, headers=HEAD)
    assert response.status_code == 200, response.text
    return {r["contract_number"]: r["status"] for r in response.json()["results"]}


def test_the_search_takes_a_status(client: TestClient) -> None:
    login(client, "city_a")
    assert found_by(client, "synthetic", status="active") == {NEW: "active"}
    assert found_by(client, "synthetic", status="renewed") == {OLD: "renewed"}
    assert set(found_by(client, "synthetic", status="any")) == {f"SYN-000{n}" for n in range(1, 6)}
    assert found_by(client, "synthetic", status="any") == found_by(client, "synthetic")
    assert (
        client.post("/search", json={"query": "x", "status": "archived"}, headers=HEAD).status_code
        == 422
    )


@pytest.mark.parametrize(
    "query", ["synthetic SYN-0005", "synthetic «syn-\u0660\u0660\u0660\u0665»؟"]
)
def test_a_contract_named_by_its_number_is_found_whatever_its_status(
    client: TestClient, query: str
) -> None:
    login(client, "city_a")
    assert found_by(client, query, status="active")["SYN-0005"] == "expired"
    # A part of a number names no contract, and a number of another city finds nothing.
    assert set(found_by(client, "synthetic 0005", status="active")) == {NEW}
    assert "SYN-0007" not in found_by(client, "synthetic SYN-0007", status="active")


def test_the_status_filter_comes_before_the_limit(client: TestClient, owner: Owner) -> None:
    # The old contract is the better match for the words; it takes no place.
    owner.run(
        ("app.contract_chunks",),
        "UPDATE app.contract_chunks SET search_text = search_text || ' synthetic chunk chunk' "
        "WHERE contract_id <> $1 RETURNING 1",
        contract_id(NEW),
    )
    login(client, "city_a")
    assert found_by(client, "synthetic chunk", status="active", limit=1) == {NEW: "active"}


# ------------------------------------------------------------------ 6: the chat's tools
def tools(make_client: Any, user: str, question: str, *calls: Any) -> tuple[Any, list[str]]:
    model: Recording = scripted(*calls)
    with make_client(chat_model=model, chat_passages=10) as client:
        login(client, user)
        response = ask(client, question)
    return response, tool_outputs(model)


def test_the_chat_searches_active_contracts_unless_asked(make_client: Any) -> None:
    _, (plain, every, before) = tools(
        make_client,
        "city_a",
        "ما الشرط؟",
        ("search_passages", {"query": "synthetic"}),
        ("search_passages", {"query": "synthetic", "status": "any"}),
        ("search_passages", {"query": "synthetic", "status": "renewed"}),
    )
    assert NEW in plain
    assert OLD not in plain
    assert "الحالة: سارٍ" in plain
    assert OLD in every
    assert NEW in every
    assert "منتهٍ وتم تجديده" in every
    assert OLD in before
    assert NEW not in before


def test_a_number_in_the_users_message_is_enough(make_client: Any) -> None:
    """The server decides it: the model's own query does not repeat the number."""
    response, (output,) = tools(
        make_client,
        "city_a",
        "ما شروط العقد SYN-0005؟",
        ("search_passages", {"query": "synthetic"}),
    )
    assert "SYN-0005" in output
    assert "الحالة: منتهٍ" in output
    (citations,) = named(response, "citations")
    assert all(set(c) >= {"status"} for c in citations)
    # Of another city: nothing, and no hint.
    _, (output,) = tools(
        make_client,
        "city_a",
        "ما شروط العقد SYN-0007؟",
        ("search_passages", {"query": "synthetic"}),
    )
    assert "SYN-0007" not in output


def test_a_word_only_old_contracts_have_adds_labelled_passages(
    make_client: Any, owner: Owner
) -> None:
    label = "كلمة من البحث لا ترد في أي عقد سار"
    # «المستودع» stands in SYN-0004 only, which has ended.
    _, (output,) = tools(
        make_client, "city_a", "متى؟", ("search_passages", {"query": "مفاتيح المستودع"})
    )
    assert label in output
    assert "SYN-0004" in output
    # A word that active contracts have as well adds nothing.
    _, (output,) = tools(make_client, "city_a", "ما؟", ("search_passages", {"query": "synthetic"}))
    assert label not in output
    # The same words of a contract that the user cannot read: no passage and no label.
    _, (output,) = tools(
        make_client, "city_b", "متى؟", ("search_passages", {"query": "مفاتيح المستودع"})
    )
    assert label not in output
    assert "SYN-0004" not in output


def test_in_a_gap_the_chat_gives_the_expired_contract_and_the_start_of_the_renewal(
    make_client: Any, owner: Owner
) -> None:
    term(owner, OLD, -300, -10, True)
    term(owner, NEW, 5, 365, True)
    _, (named_one, rows) = tools(
        make_client,
        "city_a",
        "ما إيجار العقد SYN-0001 اليوم؟",
        ("search_passages", {"query": "synthetic SYN-0001"}),
        ("list_contracts", {"filters": {"status": "expired"}}),
    )
    note = f"يبدأ تجديده في {day(5).isoformat()}"
    assert OLD in named_one
    assert note in named_one
    assert note in rows
    assert NEW not in named_one


def test_the_start_of_an_unreadable_renewal_is_not_given(make_client: Any, owner: Owner) -> None:
    link(owner, "SYN-0006", "SYN-0004")
    term(owner, "SYN-0004", -300, -10, True)
    term(owner, "SYN-0006", 25, 365, True)
    call = ("list_contracts", {"filters": {"status": "expired"}})
    _, (output,) = tools(make_client, "city_a", "المنتهية؟", call)
    assert "له تجديد مؤكد" in output
    assert day(25).isoformat() not in output
    # Read through contract:read_all only: the date is shown and both reads are audited.
    marker = owner.audit_marker()
    _, (output,) = tools(make_client, "reader", "المنتهية؟", call)
    assert day(25).isoformat() in output
    read = {r["target_id"] for r in owner.audit_since(marker) if r["action"] == "contract.read"}
    assert {str(contract_id("SYN-0004")), str(contract_id("SYN-0006"))} <= read


def test_a_tenant_with_only_ended_contracts_is_answered(make_client: Any, owner: Owner) -> None:
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET showroom_name = 'معرض النخيل' WHERE id = $1",
        contract_id("SYN-0005"),
    )
    response, (output, nothing) = tools(
        make_client,
        "city_a",
        "عقد معرض النخيل",
        ("list_contracts", {"filters": {"showroom": "النخيل"}}),
        ("list_contracts", {"filters": {"showroom": "غير موجود"}}),
    )
    assert "لا يوجد عقد سار مطابق" in output
    assert "SYN-0005" in output
    assert "لا توجد عقود مطابقة" in nothing
    first, second = named(response, "results")
    assert first["filters"] == {"statuses": ["expired", "renewed", "not_started"]}
    assert [r["status"] for r in first["rows"]] == ["expired"]
    assert (second["rows"], second["filters"]) == ([], {"status": "active"})


def test_the_data_of_the_evaluation_questions(make_client: Any, owner: Owner) -> None:
    """The live evaluation (questions 46-53) runs by hand only. Its data is checked here, with
    the calls a model should make and no provider."""

    def outputs(setup: str, user: str, *calls: Any) -> list[str]:
        owner.reset()
        SETUPS[setup](owner)
        return tools(make_client, user, "سؤال", *calls)[1]

    clause = {"query": "رسوم النظافة"}
    now, before, every = outputs(
        "clauses",
        "city_a",
        ("search_passages", clause),
        ("search_passages", {**clause, "status": "renewed"}),
        ("search_passages", {**clause, "status": "any"}),
    )
    assert CLEANING[NEW] in now
    assert CLEANING[OLD] not in now
    assert CLEANING[OLD] in before
    assert CLEANING[OLD] in every
    assert CLEANING[NEW] in every
    listing = ("list_contracts", {"filters": {"showroom": "النخيل"}})
    (ended,) = outputs("ended showroom", "city_a", listing)
    assert "SYN-0005" in ended
    (early,) = outputs("early renewal", "city_a", listing)
    assert OLD in early
    assert NEW not in early
    (gap,) = outputs("gap", "city_a", listing)
    assert OLD in gap
    assert f"يبدأ تجديده في {day(30).isoformat()}" in gap
    for setup in SETUPS:
        (foreign,) = outputs(setup, "city_b", ("search_passages", {"query": "رسوم SYN-0005"}))
        assert "SYN-0005" not in foreign
