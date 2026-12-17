"""At least one active person can manage users, also when two managers act at the same time.

Two connections as ``lease_app`` (the runtime role), in one event loop: the first transaction is
left open while the second one starts, so the two changes really overlap (review of #21).
"""

import asyncio
import os
from typing import Any, Final

import asyncpg
from dbsupport import Owner, role_id, user_id

ENV: Final = os.environ
ADMIN: Final = user_id("admin")
SECOND: Final = user_id("reader")
DEACTIVATE: Final = "SELECT authz.update_user($1, false, NULL)"
REVOKE_ROLE: Final = "SELECT authz.revoke_role($1, $2)"


async def _app_connection() -> Any:
    return await asyncpg.connect(
        host=ENV["LEASE_DB_HOST"],
        port=int(ENV.get("LEASE_DB_PORT", "5432")),
        database=ENV.get("LEASE_DB_NAME", "lease_rag"),
        user="lease_app",
        password=ENV["LEASE_DB_APP_PASSWORD"],
        ssl="disable",
        timeout=10,
    )


async def _overlap(first: tuple[Any, ...], second: tuple[Any, ...]) -> tuple[str, str, bool]:
    """``first`` = (actor, statement, *arguments) runs and stays uncommitted while ``second``
    starts; then the first commits and the second finishes. Returns both answers and whether
    the second had to wait for the first."""
    a, b = await _app_connection(), await _app_connection()
    try:
        tx_a = a.transaction()
        await tx_a.start()
        await a.execute("SELECT set_config('app.user_id', $1, true)", str(first[0]))
        answer_a = await a.fetchval(first[1], *first[2:])

        async def run_b() -> str:
            async with b.transaction():
                await b.execute("SELECT set_config('app.user_id', $1, true)", str(second[0]))
                return str(await b.fetchval(second[1], *second[2:]))

        task = asyncio.create_task(run_b())
        await asyncio.sleep(0.5)
        waited = not task.done()
        await tx_a.commit()
        answer_b = await asyncio.wait_for(task, timeout=10)
        return str(answer_a), answer_b, waited
    finally:
        await a.close()
        await b.close()


def _second_manager(owner: Owner) -> None:
    owner.run(
        ("app.user_roles",),
        "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2) RETURNING user_id",
        SECOND,
        role_id("administrator"),
    )


def _active_managers(owner: Owner) -> int:
    (row,) = owner.run(
        ("app.users", "app.user_roles", "app.role_permissions", "app.permissions"),
        "SELECT count(DISTINCT u.id) AS n FROM app.users u "
        "JOIN app.user_roles ur ON ur.user_id = u.id "
        "JOIN app.role_permissions rp ON rp.role_id = ur.role_id "
        "JOIN app.permissions p ON p.id = rp.permission_id "
        "WHERE u.is_active AND NOT u.is_service AND p.code = 'user:manage'",
    )
    return int(row["n"])


def test_two_managers_who_deactivate_each_other_at_once_leave_one_active(
    owner: Owner, loop: asyncio.AbstractEventLoop
) -> None:
    _second_manager(owner)
    assert _active_managers(owner) == 2
    first, second, waited = loop.run_until_complete(
        _overlap((ADMIN, DEACTIVATE, SECOND), (SECOND, DEACTIVATE, ADMIN))
    )
    # The second waited for the first, then found its own actor inactive.
    assert waited
    assert (first, second) == ("ok", "denied:no_actor")
    assert _active_managers(owner) == 1


def test_a_deactivation_and_a_role_removal_at_once_leave_one_manager(
    owner: Owner, loop: asyncio.AbstractEventLoop
) -> None:
    """The other path that takes user management away runs under the same lock."""
    _second_manager(owner)
    first, second, waited = loop.run_until_complete(
        _overlap(
            (ADMIN, DEACTIVATE, SECOND),
            (SECOND, REVOKE_ROLE, ADMIN, role_id("administrator")),
        )
    )
    assert waited
    assert (first, second) == ("ok", "denied:no_actor")
    assert _active_managers(owner) == 1
