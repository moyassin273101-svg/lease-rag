"""P-21 (F-139, OPEN-26): an administrator confirms or corrects a contract's dates and rent.

Seed: SYN-0003 and SYN-0005 have a confirmed number and no confirmed terms; SYN-0006 is in
Dammam; SYN-0009 waits for its city and number; SYN-0010 is archived. Synthetic data only."""

import asyncio
import contextlib
import datetime
import json
from decimal import Decimal
from typing import Any, Final
from uuid import UUID, uuid4

import asyncpg
import pytest
from concurrency import Call, begin, blocked_on_lock, connections, interleave
from dbsupport import (
    ORIGIN,
    Owner,
    Sql,
    city_id,
    contract_id,
    error_without_request_id,
    login,
    user_id,
)
from fastapi.testclient import TestClient
from test_api_admin import only_permissions

from lease_rag.dev.data import UNASSIGNED_CITY_ID

HEAD: Final = {"Origin": ORIGIN}
CONFIRM: Final = "SELECT authz.confirm_contract_terms($1, $2::jsonb, $3, $4)"
WITH_TERMS: Final = "SELECT authz.confirm_contract_with_terms($1, $2, $3, $4, $5::jsonb, $6)"
VERSION: Final = "SELECT authz.terms_version($1)"
NO_VERSION: Final = "0" * 32
ACTION: Final = "contract.terms_confirm"
ADMIN: Final = user_id("admin")
CONTRACT: Final = contract_id("SYN-0003")
PENDING: Final = contract_id("SYN-0009")
TERMS: Final[dict[str, Any]] = {
    "start_date": "2024-03-01",
    "end_date": "2026-02-28",
    "annual_rent": 120000.5,
    "start_hijri": "1445-08-20",
    "end_hijri": None,
    "end_not_stated": False,
    "rent_not_stated": False,
}
ROW: Final = (
    "SELECT effective_from, effective_to, annual_rent, start_hijri, end_hijri, end_not_stated, "
    "rent_not_stated, terms_confirmed_at, terms_confirmed_by, terms_confirmed_run_id, city_id, "
    "contract_number, number_confirmed_at FROM app.contracts WHERE id = $1"
)


def terms(**changes: Any) -> dict[str, Any]:
    return {**TERMS, **changes}


def version(app_sql: Sql, contract: UUID | None) -> str:
    """The token of the contract's terms as the administrator is shown them now."""
    token: str | None = app_sql.call(ADMIN, VERSION, contract)
    return token or NO_VERSION


def confirm(
    app_sql: Sql,
    user: str,
    contract: UUID | None,
    value: Any,
    reason: str | None = None,
    token: str | None = None,
) -> str:
    result: str = app_sql.call(
        user_id(user),
        CONFIRM,
        contract,
        json.dumps(value),
        reason,
        token or version(app_sql, contract),
    )
    return result


def with_terms(app_sql: Sql, user: UUID, number: str, value: Any, token: str | None = None) -> str:
    result: str = app_sql.call(
        user,
        WITH_TERMS,
        PENDING,
        city_id("JEDDAH"),
        number,
        None,
        json.dumps(value),
        token or version(app_sql, PENDING),
    )
    return result


def reprocess(owner: Owner, number: str, **values: str) -> None:
    """A new extraction run becomes the current one of the contract's current version; it
    reads the fields of the run before it, with ``values`` (field name -> text) read anew."""
    contract = contract_id(number)
    rows = owner.run(
        ("app.extraction_runs", "app.contract_documents"),
        "INSERT INTO app.extraction_runs (contract_id, city_id, archived, job_id, document_id, "
        "stage, status, started_at, finished_at) "
        "SELECT r.contract_id, r.city_id, r.archived, r.job_id, r.document_id, r.stage, "
        "r.status, r.started_at, r.finished_at FROM app.extraction_runs r "
        "JOIN app.contract_documents d ON d.current_run_id = r.id "
        "WHERE r.contract_id = $1 AND d.is_current RETURNING id",
        contract,
    )
    run = rows[0]["id"]
    owner.run(
        ("app.contract_fields", "app.contract_documents"),
        "INSERT INTO app.contract_fields (contract_id, city_id, archived, document_id, "
        "extraction_run_id, field_name, value_text, page_number, char_start, char_end, "
        "confidence, source) "
        "SELECT f.contract_id, f.city_id, f.archived, f.document_id, $2, f.field_name, "
        "coalesce($3::jsonb ->> f.field_name, f.value_text), f.page_number, f.char_start, "
        "f.char_end, f.confidence, f.source FROM app.contract_fields f "
        "JOIN app.contract_documents d ON d.id = f.document_id AND d.is_current "
        " AND d.current_run_id = f.extraction_run_id WHERE f.contract_id = $1 RETURNING 1",
        contract,
        run,
        json.dumps(values),
    )
    # The guard wants searchable text of the new run; this helper has none to give.
    for statement in (
        "ALTER TABLE app.contract_documents DISABLE TRIGGER contract_documents_guard_current",
        "UPDATE app.contract_documents SET current_run_id = $2 "
        "WHERE contract_id = $1 AND is_current",
        "ALTER TABLE app.contract_documents ENABLE TRIGGER contract_documents_guard_current",
    ):
        arguments = (contract, run) if statement.startswith("UPDATE") else ()
        owner.run(("app.contract_documents",), statement, *arguments)


