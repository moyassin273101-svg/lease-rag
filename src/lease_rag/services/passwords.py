"""Passwords of the interim login (P-18, ADR-0012 addendum).

argon2id through ``argon2-cffi`` with the library's defaults (t=3, m=64 MiB, p=4: the second
recommended profile of RFC 9106). The database stores the PHC string only and never sees a
password. Nothing here logs a password, a hash or a login name.
"""

import secrets
import string
from dataclasses import dataclass
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH: Final = 12
MAX_LENGTH: Final = 128
TEMPORARY_LENGTH: Final = 20
LOGIN_NAME_PATTERN: Final = r"^[a-z0-9_.-]{3,64}$"
# No look-alike characters (0/O, 1/l/I), so a temporary password can be read out or copied.
_TEMPORARY_ALPHABET: Final = "".join(
    ch for ch in string.ascii_letters + string.digits if ch not in "0O1lI"
)

_HASHER: Final = PasswordHasher()
# Verified when there is no such user, so a missing user costs the same time as a wrong password
# (no user enumeration by timing). Its password is random and thrown away.
_DUMMY_HASH: Final = _HASHER.hash(secrets.token_urlsafe(32))


@dataclass(frozen=True)
class Verified:
    """The outcome of a verification. ``new_hash`` is set when the stored hash used old
    parameters and the password was right: the caller stores it."""

    ok: bool
    new_hash: str | None = None


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify(stored_hash: str | None, password: str) -> Verified:
    """Constant work whether or not a hash exists; never raises for a bad password or hash."""
    if stored_hash is None:
        _check(_DUMMY_HASH, password)
        return Verified(ok=False)
    if not _check(stored_hash, password):
        return Verified(ok=False)
    try:
        stale = _HASHER.check_needs_rehash(stored_hash)
    except InvalidHashError:
        stale = False
    return Verified(ok=True, new_hash=_HASHER.hash(password) if stale else None)


def _check(stored_hash: str, password: str) -> bool:
    try:
        return _HASHER.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def policy_refusal(new_password: str, login_name: str, current_password: str | None) -> str | None:
    """Why a new password is refused, or None. Length only, no composition rules (NIST SP
    800-63B); not the current password and not the login name."""
    if not MIN_LENGTH <= len(new_password) <= MAX_LENGTH:
        return "length"
    if current_password is not None and secrets.compare_digest(
        new_password.encode("utf-8"), current_password.encode("utf-8")
    ):
        return "unchanged"
    if new_password.strip().lower() == login_name.lower():
        return "login_name"
    return None


def temporary_password() -> str:
    """A random temporary password, shown once to the administrator."""
    return "".join(secrets.choice(_TEMPORARY_ALPHABET) for _ in range(TEMPORARY_LENGTH))
