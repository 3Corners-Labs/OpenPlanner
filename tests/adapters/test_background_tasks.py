"""A background task's stop: it waits for the task, logs its error and passes a cancel on."""

import asyncio
from contextlib import AsyncExitStack

import pytest
import structlog

from app.adapters.background_tasks import cancelled, run_until_closed


async def test_the_error_a_task_ended_with_is_logged_not_raised() -> None:
    async def broken(_stop: asyncio.Event) -> None:
        raise ValueError("broke")

    with structlog.testing.capture_logs() as logs:
        async with AsyncExitStack() as closing:
            run_until_closed(closing, "demo", broken)
            await asyncio.sleep(0)  # the task runs and breaks before the stack closes

    assert [(e["event"], e["task"], e["error"]) for e in logs] == [
        ("process.task_failed", "demo", "ValueError")
    ]


async def test_a_stop_that_is_cancelled_itself_ends_the_task_and_passes_the_cancel_on() -> None:
    cleaned_up = asyncio.Event()

    async def holds_a_connection() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.01)  # returning the connection takes a moment
            cleaned_up.set()

    task = asyncio.create_task(holds_a_connection())
    await asyncio.sleep(0)
    waiting = asyncio.create_task(cancelled(task, "slow"))
    await asyncio.sleep(0.001)  # the task is in its cleanup now
    waiting.cancel()  # a second cancel must not cut that cleanup off

    with pytest.raises(asyncio.CancelledError):
        await waiting
    # Before the stop returns: the task is over and its cleanup ran, so the engine can go.
    assert task.cancelled()
    assert cleaned_up.is_set()