def row(owner: Owner, contract: UUID) -> dict[str, Any]:
    return dict(owner.run(("app.contracts",), ROW, contract)[0])


def audits(owner: Owner, marker: int) -> list[dict[str, Any]]:
    return [entry for entry in owner.audit_since(marker) if entry["action"] == ACTION]


def add_field(owner: Owner, number: str, name: str, value: str, page: int = 2) -> None:
    """A field of the current run of the contract's current version."""
    owner.run(
        ("app.contract_fields",),
        "INSERT INTO app.contract_fields (contract_id, city_id, archived, document_id, "
        "extraction_run_id, field_name, value_text, page_number, char_start, char_end, "
        "confidence, source) "
        "SELECT f.contract_id, f.city_id, f.archived, f.document_id, f.extraction_run_id, "
        "$2, $3, $4, 0, 1, 0.900, f.source FROM app.contract_fields f "
        "WHERE f.contract_id = $1 AND f.field_name = 'contract_number' RETURNING 1",
        contract_id(number),
        name,
        value,
        page,
    )


def another_run_was_confirmed(owner: Owner, contract: UUID) -> None:
    """As after a reprocessing: the current run is not the one the terms were confirmed against."""
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET terms_confirmed_run_id = $2 WHERE id = $1 RETURNING 1",
        contract,
        uuid4(),
    )


# ------------------------------------------------------------------ the function: refusals
@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("not an object", "invalid_terms"),
        ({key: TERMS[key] for key in TERMS if key != "end_hijri"}, "invalid_terms"),
        (terms(lessee="x"), "invalid_terms"),
        (terms(end_not_stated="false"), "invalid_terms"),
        (terms(annual_rent="120000"), "invalid_terms"),
        (terms(start_date=20240301), "invalid_terms"),
        (terms(start_date=None), "invalid_dates"),
        (terms(start_date="2024-02-30"), "invalid_dates"),
        (terms(start_date="01/03/2024"), "invalid_dates"),
        (terms(start_date="1900-01-01"), "invalid_dates"),
        (terms(end_date="2024-02-29"), "invalid_dates"),  # before the start
        (terms(end_date="2101-01-01"), "invalid_dates"),
        (terms(start_hijri="1445-13-01"), "invalid_dates"),
        (terms(end_hijri="2026-02-28"), "invalid_dates"),
        (terms(annual_rent=-1), "invalid_rent"),
        (terms(annual_rent=1.234), "invalid_rent"),
        (terms(annual_rent=10**12), "invalid_rent"),
        (terms(end_date=None), "terms_incomplete"),
        (terms(end_not_stated=True), "terms_incomplete"),
        (terms(annual_rent=None), "terms_incomplete"),
        (terms(rent_not_stated=True), "terms_incomplete"),
    ],
)
def test_unacceptable_terms_are_refused_and_audited(
    app_sql: Sql, owner: Owner, value: Any, reason: str
) -> None:
    before = row(owner, CONTRACT)
    marker = owner.audit_marker()
    assert confirm(app_sql, "admin", CONTRACT, value) == f"rejected:{reason}"
    assert row(owner, CONTRACT) == before
    assert [(e["outcome"], e["reason_code"], e["target_id"]) for e in audits(owner, marker)] == [
        ("rejected", reason, str(CONTRACT))
    ]


def test_only_a_holder_of_the_permission_confirms_terms(app_sql: Sql, owner: Owner) -> None:
    before = row(owner, CONTRACT)
    # city_a reads SYN-0003 (Riyadh); reading, or assigning cities, is not enough.
    assert confirm(app_sql, "city_a", CONTRACT, TERMS).startswith("denied:")
    only_permissions(owner, "city_a", "contract:read", "contract:assign_city")
    marker = owner.audit_marker()
    assert confirm(app_sql, "city_a", CONTRACT, TERMS).startswith("denied:")
    assert [(e["outcome"], e["actor_user_id"]) for e in audits(owner, marker)] == [
        ("denied", user_id("city_a"))
    ]
    assert row(owner, CONTRACT) == before
    result: str = app_sql.call(None, CONFIRM, CONTRACT, json.dumps(TERMS), None, NO_VERSION)
    assert result.startswith("denied:")


