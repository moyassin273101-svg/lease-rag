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
from lease_rag.infrastructure.db import AuthGateway, UserTransaction
from lease_rag.services import passwords

# The failed-login subject of the password login. Distinct from the development login's subjects.
LOCAL_SUBJECT_PREFIX = "local:"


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
    # The password login only: the user must replace a temporary password first.
    must_change_password: bool = False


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
        self._source_max_failures = settings.login_source_max_failures
        self._window = settings.login_failure_window_seconds
        self._circuit_threshold = settings.login_circuit_threshold
        self._circuit_window = settings.login_circuit_window_seconds
        self._absolute = settings.session_absolute_seconds
        self._idle = settings.session_idle_seconds
        self.hashing = passwords.HashingGate(
            settings.password_hash_concurrency, settings.password_hash_wait_seconds
        )

    def _digest(self, kind: str, value: str) -> bytes:
        # The failed-login counter never stores who was tried or from where, only keyed digests.
        # The kind prefix keeps a subject and an address with the same text apart.
        message = f"{kind}:{value}".encode()
        return hmac.new(self._hmac_key, message, hashlib.sha256).digest()

    async def login(
        self, authenticator: Authenticator, username: str, source_address: str
    ) -> LoginResult:
        """Unknown user, inactive user, and failed verification all end in the same failure.

        ``source_address`` comes from ``client_address`` (the socket peer, or a trusted proxy's
        header), never from a value the client chose freely.
        """
        subject_hmac = self._digest("subject", authenticator.subject_for(username))
        source_hmac = self._digest("source", source_address)
        locked_for = max(
            await self._gateway.lockout_seconds(subject_hmac, self._max_failures, self._window),
            await self._gateway.source_lockout_seconds(
                source_hmac, self._source_max_failures, self._window
            ),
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
        circuit_open_for = await self._gateway.record_failure(
            subject_hmac,
            source_hmac,
            self._max_failures,
            self._source_max_failures,
            self._window,
            self._circuit_threshold,
            self._circuit_window,
        )
        return LoginResult(retry_after_seconds=circuit_open_for)

    async def _locked_for(
        self, subject: str, source_address: str, via: UserTransaction | None = None
    ) -> tuple[bytes, bytes, int]:
        subject_hmac = self._digest("subject", subject)
        source_hmac = self._digest("source", source_address)
        locked_for = max(
            await self._gateway.lockout_seconds(
                subject_hmac, self._max_failures, self._window, via=via
            ),
            await self._gateway.source_lockout_seconds(
                source_hmac, self._source_max_failures, self._window, via=via
            ),
        )
        return subject_hmac, source_hmac, locked_for

    async def _failure(
        self, subject_hmac: bytes, source_hmac: bytes, via: UserTransaction | None = None
    ) -> int:
        return await self._gateway.record_failure(
            subject_hmac,
            source_hmac,
            self._max_failures,
            self._source_max_failures,
            self._window,
            self._circuit_threshold,
            self._circuit_window,
            via=via,
        )

    async def new_session_in(self, tx: UserTransaction, user_id: UUID) -> str:
        """A new session in the caller's transaction (after a password change ended all the
        user's sessions in it), so the change and the new session commit together."""
        session_value = secrets.token_urlsafe(32)
        created = await tx.fetchval(
            "SELECT authz.create_session($1, $2, $3, $4)",
            user_id,
            hash_session_value(session_value),
            self._absolute,
            self._idle,
        )
        if not created:
            msg = "the session could not be created"
            raise RuntimeError(msg)
        return session_value

    async def password_login(
        self,
        login_name: str,
        password: str,
        source_address: str,
        previous_session_value: str | None,
    ) -> LoginResult:
        """Username and password (P-18). Unknown user, inactive user, no password set and a wrong
        password all end in the same failure, after the same argon2 work (a dummy hash when
        there is no user). A session sent with the request is ended first (rotation)."""
        subject_hmac, source_hmac, locked_for = await self._locked_for(
            LOCAL_SUBJECT_PREFIX + login_name, source_address
        )
        if locked_for > 0:
            return LoginResult(retry_after_seconds=locked_for)

        credentials = await self._gateway.password_credentials(login_name)
        stored = None if credentials is None else credentials.password_hash
        verified = await self.hashing.run(passwords.verify, stored, password)
        if credentials is not None and verified.ok:
            await self.logout(previous_session_value)
            session_value = secrets.token_urlsafe(32)
            if await self._gateway.start_password_session(
                credentials.user_id,
                credentials.password_hash,
                verified.new_hash,
                hash_session_value(session_value),
                self._absolute,
                self._idle,
            ):
                return LoginResult(
                    session_value=session_value,
                    must_change_password=credentials.must_change,
                )
        return LoginResult(retry_after_seconds=await self._failure(subject_hmac, source_hmac))

    async def check_current_password(
        self,
        tx: UserTransaction,
        login_name: str,
        stored_hash: str,
        password: str,
        source_address: str,
    ) -> int | None:
        """Before a password change: None when the current password is right; else the seconds
        to wait (0: wrong, not locked). A wrong one counts as a failed login of that name.

        Runs in the request's transaction (``tx``): the request already holds a connection and
        never waits for a second one. The caller commits that transaction also on a refusal (it
        returns the error instead of raising it), so the failure is counted."""
        subject_hmac, source_hmac, locked_for = await self._locked_for(
            LOCAL_SUBJECT_PREFIX + login_name, source_address, via=tx
        )
        if locked_for > 0:
            return locked_for
        if (await self.hashing.run(passwords.verify, stored_hash, password)).ok:
            return None
        return await self._failure(subject_hmac, source_hmac, via=tx)

    async def user_for(self, session_value: str | None) -> UUID | None:
        """The user of a valid session. Also moves its idle expiry forward."""
        if not session_value or len(session_value) > 128:
            return None
        return await self._gateway.resolve_session(hash_session_value(session_value))

    async def logout(self, session_value: str | None) -> None:
        if session_value and len(session_value) <= 128:
            await self._gateway.end_session(hash_session_value(session_value))
