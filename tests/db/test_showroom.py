"""P-22 (OPEN-27): the showroom name. The registration stores what the file name suggests; only
the confirmation of the terms writes the contract's name; readers see it under RLS.

Seed: SYN-0003 (Riyadh) and SYN-0005 (Jeddah) have a confirmed number and no confirmed terms;
SYN-0006 is in Dammam; SYN-0009 waits. Synthetic names only."""

import json
from typing import Any, Final
from uuid import UUID

import asyncpg
import pytest
from dbsupport import Owner, Sql, contract_id, login
from fastapi.testclient import TestClient
from test_api_admin import add_version
from test_chat_tools_read_all import LAST, ask, numbers, results
from test_confirm_terms import (
    ADMIN,
    CONTRACT,
    HEAD,
    PENDING,
    TERMS,
    audits,
    confirm,
    listed,
    loaded,
    put,
    queue,
    terms,
    with_terms,
)
from test_ingest_pipeline import TEXT_1, TEXT_2, WHEN, sha

ENQUEUE: Final = "SELECT ingest.enqueue_document($1, $2, $3, $4, $5, $6, $7)"
ENQUEUE_VERSION: Final = "SELECT ingest.enqueue_version($1, $2, $3, $4, $5, $6, $7, $8)"
OLAYA: Final = "معرض العليا"
NAKHEEL: Final = "معرض النخيل"
DOCUMENTS: Final = ("app.contract_documents",)
SUGGESTED: Final = (
    "SELECT d.showroom_suggested FROM app.contract_documents d "
    "WHERE d.source_item_id = $1 ORDER BY d.version"
)


def register(sql: Sql, item: str, digest: bytes, showroom: str | None, etag: str = "e1") -> str:
    with sql.transaction(commit=True):
        return str(
            sql.fetchval(
                ENQUEUE,
                item,
                etag,
                "/dev/synthetic/x.pdf",
                WHEN,
                "up@dev.invalid",
                digest,
                showroom,
            )
        )


def suggest(owner: Owner, number: str, name: str | None) -> None:
    """The current version of a seeded contract, as if its file had this name."""
    owner.run(
        DOCUMENTS,
        "UPDATE app.contract_documents SET showroom_suggested = $2 "
        "WHERE contract_id = $1 AND is_current RETURNING 1",
        contract_id(number),
        name,
    )


def name_of(owner: Owner, contract: UUID) -> str | None:
    rows = owner.run(
        ("app.contracts",), "SELECT showroom_name FROM app.contracts WHERE id = $1", contract
    )
    value: str | None = rows[0]["showroom_name"]
    return value