def test_an_unreadable_or_missing_contract_is_one_answer(app_sql: Sql, owner: Owner) -> None:
    # city_a holds the permission and Riyadh, not Dammam (SYN-0006).
    only_permissions(owner, "city_a", "contract:read", "contract:confirm_terms")
    before = row(owner, contract_id("SYN-0006"))
    for contract in (contract_id("SYN-0006"), uuid4()):
        assert confirm(app_sql, "city_a", contract, TERMS) == "rejected:not_found"
    assert row(owner, contract_id("SYN-0006")) == before
    assert confirm(app_sql, "city_a", None, TERMS) == "rejected:invalid_argument"
    # The same permission in the caller's own city works.
    assert confirm(app_sql, "city_a", CONTRACT, TERMS) == "ok"


def test_a_waiting_or_archived_contract_is_refused(app_sql: Sql, owner: Owner) -> None:
    assert confirm(app_sql, "admin", PENDING, TERMS) == "rejected:not_confirmed"
    assert confirm(app_sql, "admin", contract_id("SYN-0010"), TERMS) == "rejected:archived"
    assert row(owner, PENDING)["terms_confirmed_at"] is None
    assert row(owner, contract_id("SYN-0010"))["terms_confirmed_at"] is None


@pytest.mark.parametrize("reason", ["ab", "x" * 301, "line\nbreak"])
def test_a_malformed_reason_is_refused(app_sql: Sql, reason: str) -> None:
    assert confirm(app_sql, "admin", CONTRACT, TERMS, reason) == "rejected:invalid_argument"


# ------------------------------------------------------------------ the function: writes
def test_the_first_confirmation_writes_the_terms_and_audits_them(
    app_sql: Sql, owner: Owner
) -> None:
    marker = owner.audit_marker()
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"
    after = row(owner, CONTRACT)
    assert after["effective_from"] == datetime.date(2024, 3, 1)
    assert after["effective_to"] == datetime.date(2026, 2, 28)
    assert after["annual_rent"] == Decimal("120000.50")
    assert (after["start_hijri"], after["end_hijri"]) == ("1445-08-20", None)
    assert (after["end_not_stated"], after["rent_not_stated"]) == (False, False)
    assert after["terms_confirmed_by"] == ADMIN
    assert after["terms_confirmed_at"] is not None
    # The run the administrator saw.
    runs = owner.run(
        ("app.contract_documents",),
        "SELECT current_run_id FROM app.contract_documents WHERE contract_id = $1 AND is_current",
        CONTRACT,
    )
    assert after["terms_confirmed_run_id"] == runs[0]["current_run_id"] is not None
    (entry,) = audits(owner, marker)
    assert (entry["outcome"], entry["actor_user_id"], entry["target_id"]) == (
        "ok",
        ADMIN,
        str(CONTRACT),
    )
    assert entry["detail"] == {
        "first_confirmation": True,
        "changed": True,
        "old": None,
        "new": {**TERMS, "annual_rent": 120000.50},
        "reason": None,
    }


def test_a_correction_needs_a_reason_and_audits_old_and_new(app_sql: Sql, owner: Owner) -> None:
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"
    corrected = terms(end_date="2027-02-28", annual_rent=130000)
    before = row(owner, CONTRACT)
    marker = owner.audit_marker()
    assert confirm(app_sql, "admin", CONTRACT, corrected) == "rejected:reason_required"
    assert confirm(app_sql, "admin", CONTRACT, corrected, "   ") == "rejected:reason_required"
    assert row(owner, CONTRACT) == before
    assert confirm(app_sql, "admin", CONTRACT, corrected, " قراءة خاطئة للتاريخ ") == "ok"
    after = row(owner, CONTRACT)
    assert after["effective_to"] == datetime.date(2027, 2, 28)
    assert after["annual_rent"] == Decimal("130000.00")
    entry = audits(owner, marker)[-1]
    assert entry["detail"]["first_confirmation"] is False
    assert entry["detail"]["changed"] is True
    assert entry["detail"]["old"]["end_date"] == "2026-02-28"
    assert entry["detail"]["old"]["annual_rent"] == 120000.50
    assert entry["detail"]["new"]["end_date"] == "2027-02-28"
    assert entry["detail"]["new"]["annual_rent"] == 130000
    assert entry["detail"]["reason"] == "قراءة خاطئة للتاريخ"


def test_confirming_the_same_values_again_needs_no_reason(app_sql: Sql, owner: Owner) -> None:
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"
    marker = owner.audit_marker()
    # 120000.5 and 120000.50 are the same rent.
    assert confirm(app_sql, "admin", CONTRACT, terms(annual_rent=120000.50)) == "ok"
    (entry,) = audits(owner, marker)
    assert entry["detail"]["changed"] is False


