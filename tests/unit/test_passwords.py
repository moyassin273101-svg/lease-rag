"""P-18: argon2id hashing, verification, the password policy and temporary passwords."""

import secrets

import pytest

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
