"""Maintenance worker: ``python -m lease_rag.infrastructure.worker``.

Runs ``maint.purge_expired()`` every ``LEASE_PURGE_INTERVAL_SECONDS`` (default 300) as
``lease_maint``, on a fresh connection each time. Logs counts only; a failed run is logged by its
error type only (never the message, which could carry connection details) and the loop goes on.
Stops on SIGTERM or SIGINT. The schedule is fixed-rate: a run that overruns its slot is followed
by the next one at once, never by a burst of missed runs.

``run_forever`` takes the clock, the sleep function, and the job as arguments, so tests drive the
loop with a fake clock and no database.
"""

import asyncio
import contextlib
import logging
import signal
import sys
import time
from collections.abc import Awaitable, Callable

from lease_rag.infrastructure.pg import WorkerSettings
from lease_rag.infrastructure.purge import log_counts, run
from lease_rag.log import configure_logging

logger = logging.getLogger(__name__)

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[object]]
Job = Callable[[], Awaitable[dict[str, int]]]


async def run_forever(
    job: Job,
    interval: float,
    stop: asyncio.Event,
    *,
    clock: Clock = time.monotonic,
    sleep: Sleep | None = None,
    max_runs: int | None = None,
) -> int:
    """Run ``job`` every ``interval`` seconds until ``stop`` is set. Returns the runs made."""
    runs = 0
    next_at = clock()
    while not stop.is_set() and (max_runs is None or runs < max_runs):
        try:
            log_counts(await job())
        except Exception as error:  # one failed run must not stop the worker
            logger.warning("purge failed: %s", type(error).__name__)
        runs += 1
        if max_runs is not None and runs >= max_runs:
            break  # no wait after the last run
        next_at += interval
        now = clock()
        if next_at <= now:
            # Overran its slot (or the clock jumped): start the next run now, skip missed slots.
            next_at = now
            continue
        delay = next_at - now
        if sleep is not None:
            await sleep(delay)
        else:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
    return runs


def main() -> int:
    configure_logging("INFO")
    settings = WorkerSettings()

    async def serve() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
        logger.info("worker started: interval=%ds", settings.purge_interval_seconds)
        await run_forever(lambda: run(settings), settings.purge_interval_seconds, stop)
        logger.info("worker stopped")

    asyncio.run(serve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
