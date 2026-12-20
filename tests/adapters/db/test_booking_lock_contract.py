"""Contract: concurrent bookings of the last place never both succeed (ADR 0036 point 3).

The guarantee belongs to the unit of work, not to one database: whoever holds the write lock
books the place, the others find it taken. The test states it through ``BookingService`` only,
on the SQL adapter (separate connections, as separate processes would have), on PostgreSQL when
a server is configured (ADR 0141), and on the in-memory fake: every database passes the one test.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.errors import DomainError, ErrorCode
from app.domain.scheduling import ScheduleRule
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import (
    MONDAY,
    NOW,
    SLOT_0900,
    SLOT_0930,
    TEST_TOKEN_KEY,
    another_participant,
    book,
    make_group,
    window,
)
from tests.support.seed_rows import seed_group

CONTENDERS = 3
PATIENT_BUSY_TIMEOUT_MS = 60_000
"""A lock wait no test should reach: the loser of the race waits for the winner, never gives up."""


def _services(units: list[object]) -> list[BookingService]:
    return [
        BookingService(u, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)  # type: ignore[arg-type]
        for u in units
    ]


@pytest.fixture(params=["sql", "postgresql", "fake"])
async def contenders(
    request: pytest.FixtureRequest,
    engine: AsyncEngine,
    database_url: str,
    postgresql_database: str | None,
) -> AsyncIterator[list[BookingService]]:
    """Booking services that share one database, each on a connection of its own."""
    if request.param == "fake":
        state = State()
        state.groups[1] = make_group(id=1, slug="balie")
        state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
        shared = InMemoryUnitOfWork(state)
        yield _services([shared] * CONTENDERS)
        return
    if request.param == "postgresql":
        if postgresql_database is None:
            pytest.skip("TEST_POSTGRESQL_URL names no PostgreSQL server")
        database_url = postgresql_database
        seeding = create_engine(database_url)
        await seed_group(seeding)
        await seeding.dispose()
    else:
        await seed_group(engine)
    async with AsyncExitStack() as stack:
        units = []
        for _ in range(CONTENDERS):
            own = create_engine(database_url, busy_timeout_ms=PATIENT_BUSY_TIMEOUT_MS)
            stack.push_async_callback(own.dispose)
            units.append(SqlUnitOfWork(own))
        yield _services(units)


async def test_only_one_of_several_concurrent_bookings_gets_the_last_place(
    contenders: list[BookingService],
) -> None:
    results = await asyncio.gather(
        *(book(s, contact=another_participant()) for s in contenders), return_exceptions=True
    )

    successes = [r for r in results if not isinstance(r, BaseException)]
    failures = [r for r in results if isinstance(r, BaseException)]
    assert len(successes) == 1
    assert all(isinstance(f, DomainError) and f.code is ErrorCode.SLOT_FULL for f in failures)
    taken = await contenders[0].availability("balie", MONDAY, MONDAY)
    assert [s.start for s in taken] == [SLOT_0930]
    assert SLOT_0900 not in [s.start for s in taken]
