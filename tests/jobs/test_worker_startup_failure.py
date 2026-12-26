"""A worker start that fails still stops its tasks and closes its clients and its engine."""

import asyncio
from contextlib import AsyncExitStack

import pytest
import structlog

import app.jobs.worker as worker_module
from app.adapters.log_shipping import LogShipper
from app.config import Settings
from tests.fakes.clock import FixedClock
from tests.support.closes import record_closes


@pytest.mark.parametrize("shipper_broke", [False, True], ids=["shipper running", "shipper broke"])
async def test_a_failing_start_stops_the_shipper_and_closes_what_it_opened(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, shipper_broke: bool
) -> None:
    closes = record_closes(monkeypatch)

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("start-up refused")

    async def broken(*_args: object, **_kwargs: object) -> None:
        raise ValueError("shipper broke")

    # The last step of the start, after the log shipper and every client exist.
    monkeypatch.setattr(worker_module, "repair_default_flows", refuse)
    if shipper_broke:  # a task that died earlier must not hide why the start failed
        monkeypatch.setattr(LogShipper, "run", broken)

    with (
        structlog.testing.capture_logs() as logs,
        pytest.raises(RuntimeError, match="start-up refused"),
    ):
        await worker_module.run_worker(settings, asyncio.Event(), clock=FixedClock())

    assert asyncio.all_tasks() == {asyncio.current_task()}  # the shipper does not run on
    assert len(closes.engines) == 1
    assert len(closes.clients) == 2  # the plain client and the provider client
    events = [e["event"] for e in logs]
    assert events[-1] == "worker.stopped"
    failed = [(e["task"], e["error"]) for e in logs if e["event"] == "process.task_failed"]
    assert failed == ([("log_shipping", "ValueError")] if shipper_broke else [])


async def test_a_flow_check_still_running_is_stopped_after_its_cleanup() -> None:
    cleaned_up = asyncio.Event()

    class SlowWatch:
        async def check(self) -> None:
            try:
                await asyncio.sleep(60)
            finally:
                await asyncio.sleep(0.01)  # returning the connection takes a moment
                cleaned_up.set()

    runs: set[asyncio.Task[None]] = set()
    async with AsyncExitStack() as closing:
        closing.push_async_callback(worker_module._stop_flow_runs, runs)
        worker_module._start_flow_check(SlowWatch(), runs)  # type: ignore[arg-type]
        await asyncio.sleep(0)

    assert cleaned_up.is_set()
    assert asyncio.all_tasks() == {asyncio.current_task()}
