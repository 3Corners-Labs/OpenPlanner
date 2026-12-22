"""The calendar event of a moved booking is stored and read back on every database.

A move stores a new booking that carries the participant's calendar event on (migration 0134);
the same flow runs on the SQL adapter over SQLite, on PostgreSQL when a server is configured
(ADR 0143), and on the in-memory fake, and the calendar files composed from the stored bookings
name one event with a rising revision.
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.booking import Booking
from app.domain.job_plan import JobType
from app.domain.ports import UnitOfWork
from app.domain.scheduling import Group, ScheduleRule
from app.domain.services import BookingService
from app.i18n import Translator, load_catalogues
from app.jobs.messages import MessageComposer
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


async def _stored(unit: UnitOfWork, booking: Booking) -> tuple[Booking, Group]:
    async with unit.read() as tx:
        found = await tx.get_booking(booking.id or 0)
        group = await tx.get_group_by_id(found.group_id) if found else None
    assert found is not None
    assert group is not None
    return found, group


def _revision(booking: Booking, group: Group, kind: JobType) -> tuple[str, int]:
    """Return the UID and SEQUENCE of the calendar file of ``kind`` about ``booking``."""
    composer = MessageComposer(Translator(load_catalogues()), TEST_TOKEN_KEY, "https://a.example")
    ics = composer.compose(kind, booking, group, NOW).attachments[0].data.decode()
    fields = dict(line.split(":", 1) for line in ics.split("\r\n") if ":" in line)
    return fields["UID"], int(fields["SEQUENCE"])


async def test_two_moves_and_a_cancel_keep_one_event_with_a_rising_revision(
    unit: UnitOfWork,
) -> None:
    service = BookingService(unit, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)
    first = await book(service)
    second = await service.reschedule(first.management_token, SLOT_0930)
    third = await service.reschedule(second.management_token, SLOT_0900)
    await service.cancel(third.management_token)

    stored = [await _stored(unit, r.booking) for r in (first, second, third)]

    assert [(b.calendar_origin_id, b.calendar_sequence) for b, _ in stored] == [
        (None, 0),
        (first.booking.id, 1),
        (first.booking.id, 2),
    ]
    uid = f"booking-{first.booking.id}@a.example"
    assert [
        _revision(*stored[0], JobType.SEND_CONFIRMATION),
        _revision(*stored[1], JobType.SEND_CHANGE),
        _revision(*stored[2], JobType.SEND_CHANGE),
        _revision(*stored[2], JobType.SEND_CANCELLATION),
    ] == [(uid, 0), (uid, 1), (uid, 2), (uid, 3)]
