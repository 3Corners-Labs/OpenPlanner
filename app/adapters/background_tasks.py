"""Background tasks that stop with the process, however its start or its run ends.

A process (web or worker) registers each task's stop on its ``AsyncExitStack`` the moment the
task starts. A start that fails later then stops what had started, every stop runs even when
another raises, and the stops run before the stack closes the engine and the HTTP clients, so
no task keeps a database connection in use. A stop never raises the error its task had ended
with over the reason the process stops; it logs it as ``process.task_failed``.
"""

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import AsyncExitStack

import structlog


async def _ended(task: asyncio.Task[None], name: str) -> None:
    """Wait until ``task`` has ended; log the error it ended with instead of raising it.

    A stop never hides the reason the process is stopping, and a task that had died is still
    seen.
    """
    try:
        await asyncio.wait({task})  # raises nothing of the task's own outcome
    except asyncio.CancelledError:  # the stop itself is cancelled: the task ends with it
        if not task.cancelling():  # a task already being cancelled is cleaning up: let it
            task.cancel()
        # Its cleanup runs before the stack closes the engine; a second cancel gives up on it.
        await asyncio.shield(asyncio.wait({task}))
        raise
    error = None if task.cancelled() else task.exception()
    if isinstance(error, Exception):
        structlog.get_logger().warning("process.task_failed", task=name, error=type(error).__name__)


async def cancelled(task: asyncio.Task[None], name: str) -> None:
    """Cancel ``task`` and wait until its cleanup has run (see ``_ended``)."""
    task.cancel()
    await _ended(task, name)


def run_until_closed(
    closing: AsyncExitStack,
    name: str,
    run: Callable[[asyncio.Event], Coroutine[object, object, None]],
) -> None:
    """Start ``run(stop)`` as a task; ``closing`` sets ``stop`` and waits for the task to end.

    The stop is registered as the task starts, so a start-up that fails later stops it too. As
    with ``cancelled``, an error the task ended with is logged, not raised over the reason to
    stop.
    """
    stop = asyncio.Event()
    task = asyncio.create_task(run(stop))

    async def stopped() -> None:
        stop.set()
        await _ended(task, name)

    closing.push_async_callback(stopped)
