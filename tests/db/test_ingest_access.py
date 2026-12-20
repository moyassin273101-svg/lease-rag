"""T31, T36, T17 (part): the loader reaches contract data only through a running job.

The loader logs in as ``lease_ingest`` and acts as the service principal (``app.user_id``). Its
policies are JOB_SCOPED (migration 0014): ``contract:ingest`` held by the context user AND a
running job with a live lease for the row's contract. Cities play no part for the loader.
"""

from typing import Final
from uuid import UUID

import asyncpg
import pytest
from dbsupport import Owner, Sql, city_id, contract_id, document_id, queue_job, user_id

from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC

WORKER: Final = "worker-1"
CLAIM: Final = "SELECT ingest.claim_job($1, 300)"
# One OCR field for the contract's seeded run; three constant variants (CLAUDE.md rule 9).
OCR_FIELD_WITH_VERIFIER: Final = (
    "INSERT INTO app.contract_fields (contract_id, city_id, document_id, extraction_run_id, "
    "field_name, value_text, page_number, char_start, char_end, confidence, source, verified, "
    "verified_by, verified_at) "
    "SELECT r.contract_id, r.city_id, r.document_id, r.id, 'rent_amount', '1000', 2, 0, 4, "
    "0.7, 'ocr', true, $2::uuid, now() FROM app.extraction_runs r WHERE r.contract_id = $1"
)
OCR_FIELD_VERIFIED: Final = (
    "INSERT INTO app.contract_fields (contract_id, city_id, document_id, extraction_run_id, "
    "field_name, value_text, page_number, char_start, char_end, confidence, source, verified) "
    "SELECT r.contract_id, r.city_id, r.document_id, r.id, 'rent_amount', '1000', 2, 0, 4, "
    "0.7, 'ocr', true FROM app.extraction_runs r WHERE r.contract_id = $1"
)
OCR_FIELD_UNVERIFIED: Final = (
    "INSERT INTO app.contract_fields (contract_id, city_id, document_id, extraction_run_id, "
    "field_name, value_text, page_number, char_start, char_end, confidence, source, verified) "
    "SELECT r.contract_id, r.city_id, r.document_id, r.id, 'rent_amount', '1000', 2, 0, 4, "
    "0.7, 'ocr', false FROM app.extraction_runs r WHERE r.contract_id = $1"
)
DERIVED: Final = (
    "app.contracts",
    "app.contract_documents",
    "app.contract_pages",
    "app.city_suggestions",
    "app.extraction_runs",
    "app.contract_fields",
    "app.contract_chunks",
)
# Constant statements per table, written out (CLAUDE.md rule 9).
_COUNT: Final = {
    "app.contracts": "SELECT count(*) FROM app.contracts",
    "app.contract_documents": "SELECT count(*) FROM app.contract_documents",
    "app.contract_pages": "SELECT count(*) FROM app.contract_pages",
    "app.city_suggestions": "SELECT count(*) FROM app.city_suggestions",
    "app.extraction_runs": "SELECT count(*) FROM app.extraction_runs",
    "app.contract_fields": "SELECT count(*) FROM app.contract_fields",
    "app.contract_chunks": "SELECT count(*) FROM app.contract_chunks",
}
_CONTRACTS_SEEN: Final = {
    "app.contracts": "SELECT DISTINCT id AS c FROM app.contracts",
    "app.contract_documents": "SELECT DISTINCT contract_id AS c FROM app.contract_documents",
    "app.contract_pages": "SELECT DISTINCT contract_id AS c FROM app.contract_pages",
    "app.city_suggestions": "SELECT DISTINCT contract_id AS c FROM app.city_suggestions",
    "app.extraction_runs": "SELECT DISTINCT contract_id AS c FROM app.extraction_runs",
    "app.contract_fields": "SELECT DISTINCT contract_id AS c FROM app.contract_fields",
    "app.contract_chunks": "SELECT DISTINCT contract_id AS c FROM app.contract_chunks",
}
assert set(_COUNT) == set(_CONTRACTS_SEEN) == set(DERIVED)


def seen_contracts(sql: Sql, user: UUID | None = SERVICE_FOLDER_SYNC) -> set[UUID]:
    """Every contract the loader can see a row of, in any table."""
    with sql.transaction(user):
        return {row["c"] for table in DERIVED for row in sql.fetch(_CONTRACTS_SEEN[table])}


def claim(ingest_sql: Sql) -> UUID:
    job = ingest_sql.call(SERVICE_FOLDER_SYNC, CLAIM, WORKER)
    assert job is not None
    return UUID(str(job))


