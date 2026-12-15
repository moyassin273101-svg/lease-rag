"""T46 (archiving, OPEN-5) and T37 (re-processing, ADR-0007) through the authz functions.

Archiving is the only way to take a contract out of normal use: there is no DELETE path. An
archived contract and all its derived rows are hidden from city users and from the assignment
queue, and visible, read-only, to holders of contract:archive and contract:read_all.
"""

from typing import Final
from uuid import UUID, uuid4

import pytest
from dbsupport import Owner, Sql, city_id, contract_id, user_id

ARCHIVE: Final = "SELECT authz.archive_contract($1, $2)"
UNARCHIVE: Final = "SELECT authz.unarchive_contract($1, $2)"
REPROCESS: Final = "SELECT authz.request_reprocess($1, $2)"
ADMIN: Final = user_id("admin")
SYN1: Final = contract_id("SYN-0001")
SYN10: Final = contract_id("SYN-0010")  # seeded archived
DERIVED: Final = (
    "app.contract_documents",
    "app.contract_pages",
    "app.ingestion_jobs",
    "app.extraction_runs",
    "app.contract_fields",
    "app.contract_chunks",
)
_ARCHIVED_FLAGS: Final = {
    table: f"SELECT DISTINCT archived FROM {table} WHERE contract_id = $1"  # noqa: S608
    for table in DERIVED
}
_APP_TABLES: Final = (
    "app.contracts",
    "app.contract_documents",
    "app.contract_pages",
    "app.contract_fields",
    "app.contract_chunks",
)
_VISIBLE: Final = {
    table: f"SELECT count(*) FROM {table} WHERE {'id' if table == 'app.contracts' else 'contract_id'} = $1"  # noqa: S608, E501
    for table in _APP_TABLES
}


def visible_rows(sql: Sql, username: str, contract: UUID) -> list[int]:
    """Rows of one contract a user sees: contract, document, pages, fields, chunks."""
    with sql.transaction(user_id(username)):
        return [sql.fetchval(_VISIBLE[table], contract) for table in _APP_TABLES]


def last_audit(owner: Owner, marker: int) -> tuple[object, ...]:
    rows = owner.audit_since(marker)
    assert len(rows) == 1, rows
    row = rows[0]
    return (row["actor_user_id"], row["action"], row["outcome"], row["reason_code"])


# ------------------------------------------------------------------ archiving


def test_t46_archiving_hides_the_contract_and_every_derived_row(app_sql: Sql, owner: Owner) -> None:
    assert visible_rows(app_sql, "city_a", SYN1) == [1, 1, 3, 1, 1]
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, ARCHIVE, SYN1, "duplicate") == "ok"
    assert last_audit(owner, marker) == (ADMIN, "contract.archive", "ok", "duplicate")
    # The flag reached every derived row through the foreign key cascade.
    for table in DERIVED:
        rows = owner.run((table,), _ARCHIVED_FLAGS[table], SYN1)
        assert [row["archived"] for row in rows] == [True], table
    assert visible_rows(app_sql, "city_a", SYN1) == [0, 0, 0, 0, 0]
    # Visible to contract:read_all and to contract:archive holders.
    assert visible_rows(app_sql, "reader", SYN1) == [1, 1, 3, 1, 1]
    owner.drop_read_all("admin")
    assert visible_rows(app_sql, "admin", SYN1) == [1, 1, 3, 1, 1]


def test_t46_unarchiving_brings_it_back(app_sql: Sql, owner: Owner) -> None:
    assert visible_rows(app_sql, "city_a", SYN10) == [0, 0, 0, 0, 0]
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, UNARCHIVE, SYN10, "archived_in_error") == "ok"
    assert last_audit(owner, marker) == (ADMIN, "contract.unarchive", "ok", "archived_in_error")
    assert visible_rows(app_sql, "city_a", SYN10) == [1, 1, 2, 1, 1]
    rows = owner.run(
        ("app.contracts",),
        "SELECT archived, archived_at, archived_by FROM app.contracts WHERE id = $1",
        SYN10,
    )
    assert tuple(rows[0]) == (False, None, None)


