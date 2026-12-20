"""Moves the write-lock measurements of this process into the database and reads them back.

The recorder (``app.domain.db_load``) counts in memory; a process flushes it about once a minute,
so ``web`` and ``worker`` both show up on System status, which is served by ``web``. A flush
that fails puts its counts back and raises, so a busy database never loses the measurements that
would have said so; the caller (the web loop, the worker's housekeeping) logs the failure.
The flush is itself a write transaction and counts as one: two writes a minute per process.
"""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from datetime import timedelta

from app.domain.db_load import RECORDER, LoadRecorder, LoadSummary, hour_of, summarise
from app.domain.ports import Clock, UnitOfWork

FLUSH_EVERY = timedelta(minutes=1)
"""How often a process writes its counts. Only how fresh System status is; not a threshold."""

PRUNE_EVERY = timedelta(hours=6)
"""How often the worker deletes hours past ``load_retention_days``."""

WINDOW = timedelta(hours=24)
"""The period System status sums: the last day, like the triggers of ADR 0036 speak of a day."""


class LoadService:
    """Flushes a process's counts, prunes old hours and sums a period for System status."""

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        service: str,
        retention: Callable[[], timedelta],
        recorder: LoadRecorder = RECORDER,
    ) -> None:
        """Store the collaborators.

        Args:
            uow: The unit of work to write and read the hourly counts through.
            clock: The time source.
            service: Which process this is: ``web`` or ``worker``.
            retention: How long hours are kept (``load_retention_days``, read live).
            recorder: The recorder to drain (the process-wide one).
        """
        self._uow = uow
        self._clock = clock
        self._service = service
        self._retention = retention
        self._recorder = recorder

    async def flush(self) -> int:
        """Write the counts collected so far; return how many hours were written.

        Raises:
            Exception: Whatever the write raised, after the counts were put back for the next
                flush.
        """
        cells = self._recorder.drain(self._service)
        if not cells:
            return 0
        try:
            async with self._uow.locked() as tx:
                await tx.add_load_cells(cells)
        except Exception:
            self._recorder.put_back(cells)
            raise
        return len(cells)

    async def prune(self) -> int:
        """Delete the hours past the retention; return how many rows went."""
        before = hour_of(self._clock.now()) - self._retention()
        async with self._uow.locked() as tx:
            return await tx.prune_load_cells(before)

    async def summary(self, window: timedelta = WINDOW) -> LoadSummary:
        """Return the last ``window`` of both processes added up, in whole hours.

        The counts are hourly, so the oldest hour counted may start up to 59 minutes before
        ``window`` ago; an hour is never split.
        """
        since = hour_of(self._clock.now() - window)
        async with self._uow.read() as tx:
            return summarise(await tx.load_cells_since(since))

    async def run(self, stop: asyncio.Event, on_error: Callable[[Exception], None]) -> None:
        """Flush every ``FLUSH_EVERY`` until ``stop`` is set, then once more (the web process).

        A failed flush goes to ``on_error`` and the loop goes on: measurements never stop a
        process.
        """
        try:
            while not stop.is_set():
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), FLUSH_EVERY.total_seconds())
                await self._flush_reporting(on_error)
        finally:  # a stop, or the task being cancelled: write what came in meanwhile
            await self._flush_reporting(on_error)

    async def _flush_reporting(self, on_error: Callable[[Exception], None]) -> None:
        """Flush once; hand a failure to ``on_error``, and let neither it nor that raise."""
        try:
            await self.flush()
        except Exception as exc:  # measurements never stop a process
            with suppress(Exception):
                on_error(exc)
