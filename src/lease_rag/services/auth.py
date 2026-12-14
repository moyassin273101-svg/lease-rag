"""Authentication: who is asking. Nothing here decides what they may do.

``Authenticator`` is the seam for the identity provider (ADR-0012). It turns a login attempt
into the provider's subject for a user, or into nothing. Mapping that subject to an internal
user, the failed-login counter, and sessions are the same for every authenticator and live in
``SessionService``; authorization code never sees which authenticator was used.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from lease_rag.config import Settings
from lease_rag.dev.data import DEV_SUBJECT_PREFIX, USERS
from lease_rag.infrastructure.db import AuthGateway


class Authenticator(Protocol):
    """Verifies a login attempt and names the user at the identity provider."""

    def subject_for(self, username: str) -> str:
        """The external subject this attempt claims. Used to count failures; proves nothing."""
        ...

    async def authenticate(self, username: str) -> str | None:
        """The verified external subject, or None when verification fails."""
        ...


class DevAuthenticator:
    """Development only: a seeded user is chosen by name, with no password.

    Built only when ``LEASE_ENVIRONMENT=development`` and ``LEASE_DEV_AUTH=true`` (the settings
    refuse any other combination, so the process does not start).
    """

    def __init__(self) -> None:
        self._known = frozenset(user.username for user in USERS)

    def subject_for(self, username: str) -> str:
        return f"{DEV_SUBJECT_PREFIX}{username}"

    async def authenticate(self, username: str) -> str | None:
        return self.subject_for(username) if username in self._known else None


@dataclass(frozen=True)
class LoginResult:
    """Exactly one of: a new session value, a lockout, or a plain failure."""

    session_value: str | None = None
    retry_after_seconds: int = 0


def hash_session_value(session_value: str) -> bytes:
    """What the database stores and looks up: SHA-256 of the cookie value."""
    return hashlib.sha256(session_value.encode("utf-8")).digest()


class SessionService:
    """Login, session lookup, and logout, through the ``authz`` functions only."""

    def __init__(self, gateway: AuthGateway, settings: Settings) -> None:
        if settings.auth_hmac_key is None:
            msg = "auth_hmac_key is not configured"
            raise RuntimeError(msg)
        self._gateway = gateway
        self._hmac_key = settings.auth_hmac_key.get_secret_value().encode("utf-8")
        self._max_failures = settings.login_max_failures
        self._window = settings.login_failure_window_seconds
        self._absolute = settings.session_absolute_seconds
        self._idle = settings.session_idle_seconds

    def _subject_hmac(self, subject: str) -> bytes:
        # The failed-login counter never stores who was tried, only this keyed digest.
        return hmac.new(self._hmac_key, subject.encode("utf-8"), hashlib.sha256).digest()

    async def login(self, authenticator: Authenticator, username: str) -> LoginResult:
        """Unknown user, inactive user, and failed verification all end in the same failure."""
        subject_hmac = self._subject_hmac(authenticator.subject_for(username))
        locked_for = await self._gateway.lockout_seconds(
            subject_hmac, self._max_failures, self._window
        )
        if locked_for > 0:
            return LoginResult(retry_after_seconds=locked_for)

        subject = await authenticator.authenticate(username)
        user_id = None if subject is None else await self._gateway.resolve_login(subject)
        if user_id is not None:
            session_value = secrets.token_urlsafe(32)
            created = await self._gateway.create_session(
                user_id, hash_session_value(session_value), self._absolute, self._idle
            )
            if created:
                return LoginResult(session_value=session_value)
        await self._gateway.record_failure(subject_hmac, self._max_failures, self._window)
        return LoginResult()

    async def user_for(self, session_value: str | None) -> UUID | None:
        """The user of a valid session. Also moves its idle expiry forward."""
        if not session_value or len(session_value) > 128:
            return None
        return await self._gateway.resolve_session(hash_session_value(session_value))

    async def logout(self, session_value: str | None) -> None:
        if session_value and len(session_value) <= 128:
            await self._gateway.end_session(hash_session_value(session_value))
