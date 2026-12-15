"""The bootstrap tool's command line (P-13 scope 5); the database side is in tests/db."""

import argparse
import logging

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
    async def fake_run(_settings: object, _arguments: argparse.Namespace) -> str:
        return result

    monkeypatch.setattr(bootstrap, "run", fake_run)
    monkeypatch.setattr(bootstrap, "BootstrapSettings", lambda: None)
    with caplog.at_level(logging.INFO):
        assert bootstrap.main(["grant-read-all", "--email", ADDRESS]) == code
    assert result in caplog.text
    assert ADDRESS not in caplog.text
