"""Database access for the API process — the only module that holds the connection pool.

The pool logs in as ``lease_app`` (CLAUDE.md rule 12). There are exactly two ways to reach the
database from application code:

- ``Database.user_transaction(user_id)``: one transaction that begins by setting the user
  context with ``set_config('app.user_id', $1, true)`` (transaction-local, rule 7). It yields a
  ``UserTransaction``; repositories take one by signature, so no query on an application table
  can run without a user context.
- ``Database.auth``: the calls that happen before a user is known (login, session lookup).
  They are ``authz`` functions; ``lease_app`` has no table privilege that would let them be
  written as plain queries.

Every statement is a constant string with bind parameters (rule 9). asyncpg resets a connection
when it goes back to the pool (``RESET ALL`` and friends), as a second layer under the
transaction-local context.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

import asyncpg

from lease_rag.config import Settings

Row = Any  # an asyncpg Record: read columns by name


class UserTransaction:
    """A transaction whose user context is set. Created only by ``Database.user_transaction``."""

    def __init__(self, connection: Any, user_id: UUID) -> None:
        self._connection = connection
        self.user_id = user_id

    async def fetch(self, statement: str, *arguments: object) -> Sequence[Row]:
        rows: Sequence[Row] = await self._connection.fetch(statement, *arguments)
        return rows

    async def fetchrow(self, statement: str, *arguments: object) -> Row | None:
        return await self._connection.fetchrow(statement, *arguments)

    async def fetchval(self, statement: str, *arguments: object) -> Any:
        return await self._connection.fetchval(statement, *arguments)

    async def execute(self, statement: str, *arguments: object) -> None:
        await self._connection.execute(statement, *arguments)


class AuthGateway:
    """The pre-login calls. Each runs in its own short transaction, without a user context."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def _call(self, statement: str, *arguments: object, via: Any = None) -> Any:
        """In its own short transaction; or, with ``via`` (an open transaction that already
        holds a connection), in that one, so a request never waits for a second connection."""
        if via is not None:
            return await via.fetchval(statement, *arguments)
        async with self._pool.acquire() as connection, connection.transaction():
            return await connection.fetchval(statement, *arguments)

    async def resolve_login(self, external_subject: str) -> UUID | None:
        user_id: UUID | None = await self._call("SELECT authz.resolve_login($1)", external_subject)
        return user_id

    async def lockout_seconds(
        self, subject_hmac: bytes, max_failures: int, window: int, via: Any = None
    ) -> int:
        seconds = await self._call(
            "SELECT authz.check_auth_lockout($1, $2, $3)",
            subject_hmac,
            max_failures,
            window,
            via=via,
        )
        return int(seconds)

    async def source_lockout_seconds(
        self, source_hmac: bytes, max_failures: int, window: int, via: Any = None
    ) -> int:
        seconds = await self._call(
            "SELECT authz.check_source_lockout($1, $2, $3)",
            source_hmac,
            max_failures,
            window,
            via=via,
        )
        return int(seconds)

    async def record_failure(
        self,
        subject_hmac: bytes,
        source_hmac: bytes,
        max_failures: int,
        source_max_failures: int,
        window: int,
        circuit_threshold: int,
        circuit_window: int,
        via: Any = None,
    ) -> int:
        """Records one failure; returns the seconds the global circuit stays open (0: closed)."""
        seconds = await self._call(
            "SELECT authz.record_auth_failure($1, $2, $3, $4, $5, $6, $7)",
            subject_hmac,
            source_hmac,
            max_failures,
            source_max_failures,
            window,
            circuit_threshold,
            circuit_window,
            via=via,
        )
        return int(seconds)

    async def create_session(
        self, user_id: UUID, token_hash: bytes, absolute_seconds: int, idle_seconds: int
    ) -> bool:
        created = await self._call(
            "SELECT authz.create_session($1, $2, $3, $4)",
            user_id,
            token_hash,
            absolute_seconds,
            idle_seconds,
        )
        return bool(created)

    async def resolve_session(self, token_hash: bytes) -> UUID | None:
        """The session's user, and the idle expiry moved forward; None for anything invalid."""
        async with self._pool.acquire() as connection, connection.transaction():
            user_id: UUID | None = await connection.fetchval(
                "SELECT authz.resolve_session($1)", token_hash
            )
            if user_id is not None:
                await connection.execute("SELECT authz.touch_session($1)", token_hash)
            return user_id

    async def end_session(self, token_hash: bytes) -> None:
        await self._call("SELECT authz.end_session($1)", token_hash)

    async def password_credentials(self, login_name: str) -> "PasswordCredentials | None":
        """The stored hash of an active person's login name; None for every other case."""
        async with self._pool.acquire() as connection, connection.transaction():
            row = await connection.fetchrow(
                "SELECT user_id, password_hash, must_change FROM authz.password_credentials($1)",
                login_name,
            )
        if row is None:
            return None
        return PasswordCredentials(row["user_id"], row["password_hash"], row["must_change"])

    async def start_password_session(
        self,
        user_id: UUID,
        verified_hash: str,
        new_hash: str | None,
        token_hash: bytes,
        absolute_seconds: int,
        idle_seconds: int,
    ) -> bool:
        """One transaction: the credential row is locked and must still hold ``verified_hash``;
        then the optional rehash and the new session. A concurrent change or reset waits for it
        (and then ends this session too), so no session outlives the password it was made with."""
        async with self._pool.acquire() as connection, connection.transaction():
            if not await connection.fetchval(
                "SELECT authz.complete_password_login($1, $2)", user_id, verified_hash
            ):
                return False
            if new_hash is not None:
                await connection.fetchval(
                    "SELECT authz.rehash_password($1, $2, $3)", user_id, verified_hash, new_hash
                )
            return bool(
                await connection.fetchval(
                    "SELECT authz.create_session($1, $2, $3, $4)",
                    user_id,
                    token_hash,
                    absolute_seconds,
                    idle_seconds,
                )
            )


