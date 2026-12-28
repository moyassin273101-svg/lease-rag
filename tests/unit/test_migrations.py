"""The migration runner's rules that need no database: file names, order, destructive content,
and the history check."""

import re
from pathlib import Path

import pytest

from lease_rag.infrastructure.migrate import (
    Migration,
    MigrationError,
    check_history,
    find_destructive_statements,
    load_migrations,
)

REPOSITORY_MIGRATIONS = Path(__file__).parents[2] / "migrations"


def write(directory: Path, name: str, sql: str = "CREATE TABLE app.t (id integer);") -> None:
    (directory / name).write_text(sql, encoding="utf-8", newline="\n")


@pytest.mark.parametrize(
    ("sql", "found"),
    [
        ("DROP TABLE app.contracts;", ["DROP"]),
        ("drop   policy p ON app.contracts;", ["DROP"]),
        ("ALTER TABLE app.contracts DROP COLUMN status;", ["DROP"]),
        ("TRUNCATE app.audit_log;", ["TRUNCATE"]),
        ("DELETE FROM app.contracts;", ["DELETE without WHERE"]),
        ("DELETE FROM app.a WHERE id = 1; DELETE FROM app.b;", ["DELETE without WHERE"]),
        ("DROP TABLE a; TRUNCATE b; DELETE FROM c;", ["DROP", "TRUNCATE", "DELETE without WHERE"]),
        # inside a function body it counts as well
        (
            "CREATE FUNCTION f() RETURNS void AS $$ BEGIN DELETE FROM app.t; END $$;",
            ["DELETE without WHERE"],
        ),
        ("DELETE FROM app.sessions s WHERE s.idle_expires_at <= now();", []),
        ("-- DROP TABLE app.contracts\nCREATE TABLE app.t (id integer);", []),
        ("/* TRUNCATE app.t */ CREATE TABLE app.t (id integer);", []),
        ("INSERT INTO app.permissions (description) VALUES ('may DROP TABLE and TRUNCATE');", []),
        ("CREATE TABLE app.dropbox (truncated boolean);", []),
    ],
)
def test_destructive_statements_are_found(sql: str, found: list[str]) -> None:
    assert find_destructive_statements(sql) == found


def test_destructive_migration_is_refused_unless_named_destructive(tmp_path: Path) -> None:
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "0002_cleanup.sql", "DROP TABLE app.t;")
    with pytest.raises(MigrationError, match=r"0002_cleanup\.sql contains DROP"):
        load_migrations(tmp_path)
    (tmp_path / "0002_cleanup.sql").rename(tmp_path / "0002_cleanup.destructive.sql")
    migrations = load_migrations(tmp_path)
    assert [migration.destructive_allowed for migration in migrations] == [False, True]


@pytest.mark.parametrize(
    "names",
    [
        ["0001_first.sql", "0003_third.sql"],  # gap
        ["0002_second.sql"],  # does not start at 1
        ["0001_first.sql", "0001_again.sql"],  # duplicate
        ["0001_first.sql", "second.sql"],
        ["0001_First.sql"],
        ["1_first.sql"],
    ],
)
def test_file_names_and_numbering_are_strict(tmp_path: Path, names: list[str]) -> None:
    for name in names:
        write(tmp_path, name)
    with pytest.raises(MigrationError):
        load_migrations(tmp_path)


def test_checksum_ignores_line_endings_only(tmp_path: Path) -> None:
    (tmp_path / "unix").mkdir()
    (tmp_path / "windows").mkdir()
    (tmp_path / "unix" / "0001_first.sql").write_bytes(b"CREATE TABLE app.t (\n  id integer\n);\n")
    (tmp_path / "windows" / "0001_first.sql").write_bytes(
        b"CREATE TABLE app.t (\r\n  id integer\r\n);\r\n"
    )
    unix = load_migrations(tmp_path / "unix")[0]
    windows = load_migrations(tmp_path / "windows")[0]
    assert unix.checksum == windows.checksum
    (tmp_path / "unix" / "0001_first.sql").write_bytes(b"CREATE TABLE app.t (\n  id bigint\n);\n")
    assert load_migrations(tmp_path / "unix")[0].checksum != unix.checksum


def _migration(version: int, checksum: str = "same") -> Migration:
    return Migration(
        version, f"{version:04d}_x.sql", "SELECT 1;", checksum, destructive_allowed=False
    )


def test_history_returns_what_is_pending() -> None:
    migrations = [_migration(1), _migration(2), _migration(3)]
    assert check_history(migrations, {}) == migrations
    assert check_history(migrations, {1: "same"}) == migrations[1:]
    assert check_history(migrations, {1: "same", 2: "same", 3: "same"}) == []