def test_t46_an_archived_unassigned_contract_leaves_the_assignment_queue(
    app_sql: Sql, owner: Owner
) -> None:
    syn9 = contract_id("SYN-0009")
    assert app_sql.call(ADMIN, ARCHIVE, syn9, "not_a_contract") == "ok"
    # Without read_all and without contract:archive, an assigner would no longer see it: the
    # queue branch requires NOT archived. The administrator still sees it as an archive holder.
    owner.drop_read_all("admin")
    with app_sql.transaction(ADMIN):
        assert (
            app_sql.fetchval(
                "SELECT count(*) FROM app.contracts WHERE id = $1 AND NOT archived", syn9
            )
            == 0
        )
        assert app_sql.fetchval("SELECT count(*) FROM app.contracts WHERE id = $1", syn9) == 1
    # An archived contract is read-only: neither assigned nor moved until it is unarchived.
    assert (
        app_sql.call(ADMIN, "SELECT authz.assign_contract_city($1, $2)", syn9, city_id("JEDDAH"))
        == "rejected:archived"
    )


def test_t46_an_archived_contract_is_not_moved(app_sql: Sql, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert (
        app_sql.call(ADMIN, "SELECT authz.move_contract($1, $2)", SYN10, city_id("JEDDAH"))
        == "rejected:archived"
    )
    assert last_audit(owner, marker) == (ADMIN, "contract.move", "rejected", "archived")
    rows = owner.run(("app.contracts",), "SELECT city_id FROM app.contracts WHERE id = $1", SYN10)
    assert rows[0]["city_id"] == city_id("RIYADH")


@pytest.mark.parametrize(
    ("actor", "statement", "contract", "reason", "result"),
    [
        ("city_a", ARCHIVE, SYN1, "duplicate", "denied:permission"),
        ("reader", ARCHIVE, SYN1, "duplicate", "denied:permission"),
        ("inactive", ARCHIVE, SYN1, "duplicate", "denied:no_actor"),
        ("admin", ARCHIVE, SYN1, "because I said so", "rejected:invalid_argument"),
        ("admin", ARCHIVE, SYN1, None, "rejected:invalid_argument"),
        ("admin", ARCHIVE, None, "duplicate", "rejected:invalid_argument"),
        ("admin", ARCHIVE, uuid4(), "duplicate", "rejected:invalid_contract"),
        ("admin", ARCHIVE, SYN10, "duplicate", "rejected:no_change"),
        ("admin", UNARCHIVE, SYN1, "other", "rejected:no_change"),
        ("admin", UNARCHIVE, SYN10, "duplicate", "rejected:invalid_argument"),
        ("city_a", UNARCHIVE, SYN10, "other", "denied:permission"),
    ],
)
def test_t46_archive_refusals_change_nothing_and_are_audited(
    app_sql: Sql,
    owner: Owner,
    actor: str,
    statement: str,
    contract: UUID | None,
    reason: str | None,
    result: str,
) -> None:
    before = owner.run(("app.contracts",), "SELECT id, archived FROM app.contracts ORDER BY id")
    marker = owner.audit_marker()
    assert app_sql.call(user_id(actor), statement, contract, reason) == result
    after = owner.run(("app.contracts",), "SELECT id, archived FROM app.contracts ORDER BY id")
    assert [tuple(row) for row in after] == [tuple(row) for row in before]
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert f"{rows[0]['outcome']}:{rows[0]['reason_code']}" == result


def test_t46_a_contract_the_actor_cannot_read_is_an_unknown_contract(
    app_sql: Sql, owner: Owner
) -> None:
    """IDOR: without read_all the administrator cannot read Riyadh's SYN-0001, so it does not
    exist for the function either (same answer as a random ID)."""
    owner.drop_read_all("admin")
    assert app_sql.call(ADMIN, ARCHIVE, SYN1, "duplicate") == "rejected:invalid_contract"
    assert app_sql.call(ADMIN, ARCHIVE, uuid4(), "duplicate") == "rejected:invalid_contract"


def test_t46_archived_rows_are_read_only_for_their_viewers(app_sql: Sql) -> None:
    for statement in (
        "UPDATE app.contracts SET archived = false WHERE id = $1",
        "UPDATE app.contract_chunks SET text = 'x' WHERE contract_id = $1",
        "DELETE FROM app.contract_pages WHERE contract_id = $1",
    ):
        assert app_sql.error(ADMIN, statement, SYN10) is not None, statement


# ------------------------------------------------------------------ re-processing


def jobs_of(owner: Owner, contract: UUID) -> list[dict[str, object]]:
    rows = owner.run(
        ("app.ingestion_jobs",),
        "SELECT kind, status, reason, submitted_by FROM app.ingestion_jobs "
        "WHERE contract_id = $1 AND kind = 'reprocess' ORDER BY created_at",
        contract,
    )
    return [dict(row) for row in rows]


def test_t37_a_reprocess_request_opens_one_job_and_is_idempotent(
    app_sql: Sql, owner: Owner
) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(ADMIN, REPROCESS, SYN1, "model_change") == "ok"
    assert jobs_of(owner, SYN1) == [
        {"kind": "reprocess", "status": "queued", "reason": "model_change", "submitted_by": ADMIN}
    ]
    rows = owner.audit_since(marker)
    assert [(r["actor_user_id"], r["action"], r["outcome"], r["reason_code"]) for r in rows] == [
        (ADMIN, "contract.reprocess", "ok", "model_change")
    ]
    assert set(rows[0]["detail"]) == {"job_id"}
    # The same content already has an open job.
    assert app_sql.call(ADMIN, REPROCESS, SYN1, "other") == "rejected:no_change"
    assert len(jobs_of(owner, SYN1)) == 1


def test_t37_one_call_per_contract_opens_one_job_each(app_sql: Sql, owner: Owner) -> None:
    numbers = ("SYN-0002", "SYN-0004", "SYN-0006")
    for number in numbers:
        assert app_sql.call(ADMIN, REPROCESS, contract_id(number), "extraction_error") == "ok"
    for number in numbers:
        assert len(jobs_of(owner, contract_id(number))) == 1


def test_t37_no_document_means_nothing_to_reprocess(app_sql: Sql, owner: Owner) -> None:
    empty = UUID("00000000-0000-0000-00fe-000000000001")
    owner.run(
        ("app.contracts",),
        "INSERT INTO app.contracts (id, contract_number, city_id, status) "
        "VALUES ($1, 'SYN-T37-EMPTY', $2, 'active')",
        empty,
        city_id("RIYADH"),
    )
    assert app_sql.call(ADMIN, REPROCESS, empty, "other") == "rejected:no_document"


@pytest.mark.parametrize(
    ("actor", "contract", "reason", "result"),
    [
        ("city_a", SYN1, "other", "denied:permission"),
        ("reader", SYN1, "other", "denied:permission"),
        ("inactive", SYN1, "other", "denied:no_actor"),
        ("admin", SYN1, "free text", "rejected:invalid_argument"),
        ("admin", None, "other", "rejected:invalid_argument"),
        ("admin", uuid4(), "other", "rejected:invalid_contract"),
        ("admin", SYN10, "other", "rejected:archived"),
    ],
)
def test_t37_reprocess_refusals(
    app_sql: Sql,
    owner: Owner,
    actor: str,
    contract: UUID | None,
    reason: str,
    result: str,
) -> None:
    marker = owner.audit_marker()
    assert app_sql.call(user_id(actor), REPROCESS, contract, reason) == result
    count = owner.run(
        ("app.ingestion_jobs",),
        "SELECT count(*) AS n FROM app.ingestion_jobs WHERE kind = 'reprocess'",
    )
    assert count[0]["n"] == 0
    rows = owner.audit_since(marker)
    assert len(rows) == 1
    assert f"{rows[0]['outcome']}:{rows[0]['reason_code']}" == result