def insert_chunk(sql: Sql, number: str, city: UUID, index: int = 7) -> None:
    """A new chunk under a new run of the contract's running job, as the loader writes them."""
    run = sql.fetchval(
        "INSERT INTO app.extraction_runs (contract_id, city_id, job_id, document_id, stage) "
        "SELECT $1, $2, j.id, j.document_id, 'chunking' FROM app.ingestion_jobs j "
        "WHERE j.contract_id = $1 AND j.status = 'running' RETURNING id",
        contract_id(number),
        city,
    )
    sql.execute(
        "INSERT INTO app.contract_chunks (contract_id, city_id, document_id, extraction_run_id, "
        "chunk_index, text, page_from, page_to, char_start, char_end) "
        "VALUES ($1, $2, $3, $4, $5, 'Synthetic chunk (test).', 1, 1, 0, 23)",
        contract_id(number),
        city,
        document_id(number),
        run,
        index,
    )


def test_t31_without_a_running_job_the_loader_sees_and_writes_nothing(ingest_sql: Sql) -> None:
    # Ten contracts with derived rows, each with a FINISHED job: nothing is reachable.
    assert seen_contracts(ingest_sql) == set()
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC):
        for table in DERIVED:
            assert ingest_sql.fetchval(_COUNT[table]) == 0, table
    error = ingest_sql.error(
        SERVICE_FOLDER_SYNC,
        "INSERT INTO app.contract_pages (contract_id, city_id, document_id, page_number, "
        "text_source) VALUES ($1, $2, $3, 99, 'ocr')",
        contract_id("SYN-0001"),
        city_id("RIYADH"),
        document_id("SYN-0001"),
    )
    assert isinstance(error, asyncpg.InsufficientPrivilegeError)


def test_t31_a_running_job_opens_exactly_its_contract(ingest_sql: Sql, owner: Owner) -> None:
    queue_job(owner, "SYN-0006")  # Dammam
    claim(ingest_sql)
    assert seen_contracts(ingest_sql) == {contract_id("SYN-0006")}
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC):
        # The contract row, its document, 3 pages, one run, one field, two chunks (the seed gives
        # SYN-0006 a known search phrase, P-16 item F).
        counts = [ingest_sql.fetchval(_COUNT[table]) for table in DERIVED]
    assert counts == [1, 1, 3, 0, 1, 1, 2]
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC, commit=True):
        insert_chunk(ingest_sql, "SYN-0006", city_id("DAMMAM"))
    # A row for another contract is refused, whatever its city.
    error = ingest_sql.error(
        SERVICE_FOLDER_SYNC,
        "INSERT INTO app.contract_pages (contract_id, city_id, document_id, page_number, "
        "text_source) VALUES ($1, $2, $3, 99, 'ocr')",
        contract_id("SYN-0007"),
        city_id("DAMMAM"),
        document_id("SYN-0007"),
    )
    assert isinstance(error, asyncpg.InsufficientPrivilegeError)


def test_t31_an_expired_lease_or_a_finished_job_closes_access(
    ingest_sql: Sql, owner: Owner
) -> None:
    job = queue_job(owner, "SYN-0001")
    claim(ingest_sql)
    assert seen_contracts(ingest_sql) == {contract_id("SYN-0001")}
    owner.run(
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET lease_expires_at = now() - interval '1 second' "
        "WHERE id = $1 RETURNING 1",
        job,
    )
    assert seen_contracts(ingest_sql) == set()
    # Reclaimed (the lease expired), then finished: access ends with the job.
    assert claim(ingest_sql) == job
    assert seen_contracts(ingest_sql) == {contract_id("SYN-0001")}
    assert ingest_sql.call(SERVICE_FOLDER_SYNC, "SELECT ingest.finish_job($1, $2)", job, WORKER)
    assert seen_contracts(ingest_sql) == set()


@pytest.mark.parametrize("context", [None, user_id("admin"), user_id("reader")])
def test_t31_the_job_branch_needs_the_ingest_permission_of_the_context(
    ingest_sql: Sql, owner: Owner, context: UUID | None
) -> None:
    """A person's context (even read_all) gives the loader login nothing."""
    queue_job(owner, "SYN-0001")
    claim(ingest_sql)
    assert seen_contracts(ingest_sql, context) == set()


def test_t31_the_service_principal_holds_ingest_only(owner: Owner) -> None:
    rows = owner.run(
        ("app.user_roles", "app.role_permissions", "app.permissions"),
        "SELECT p.code FROM app.user_roles ur "
        "JOIN app.role_permissions rp ON rp.role_id = ur.role_id "
        "JOIN app.permissions p ON p.id = rp.permission_id WHERE ur.user_id = $1",
        SERVICE_FOLDER_SYNC,
    )
    assert [row["code"] for row in rows] == ["contract:ingest"]


