"""The write lock on PostgreSQL: one advisory lock, a limit on the wait, one snapshot per read.

These tests need a server (``TEST_POSTGRESQL_URL``); they skip without one (ADR 0143 point 14).
"""

import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.engine import _LIMITS as LIMITS  # noqa: PLC2701 - the tests set it directly
from app.adapters.db.engine import DatabaseLimits, create_engine
from app.adapters.db.uow import SqlUnitOfWork, locked_session
from app.domain.errors import DomainError, ErrorCode


@pytest.fixture
async def engines(postgresql_url: str) -> AsyncIterator[tuple[AsyncEngine, AsyncEngine]]:
    """Two engines on one database: two processes, as far as the database can tell."""
    first, second = create_engine(postgresql_url), create_engine(postgresql_url)
    yield first, second
    await first.dispose()
    await second.dispose()


@pytest.fixture(autouse=True)
def _default_limits() -> AsyncIterator[None]:
    before = LIMITS[0]
    yield  # type: ignore[misc]
    LIMITS[0] = before


async def test_a_second_writer_waits_for_the_first_and_both_commit(
    engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    first, second = engines
    order: list[str] = []
    holding = asyncio.Event()

    async def holder() -> None:
        async with locked_session(first):
            order.append("first in")
            holding.set()
            await asyncio.sleep(0.4)
            order.append("first out")

    async def waiter() -> None:
        await holding.wait()
        async with locked_session(second):
            order.append("second in")

    await asyncio.gather(holder(), waiter())

    assert order == ["first in", "first out", "second in"]


async def test_a_writer_that_waits_longer_than_the_limit_is_refused_as_busy(
    engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    first, second = engines
    LIMITS[0] = DatabaseLimits(lock_timeout_ms=300)
    holding, release = asyncio.Event(), asyncio.Event()

    async def holder() -> None:
        async with locked_session(first):
            holding.set()
            await release.wait()

    task = asyncio.create_task(holder())
    await holding.wait()
    try:
        with pytest.raises(DomainError) as refused:
            async with locked_session(second):
                pass  # pragma: no cover - the lock is held
        assert refused.value.code is ErrorCode.DATABASE_BUSY
    finally:
        release.set()
        await task


async def test_the_lock_is_released_when_the_transaction_fails(
    engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    first, second = engines
    with pytest.raises(RuntimeError):
        async with locked_session(first):
            raise RuntimeError("the body failed")

    async with asyncio.timeout(2):
        async with locked_session(second):
            pass


async def test_a_transaction_runs_under_the_limits_in_force(
    engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    LIMITS[0] = DatabaseLimits(
        lock_timeout_ms=1500, statement_timeout_s=7, idle_in_transaction_timeout_s=15
    )

    async with locked_session(engines[0]) as session:
        found = [
            (await session.execute(text(f"SHOW {name}"))).scalar()
            for name in ("lock_timeout", "statement_timeout", "idle_in_transaction_session_timeout")
        ]
        isolation = (await session.execute(text("SHOW transaction_isolation"))).scalar()

    assert found == ["1500ms", "7s", "15s"]
    assert isolation == "read committed"


async def test_a_read_is_one_snapshot_and_may_not_write(
    engines: tuple[AsyncEngine, AsyncEngine],
) -> None:
    unit = SqlUnitOfWork(engines[0])
    async with unit.read() as reading:
        session = reading._session  # noqa: SLF001 - the transaction's own session
        isolation = (await session.execute(text("SHOW transaction_isolation"))).scalar()
        read_only = (await session.execute(text("SHOW transaction_read_only"))).scalar()
        with pytest.raises(DBAPIError):
            await session.execute(text("CREATE TABLE written_in_a_read (id integer)"))

    assert (isolation, read_only) == ("repeatable read", "on")