# ------------------------------------------------------------------ registration
def test_the_registration_stores_the_suggested_name(fetch_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert register(fetch_sql, "test:showroom", sha(TEXT_1), OLAYA) == "new_contract"
    with fetch_sql.transaction(commit=True):
        code = fetch_sql.fetchval(
            ENQUEUE_VERSION,
            "test:showroom",
            "e1",
            "e2",
            "/dev/synthetic/y.pdf",
            WHEN,
            "up@dev.invalid",
            sha(TEXT_2),
            NAKHEEL,
        )
    assert code == "new_version"
    rows = owner.run(DOCUMENTS, SUGGESTED, "test:showroom")
    assert [row["showroom_suggested"] for row in rows] == [OLAYA, NAKHEEL]
    # The audit rows say that a name was stored, never the name.
    details = [entry["detail"] for entry in owner.audit_since(marker) if entry["outcome"] == "ok"]
    assert [detail["showroom"] for detail in details] == ["stored", "stored"]
    assert OLAYA not in json.dumps(details, ensure_ascii=False)


@pytest.mark.parametrize(
    "refused",
    [
        "a\u202eb",
        "a\nb",
        "a/b",
        "a\\b",
        " a",
        "a  b",
        "",
        "x" * 121,
        "a\u200bb",
        "a\ufeffb",
        # What the function of domain/showroom.py never returns is not stored either.
        "a\u0600b",
        "a\u00a0b",
        "a\u0640b",
        "a\ue000b",
        "a\U000e0001b",
        "e\u0301",
    ],
)
def test_a_name_the_table_would_refuse_is_not_stored_and_stops_nothing(
    fetch_sql: Sql, owner: Owner, refused: str
) -> None:
    marker = owner.audit_marker()
    assert register(fetch_sql, "test:refused", sha(TEXT_1), refused) == "new_contract"
    (document,) = owner.run(DOCUMENTS, SUGGESTED, "test:refused")
    assert document["showroom_suggested"] is None
    (entry,) = [e for e in owner.audit_since(marker) if e["outcome"] == "ok"]
    assert entry["detail"]["showroom"] == "refused"


def test_a_registration_without_a_name_stores_none(fetch_sql: Sql, owner: Owner) -> None:
    assert register(fetch_sql, "test:none", sha(TEXT_1), None) == "new_contract"
    # The function of 0023, without the argument, still registers.
    with fetch_sql.transaction(commit=True):
        code = fetch_sql.fetchval(
            "SELECT ingest.enqueue_document($1, $2, $3, $4, $5, $6)",
            "test:old",
            "e1",
            "/dev/synthetic/z.pdf",
            WHEN,
            "up@dev.invalid",
            sha(TEXT_2),
        )
    assert code == "new_contract"
    for item in ("test:none", "test:old"):
        (document,) = owner.run(DOCUMENTS, SUGGESTED, item)
        assert document["showroom_suggested"] is None


@pytest.mark.parametrize(
    "value",
    [
        "a\u202eb",
        "a/b",
        "",
        " a",
        "x" * 121,
        "a\u0600b",
        "a\u00a0b",
        "a\u0640b",
        "a\ue000b",
        "a\U000e0001b",
        "e\u0301",
    ],
)
def test_the_tables_refuse_an_unclean_name(owner: Owner, value: str) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        suggest(owner, "SYN-0003", value)
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(
            ("app.contracts",),
            "UPDATE app.contracts SET showroom_name = $2 WHERE id = $1 RETURNING 1",
            CONTRACT,
            value,
        )


@pytest.mark.parametrize("fixture", ["app_sql", "ingest_sql", "fetch_sql"])
def test_no_login_writes_a_name_itself(request: pytest.FixtureRequest, fixture: str) -> None:
    """Only the registration functions write the suggestion and only the confirmation functions
    write the name: no login has the column privilege."""
    sql: Sql = request.getfixturevalue(fixture)
    for statement in (
        "UPDATE app.contracts SET showroom_name = 'x' WHERE id = $1",
        "UPDATE app.contract_documents SET showroom_suggested = 'x' WHERE contract_id = $1",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError), sql.transaction():
            sql.execute(statement, CONTRACT)


# ------------------------------------------------------------------ confirmation
def test_the_confirmation_writes_the_name_and_audits_old_suggested_and_new(
    app_sql: Sql, owner: Owner
) -> None:
    suggest(owner, "SYN-0003", OLAYA)
    marker = owner.audit_marker()
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name="معرض العليا الجديد")) == "ok"
    assert name_of(owner, CONTRACT) == "معرض العليا الجديد"
    (entry,) = audits(owner, marker)
    assert entry["detail"]["showroom"] == {
        "old": None,
        "suggested": OLAYA,
        "new": "معرض العليا الجديد",
    }
    # The same terms without the key: the name stays, and the audit row does not name it.
    marker = owner.audit_marker()
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"
    assert name_of(owner, CONTRACT) == "معرض العليا الجديد"
    (entry,) = audits(owner, marker)
    assert "showroom" not in entry["detail"]
    # null clears it; a changed name alone needs no reason.
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name=None)) == "ok"
    assert name_of(owner, CONTRACT) is None


