"""The bootstrap tool's command line (P-13 scope 5); the database side is in tests/db."""

import argparse
import asyncio
import logging
import os

import pytest

from lease_rag.infrastructure import bootstrap

ADDRESS = "first.admin@example.invalid"


def test_the_administrator_command_needs_an_address_and_a_name() -> None:
    arguments = bootstrap.parse_arguments(
        ["administrator", "--email", ADDRESS, "--display-name", "First administrator"]
    )
    assert (arguments.command, arguments.email, arguments.display_name) == (
        "administrator",
        ADDRESS,
        "First administrator",
    )
    with pytest.raises(SystemExit) as error:
        bootstrap.parse_arguments(["administrator", "--email", ADDRESS])
    assert error.value.code == 2


@pytest.mark.parametrize("command", ["grant-read-all", "revoke-read-all"])
def test_the_read_all_commands_need_an_address(command: str) -> None:
    assert bootstrap.parse_arguments([command, "--email", ADDRESS]).command == command
    with pytest.raises(SystemExit):
        bootstrap.parse_arguments([command])


@pytest.mark.parametrize(("result", "code"), [("ok", 0), ("rejected:administrator_exists", 1)])
def test_main_exits_by_result_and_logs_the_code_only(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    result: str,
    code: int,
) -> None:
    async def fake_run(
        _settings: object, _arguments: argparse.Namespace, _temporary: str | None = None
    ) -> str:
        return result

    monkeypatch.setattr(bootstrap, "run", fake_run)
    monkeypatch.setattr(bootstrap, "BootstrapSettings", lambda: None)
    with caplog.at_level(logging.INFO):
        assert bootstrap.main(["grant-read-all", "--email", ADDRESS]) == code
    assert result in caplog.text
    assert ADDRESS not in caplog.text


def test_set_password_prints_the_temporary_password_once_and_logs_only_the_code(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    received: list[str | None] = []

    async def fake_run(
        _settings: object, _arguments: argparse.Namespace, temporary: str | None = None
    ) -> str:
        received.append(temporary)
        return "ok"

    monkeypatch.setattr(bootstrap, "run", fake_run)
    monkeypatch.setattr(bootstrap, "BootstrapSettings", lambda: None)
    read_end, write_end = os.pipe()  # stands in for /dev/tty
    monkeypatch.setattr(bootstrap, "_open_terminal", lambda: write_end)
    argv = ["set-password", "--email", ADDRESS, "--login-name", "first.admin"]
    with caplog.at_level(logging.INFO):
        assert bootstrap.main(argv) == 0
    temporary = received[0]
    assert temporary is not None
    assert len(temporary) == 20
    with os.fdopen(read_end) as terminal:  # main closed the write end
        shown = terminal.read()
    assert shown.count(temporary) == 1
    assert temporary not in "".join(capsys.readouterr())
    for secret in (temporary, ADDRESS, "first.admin"):
        assert secret not in caplog.text


def test_set_password_refuses_without_a_terminal_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    called: list[object] = []

    async def fake_run(*args: object) -> str:
        called.append(args)
        return "ok"

    monkeypatch.setattr(bootstrap, "run", fake_run)
    monkeypatch.setattr(bootstrap, "BootstrapSettings", lambda: None)
    monkeypatch.setattr(bootstrap.sys.stdout, "isatty", lambda: False)
    argv = ["set-password", "--email", ADDRESS, "--login-name", "first.admin"]
    with caplog.at_level(logging.DEBUG):
        assert bootstrap.main(argv) == 2
    assert called == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "terminal" in captured.err
    assert "password" not in caplog.text.replace("set-password", "")


def test_set_password_sends_only_a_hash_to_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[object, ...]] = []

    class FakeConnection:
        def transaction(self) -> "FakeConnection":
            return self

        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *_: object) -> None:
            return None

        async def fetchval(self, _statement: str, *values: object) -> str:
            sent.append(values)
            return "ok"

        async def close(self) -> None:
            return None

    async def fake_connect(*_: object, **__: object) -> FakeConnection:
        return FakeConnection()

    class FakeSettings:
        db_bootstrap_user = "lease_bootstrap"
        db_bootstrap_password = None

    monkeypatch.setattr(bootstrap, "connect", fake_connect)
    arguments = bootstrap.parse_arguments(
        ["set-password", "--email", ADDRESS, "--login-name", " First.Admin "]
    )
    result = asyncio.run(bootstrap.run(FakeSettings(), arguments, "temporary-value-xyz"))  # type: ignore[arg-type]
    assert result == "ok"
    email, login_name, hashed = sent[0]
    assert (email, login_name) == (ADDRESS, "first.admin")
    assert isinstance(hashed, str)
    assert hashed.startswith("$argon2id$")
    assert "temporary-value-xyz" not in hashed
