"""The hourly write-transaction counts, on the SQL adapter and on the fake (ADR 0036)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.uow import SqlUnitOfWork
from app.domain.db_load import BUCKETS, LoadCell
from tests.fakes.persistence import InMemoryUnitOfWork

HOUR = datetime(2026, 12, 19, 10, tzinfo=UTC)


def cell(hour: datetime, service: str = "web", writes: int = 1, wait: int = 5) -> LoadCell:
    buckets = [0] * BUCKETS
    buckets[2] = writes
    return LoadCell(hour, service, writes, 0, wait * writes, wait, tuple(buckets))


@pytest.fixture(params=["sql", "fake"])
def uow(request: pytest.FixtureRequest, engine: AsyncEngine):  # type: ignore[no-untyped-def]
    return SqlUnitOfWork(engine) if request.param == "sql" else InMemoryUnitOfWork()


async def test_a_flush_adds_to_the_row_of_its_hour_and_process(uow) -> None:  # type: ignore[no-untyped-def]
    async with uow.locked() as tx:
        await tx.add_load_cells([cell(HOUR, writes=2, wait=5), cell(HOUR, "worker")])
    async with uow.locked() as tx:
        await tx.add_load_cells([cell(HOUR, writes=3, wait=9)])

    async with uow.read() as tx:
        web, worker = await tx.load_cells_since(HOUR)

    assert (web.service, web.writes, web.wait_ms_max, web.buckets[2]) == ("web", 5, 9, 5)
    assert (worker.service, worker.writes) == ("worker", 1)


async def test_cells_are_read_from_the_hour_asked_for_on(uow) -> None:  # type: ignore[no-untyped-def]
    async with uow.locked() as tx:
        await tx.add_load_cells([cell(HOUR - timedelta(hours=1)), cell(HOUR)])

    async with uow.read() as tx:
        found = await tx.load_cells_since(HOUR)

    assert [c.hour for c in found] == [HOUR]


async def test_old_hours_are_deleted(uow) -> None:  # type: ignore[no-untyped-def]
    async with uow.locked() as tx:
        await tx.add_load_cells([cell(HOUR - timedelta(days=40)), cell(HOUR)])

    async with uow.locked() as tx:
        deleted = await tx.prune_load_cells(HOUR - timedelta(days=30))

    async with uow.read() as tx:
        assert [c.hour for c in await tx.load_cells_since(HOUR - timedelta(days=60))] == [HOUR]
    assert deleted == 1