def test_t17_the_loader_cannot_change_jobs_or_contracts(ingest_sql: Sql, owner: Owner) -> None:
    queue_job(owner, "SYN-0001")
    job = claim(ingest_sql)
    for statement, arguments in (
        ("UPDATE app.ingestion_jobs SET status = 'succeeded' WHERE id = $1", (job,)),
        ("UPDATE app.ingestion_jobs SET submitted_by = $1", (user_id("admin"),)),
        (
            "INSERT INTO app.ingestion_jobs (contract_id, city_id, document_id, content_sha256, "
            "kind, submitted_by) SELECT contract_id, city_id, document_id, content_sha256, "
            "'sync', submitted_by FROM app.ingestion_jobs WHERE id = $1",
            (job,),
        ),
        ("UPDATE app.contracts SET city_id = $1", (city_id("JEDDAH"),)),
        ("UPDATE app.contracts SET archived = true", ()),
        ("UPDATE app.contract_chunks SET text = 'x'", ()),
        ("DELETE FROM app.contract_chunks WHERE true", ()),
        ("DELETE FROM app.contract_pages WHERE true", ()),
        ("UPDATE app.contract_fields SET verified = true", ()),
        ("SELECT email FROM app.users", ()),
        ("SELECT * FROM app.audit_log", ()),
        ("SELECT authz.archive_contract($1, 'other')", (contract_id("SYN-0001"),)),
    ):
        error = ingest_sql.error(SERVICE_FOLDER_SYNC, statement, *arguments)
        assert isinstance(error, asyncpg.InsufficientPrivilegeError), (statement, error)


def test_t32_the_loader_cannot_mark_a_value_as_verified_by_a_person(
    ingest_sql: Sql, owner: Owner
) -> None:
    queue_job(owner, "SYN-0003")  # page 2 is OCR
    claim(ingest_sql)
    # verified_by is not among the loader's insertable columns.
    error = ingest_sql.error(
        SERVICE_FOLDER_SYNC,
        OCR_FIELD_WITH_VERIFIER,
        contract_id("SYN-0003"),
        user_id("admin"),
    )
    assert isinstance(error, asyncpg.InsufficientPrivilegeError)
    # verified = true without a person is refused by the table itself for OCR values.
    error = ingest_sql.error(
        SERVICE_FOLDER_SYNC,
        OCR_FIELD_VERIFIED,
        contract_id("SYN-0003"),
    )
    assert isinstance(error, asyncpg.CheckViolationError)
    # An unverified OCR value is what the loader writes.
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC):
        ingest_sql.execute(
            OCR_FIELD_UNVERIFIED,
            contract_id("SYN-0003"),
        )


def test_t36_a_move_during_a_running_job_keeps_access_and_new_rows_take_the_new_city(
    app_sql: Sql, ingest_sql: Sql, owner: Owner
) -> None:
    queue_job(owner, "SYN-0001")  # Riyadh
    job = claim(ingest_sql)
    assert (
        app_sql.call(
            user_id("admin"),
            "SELECT authz.move_contract($1, $2)",
            contract_id("SYN-0001"),
            city_id("JEDDAH"),
        )
        == "ok"
    )
    # The job followed the move (foreign key cascade); the loader still reaches the contract.
    assert seen_contracts(ingest_sql) == {contract_id("SYN-0001")}
    rows = owner.run(
        ("app.ingestion_jobs",), "SELECT city_id FROM app.ingestion_jobs WHERE id = $1", job
    )
    assert rows[0]["city_id"] == city_id("JEDDAH")
    # A row with the old city no longer matches the contract: refused by the foreign key.
    with (
        pytest.raises(asyncpg.ForeignKeyViolationError),
        ingest_sql.transaction(SERVICE_FOLDER_SYNC),
    ):
        insert_chunk(ingest_sql, "SYN-0001", city_id("RIYADH"))
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC, commit=True):
        insert_chunk(ingest_sql, "SYN-0001", city_id("JEDDAH"))
    # The city user of the new city sees the new chunk; the old city's user nothing of it.
    with app_sql.transaction(user_id("city_a")):  # Riyadh and Jeddah
        assert (
            app_sql.fetchval(
                "SELECT count(*) FROM app.contract_chunks WHERE contract_id = $1",
                contract_id("SYN-0001"),
            )
            == 2
        )
    with app_sql.transaction(user_id("city_b")):  # Dammam
        # SYN-0006 (two: its known search phrase, P-16 item F) and SYN-0007.
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_chunks") == 3
    assert ingest_sql.call(SERVICE_FOLDER_SYNC, "SELECT ingest.finish_job($1, $2)", job, WORKER)
    assert seen_contracts(ingest_sql) == set()


def test_t31_the_loader_writes_its_own_audit_rows_only(ingest_sql: Sql) -> None:
    for actor, expected in ((SERVICE_FOLDER_SYNC, None), (user_id("admin"), "refused")):
        error = ingest_sql.error(
            SERVICE_FOLDER_SYNC,
            "INSERT INTO app.audit_log (actor_user_id, action, outcome) "
            "VALUES ($1, 'ingest.probe', 'ok')",
            actor,
        )
        if expected is None:
            assert error is None
        else:
            assert isinstance(error, asyncpg.InsufficientPrivilegeError)
