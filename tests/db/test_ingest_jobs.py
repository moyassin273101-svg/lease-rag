"""The job life cycle (ARCH-9) through the ``ingest`` functions; T22, T30 (part), T17 (part).

Only ``lease_ingest`` executes these functions; they change job state and read no contract data.
Every transition is audited without an actor (the service acts, not a person).
"""

import time
from typing import Final
from uuid import UUID

import asyncpg
import pytest
from dbsupport import Owner, Sql, queue_job, user_id

from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC

WORKER: Final = "worker-1"
OTHER: Final = "worker-2"
CLAIM: Final = "SELECT ingest.claim_job($1, $2)"
HEARTBEAT: Final = "SELECT ingest.heartbeat_job($1, $2, $3)"
FINISH: Final = "SELECT ingest.finish_job($1, $2)"
FAIL: Final = "SELECT ingest.fail_job($1, $2, $3, $4)"


def job_row(owner: Owner, job: UUID) -> dict[str, object]:
    rows = owner.run(
        ("app.ingestion_jobs",),
        "SELECT status, attempts, claimed_by, lease_expires_at IS NOT NULL AS leased, "
        "last_error_class, available_at > now() AS backed_off FROM app.ingestion_jobs "
        "WHERE id = $1",
        job,
    )
    return dict(rows[0])


def call(sql: Sql, statement: str, *arguments: object) -> object:
    return sql.call(SERVICE_FOLDER_SYNC, statement, *arguments)


def test_a_finish_after_the_lease_ended_is_refused_inside_a_long_transaction(
    ingest_sql: Sql, owner: Owner
) -> None:
    """The lease is checked against the wall clock, not the start of the load's transaction: a
    load that waited (for the contract's lock) past its lease is not accepted (review of #20)."""
    job = queue_job(owner, "SYN-0001")
    assert call(ingest_sql, CLAIM, WORKER, 300) == job
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC):
        started = ingest_sql.fetchval("SELECT now()")
        # The lease ends one second after the transaction started (shorter than any lease a
        # worker can ask for), and the finish comes after that.
        owner.run(
            ("app.ingestion_jobs",),
            "UPDATE app.ingestion_jobs SET lease_expires_at = clock_timestamp() + interval '1 s' "
            "WHERE id = $1 RETURNING id",
            job,
        )
        time.sleep(1.5)
        assert ingest_sql.fetchval("SELECT now()") == started  # still the same transaction
        assert ingest_sql.fetchval(FINISH, job, WORKER) is False
    assert job_row(owner, job)["status"] == "running"


