"""The loader renews its job's lease while the embedder works (review of #24). The heartbeat
statement is replaced by a stub; the database side of the lease is tested in tests/db."""

import asyncio
import itertools
import time
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from lease_rag.ingestion.loader import JobFailure, Loader


def loader(alive: bool) -> tuple[Loader, list[float]]:
    """A loader with a 0.3-second lease (renewed every 0.1 s) and a stubbed heartbeat."""
    beats: list[float] = []
    subject = object.__new__(Loader)
    subject._settings = SimpleNamespace(ingest_lease_seconds=0.3, ingest_worker="test")  # type: ignore[assignment]
    subject._last_beat = time.monotonic()

    async def heartbeat(*_: Any) -> bool:
        beats.append(time.monotonic())
        return alive

    subject._in_context = heartbeat  # type: ignore[method-assign]
    return subject, beats


def test_the_lease_is_renewed_until_the_work_is_done() -> None:
    """The work ends only after three renewals: the test depends on their count, not on how
    many fit into a stretch of wall-clock time on a loaded machine (review of #24)."""
    subject, beats = loader(alive=True)

    async def scenario() -> list[list[float]]:
        async def work() -> list[list[float]]:
            while len(beats) < 3:
                await asyncio.sleep(0.01)
            return [[1.0]]

        return await asyncio.wait_for(subject._renewing(uuid4(), work()), timeout=30)

    assert asyncio.run(scenario()) == [[1.0]]
    assert len(beats) == 3
    # Renewals are spaced by the schedule (lease / 3), not back to back.
    assert all(later - earlier >= 0.05 for earlier, later in itertools.pairwise(beats))


def test_quick_work_needs_no_renewal() -> None:
    subject, beats = loader(alive=True)

    async def work() -> list[list[float]]:
        return [[2.0]]

    assert asyncio.run(subject._renewing(uuid4(), work())) == [[2.0]]
    assert beats == []


def test_a_lost_lease_stops_the_job_and_cancels_the_work() -> None:
    subject, beats = loader(alive=False)
    cancelled = asyncio.Event()

    async def work() -> list[list[float]]:
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return [[3.0]]

    async def scenario() -> None:
        with pytest.raises(JobFailure, match="lease_lost"):
            await subject._renewing(uuid4(), work())
        assert cancelled.is_set()

    asyncio.run(scenario())
    assert len(beats) == 1
