"""Maintenance worker schedule (P-13 scope 4), driven by a fake clock and no database."""

import asyncio
import logging

import pytest

from lease_rag.infrastructure import worker


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def drive(job: worker.Job, clock: FakeClock, runs: int, stop: asyncio.Event | None = None) -> int:
    return asyncio.run(
        worker.run_forever(
            job, 300, stop or asyncio.Event(), clock=clock, sleep=clock.sleep, max_runs=runs
        )
    )


def test_runs_at_a_fixed_rate() -> None:
    clock = FakeClock()
    started: list[float] = []

    async def job() -> dict[str, int]:
        started.append(clock.now)
        clock.now += 20  # the purge itself takes 20 seconds
        return {"sessions": 1}

    assert drive(job, clock, 3) == 3
    assert started == [1000.0, 1300.0, 1600.0]
    assert clock.sleeps == [280.0, 280.0]  # none after the last run


def test_an_overrun_starts_the_next_run_at_once_and_skips_missed_slots() -> None:
    clock = FakeClock()
    started: list[float] = []

    async def job() -> dict[str, int]:
        started.append(clock.now)
        clock.now += 700 if len(started) == 1 else 10
        return {}

    drive(job, clock, 3)
    # The first run overran two slots: no burst of catch-up runs, one run now, then every 300 s.
    assert started == [1000.0, 1700.0, 2000.0]


def test_a_failed_run_is_logged_by_type_only_and_the_loop_goes_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = FakeClock()
    calls = 0

    async def job() -> dict[str, int]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("host=db password=secret")
        return {"sessions": 2}

    with caplog.at_level(logging.INFO):
        assert drive(job, clock, 2) == 2
    text = caplog.text
    assert "ConnectionError" in text
    assert "secret" not in text and "host=db" not in text


def test_a_set_stop_event_ends_the_loop() -> None:
    clock = FakeClock()
    stop = asyncio.Event()

    async def job() -> dict[str, int]:
        stop.set()
        return {}

    assert drive(job, clock, 10, stop) == 1


def test_without_a_sleep_function_the_stop_event_cuts_the_wait_short() -> None:
    async def scenario() -> int:
        stop = asyncio.Event()

        async def job() -> dict[str, int]:
            asyncio.get_running_loop().call_later(0.01, stop.set)
            return {}

        return await asyncio.wait_for(worker.run_forever(job, 3600, stop), timeout=5)

    assert asyncio.run(scenario()) == 1
