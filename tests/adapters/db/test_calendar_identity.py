"""The calendar event of a moved booking is stored and read back on every database.

A move stores a new booking that carries the participant's calendar event on (migration 0134);
the same flow runs on the SQL adapter over SQLite, on PostgreSQL when a server is configured
(ADR 0143), and on the in-memory fake. The calendar files themselves are the jobs' test
(``tests/jobs/test_calendar_identity.py``).
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.booking import Booking
from app.domain.ports import UnitOfWork
from app.domain.scheduling import ScheduleRule
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, SLOT_0900, SLOT_0930, TEST_TOKEN_KEY, book, make_group, window
from tests.support.seed_rows import seed_group


@pytest.fixture(params=["sql", "postgresql", "fake"])
async def unit(
    request: pytest.FixtureRequest, engine: AsyncEngine, postgresql_database: str | None
) -> AsyncIterator[UnitOfWork]:
    """A unit of work with group ``balie`` (one place, 09:00-10:00 on Mondays)."""
    if request.param == "fake":
        state = State()
        state.groups[1] = make_group(id=1, slug="balie")
        state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
        yield InMemoryUnitOfWork(state)
        return
    if request.param == "postgresql":
        if postgresql_database is None:
            pytest.skip("TEST_POSTGRESQL_URL names no PostgreSQL server")
        own = create_engine(postgresql_database)
        await seed_group(own)
        yield SqlUnitOfWork(own)
        await own.dispose()
        return
    await seed_group(engine)
    yield SqlUnitOfWork(engine)


async def _stored(unit: UnitOfWork, booking: Booking) -> tuple[int | None, int]:
    async with unit.read() as tx:
        found = await tx.get_booking(booking.id or 0)
    assert found is not None
    return found.calendar_origin_id, found.calendar_sequence


async def test_two_moves_and_a_cancel_carry_the_first_bookings_event_and_its_revision(
    unit: UnitOfWork,
) -> None:
    service = BookingService(unit, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)
    first = await book(service)
    second = await service.reschedule(first.management_token, SLOT_0930)
    third = await service.reschedule(second.management_token, SLOT_0900)
    await service.cancel(third.management_token)

    assert [await _stored(unit, r.booking) for r in (first, second, third)] == [
        (None, 0),
        (first.booking.id, 1),
        (first.booking.id, 2),
    ]
