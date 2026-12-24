"""The employee sheet (CSV) and the password file of the user import. Synthetic rows only."""

import csv
import os
import stat
from pathlib import Path

import pytest

from lease_rag.infrastructure.user_import import (
    PasswordFileRefused,
    inside_git_repository,
    main,
    open_password_file,
    parse_arguments,
    write_passwords,
)
from lease_rag.services.user_import import ALL_CITIES, RowError, parse

HEADER = "employee_number,name,cities,role\n"
RIYADH = "\u0627\u0644\u0631\u064a\u0627\u0636"
JEDDAH = "\u062c\u062f\u0629"


def sheet(*rows: str, bom: bool = False) -> bytes:
    return (("\ufeff" if bom else "") + HEADER + "".join(f"{r}\n" for r in rows)).encode()


def test_a_valid_sheet_with_a_byte_order_mark() -> None:
    employees, errors = parse(
        sheet(
            f"E1001,Synthetic One,{RIYADH}\u060c {JEDDAH},user",
            f"e1002,Synthetic Two,{ALL_CITIES},ADMIN",
            bom=True,
        )
    )
    assert errors == []
    first, second = employees
    assert (first.employee_number, first.role, first.all_cities, first.cities) == (
        "e1001",
        "user",
        False,
        (RIYADH, JEDDAH),
    )
    assert (second.role, second.all_cities, second.cities) == ("admin", True, ())


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        (f"12,Synthetic,{RIYADH},user", "bad_employee_number"),  # shorter than 3: not padded
        (f"e 1001,Synthetic,{RIYADH},user", "bad_employee_number"),
        (f"e1001,,{RIYADH},user", "bad_name"),
        (f"e1001,Synthetic,{RIYADH},owner", "unknown_role"),
        ("e1001,Synthetic,,user", "no_cities"),
        (f"e1001,Synthetic,{ALL_CITIES}\u060c{RIYADH},user", "all_cities_with_others"),
        (f"e1001,Synthetic,{RIYADH}\u060c{RIYADH},user", "bad_cities"),
        ("e1001,Synthetic,user", "wrong_column_count"),
    ],
)
def test_a_bad_row_is_named_by_row_number_and_reason(line: str, reason: str) -> None:
    employees, errors = parse(sheet(f"e2000,Synthetic,{RIYADH},user", line))
    assert employees == []  # all or nothing
    assert errors == [RowError(3, reason)]


def test_every_error_is_reported_and_no_row_is_returned() -> None:
    employees, errors = parse(
        sheet(f"e1001,A,{RIYADH},user", f"E1001,B,{RIYADH},user", f"x,C,{RIYADH},boss")
    )
    assert employees == []
    assert errors == [RowError(3, "duplicate"), RowError(4, "bad_employee_number")]


def test_a_wrong_header_or_encoding_is_refused() -> None:
    assert parse(b"number,name,cities,role\ne1001,A,x,user\n")[1] == [RowError(1, "bad_header")]
    assert parse(b"\xff\xfe" + HEADER.encode())[1] == [RowError(1, "not_utf8")]
    assert parse(HEADER.encode())[1] == [RowError(2, "no_rows")]


def test_a_row_the_csv_module_refuses_is_a_row_error_not_a_traceback() -> None:
    huge = "x" * (csv.field_size_limit() + 1)  # the default limit is kept
    good = "1001,Synthetic One,الكل,user\n"
    employees, errors = parse(f"{HEADER}{good}1002,{huge},الكل,user\n{good}".encode())
    assert employees == []
    assert errors == [RowError(3, "unreadable_row")]
    assert csv.field_size_limit() == 131072
    employees, errors = parse(f"employee_number,{huge}\n".encode())
    assert (employees, errors) == ([], [RowError(1, "unreadable_row")])


def test_an_error_names_no_employee() -> None:
    _, errors = parse(sheet(f"e1001,Synthetic Person,{RIYADH},boss"))
    assert "e1001" not in str(errors[0])
    assert "Synthetic" not in str(errors[0])


# ------------------------------------------------------------------------ the password file
def test_the_password_file_is_new_and_private(tmp_path: Path) -> None:
    path = tmp_path / "passwords.csv"
    descriptor = open_password_file(path)
    os.close(descriptor)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(PasswordFileRefused):
        open_password_file(path)  # never overwritten


def test_every_byte_of_the_password_file_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "passwords.csv"
    descriptor = open_password_file(path)
    real_write = os.write
    # The system may write less than it was given, without an error.
    monkeypatch.setattr(os, "write", lambda fd, data: real_write(fd, bytes(data[:5])))
    write_passwords(descriptor, {"e1001": "synthetic-one", "e1002": "synthetic-two"})
    os.close(descriptor)
    assert path.read_text() == (
        "employee_number,temporary_password\ne1001,synthetic-one\ne1002,synthetic-two\n"
    )
    descriptor = open_password_file(tmp_path / "second.csv")
    monkeypatch.setattr(os, "write", lambda _fd, _data: 0)
    with pytest.raises(OSError, match="could not be written"):
        write_passwords(descriptor, {"e1001": "synthetic-one"})
    os.close(descriptor)


