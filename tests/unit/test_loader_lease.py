"""The loader renews its job's lease while the embedder works (review of #24). The heartbeat
statement is replaced by a stub; the database side of the lease is tested in tests/db."""

import asyncio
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
    subject, beats = loader(alive=True)

    async def work() -> list[list[float]]:
        await asyncio.sleep(0.55)
        return [[1.0]]

    assert asyncio.run(subject._renewing(uuid4(), work())) == [[1.0]]
    assert len(beats) >= 4  # every 0.1 s for 0.55 s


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