def test_no_end_date_or_rent_only_with_the_explicit_mark(app_sql: Sql, owner: Owner) -> None:
    value = terms(end_date=None, end_not_stated=True, annual_rent=None, rent_not_stated=True)
    assert confirm(app_sql, "admin", CONTRACT, value) == "ok"
    after = row(owner, CONTRACT)
    assert (after["effective_to"], after["annual_rent"]) == (None, None)
    assert (after["end_not_stated"], after["rent_not_stated"]) == (True, True)


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        # Confirmed, and neither an end date nor its mark.
        (
            "UPDATE app.contracts SET terms_confirmed_at = now(), terms_confirmed_by = $2, "
            "annual_rent = 1, effective_to = NULL WHERE id = $1 RETURNING 1",
            "contracts_confirmed_terms_complete",
        ),
        # Confirmed, and neither a rent nor its mark.
        (
            "UPDATE app.contracts SET terms_confirmed_at = now(), terms_confirmed_by = $2 "
            "WHERE id = $1 RETURNING 1",
            "contracts_confirmed_terms_complete",
        ),
        # A mark beside a value.
        (
            "UPDATE app.contracts SET end_not_stated = true WHERE id = $1 AND $2::uuid IS NOT NULL "
            "RETURNING 1",
            "contracts_not_stated_has_no_value",
        ),
        (
            "UPDATE app.contracts SET annual_rent = 1, rent_not_stated = true "
            "WHERE id = $1 AND $2::uuid IS NOT NULL RETURNING 1",
            "contracts_not_stated_has_no_value",
        ),
        # Confirmed by nobody.
        (
            "UPDATE app.contracts SET terms_confirmed_at = now(), annual_rent = 1 "
            "WHERE id = $1 AND $2::uuid IS NOT NULL RETURNING 1",
            "contracts_terms_confirmer_complete",
        ),
        (
            "UPDATE app.contracts SET annual_rent = -1 WHERE id = $1 AND $2::uuid IS NOT NULL "
            "RETURNING 1",
            "contracts_annual_rent_not_negative",
        ),
        (
            "UPDATE app.contracts SET start_hijri = '2024-03-01' "
            "WHERE id = $1 AND $2::uuid IS NOT NULL RETURNING 1",
            "contracts_hijri_dates_format",
        ),
    ],
)
def test_the_table_refuses_silently_empty_confirmed_terms(
    owner: Owner, statement: str, constraint: str
) -> None:
    """The constraints hold for every writer, not only for the function."""
    with pytest.raises(asyncpg.CheckViolationError, match=constraint):
        owner.run(("app.contracts",), statement, CONTRACT, ADMIN)


def test_the_runtime_role_cannot_write_the_terms_itself(app_sql: Sql) -> None:
    error = app_sql.error(
        ADMIN,
        "UPDATE app.contracts SET annual_rent = 1, terms_confirmed_at = now(), "
        "terms_confirmed_by = $2 WHERE id = $1",
        CONTRACT,
        ADMIN,
    )
    assert error is not None and "permission denied" in str(error)