def test_an_employee_keeps_the_row_of_the_file() -> None:
    employees, errors = parse(sheet("", "E1001,Synthetic One,\u0627\u0644\u0643\u0644,user"))
    assert errors == []
    assert [e.row for e in employees] == [3]  # row 2 is blank


def test_the_password_file_is_refused_inside_a_git_repository(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    inside = tmp_path / "sub" / "passwords.csv"
    inside.parent.mkdir()
    assert inside_git_repository(inside)
    with pytest.raises(PasswordFileRefused):
        open_password_file(inside)
    assert not inside.exists()


def test_a_real_run_needs_a_password_file_and_a_dry_run_takes_none() -> None:
    with pytest.raises(SystemExit):
        parse_arguments(["import-users", "x.csv", "--as", "adm"])
    with pytest.raises(SystemExit):
        parse_arguments(
            ["import-users", "x.csv", "--as", "adm", "--dry-run", "--password-file", "p"]
        )
    assert parse_arguments(["import-users", "x.csv", "--as", "adm", "--dry-run"]).dry_run


def test_a_sheet_with_errors_touches_neither_database_nor_password_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    employees = tmp_path / "employees.csv"
    employees.write_bytes(sheet(f"e1001,Synthetic Person,{RIYADH},boss"))
    passwords = tmp_path / "passwords.csv"
    # No settings and no database: the refusal comes before either is needed.
    code = main(["import-users", str(employees), "--as", "adm", "--password-file", str(passwords)])
    assert code == 1
    assert not passwords.exists()
    out = capsys.readouterr().out
    assert "row 2: unknown_role" in out
    assert "e1001" not in out


def test_a_nul_character_is_a_row_error() -> None:
    """The csv module accepts a NUL; the database's jsonb does not. Refused with the row."""
    employees, errors = parse(sheet(f"e1001,Synthetic\x00 Person,{RIYADH},user"))
    assert (employees, errors) == ([], [RowError(2, "unreadable_row")])
    employees, errors = parse(sheet(f"e1001,Synthetic Person,{RIYADH},user\x00"))
    assert (employees, errors) == ([], [RowError(2, "unreadable_row")])


def test_a_settings_error_never_shows_the_database_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pydantic import ValidationError

    from lease_rag.infrastructure.user_import import ImportSettings

    secret = "synthetic-not-a-real-password"  # noqa: S105
    for name in ("LEASE_DB_HOST", "LEASE_DB_PORT", "LEASE_DB_NAME", "LEASE_DB_SSLMODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LEASE_DB_APP_PASSWORD", secret)
    monkeypatch.setenv("LEASE_DB_PORT", "not-a-port")
    with pytest.raises(ValidationError) as raised:
        ImportSettings()
    assert secret not in str(raised.value)
    assert "not-a-port" not in str(raised.value)
    employees = tmp_path / "employees.csv"
    employees.write_bytes(sheet(f"e1001,Synthetic Person,{RIYADH},user"))
    passwords = tmp_path / "passwords.csv"
    code = main(["import-users", str(employees), "--as", "adm", "--password-file", str(passwords)])
    captured = capsys.readouterr()
    assert code == 2
    assert "db_host" in captured.err
    assert secret not in captured.err + captured.out
    assert not passwords.exists()


def _run_main_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, store_first: bool
) -> tuple[Path, type[Exception]]:
    import lease_rag.infrastructure.user_import as cli

    class ConnectionLost(Exception):
        pass

    async def run(*_arguments: object, store_passwords: object, **_options: object) -> None:
        if store_first:
            assert callable(store_passwords)
            store_passwords({"e1001": "synthetic-temporary-1"})
        raise ConnectionLost

    monkeypatch.setattr(cli, "run", run)
    employees = tmp_path / "employees.csv"
    employees.write_bytes(sheet(f"e1001,Synthetic Person,{RIYADH},user"))
    passwords = tmp_path / "passwords.csv"
    settings = cli.ImportSettings(db_host="db.invalid", db_app_password="synthetic")  # noqa: S106
    with pytest.raises(ConnectionLost):
        main(
            ["import-users", str(employees), "--as", "adm", "--password-file", str(passwords)],
            settings,
        )
    return passwords, ConnectionLost


def test_the_password_file_is_kept_when_the_result_of_the_commit_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The passwords were written, then the connection was lost: the transaction may have
    committed, and the file is then the only copy of the passwords."""
    passwords, _ = _run_main_with(tmp_path, monkeypatch, store_first=True)
    assert passwords.read_text(encoding="utf-8").count("e1001") == 1
    captured = capsys.readouterr()
    assert "password file was kept" in captured.err
    assert "synthetic-temporary-1" not in captured.err + captured.out


def test_the_empty_password_file_is_removed_when_nothing_was_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    passwords, _ = _run_main_with(tmp_path, monkeypatch, store_first=False)
    assert not passwords.exists()