@pytest.mark.parametrize(
    "value",
    [
        "a\u202eb",
        "a/b",
        "",
        " a",
        "a  b",
        "x" * 121,
        5,
        ["a"],
        "a\u0600b",
        "a\u00a0b",
        "a\u0640b",
        "a\ue000b",
        "a\U000e0001b",
        "e\u0301",
    ],
)
def test_an_unusable_name_refuses_the_confirmation(
    app_sql: Sql, owner: Owner, value: object
) -> None:
    marker = owner.audit_marker()
    answer = confirm(app_sql, "admin", CONTRACT, terms(showroom_name=value))
    assert answer == "rejected:invalid_showroom"
    assert name_of(owner, CONTRACT) is None
    (entry,) = audits(owner, marker)
    assert (entry["outcome"], entry["reason_code"]) == ("rejected", "invalid_showroom")
    # Nothing of the refused text is kept.
    assert entry["detail"] is None or "showroom" not in entry["detail"]


def test_a_waiting_contract_gets_its_name_with_its_terms(app_sql: Sql, owner: Owner) -> None:
    assert with_terms(app_sql, ADMIN, "SYN-9009", terms(showroom_name=NAKHEEL)) == "ok"
    assert name_of(owner, PENDING) == NAKHEEL


def test_a_city_reader_cannot_set_a_name(app_sql: Sql, owner: Owner) -> None:
    assert confirm(app_sql, "city_a", CONTRACT, terms(showroom_name=OLAYA)).startswith("denied")
    assert name_of(owner, CONTRACT) is None


# ------------------------------------------------------------------ the API
def test_the_terms_screen_shows_the_name_and_the_suggestion(
    client: TestClient, owner: Owner
) -> None:
    suggest(owner, "SYN-0003", OLAYA)
    login(client, "admin")
    body = client.get(f"/admin/contracts/{CONTRACT}/terms").json()
    assert body["showroom"] == {"name": None, "suggested": OLAYA}
    assert put(client, CONTRACT, {"terms": terms(showroom_name=NAKHEEL)}).status_code == 204
    body = client.get(f"/admin/contracts/{CONTRACT}/terms").json()
    assert body["showroom"] == {"name": NAKHEEL, "suggested": OLAYA}
    assert name_of(owner, CONTRACT) == NAKHEEL


def test_the_api_normalizes_a_typed_name(client: TestClient, owner: Owner) -> None:
    login(client, "admin")
    typed = "  معـرض   النخيل "
    assert put(client, CONTRACT, {"terms": terms(showroom_name=typed)}).status_code == 204
    assert name_of(owner, CONTRACT) == NAKHEEL


@pytest.mark.parametrize("value", ["a\u202eb", "a/b", "a\\b", "", "   ", "x" * 121, 5, "a\nb"])
def test_the_api_refuses_an_unusable_name(client: TestClient, owner: Owner, value: object) -> None:
    login(client, "admin")
    body = {"terms": terms(showroom_name=value), "version": loaded(client, CONTRACT)}
    response = client.put(f"/admin/contracts/{CONTRACT}/terms", json=body, headers=HEAD)
    assert response.status_code == 422
    assert '"input"' not in response.text  # the refusal names the field, never the value
    assert name_of(owner, CONTRACT) is None


def test_the_contracts_list_shows_the_suggestion_as_unconfirmed_then_the_name(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    login(client, "city_a")
    assert listed(client, "SYN-0003")["showroom_name"] is None
    suggest(owner, "SYN-0003", OLAYA)
    item = listed(client, "SYN-0003")
    assert item["showroom_name"] == OLAYA
    assert "showroom_name" in item["unconfirmed"]
    detail = client.get(f"/contracts/{CONTRACT}").json()
    assert detail["showroom_name"] == OLAYA
    assert "showroom_name" in detail["unconfirmed"]
    # Confirmed with another name: that name, and no mark.
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name=NAKHEEL)) == "ok"
    item = listed(client, "SYN-0003")
    assert (item["showroom_name"], item["unconfirmed"]) == (NAKHEEL, [])
    # Cleared: the contract has no name again, so the suggestion is shown, marked.
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name=None)) == "ok"
    item = listed(client, "SYN-0003")
    assert (item["showroom_name"], item["unconfirmed"]) == (OLAYA, ["showroom_name"])