def test_a_changed_applied_migration_is_refused() -> None:
    with pytest.raises(MigrationError, match="changed after it was applied"):
        check_history([_migration(1, "edited"), _migration(2)], {1: "original"})


def test_a_missing_applied_migration_is_refused() -> None:
    with pytest.raises(MigrationError, match="missing from the folder"):
        check_history([_migration(1)], {1: "same", 2: "same"})


def test_a_migration_older_than_an_applied_one_is_refused() -> None:
    with pytest.raises(MigrationError, match="older than an applied migration"):
        check_history([_migration(1), _migration(2), _migration(3)], {1: "same", 3: "same"})


# Migrations allowed to DROP, each reviewed in docs/design/phase3b-plan.md section 3 (0021:
# docs/design/phase4-plan.md section 13; it replaces one CHECK constraint by a wider one and
# deletes nothing). A new destructive migration must be added here on purpose.
# 0037 (P-23, docs/design/p23-uploads-design.md section 5) drops one UNIQUE constraint, one
# index and one CHECK constraint and replaces each in the same file; it deletes no data.
APPROVED_DESTRUCTIVE = {
    "0009_contract_archiving.destructive.sql",
    "0010_documents_and_pages.destructive.sql",
    "0015_authz_functions.destructive.sql",
    "0021_search_rate_limit.destructive.sql",
    "0037_uploads.destructive.sql",
}
# Migrations that lift FORCE to load reference data and set it again in the same transaction.
# 0033 adds one row to app.permissions and one to app.role_permissions (contract:confirm_terms
# for the administrator role), as 0013 did for the first catalogue.
# 0036 adds two permissions, the role contract_uploader and three role_permissions rows
# (P-23, OPEN-31), in the same way; FORCE is set again in the same file.
APPROVED_FORCE_LIFT = {
    "0013_reference_data.sql",
    "0033_confirm_terms.sql",
    "0036_contract_details_upload_right.sql",
}


def test_the_repository_migrations_load_and_only_approved_ones_are_destructive() -> None:
    migrations = load_migrations(REPOSITORY_MIGRATIONS)
    assert [migration.version for migration in migrations] == list(range(1, len(migrations) + 1))
    assert len(migrations) >= 18
    assert {m.name for m in migrations if m.destructive_allowed} == APPROVED_DESTRUCTIVE


def _normalized(sql: str) -> str:
    statements = "\n".join(line.split("--")[0] for line in sql.splitlines())
    return " ".join(statements.lower().split())


def test_an_approved_force_lift_sets_force_again_on_every_table() -> None:
    for migration in load_migrations(REPOSITORY_MIGRATIONS):
        if migration.name not in APPROVED_FORCE_LIFT:
            continue
        text = _normalized(migration.sql)
        lifted = re.findall(r"alter table (app\.\w+) no force row level security", text)
        assert lifted
        for table in lifted:
            # FORCE again after the last lift of that table.
            last_lift = text.rindex(f"alter table {table} no force row level security")
            assert f"alter table {table} force row level security" in text[last_lift:], table


def test_the_repository_migrations_never_weaken_rls() -> None:
    """Rules of the prompt, checked on the text: no USING (true), no session-level SET of the
    context, no BYPASSRLS, no NO FORCE, no DISABLE."""
    for migration in load_migrations(REPOSITORY_MIGRATIONS):
        text = _normalized(migration.sql)
        forbidden_here = (
            "using (true)",
            "with check (true)",
            "bypassrls",
            "disable row level security",
            "set app.user_id",
            "set session",
            "to public",
        )
        if migration.name not in APPROVED_FORCE_LIFT:
            forbidden_here = (*forbidden_here, "no force row level security")
        for forbidden in forbidden_here:
            assert forbidden not in text, (migration.name, forbidden)


def test_two_migrations_with_one_number_are_refused(tmp_path: Path) -> None:
    """Two stacked branches can each add the same number (P-16: 0027 twice); the runner refuses
    the folder, and the repository's own folder has every number once."""
    write(tmp_path, "0001_first.sql")
    write(tmp_path, "0002_one.sql")
    write(tmp_path, "0002_other.sql")
    with pytest.raises(MigrationError, match="duplicates"):
        load_migrations(tmp_path)
    numbers = [path.name[:4] for path in REPOSITORY_MIGRATIONS.glob("*.sql")]
    assert len(numbers) == len(set(numbers))


@pytest.mark.parametrize("name", ["003\u0662_x.sql", "000\u0662_second.sql"])
def test_a_migration_number_with_non_ascii_digits_is_refused(tmp_path: Path, name: str) -> None:
    # "\d" also matches Arabic-Indic digits; int() would read "000٢" as version 2.
    write(tmp_path, "0001_first.sql")
    write(tmp_path, name)
    with pytest.raises(MigrationError, match="unexpected migration file name"):
        load_migrations(tmp_path)
