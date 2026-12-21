"""Every write transaction records its lock wait and hold time; a busy timeout is counted."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork, locked_session
from app.domain.db_load import RECORDER
from app.domain.errors import DomainError, ErrorCode
from tests.support.write_lock import hold_write_lock


@pytest.fixture(autouse=True)
async def _empty_recorder(engine: AsyncEngine) -> AsyncIterator[None]:
    """Open the engine's connection first: a new connection sets its pragmas before it can wait."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
    RECORDER.drain("test")
    yield
    RECORDER.drain("test")


async def _write(engine: AsyncEngine) -> None:
    """Run one real write transaction: the lock is taken by its first statement."""
    async with locked_session(engine) as session:
        await session.execute(text("SELECT 1"))


async def test_a_write_transaction_is_recorded_once(engine: AsyncEngine) -> None:
    await _write(engine)

    [cell] = RECORDER.drain("web")
    assert (cell.service, cell.writes, cell.busy) == ("web", 1, 0)
    assert sum(cell.buckets) == 1


async def test_a_read_transaction_is_not_a_write(engine: AsyncEngine) -> None:
    async with SqlUnitOfWork(engine).read() as tx:
        await tx.load_cells_since(datetime(2000, 1, 1, tzinfo=UTC))

    assert RECORDER.drain("web") == []


async def test_the_wait_for_a_held_lock_is_the_lock_wait(
    engine: AsyncEngine, database_url: str
) -> None:
    blocker = create_engine(database_url)
    begun = asyncio.Event()

    def _writer_is_waiting(conn: object, cursor: object, statement: str, *args: object) -> None:
        """Signal that the writer has sent ``BEGIN IMMEDIATE`` and now waits for the lock."""
        if statement.startswith("BEGIN IMMEDIATE"):
            begun.set()

    event.listen(engine.sync_engine, "before_cursor_execute", _writer_is_waiting)
    try:
        async with hold_write_lock(blocker):
            task = asyncio.ensure_future(_write(engine))
            # Hold the lock only once the writer waits for it: a fixed sleep let a loaded
            # machine start the writer after the release and measure no wait at all.
            await asyncio.wait_for(begun.wait(), timeout=5)
            await asyncio.sleep(0.1)
        await task
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _writer_is_waiting)
        await blocker.dispose()

    [cell] = RECORDER.drain("web")
    assert cell.writes == 1
    assert cell.wait_ms_max >= 50


async def test_a_busy_timeout_is_counted_and_still_raised(
    engine: AsyncEngine, database_url: str
) -> None:
    blocker = create_engine(database_url)
    try:
        async with hold_write_lock(blocker):
            with pytest.raises(DomainError) as refused:
                await _write(engine)
    finally:
        await blocker.dispose()

    assert refused.value.code is ErrorCode.DATABASE_BUSY
    [cell] = RECORDER.drain("web")
    assert (cell.writes, cell.busy) == (1, 1)
    assert cell.wait_ms_max >= 150  # the engine fixture waits 200 ms


async def _failing_write(engine: AsyncEngine) -> None:
    async with locked_session(engine) as session:
        await session.execute(text("SELECT 1"))
        raise RuntimeError("boom")


async def test_a_failing_transaction_is_still_recorded(engine: AsyncEngine) -> None:
    with pytest.raises(RuntimeError):
        await _failing_write(engine)

    [cell] = RECORDER.drain("web")
    assert (cell.writes, cell.busy) == (1, 0)


async def test_a_start_that_fails_never_held_the_lock(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: AsyncSession) -> None:
        raise OperationalError("BEGIN", {}, Exception("disk I/O error"))

    monkeypatch.setattr(AsyncSession, "begin", refuse)

    with pytest.raises(OperationalError):
        await _write(engine)

    assert RECORDER.drain("web") == []