def test_a_confirmation_that_does_not_name_the_showroom_keeps_the_suggestion_visible(
    client: TestClient, make_client: Any, app_sql: Sql, owner: Owner
) -> None:
    """What a screen that does not know the key sends (review of #73): the name stays empty,
    and the suggestion stays visible and unconfirmed in the list, the page and the chat."""
    suggest(owner, "SYN-0003", OLAYA)
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"  # no showroom_name key
    assert name_of(owner, CONTRACT) is None
    login(client, "city_a")
    item = listed(client, "SYN-0003")
    # The dates are confirmed; only the showroom name is not.
    assert (item["showroom_name"], item["unconfirmed"]) == (OLAYA, ["showroom_name"])
    detail = client.get(f"/contracts/{CONTRACT}").json()
    assert (detail["showroom_name"], detail["unconfirmed"]) == (OLAYA, ["showroom_name"])
    assert numbers(by_showroom(make_client, "city_a", "العليا")) == {"SYN-0003"}
    assert f"المعرض: {OLAYA}" in LAST["model"].outputs[-1]
    # No suggestion and no name: nothing to show, nothing to mark.
    suggest(owner, "SYN-0003", None)
    item = listed(client, "SYN-0003")
    assert (item["showroom_name"], item["unconfirmed"]) == (None, [])


def test_a_reader_of_another_city_never_gets_the_name(client: TestClient, owner: Owner) -> None:
    suggest(owner, "SYN-0006", OLAYA)  # Dammam
    login(client, "city_a")
    assert client.get(f"/contracts/{contract_id('SYN-0006')}").status_code == 404
    assert OLAYA not in client.get("/contracts", params={"limit": 100}).text


# ------------------------------------------------------------------ review after a new version
def after_the_confirmation(owner: Owner, number: str, name: str) -> None:
    """As after a new version: the current document arrived after the terms were confirmed."""
    owner.run(
        DOCUMENTS,
        "UPDATE app.contract_documents SET showroom_suggested = $2, "
        "created_at = clock_timestamp() WHERE contract_id = $1 AND is_current RETURNING 1",
        contract_id(number),
        name,
    )


def test_a_new_version_under_another_file_name_asks_for_review(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    suggest(owner, "SYN-0003", OLAYA)
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name="معرض العليا 1")) == "ok"
    login(client, "admin")
    # The administrator corrected the suggestion: that alone asks for nothing.
    assert "SYN-0003" not in queue(client)
    after_the_confirmation(owner, "SYN-0003", NAKHEEL)
    assert queue(client)["SYN-0003"] == "needs_review"
    body = client.get(f"/admin/contracts/{CONTRACT}/terms").json()
    assert body["needs_review"] is True
    assert body["showroom"] == {"name": "معرض العليا 1", "suggested": NAKHEEL}
    # The confirmed name stays in effect until someone decides.
    assert listed(client, "SYN-0003")["showroom_name"] == "معرض العليا 1"
    # Deciding (here: keeping the name) ends the review.
    assert put(client, CONTRACT, {"terms": terms()}).status_code == 204
    assert "SYN-0003" not in queue(client)
    assert name_of(owner, CONTRACT) == "معرض العليا 1"


