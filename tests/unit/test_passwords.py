"""P-18: argon2id hashing, verification, the password policy and temporary passwords."""

import asyncio
import secrets
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lease_rag.api.errors import register_exception_handlers
from lease_rag.config import Settings
from lease_rag.services import passwords


def test_a_hash_is_argon2id_and_verifies_only_the_right_password() -> None:
    password = secrets.token_urlsafe(16)
    stored = passwords.hash_password(password)
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert password not in stored
    assert passwords.verify(stored, password) == passwords.Verified(ok=True)
    assert passwords.verify(stored, password + "x").ok is False


def test_two_hashes_of_one_password_differ() -> None:
    password = secrets.token_urlsafe(16)
    assert passwords.hash_password(password) != passwords.hash_password(password)


@pytest.mark.parametrize("stored", [None, "", "not-a-hash", "$argon2id$v=19$broken"])
def test_a_missing_or_broken_hash_is_a_plain_refusal(stored: str | None) -> None:
    assert passwords.verify(stored, "whatever-password") == passwords.Verified(ok=False)


def test_no_hash_still_verifies_the_dummy(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    original = passwords._check

    def spy(stored_hash: str, password: str) -> bool:
        seen.append(stored_hash)
        return original(stored_hash, password)

    monkeypatch.setattr(passwords, "_check", spy)
    passwords.verify(None, "whatever-password")
    assert seen == [passwords._DUMMY_HASH]


def test_a_hash_with_old_parameters_is_replaced_after_a_right_password() -> None:
    from argon2 import PasswordHasher

    password = secrets.token_urlsafe(16)
    old = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1).hash(password)
    verified = passwords.verify(old, password)
    assert verified.ok
    assert verified.new_hash is not None
    assert verified.new_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert passwords.verify(old, "wrong").new_hash is None


@pytest.mark.parametrize(
    ("new", "login", "current", "reason"),
    [
        ("a" * 11, "user.a", None, "length"),
        ("a" * 129, "user.a", None, "length"),
        ("same-password-123", "user.a", "same-password-123", "unchanged"),
        ("User.Name.Long", "user.name.long", None, "login_name"),
        ("a" * 12, "user.a", None, None),
        ("long enough phrase", "user.a", "something-else-1", None),
    ],
)
def test_the_policy_is_length_not_current_not_login_name(
    new: str, login: str, current: str | None, reason: str | None
) -> None:
    assert passwords.policy_refusal(new, login, current) == reason


def test_a_temporary_password_is_random_long_and_readable() -> None:
    made = {passwords.temporary_password() for _ in range(50)}
    assert len(made) == 50
    for value in made:
        assert len(value) == passwords.TEMPORARY_LENGTH
        assert not set(value) & set("0O1lI")
        assert value.isalnum()


def test_password_login_needs_a_database() -> None:
    with pytest.raises(ValueError, match="password_login needs a configured database"):
        Settings(password_login=True)


# --- The argon2 concurrency cap (P-18 follow-up) ---------------------------------------------


def _blocking(gate_open: threading.Event, active: list[int], peak: list[int]) -> str:
    active[0] += 1
    peak[0] = max(peak[0], active[0])
    gate_open.wait(5)
    active[0] -= 1
    return "done"


def test_no_more_than_the_limit_run_at_once() -> None:
    async def scenario() -> list[str]:
        gate = passwords.HashingGate(limit=2, wait_seconds=5)
        release, active, peak = threading.Event(), [0], [0]
        tasks = [asyncio.create_task(gate.run(_blocking, release, active, peak)) for _ in range(5)]
        await asyncio.sleep(0.2)
        assert peak[0] == 2
        release.set()
        return await asyncio.gather(*tasks)

    assert asyncio.run(scenario()) == ["done"] * 5


def test_a_request_that_waits_too_long_is_refused_and_the_check_does_not_run() -> None:
    called: list[str] = []

    async def scenario() -> None:
        gate = passwords.HashingGate(limit=1, wait_seconds=0.1)
        release, active, peak = threading.Event(), [0], [0]
        holder = asyncio.create_task(gate.run(_blocking, release, active, peak))
        await asyncio.sleep(0.05)
        with pytest.raises(passwords.HashingBusy):
            await gate.run(called.append, "verify")
        release.set()
        await holder

    asyncio.run(scenario())
    assert called == []


def test_a_cancelled_request_keeps_its_slot_until_the_thread_ends() -> None:
    async def scenario() -> None:
        gate = passwords.HashingGate(limit=1, wait_seconds=0.1)
        release, active, peak = threading.Event(), [0], [0]
        holder = asyncio.create_task(gate.run(_blocking, release, active, peak))
        await asyncio.sleep(0.05)
        holder.cancel()
        await asyncio.sleep(0.05)
        assert active[0] == 1  # the thread still works: its memory is still in use
        with pytest.raises(passwords.HashingBusy):
            await gate.run(str, "next")
        release.set()
        await asyncio.sleep(0.1)
        assert await gate.run(str, "next") == "next"

    asyncio.run(scenario())


def test_a_full_gate_answers_a_neutral_503() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/auth/login")
    async def busy() -> None:
        raise passwords.HashingBusy

    with TestClient(app) as client:
        response = client.post("/auth/login")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    error = response.json()["error"]
    assert (error["code"], error["message"]) == ("service_unavailable", "Service Unavailable")
    assert set(error) == {"code", "message", "request_id"}
