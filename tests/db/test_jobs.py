"""The command-line jobs on the real database: migrations, development seed, purge."""

import asyncio
import shutil
from pathlib import Path

import pytest
from dbsupport import ENV, SEEDED_USERS, Owner, Sql
from pydantic import SecretStr

from lease_rag.dev import seed
from lease_rag.infrastructure import bootstrap, migrate, purge, worker
from lease_rag.infrastructure.pg import MigratorSettings, WorkerSettings

MIGRATIONS = Path(__file__).parents[2] / "migrations"
JOB_VARIABLES = (
    "LEASE_DB_HOST",
    "LEASE_DB_PORT",
    "LEASE_DB_NAME",
    "LEASE_DB_MIGRATOR_PASSWORD",
    "LEASE_DB_MAINT_PASSWORD",
    "LEASE_DB_BOOTSTRAP_PASSWORD",
)


def migrator_settings() -> MigratorSettings:
    return MigratorSettings(
        db_host=ENV["LEASE_DB_HOST"],
        db_port=int(ENV.get("LEASE_DB_PORT", "5432")),
        db_name=ENV.get("LEASE_DB_NAME", "lease_rag"),
        db_sslmode="disable",
        db_migrator_password=SecretStr(ENV["LEASE_DB_MIGRATOR_PASSWORD"]),
    )


@pytest.fixture
def job_environment(monkeypatch: pytest.MonkeyPatch, owner: Owner) -> pytest.MonkeyPatch:
    for name in JOB_VARIABLES:
        if name in ENV:
            monkeypatch.setenv(name, ENV[name])
    monkeypatch.setenv("LEASE_DB_SSLMODE", "disable")
    return monkeypatch


def test_migrations_are_up_to_date_and_a_second_run_applies_nothing(owner: Owner) -> None:
    assert asyncio.run(migrate.run(migrator_settings(), MIGRATIONS)) == []


def test_the_bookkeeping_matches_the_folder(owner: Owner) -> None:
    files = migrate.load_migrations(MIGRATIONS)

    async def applied() -> dict[int, str]:
        connection = await migrate.connect(
            migrator_settings(),
            user="lease_migrator",
            password=migrator_settings().db_migrator_password,
            application_name="lease-tests",
        )
        try:
            async with connection.transaction():
                return await migrate._applied(connection)
        finally:
            await connection.close()

    assert asyncio.run(applied()) == {migration.version: migration.checksum for migration in files}


def test_a_changed_applied_migration_stops_the_runner(
    tmp_path: Path, job_environment: pytest.MonkeyPatch, app_sql: Sql
) -> None:
    folder = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, folder)
    target = folder / "0003_cities.sql"
    target.write_text(
        target.read_text(encoding="utf-8") + "\n-- edited after it was applied\n", encoding="utf-8"
    )
    job_environment.setenv("LEASE_MIGRATIONS_DIR", str(folder))
    assert migrate.main() == 1
    # ... and with a file gone
    shutil.rmtree(folder)
    shutil.copytree(MIGRATIONS, folder)
    last = sorted(folder.glob("*.sql"))[-1]
    last.unlink()
    assert migrate.main() == 1
    # Nothing was applied or changed.
    job_environment.setenv("LEASE_MIGRATIONS_DIR", str(MIGRATIONS))
    assert migrate.main() == 0
    with app_sql.transaction():
        assert app_sql.fetchval("SELECT count(*) FROM pg_catalog.pg_policies") == 111


def test_the_runtime_role_cannot_run_migrations(owner: Owner) -> None:
    """The runner becomes the owner with SET ROLE; the runtime login is not allowed to."""

    async def attempt() -> None:
        settings = migrator_settings()
        connection = await migrate.connect(
            settings,
            user="lease_app",
            password=SecretStr(ENV["LEASE_DB_APP_PASSWORD"]),
            application_name="lease-tests",
        )
        try:
            await migrate.apply_migrations(connection, migrate.load_migrations(MIGRATIONS))
        finally:
            await connection.close()

    with pytest.raises(Exception, match="permission denied to set role"):
        asyncio.run(attempt())


def test_the_seed_can_be_repeated(job_environment: pytest.MonkeyPatch, owner: Owner) -> None:
    job_environment.setenv("LEASE_ENVIRONMENT", "development")

    def counts() -> list[int]:
        # Users created by other tests (bootstrap) stay, deactivated: there is no DELETE path.
        users = owner.run(
            ("app.users",),
            "SELECT count(*) AS n FROM app.users WHERE id = ANY($1::uuid[]) OR is_service",
            SEEDED_USERS,
        )[0]["n"]
        return [users] + [
            owner.run((table,), statement)[0]["n"]
            for table, statement in (
                ("app.user_roles", "SELECT count(*) AS n FROM app.user_roles"),
                ("app.user_cities", "SELECT count(*) AS n FROM app.user_cities"),
                ("app.cities", "SELECT count(*) AS n FROM app.cities"),
                ("app.contracts", "SELECT count(*) AS n FROM app.contracts"),
                ("app.contract_pages", "SELECT count(*) AS n FROM app.contract_pages"),
                ("app.contract_documents", "SELECT count(*) AS n FROM app.contract_documents"),
                ("app.ingestion_jobs", "SELECT count(*) AS n FROM app.ingestion_jobs"),
                ("app.extraction_runs", "SELECT count(*) AS n FROM app.extraction_runs"),
                ("app.contract_fields", "SELECT count(*) AS n FROM app.contract_fields"),
                ("app.contract_chunks", "SELECT count(*) AS n FROM app.contract_chunks"),
            )
        ]

    before = counts()
    # 6 dev users + the service principal; 6 + the administrator's reader_all (OPEN-16) + the
    # service role; 10 contracts with one document, job, run and field each; 13 chunks (one
    # each, plus the known search phrase of SYN-0002, SYN-0004 and SYN-0006, P-16 item F).
    assert before == [7, 8, 4, 11, 10, 23, 10, 10, 10, 10, 13]
    assert seed.main() == 0
    assert seed.main() == 0
    assert counts() == before


def test_the_purge_job(job_environment: pytest.MonkeyPatch, owner: Owner) -> None:
    marker = owner.audit_marker()
    assert purge.main() == 0
    assert [row["action"] for row in owner.audit_since(marker)] == ["maint.purge"]


def test_the_bootstrap_tool_refuses_a_second_administrator(
    job_environment: pytest.MonkeyPatch,
) -> None:
    # The seeded administrator is active, so the first-administrator path is closed.
    argv = ["administrator", "--email", "second@example.invalid", "--display-name", "Second"]
    assert bootstrap.main(argv) == 1
    assert bootstrap.main(["grant-read-all", "--email", "nobody@example.invalid"]) == 1


def test_one_worker_run_purges_through_lease_maint(job_environment: pytest.MonkeyPatch) -> None:
    settings = WorkerSettings()

    async def once() -> int:
        return await worker.run_forever(
            lambda: purge.run(settings), 300, asyncio.Event(), max_runs=1
        )

    assert asyncio.run(once()) == 1
