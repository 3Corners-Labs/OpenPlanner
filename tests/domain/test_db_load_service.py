"""Flushing, pruning and summing the write-lock measurements (ADR 0036 point 4)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.db_load import LoadRecorder
from app.domain.db_load_service import LoadService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork

NOW = datetime(2026, 12, 19, 10, 17, tzinfo=UTC)


def make(uow: InMemoryUnitOfWork | None = None) -> tuple[LoadService, LoadRecorder, FixedClock]:
    clock = FixedClock(NOW)
    recorder = LoadRecorder(lambda: clock.now())
    service = LoadService(
        uow or InMemoryUnitOfWork(), clock, "web", lambda: timedelta(days=30), recorder
    )
    return service, recorder, clock


async def test_a_flush_writes_the_counts_and_the_recorder_starts_over() -> None:
    service, recorder, _ = make()
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)

    assert await service.flush() == 1
    assert await service.flush() == 0

    assert (await service.summary()).writes == 1


async def test_a_failed_flush_raises_and_keeps_the_counts_for_the_next_one() -> None:
    class Failing(InMemoryUnitOfWork):
        failing = True

        def locked(self):  # type: ignore[no-untyped-def]
            if self.failing:
                raise OSError("disk")
            return super().locked()

    uow = Failing()
    service, recorder, _ = make(uow)
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)

    with pytest.raises(OSError, match="disk"):
        await service.flush()
    uow.failing = False

    assert await service.flush() == 1
    assert (await service.summary()).writes == 1


async def test_the_loop_reports_a_failed_flush_and_flushes_once_more_on_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.domain.db_load_service.FLUSH_EVERY", timedelta(milliseconds=10))
    service, recorder, _ = make()
    failures: list[Exception] = []

    async def failing_flush() -> int:
        raise OSError("disk")

    stop = asyncio.Event()
    monkeypatch.setattr(service, "flush", failing_flush)
    task = asyncio.ensure_future(service.run(stop, failures.append))
    await asyncio.sleep(0.05)
    stop.set()
    await task

    assert failures
    assert all(isinstance(f, OSError) for f in failures)
    assert recorder.drain("web") == []


async def test_the_summary_covers_the_last_day_only() -> None:
    service, recorder, clock = make()
    clock.advance(-timedelta(days=2))
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)
    await service.flush()
    clock.advance(timedelta(days=2))
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)
    await service.flush()

    assert (await service.summary()).writes == 1


async def test_hours_past_the_retention_are_pruned() -> None:
    service, recorder, clock = make()
    clock.advance(-timedelta(days=31))
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)
    await service.flush()
    clock.advance(timedelta(days=31))
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)
    await service.flush()

    assert await service.prune() == 1
    assert (await service.summary(timedelta(days=60))).writes == 1


@pytest.mark.parametrize("busy", [True, False])
async def test_busy_timeouts_are_summed(busy: bool) -> None:
    service, recorder, _ = make()
    recorder.record(wait_seconds=5.0, held_seconds=0.0, busy=busy)
    await service.flush()

    assert (await service.summary()).busy == int(busy)


async def test_a_failing_error_handler_does_not_stop_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.domain.db_load_service.FLUSH_EVERY", timedelta(milliseconds=10))
    service, _, _ = make()
    calls: list[int] = []

    async def failing_flush() -> int:
        raise OSError("disk")

    def broken(_: Exception) -> None:
        calls.append(1)
        raise RuntimeError("log stream")

    monkeypatch.setattr(service, "flush", failing_flush)
    stop = asyncio.Event()
    task = asyncio.ensure_future(service.run(stop, broken))
    await asyncio.sleep(0.05)
    stop.set()
    await task

    assert len(calls) >= 2


async def test_the_last_flush_follows_a_stop_that_came_during_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.domain.db_load_service.FLUSH_EVERY", timedelta(milliseconds=10))
    service, _, _ = make()
    flushes: list[int] = []
    stop = asyncio.Event()
    real = service.flush

    async def flush() -> int:
        flushes.append(1)
        stop.set()  # asked to stop while this one runs
        return await real()

    service.flush = flush  # type: ignore[method-assign]
    await asyncio.wait_for(service.run(stop, lambda _: None), timeout=5)

    assert len(flushes) == 2


async def test_cancelling_the_loop_still_writes_the_last_counts() -> None:
    service, recorder, _ = make()
    task = asyncio.ensure_future(service.run(asyncio.Event(), lambda _: None))
    await asyncio.sleep(0.01)
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert (await service.summary()).writes == 1