# ------------------------------------------------------------------ the first confirmation
def test_a_waiting_contract_is_confirmed_with_its_terms(app_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert with_terms(app_sql, ADMIN, "SYN-9009", TERMS) == "ok"
    after = row(owner, PENDING)
    assert (after["city_id"], after["contract_number"]) == (city_id("JEDDAH"), "SYN-9009")
    assert after["number_confirmed_at"] is not None
    assert after["effective_to"] == datetime.date(2026, 2, 28)
    assert after["terms_confirmed_by"] == ADMIN
    assert [
        (entry["action"], entry["outcome"])
        for entry in owner.audit_since(marker)
        if entry["action"].startswith("contract.")
    ] == [("contract.confirm", "ok"), (ACTION, "ok")]


@pytest.mark.parametrize(
    ("number", "value", "answer"),
    [
        ("SYN-9009", terms(end_date=None), "rejected:terms_incomplete"),
        ("SYN-0001", TERMS, "rejected:number_conflict"),
    ],
)
def test_a_refused_part_confirms_nothing(
    app_sql: Sql, owner: Owner, number: str, value: Any, answer: str
) -> None:
    before = row(owner, PENDING)
    assert with_terms(app_sql, ADMIN, number, value) == answer
    assert row(owner, PENDING) == before
    assert before["city_id"] == UNASSIGNED_CITY_ID


def test_the_first_confirmation_is_for_administrators_only(app_sql: Sql, owner: Owner) -> None:
    """OPEN-26, decision 6: contract:assign_city alone no longer confirms a waiting contract."""
    only_permissions(owner, "city_a", "contract:read", "contract:assign_city")
    city_a = user_id("city_a")
    before = row(owner, PENDING)
    for statement, arguments in (
        (
            "SELECT authz.confirm_contract($1, $2, $3)",
            (PENDING, city_id("JEDDAH"), "SYN-9009"),
        ),
        (
            "SELECT authz.confirm_renewal($1, $2, $3, $4)",
            (PENDING, city_id("RIYADH"), "SYN-9009", CONTRACT),
        ),
        (
            WITH_TERMS,
            (
                PENDING,
                city_id("JEDDAH"),
                "SYN-9009",
                None,
                json.dumps(TERMS),
                version(app_sql, PENDING),
            ),
        ),
    ):
        answer: str = app_sql.call(city_a, statement, *arguments)
        assert answer.startswith("denied:"), statement
    assert row(owner, PENDING) == before


# ------------------------------------------------------------------ the version token
def test_a_confirmation_by_someone_else_makes_the_token_stale(app_sql: Sql, owner: Owner) -> None:
    """Two administrators load the same terms; the second confirmation does not overwrite the
    first."""
    seen = version(app_sql, CONTRACT)
    assert confirm(app_sql, "admin", CONTRACT, TERMS, token=seen) == "ok"
    after = row(owner, CONTRACT)
    marker = owner.audit_marker()
    other = terms(annual_rent=1)
    assert confirm(app_sql, "admin", CONTRACT, other, "synthetic", seen) == "rejected:stale"
    assert row(owner, CONTRACT) == after
    assert [(e["outcome"], e["reason_code"]) for e in audits(owner, marker)] == [
        ("rejected", "stale")
    ]
    assert version(app_sql, CONTRACT) != seen
    for token in (None, "", "x", NO_VERSION):
        result: str = app_sql.call(ADMIN, CONFIRM, CONTRACT, json.dumps(TERMS), None, token)
        assert result == "rejected:stale"


def test_two_confirmations_at_once_do_not_both_win(
    loop: asyncio.AbstractEventLoop, app_sql: Sql, owner: Owner
) -> None:
    """The second waits for the row lock and then finds its token stale."""
    seen = version(app_sql, CONTRACT)
    result = interleave(
        loop.run_until_complete,
        Call(ADMIN, CONFIRM, (CONTRACT, json.dumps(TERMS), None, seen)),
        Call(ADMIN, CONFIRM, (CONTRACT, json.dumps(terms(annual_rent=1)), None, seen)),
    )
    assert result.second_waited
    assert (result.first, result.second) == ("ok", "rejected:stale")
    assert row(owner, CONTRACT)["annual_rent"] == Decimal("120000.50")


RENEWAL_LOCK: Final = (
    "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('contract.link_renewal'))"
)
ROW_LOCKS: Final = (
    "SELECT count(*) FROM pg_catalog.pg_locks "
    "WHERE pid = $1 AND granted AND locktype = 'relation' "
    "  AND relation = 'app.contracts'::regclass AND mode = 'RowShareLock'"
)


async def _behind_the_renewal_lock(token: str) -> tuple[bool, int, str]:
    """A confirmation with terms and a renewal link, started while another transaction holds
    the links' advisory lock: (it waited, row locks it held on app.contracts then, its answer)."""
    async with contextlib.AsyncExitStack() as stack:
        holder, caller, observer = await connections(stack, "app", 3)
        held = await begin(holder, None)
        await holder.execute(RENEWAL_LOCK)
        mine = await begin(caller, ADMIN)
        arguments = (PENDING, city_id("RIYADH"), "SYN-9009", CONTRACT, json.dumps(TERMS), token)
        pending = asyncio.ensure_future(caller.fetchval(WITH_TERMS, *arguments))
        waited = await blocked_on_lock(observer, caller.get_server_pid(), pending)
        row_locks = await observer.fetchval(ROW_LOCKS, caller.get_server_pid())
        await held.commit()
        answer = await pending
        await mine.rollback()
        return waited, int(row_locks), str(answer)


def test_a_renewal_with_terms_takes_the_links_lock_before_the_row(
    loop: asyncio.AbstractEventLoop, app_sql: Sql
) -> None:
    """The order of authz.confirm_renewal (advisory lock, then rows): while it waits for the
    advisory lock it holds no row lock, so the two paths cannot wait for each other (review of
    #68)."""
    waited, row_locks, answer = loop.run_until_complete(
        _behind_the_renewal_lock(version(app_sql, PENDING))
    )
    assert waited
    assert row_locks == 0
    assert answer == "ok"


def test_a_reprocessing_after_the_terms_were_loaded_makes_the_token_stale(
    app_sql: Sql, owner: Owner
) -> None:
    """OPEN-26, decision 4: values of a run the administrator never saw are not recorded as
    reviewed. After loading them again, the confirmation names the new run."""
    add_field(owner, "SYN-0003", "end_date_gregorian", "2026-02-28")
    seen = version(app_sql, CONTRACT)
    reprocess(owner, "SYN-0003", end_date_gregorian="2026-12-31")
    before = row(owner, CONTRACT)
    assert confirm(app_sql, "admin", CONTRACT, TERMS, token=seen) == "rejected:stale"
    assert row(owner, CONTRACT) == before
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"
    runs = owner.run(
        ("app.contract_documents",),
        "SELECT current_run_id FROM app.contract_documents WHERE contract_id = $1 AND is_current",
        CONTRACT,
    )
    assert row(owner, CONTRACT)["terms_confirmed_run_id"] == runs[0]["current_run_id"]


def test_the_first_confirmation_with_terms_refuses_a_stale_token(
    app_sql: Sql, owner: Owner
) -> None:
    add_field(owner, "SYN-0009", "end_date_gregorian", "2026-02-28")
    seen = version(app_sql, PENDING)
    reprocess(owner, "SYN-0009", end_date_gregorian="2026-12-31")
    before = row(owner, PENDING)
    assert with_terms(app_sql, ADMIN, "SYN-9009", TERMS, seen) == "rejected:stale"
    assert row(owner, PENDING) == before
    assert before["city_id"] == UNASSIGNED_CITY_ID
    assert with_terms(app_sql, ADMIN, "SYN-9009", TERMS) == "ok"


def test_the_token_of_an_unreadable_contract_is_the_same_as_of_a_missing_one(
    app_sql: Sql,
) -> None:
    city_a = user_id("city_a")
    assert app_sql.call(city_a, VERSION, contract_id("SYN-0006")) is None  # Dammam
    assert app_sql.call(city_a, VERSION, uuid4()) is None
    assert app_sql.call(None, VERSION, CONTRACT) is None
    assert len(app_sql.call(city_a, VERSION, CONTRACT)) == 32


# ------------------------------------------------------------------ the API
def loaded(client: TestClient, contract: Any) -> str:
    """The version the terms screen was loaded with (a placeholder when there is none)."""
    response = client.get(f"/admin/contracts/{contract}/terms")
    return str(response.json()["version"]) if response.status_code == 200 else NO_VERSION


def put(client: TestClient, contract: Any, body: dict[str, Any]) -> Any:
    if "terms" in body and "version" not in body:
        body = {**body, "version": loaded(client, contract)}
    return client.put(f"/admin/contracts/{contract}/terms", json=body, headers=HEAD)


def listed(client: TestClient, number: str) -> dict[str, Any]:
    items = client.get("/contracts", params={"limit": 100}).json()["items"]
    (item,) = [entry for entry in items if entry["contract_number"] == number]
    return dict(item)


def queue(client: TestClient) -> dict[str, str]:
    body = client.get("/admin/terms", params={"limit": 100}).json()
    assert body["next_cursor"] is None
    return {item["contract_number"]: item["state"] for item in body["items"]}


def test_the_queue_lists_confirmed_contracts_without_confirmed_terms(
    client: TestClient, app_sql: Sql
) -> None:
    login(client, "admin")
    before = queue(client)
    # Not the waiting contract (SYN-0009) and not the archived one (SYN-0010).
    assert set(before) == {f"SYN-000{n}" for n in range(1, 9)}
    assert set(before.values()) == {"unconfirmed"}
    assert confirm(app_sql, "admin", CONTRACT, TERMS) == "ok"
    assert "SYN-0003" not in queue(client)
    first = client.get("/admin/terms", params={"limit": 3}).json()
    assert len(first["items"]) == 3 and first["next_cursor"]
    rest = client.get("/admin/terms", params={"limit": 100, "cursor": first["next_cursor"]}).json()
    assert len(rest["items"]) == 4 and rest["next_cursor"] is None
    assert set(first["items"][0]) == {"id", "contract_number", "city", "state"}


def test_the_terms_of_a_contract_show_the_readings_with_their_pages(
    client: TestClient, owner: Owner
) -> None:
    add_field(owner, "SYN-0003", "start_date_gregorian", "2024-03-01", 1)
    add_field(owner, "SYN-0003", "end_date_gregorian", "2026-02-28", 1)
    add_field(owner, "SYN-0003", "annual_rent", "90000", 2)
    add_field(owner, "SYN-0003", "start_date_hijri", "1445-08-20", 1)
    add_field(owner, "SYN-0003", "lessee_name", "synthetic lessee", 1)
    login(client, "admin")
    body = client.get(f"/admin/contracts/{CONTRACT}/terms").json()
    assert len(body.pop("version")) == 32
    assert body == {
        "contract_number": "SYN-0003",
        "confirmed": None,
        "confirmed_at": None,
        "needs_review": False,
        "readings": {
            "start_date": {"value": "2024-03-01", "page": 1, "confidence": 0.9},
            "end_date": {"value": "2026-02-28", "page": 1, "confidence": 0.9},
            "annual_rent": {"value": "90000", "page": 2, "confidence": 0.9},
            "start_hijri": {"value": "1445-08-20", "page": 1, "confidence": 0.9},
            "end_hijri": None,
        },
        "showroom": {"name": None, "suggested": None},
    }
    assert put(client, CONTRACT, {"terms": terms()}).status_code == 204
    body = client.get(f"/admin/contracts/{CONTRACT}/terms").json()
    assert body["confirmed"] == {**TERMS, "annual_rent": 120000.5}
    assert body["confirmed_at"] is not None
    # A waiting contract has its readings too (the first confirmation shows them).
    assert client.get(f"/admin/contracts/{PENDING}/terms").json()["confirmed"] is None


def test_an_unreadable_missing_or_malformed_contract_is_404(
    client: TestClient, owner: Owner
) -> None:
    only_permissions(owner, "city_a", "contract:read", "contract:confirm_terms")
    login(client, "city_a")
    for contract in (contract_id("SYN-0006"), uuid4(), "not-a-uuid"):
        assert client.get(f"/admin/contracts/{contract}/terms").status_code == 404
        assert put(client, contract, {"terms": terms()}).status_code == 404
    # The queue holds the caller's own cities only (RLS).
    waiting = set(queue(client))
    assert "SYN-0003" in waiting
    assert waiting.isdisjoint({"SYN-0006", "SYN-0007", "SYN-0008"})


@pytest.mark.parametrize(
    "body",
    [
        {"terms": terms(end_date=None)},
        {"terms": terms(end_not_stated=True)},
        {"terms": terms(annual_rent=None)},
        {"terms": terms(annual_rent=1.234)},
        {"terms": terms(annual_rent=-5)},
        {"terms": terms(end_date="2024-02-01")},
        {"terms": terms(start_hijri="1445-8-20")},
        {"terms": terms(end_not_stated="yes")},
        {"terms": terms(lessee="x")},
        {"terms": terms(), "reason": "ab"},
        {"terms": terms(), "confirmed_by": str(ADMIN)},
        {"terms": terms(), "version": "not-a-token"},
        {"terms": terms(), "version": None},
        {},
    ],
)
def test_a_malformed_body_is_422_and_writes_nothing(
    client: TestClient, owner: Owner, body: dict[str, Any]
) -> None:
    login(client, "admin")
    before = row(owner, CONTRACT)
    assert put(client, CONTRACT, body).status_code == 422
    assert row(owner, CONTRACT) == before


def test_a_correction_through_the_api_needs_a_reason(client: TestClient, owner: Owner) -> None:
    login(client, "admin")
    assert put(client, CONTRACT, {"terms": terms()}).status_code == 204
    corrected = terms(annual_rent=95000)
    assert put(client, CONTRACT, {"terms": corrected}).status_code == 422
    assert row(owner, CONTRACT)["annual_rent"] == Decimal("120000.50")
    response = put(client, CONTRACT, {"terms": corrected, "reason": "synthetic correction"})
    assert response.status_code == 204
    assert row(owner, CONTRACT)["annual_rent"] == Decimal("95000.00")
    # A waiting contract gets its terms with its confirmation: a neutral conflict here.
    assert put(client, PENDING, {"terms": terms()}).status_code == 409


def test_the_confirmation_of_a_waiting_contract_takes_the_terms(
    client: TestClient, owner: Owner
) -> None:
    login(client, "admin")
    body = {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009"}
    path = f"/admin/pending/{PENDING}/confirm"
    token = loaded(client, PENDING)
    for bad in (
        {**body, "terms": terms(end_date=None), "terms_version": token},
        {**body, "terms": terms()},  # terms without the version they were loaded with
        {**body, "terms_version": token},
    ):
        assert client.post(path, json=bad, headers=HEAD).status_code == 422
    assert row(owner, PENDING)["city_id"] == UNASSIGNED_CITY_ID
    # The document is read again after the screen was loaded: a neutral conflict, nothing done.
    reprocess(owner, "SYN-0009")
    stale = client.post(path, json={**body, "terms": terms(), "terms_version": token}, headers=HEAD)
    assert stale.status_code == 409
    assert row(owner, PENDING)["city_id"] == UNASSIGNED_CITY_ID
    fresh = {**body, "terms": terms(), "terms_version": loaded(client, PENDING)}
    assert client.post(path, json=fresh, headers=HEAD).status_code == 204
    after = row(owner, PENDING)
    assert after["city_id"] == city_id("JEDDAH")
    assert after["terms_confirmed_by"] == ADMIN
    assert listed(client, "SYN-9009")["unconfirmed"] == []


def test_a_confirmation_without_terms_leaves_them_unconfirmed(
    client: TestClient, owner: Owner
) -> None:
    login(client, "admin")
    body = {"city_id": str(city_id("JEDDAH")), "contract_number": "SYN-9009"}
    response = client.post(f"/admin/pending/{PENDING}/confirm", json=body, headers=HEAD)
    assert response.status_code == 204
    assert row(owner, PENDING)["terms_confirmed_at"] is None
    assert queue(client)["SYN-9009"] == "unconfirmed"


# ------------------------------------------------------------------ what the readers see
def test_confirmed_terms_replace_the_extracted_values(client: TestClient, owner: Owner) -> None:
    number = "SYN-0005"  # Jeddah
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET effective_from = NULL, effective_to = NULL "
        "WHERE id = $1 RETURNING 1",
        contract_id(number),
    )
    add_field(owner, number, "start_date_gregorian", "2031-02-01")
    add_field(owner, number, "end_date_gregorian", "2032-01-31")
    login(client, "admin")
    item = listed(client, number)
    assert (item["effective_from"], item["effective_to"]) == ("2031-02-01", "2032-01-31")
    assert item["unconfirmed"] == ["effective_from", "effective_to"]
    # The administrator corrects the start and marks the end date as not stated.
    value = terms(start_date="2031-03-01", end_date=None, end_not_stated=True)
    assert put(client, contract_id(number), {"terms": value}).status_code == 204
    item = listed(client, number)
    assert (item["effective_from"], item["effective_to"]) == ("2031-03-01", None)
    assert item["unconfirmed"] == []
    assert item["status"] == "not_started"  # it starts in 2031
    detail = client.get(f"/contracts/{contract_id(number)}").json()
    assert (detail["effective_from"], detail["effective_to"]) == ("2031-03-01", None)
    assert detail["unconfirmed"] == []


def test_a_reprocessing_that_reads_another_value_asks_for_review(
    client: TestClient, owner: Owner
) -> None:
    """OPEN-26, decision 4: the confirmed value stays in effect; the contract is flagged."""
    add_field(owner, "SYN-0003", "end_date_gregorian", "2026-02-28")
    add_field(owner, "SYN-0003", "annual_rent", "120000.50")
    login(client, "admin")
    assert put(client, CONTRACT, {"terms": terms()}).status_code == 204
    path = f"/admin/contracts/{CONTRACT}/terms"
    assert client.get(path).json()["needs_review"] is False
    # Another run that reads the same values: nothing to review.
    another_run_was_confirmed(owner, CONTRACT)
    assert client.get(path).json()["needs_review"] is False
    assert "SYN-0003" not in queue(client)
    # It reads another end date.
    owner.run(
        ("app.contract_fields",),
        "UPDATE app.contract_fields SET value_text = '2026-12-31' "
        "WHERE contract_id = $1 AND field_name = 'end_date_gregorian' RETURNING 1",
        CONTRACT,
    )
    body = client.get(path).json()
    assert body["needs_review"] is True
    assert body["confirmed"]["end_date"] == "2026-02-28"
    assert body["readings"]["end_date"]["value"] == "2026-12-31"
    assert queue(client)["SYN-0003"] == "needs_review"
    item = listed(client, "SYN-0003")
    assert (item["effective_to"], item["unconfirmed"]) == ("2026-02-28", [])
    # The administrator decides: keeping the confirmed values needs no reason and ends the review.
    assert put(client, CONTRACT, {"terms": terms()}).status_code == 204
    assert client.get(path).json()["needs_review"] is False
    assert "SYN-0003" not in queue(client)


def test_the_api_refuses_a_stale_version_with_a_conflict(client: TestClient, owner: Owner) -> None:
    """Both races: another administrator confirmed, or the document was read again, between
    loading the terms and sending them."""
    add_field(owner, "SYN-0003", "end_date_gregorian", "2026-02-28")
    login(client, "admin")
    first = loaded(client, CONTRACT)
    assert put(client, CONTRACT, {"terms": terms(), "version": first}).status_code == 204
    second = put(
        client,
        CONTRACT,
        {"terms": terms(annual_rent=1), "reason": "synthetic", "version": first},
    )
    assert second.status_code == 409
    assert error_without_request_id(second.json()) == {
        "error": {"code": "conflict", "message": "Conflict"}
    }
    assert row(owner, CONTRACT)["annual_rent"] == Decimal("120000.50")
    seen = loaded(client, CONTRACT)
    reprocess(owner, "SYN-0003", end_date_gregorian="2026-12-31")
    assert put(client, CONTRACT, {"terms": terms(), "version": seen}).status_code == 409
    # Loaded again, the new reading is shown and flagged; the decision on it is accepted.
    body = client.get(f"/admin/contracts/{CONTRACT}/terms").json()
    assert body["needs_review"] is True
    assert body["readings"]["end_date"]["value"] == "2026-12-31"
    assert put(client, CONTRACT, {"terms": terms(), "version": body["version"]}).status_code == 204
    assert client.get(f"/admin/contracts/{CONTRACT}/terms").json()["needs_review"] is False


def test_a_read_through_read_all_only_is_audited(client: TestClient, owner: Owner) -> None:
    """The administrator holds no city: the terms are read through contract:read_all (OPEN-16)."""
    login(client, "admin")
    marker = owner.audit_marker()
    assert client.get(f"/admin/contracts/{CONTRACT}/terms").status_code == 200
    reads = [
        (entry["reason_code"], entry["target_id"], entry["detail"])
        for entry in owner.audit_since(marker)
        if entry["action"] == "contract.read"
    ]
    assert reads == [("read_all", str(CONTRACT), {"operation": "terms"})]
