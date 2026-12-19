"""A two-connection harness for concurrency tests (P-16 item G, F-110).

``interleave`` runs two calls in two transactions on two connections, in a fixed order that
the database confirms: the first call runs and keeps its transaction open; the second starts
and the harness waits until PostgreSQL reports it waiting for a lock (``pg_stat_activity``);
only then does the first commit. Without the wait the order would be whatever the scheduler
chose, and a test would pass without the interleaving it claims to test.

``blocked_on_lock`` is also used on its own, for code (the loader) that opens its own
transactions.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

import asyncpg
from dbsupport import ENV, LOGINS

WAIT_SECONDS: Final = 20.0
_WAITING: Final = "SELECT wait_event_type = 'Lock' FROM pg_catalog.pg_stat_activity WHERE pid = $1"


@dataclass(frozen=True)
class Call:
    """One statement as one user, answered with a single value (an ``authz`` function)."""

    user: UUID | None
    statement: str
    arguments: tuple[object, ...] = ()


@dataclass(frozen=True)
class Interleaving:
    first: Any
    second: Any
    # The second call waited for a lock the first held (always checked by ``interleave``).
    second_waited: bool


async def connect(login: str) -> Any:
    user, password_variable = LOGINS[login]
    return await asyncpg.connect(
        host=ENV["LEASE_DB_HOST"],
        port=int(ENV.get("LEASE_DB_PORT", "5432")),
        database=ENV.get("LEASE_DB_NAME", "lease_rag"),
        user=user,
        password=ENV[password_variable],
        ssl="disable",
        timeout=10,
        server_settings={"application_name": "lease-tests-concurrency"},
    )


async def blocked_on_lock(observer: Any, pid: int, task: Awaitable[Any] | None = None) -> bool:
    """True once backend ``pid`` waits for a lock; False if ``task`` ends first or time runs
    out. ``observer`` is any other open connection."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_SECONDS
    while loop.time() < deadline:
        if await observer.fetchval(_WAITING, pid):
            return True
        if isinstance(task, asyncio.Future) and task.done():
            return False
        await asyncio.sleep(0.02)
    return False


async def _begin(connection: Any, user: UUID | None) -> Any:
    transaction = connection.transaction()
    await transaction.start()
    await connection.execute(
        "SELECT set_config('app.user_id', $1, true)", "" if user is None else str(user)
    )
    return transaction


async def connections(stack: contextlib.AsyncExitStack, login: str, count: int) -> list[Any]:
    """``count`` connections, each closed by ``stack`` as soon as it is open, so a failure while
    opening the next one leaves none behind (review of #26)."""
    opened = []
    for _ in range(count):
        connection = await connect(login)
        stack.push_async_callback(connection.close)
        opened.append(connection)
    return opened


async def _interleave(login: str, first: Call, second: Call) -> Interleaving:
    async with contextlib.AsyncExitStack() as stack:
        a, b, observer = await connections(stack, login, 3)
        ta = await _begin(a, first.user)
        first_result = await a.fetchval(first.statement, *first.arguments)
        tb = await _begin(b, second.user)
        pending = asyncio.ensure_future(b.fetchval(second.statement, *second.arguments))
        waited = await blocked_on_lock(observer, b.get_server_pid(), pending)
        await ta.commit()
        second_result = await pending
        await tb.commit()
        return Interleaving(first_result, second_result, waited)


def interleave(
    run: Callable[[Awaitable[Interleaving]], Interleaving],
    first: Call,
    second: Call,
    login: str = "app",
) -> Interleaving:
    """``first`` then ``second`` as described above; ``run`` drives the test's event loop."""
    return run(_interleave(login, first, second))