def test_claim_heartbeat_finish(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0001")
    marker = owner.audit_marker()
    assert call(ingest_sql, CLAIM, WORKER, 300) == job
    assert job_row(owner, job) == {
        "status": "running",
        "attempts": 1,
        "claimed_by": WORKER,
        "leased": True,
        "last_error_class": None,
        "backed_off": False,
    }
    assert call(ingest_sql, CLAIM, OTHER, 300) is None  # nothing else to do
    assert call(ingest_sql, HEARTBEAT, job, WORKER, 600) is True
    assert call(ingest_sql, HEARTBEAT, job, OTHER, 600) is False  # not its job
    assert call(ingest_sql, FINISH, job, OTHER) is False
    assert call(ingest_sql, FINISH, job, WORKER) is True
    assert job_row(owner, job)["status"] == "succeeded"
    assert call(ingest_sql, FINISH, job, WORKER) is False  # finished once
    audit = owner.audit_since(marker)
    assert [(row["action"], row["outcome"], row["actor_user_id"]) for row in audit] == [
        ("job.claim", "ok", None),
        ("job.finish", "ok", None),
    ]
    assert all(row["target_id"] == str(job) for row in audit)
    assert audit[0]["detail"] == {"worker": WORKER, "attempt": 1}


def test_t22_an_integrity_mismatch_is_final(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0002")
    call(ingest_sql, CLAIM, WORKER, 300)
    assert call(ingest_sql, FAIL, job, WORKER, "integrity_mismatch", True) == "integrity_mismatch"
    row = job_row(owner, job)
    assert (row["status"], row["claimed_by"], row["leased"]) == ("integrity_mismatch", None, False)
    assert call(ingest_sql, CLAIM, WORKER, 300) is None  # not retried


def test_retryable_failures_back_off_until_the_job_is_dead(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0004", max_attempts=2)
    call(ingest_sql, CLAIM, WORKER, 300)
    assert call(ingest_sql, FAIL, job, WORKER, "ocr_timeout", True) == "queued"
    row = job_row(owner, job)
    assert (row["status"], row["backed_off"], row["last_error_class"]) == (
        "queued",
        True,
        "ocr_timeout",
    )
    assert call(ingest_sql, CLAIM, WORKER, 300) is None  # not before its back-off
    owner.run(
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET available_at = now() WHERE id = $1 RETURNING 1",
        job,
    )
    assert call(ingest_sql, CLAIM, WORKER, 300) == job
    assert call(ingest_sql, FAIL, job, WORKER, "ocr_timeout", True) == "dead"
    assert job_row(owner, job)["attempts"] == 2


def test_a_non_retryable_failure_is_final(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0005")
    call(ingest_sql, CLAIM, WORKER, 300)
    assert call(ingest_sql, FAIL, job, WORKER, "unreadable_pdf", False) == "failed"
    assert call(ingest_sql, FAIL, job, WORKER, "unreadable_pdf", False) is None


def test_an_expired_lease_is_reclaimed_and_exhausted_jobs_die(
    ingest_sql: Sql, owner: Owner
) -> None:
    job = queue_job(owner, "SYN-0006", max_attempts=1)
    call(ingest_sql, CLAIM, WORKER, 300)
    owner.run(
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET lease_expires_at = now() - interval '1 second' "
        "WHERE id = $1 RETURNING 1",
        job,
    )
    # The dead worker can no longer act on it.
    assert call(ingest_sql, HEARTBEAT, job, WORKER, 300) is False
    assert call(ingest_sql, FINISH, job, WORKER) is False
    marker = owner.audit_marker()
    # Its single attempt is used: the next claim marks it dead instead of running it again.
    assert call(ingest_sql, CLAIM, OTHER, 300) is None
    row = job_row(owner, job)
    assert (row["status"], row["last_error_class"]) == ("dead", "lease_expired")
    assert [row["action"] for row in owner.audit_since(marker)] == ["job.dead"]


def test_a_reclaimed_job_goes_to_the_new_worker(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0007")
    call(ingest_sql, CLAIM, WORKER, 300)
    owner.run(
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET lease_expires_at = now() - interval '1 second' "
        "WHERE id = $1 RETURNING 1",
        job,
    )
    assert call(ingest_sql, CLAIM, OTHER, 300) == job
    row = job_row(owner, job)
    assert (row["claimed_by"], row["attempts"]) == (OTHER, 2)
    assert call(ingest_sql, FINISH, job, WORKER) is False
    assert call(ingest_sql, FINISH, job, OTHER) is True


@pytest.mark.parametrize(
    ("statement", "arguments"),
    [
        (CLAIM, ("bad worker!", 300)),
        (CLAIM, ("", 300)),
        (CLAIM, (WORKER, 29)),
        (CLAIM, (WORKER, 3601)),
        (CLAIM, (None, 300)),
        (HEARTBEAT, (UUID(int=1), WORKER, 10)),
        (FAIL, (UUID(int=1), WORKER, "Has Spaces", True)),
        (FAIL, (UUID(int=1), WORKER, "ocr_timeout", None)),
    ],
)
def test_arguments_are_validated(
    ingest_sql: Sql, statement: str, arguments: tuple[object, ...]
) -> None:
    error = ingest_sql.error(SERVICE_FOLDER_SYNC, statement, *arguments)
    assert isinstance(error, asyncpg.InvalidParameterValueError), error


def test_t30_one_open_job_per_content(owner: Owner) -> None:
    queue_job(owner, "SYN-0008")
    with pytest.raises(asyncpg.UniqueViolationError):
        queue_job(owner, "SYN-0008")


def test_t17_only_the_loader_executes_the_job_functions(app_sql: Sql, maint_sql: Sql) -> None:
    for sql in (app_sql, maint_sql):
        for statement, arguments in (
            (CLAIM, (WORKER, 300)),
            (FINISH, (UUID(int=1), WORKER)),
            ("SELECT ingest._audit('job.claim', 'ok', NULL, NULL)", ()),
        ):
            error = sql.error(user_id("admin"), statement, *arguments)
            assert isinstance(
                error, asyncpg.InsufficientPrivilegeError | asyncpg.InvalidSchemaNameError
            ), statement


def test_the_loader_sees_open_jobs_only(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0001")
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC):
        ids = [row["id"] for row in ingest_sql.fetch("SELECT id FROM app.ingestion_jobs")]
    # The ten finished seeded jobs are not visible; the queued one is.
    assert ids == [job]
    with ingest_sql.transaction(user_id("admin")):
        assert ingest_sql.fetchval("SELECT count(*) FROM app.ingestion_jobs") == 0