@dataclass(frozen=True)
class PasswordCredentials:
    """What the login needs from ``app.user_credentials``. Never logged."""

    user_id: UUID
    password_hash: str
    must_change: bool


# What every connection of the API's pool starts with; ``RESET ALL`` (asyncpg, when a connection
# goes back to the pool) returns to these values. ``jit = off`` (F-146): the plan PostgreSQL
# makes for an administrator's values of a list statement is estimated above ``jit_above_cost``,
# and compiling it took 0.7 to 3.0 s on each of the first five runs per connection, for a
# statement that runs in about 0.1 s. Measured 2026-12-29 on 1,038 contracts: without JIT the
# table, the chat tools and the hybrid search were as fast or faster for every kind of user.
# Set here and not on the role, so that it is the same in every environment and tested.
SERVER_SETTINGS: Final = {"application_name": "lease-api", "jit": "off"}


class Database:
    """The ``lease_app`` connection pool."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self.auth = AuthGateway(pool)

    @classmethod
    async def connect(cls, settings: Settings) -> "Database":
        if settings.db_host is None or settings.db_app_password is None:
            msg = "the database is not configured"
            raise RuntimeError(msg)
        pool = await asyncpg.create_pool(
            host=settings.db_host,
            port=settings.db_port,
            database=settings.db_name,
            user=settings.db_app_user,
            password=settings.db_app_password.get_secret_value(),
            ssl=settings.db_sslmode,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            timeout=10,
            command_timeout=10,
            server_settings=dict(SERVER_SETTINGS),
        )
        return cls(pool)

    async def close(self) -> None:
        await self._pool.close()

    async def is_ready(self) -> bool:
        """True when a connection can be taken and answers. Reads no table."""
        try:
            async with self._pool.acquire(timeout=2) as connection:
                return bool(await connection.fetchval("SELECT true"))
        except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
            return False

    @asynccontextmanager
    async def user_transaction(self, user_id: UUID) -> AsyncIterator[UserTransaction]:
        """One transaction acting as ``user_id``. The context is set first and ends with it.

        ``user_id`` must come from the verified server-side session, never from the request.
        """
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))
            yield UserTransaction(connection, user_id)