def test_the_review_compares_with_the_name_the_terms_were_confirmed_beside(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    # Version 2 was registered under another file name and never became current: it is not
    # what the administrator saw at the confirmation.
    suggest(owner, "SYN-0003", OLAYA)
    add_version(owner, "SYN-0003", 2)
    owner.run(
        DOCUMENTS,
        "UPDATE app.contract_documents SET showroom_suggested = $2 "
        "WHERE contract_id = $1 AND version = 2 RETURNING 1",
        contract_id("SYN-0003"),
        NAKHEEL,
    )
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name=OLAYA)) == "ok"
    login(client, "admin")
    assert "SYN-0003" not in queue(client)
    after_the_confirmation(owner, "SYN-0003", NAKHEEL)
    assert queue(client)["SYN-0003"] == "needs_review"
    assert client.get(f"/admin/contracts/{CONTRACT}/terms").json()["needs_review"] is True


def test_a_new_version_under_the_name_the_administrator_overrode_asks_for_nothing(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    suggest(owner, "SYN-0003", OLAYA)
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name="معرض العليا 1")) == "ok"
    after_the_confirmation(owner, "SYN-0003", OLAYA)
    login(client, "admin")
    assert "SYN-0003" not in queue(client)
    assert client.get(f"/admin/contracts/{CONTRACT}/terms").json()["needs_review"] is False


def test_a_new_version_under_the_confirmed_name_asks_for_nothing(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name=OLAYA)) == "ok"
    after_the_confirmation(owner, "SYN-0003", OLAYA)
    login(client, "admin")
    assert "SYN-0003" not in queue(client)


# ------------------------------------------------------------------ chat
def by_showroom(make_client: Any, user: str, text: str) -> Any:
    arguments = {"filters": {"status": "any", "showroom": text}, "limit": 50}
    (result,) = results(ask(make_client, user, [("list_contracts", arguments)]))
    return result


def test_the_chat_filter_matches_part_of_the_name_folded(make_client: Any, owner: Owner) -> None:
    suggest(owner, "SYN-0003", "معرض العُليا الأول")
    suggest(owner, "SYN-0005", "معرض النخيل")
    for text in ("العليا", "العُلْيا", "معرض العليا الاول", "  العليا  "):
        assert numbers(by_showroom(make_client, "city_a", text)) == {"SYN-0003"}
    assert numbers(by_showroom(make_client, "city_a", "معرض")) == {"SYN-0003", "SYN-0005"}
    assert numbers(by_showroom(make_client, "city_a", "غير موجود")) == set()
    # The row the model reads names the showroom; the results event echoes no typed text.
    result = by_showroom(make_client, "city_a", "العليا")
    assert "المعرض: معرض العُليا الأول" in LAST["model"].outputs[-1]
    assert "العليا" not in json.dumps(result["filters"], ensure_ascii=False)


@pytest.mark.parametrize("text", ["%", "_", "\\", "ـ", "ً"])
def test_wildcards_and_empty_folds_match_nothing(make_client: Any, owner: Owner, text: str) -> None:
    suggest(owner, "SYN-0003", OLAYA)
    assert numbers(by_showroom(make_client, "city_a", text)) == set()


def test_the_chat_filter_stays_inside_the_callers_cities(make_client: Any, owner: Owner) -> None:
    suggest(owner, "SYN-0003", OLAYA)  # Riyadh
    suggest(owner, "SYN-0006", OLAYA)  # Dammam
    assert numbers(by_showroom(make_client, "city_a", "العليا")) == {"SYN-0003"}
    assert numbers(by_showroom(make_client, "city_b", "العليا")) == {"SYN-0006"}
    assert numbers(by_showroom(make_client, "nocity", "العليا")) == set()
    assert numbers(by_showroom(make_client, "reader", "العليا")) == {"SYN-0003", "SYN-0006"}


def test_the_chat_uses_the_confirmed_name_once_the_terms_are_confirmed(
    make_client: Any, app_sql: Sql, owner: Owner
) -> None:
    suggest(owner, "SYN-0003", OLAYA)
    assert confirm(app_sql, "admin", CONTRACT, terms(showroom_name=NAKHEEL)) == "ok"
    assert numbers(by_showroom(make_client, "city_a", "العليا")) == set()
    assert numbers(by_showroom(make_client, "city_a", "النخيل")) == {"SYN-0003"}
