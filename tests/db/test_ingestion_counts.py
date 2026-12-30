"""The counts of the monitoring (migration 0039, docs/design/deployment-plan.md section 11)."""

import json
from typing import Final

import asyncpg
import pytest
from dbsupport import Owner, Sql

COUNTS: Final = "SELECT maint.ingestion_counts()"
LATEST: Final = (
    "SELECT count(*) FROM (SELECT DISTINCT ON (document_id) status FROM app.ingestion_jobs "
    "ORDER BY document_id, created_at DESC, id) j WHERE status = $1"
)


def counts(maint_sql: Sql) -> dict[str, int]:
    return dict(json.loads(maint_sql.fetchval(COUNTS)))


def test_the_counts_are_four_numbers(maint_sql: Sql) -> None:
    result = counts(maint_sql)
    assert set(result) == {"jobs_dead", "jobs_failed", "versions_attention", "page_image_bytes"}
    assert all(type(value) is int for value in result.values())


def test_a_document_counts_by_its_latest_job(maint_sql: Sql, owner: Owner) -> None:
    before = counts(maint_sql)
    job = owner.run(
        ("app.ingestion_jobs",),
        "SELECT DISTINCT ON (document_id) id, status "
        "FROM app.ingestion_jobs ORDER BY document_id, created_at DESC, id LIMIT 1",
    )[0]
    assert job["status"] == "succeeded"
    change = "UPDATE app.ingestion_jobs SET status = $2 WHERE id = $1 RETURNING 1"
    try:
        owner.run(("app.ingestion_jobs",), change, job["id"], "dead")
        assert counts(maint_sql)["jobs_dead"] == before["jobs_dead"] + 1
        owner.run(("app.ingestion_jobs",), change, job["id"], "failed")
        after = counts(maint_sql)
        assert after["jobs_failed"] == before["jobs_failed"] + 1
        assert after["jobs_dead"] == before["jobs_dead"]
    finally:
        owner.run(("app.ingestion_jobs",), change, job["id"], job["status"])
    assert counts(maint_sql) == before


def test_the_other_numbers_are_those_of_the_tables(maint_sql: Sql, owner: Owner) -> None:
    result = counts(maint_sql)
    size = owner.run(
        ("app.page_images",), "SELECT coalesce(sum(byte_size), 0)::bigint AS n FROM app.page_images"
    )
    assert result["page_image_bytes"] == size[0]["n"]


@pytest.mark.parametrize(
    "login", ["app_sql", "ingest_sql", "fetch_sql", "mover_sql", "bootstrap_sql"]
)
def test_no_other_login_reads_the_counts(login: str, request: pytest.FixtureRequest) -> None:
    sql: Sql = request.getfixturevalue(login)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        sql.fetchval(COUNTS)


@pytest.mark.parametrize("statement", [
    "SELECT status FROM app.ingestion_jobs",
    "SELECT attention FROM app.contract_documents",
    "SELECT byte_size FROM app.page_images",
])  # fmt: skip
def test_the_maintenance_login_still_reads_no_table(maint_sql: Sql, statement: str) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        maint_sql.fetch(statement)
