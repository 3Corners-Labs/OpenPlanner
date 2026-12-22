"""The agenda's records of a set of groups, on the SQL adapter and on the fake (ADR 0044).

``get_agenda_records`` reads the records of many groups at once. On a world with holidays of the
organisation and of the group's own choice, an open day, an exception, a closure with notices, a
shortfall with and without an acceptance, a booking awaiting confirmation, an open proposal of a
new time, two time zones and two horizons, it must return what reading each group on its own
returns (``records_one_by_one``), and the shortfall summaries must equal the old calculation.
"""

from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from app.domain.admin import AdminService
from app.domain.agenda import ShortfallAcceptance
from app.domain.agenda_records import AgendaRange
from app.domain.agenda_service import AgendaService
from app.domain.authorization import Role
from app.domain.booking import BookingStatus, Slot
from app.domain.closure import Closure
from app.domain.holidays import GroupHolidays, Holiday, HolidayCalendar, HolidaySource
from app.domain.reschedule_proposal import HeldProposal
from app.domain.scheduling import ScheduleOverride, ScheduleRule
from app.domain.services import BookingService
from tests.fakes.agenda_records import records_one_by_one
from tests.fakes.clock import FixedClock
from tests.support.admin import SUPER
from tests.support.agenda_reference import summaries_per_group
from tests.support.domain import (
    NOW,
    SLOT_0900,
    SLOT_0930,
    TEST_TOKEN_KEY,
    book,
    book_pending,
    make_group,
    participant,
    window,
)
from tests.support.flow_world import EVERYTHING, World
from tests.support.pool_slots import book_on
from tests.support.principals import principal

MONDAY_MORNING = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)
TUESDAY_HOLIDAY = date(2026, 1, 6)
TUESDAY_LATER = datetime(2026, 1, 13, 8, 0, tzinfo=UTC)
NEW_YORK_0900 = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)
BETA_ADMIN = principal("b-1", "B", frozenset({Role.ORG_ADMIN}), frozenset({"beta"}), frozenset())


def _horizon_for(world: World) -> Callable[[int], int]:
    return lambda organisation_id: 14 if organisation_id == world.acme else 7


async def _seed(world: World) -> dict[str, int]:
    """Seed ``desk`` (Acme, Amsterdam) and ``kassa`` (Beta, New York); return their ids."""
    async with world.uow.locked() as tx:
        desk = await tx.add_group(make_group(id=0, organisation_id=world.acme, slug="desk"))
        kassa = await tx.add_group(
            make_group(id=0, organisation_id=world.beta, slug="kassa", timezone="America/New_York")
        )
        monday = await tx.add_schedule_rule(desk.id, ScheduleRule(weekday=0, window=window()))
        await tx.add_schedule_rule(desk.id, ScheduleRule(weekday=1, window=window(capacity=1)))
        await tx.add_schedule_rule(kassa.id, ScheduleRule(weekday=0, window=window()))
        await tx.add_schedule_override(desk.id, ScheduleOverride(date(2026, 1, 12), None))
        national = await tx.add_holiday_calendar(HolidayCalendar(None, "landelijk", "Landelijk"))
        own = await tx.add_holiday_calendar(HolidayCalendar(None, "eigen", "Eigen"))
        await tx.add_holiday(Holiday(national.id or 0, TUESDAY_HOLIDAY, "Feestdag"))
        await tx.add_holiday(Holiday(own.id or 0, date(2026, 1, 8), "Eigen dag"))
        await tx.add_holiday(Holiday(own.id or 0, date(2026, 1, 9), "Open dag"))
        await tx.save_organisation_holiday_calendars(world.acme, frozenset({national.id or 0}))
        await tx.save_group_holidays(
            kassa.id,
            GroupHolidays(
                HolidaySource.OWN, frozenset({own.id or 0}), frozenset({date(2026, 1, 9)})
            ),
        )
    service = BookingService(world.uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)
    for number, start in enumerate((SLOT_0900, SLOT_0900, SLOT_0930, SLOT_0930), start=1):
        await book(service, start, "desk", participant(number))
    await book_pending(service, TUESDAY_LATER, "desk", participant(9))
    await book(service, NEW_YORK_0900, "kassa", participant(10))
    async with world.uow.locked() as tx:
        # Lower the staffing below the bookings: two shortfalls, one of them accepted.
        await tx.update_schedule_rule(
            desk.id, monday, ScheduleRule(weekday=0, window=window(capacity=1))
        )
        await tx.save_shortfall_acceptance(
            ShortfallAcceptance(desk.id, SLOT_0930, 1, 2, NOW, "planner")
        )
        await tx.add_closure(
            Closure(
                None,
                desk.id,
                datetime(2026, 1, 7, 7, 0, tzinfo=UTC),
                datetime(2026, 1, 7, 12, 0, tzinfo=UTC),
                {"nl": "Gesloten.", "en": "Closed."},
                NOW,
            )
        )
        elsewhere = await tx.add_slot(Slot(None, kassa.id, NOW, NOW + timedelta(minutes=30), 1))
        proposed = await tx.add_slot(
            Slot(
                None,
                kassa.id,
                NEW_YORK_0900 + timedelta(minutes=30),
                NEW_YORK_0900 + timedelta(hours=1),
                2,
            )
        )
    waiting = await book_on(world, elsewhere, 11, status=BookingStatus.AWAITING_REBOOK)
    async with world.uow.locked() as tx:
        await tx.add_proposal(
            HeldProposal(
                None,
                waiting.id or 0,
                proposed.id or 0,
                proposed.start,
                proposed.end,
                SLOT_0900,
                NOW,
            )
        )
    return {"desk": int(desk.id), "kassa": int(kassa.id)}


async def _spans(world: World) -> dict[int, AgendaRange]:
    horizon = _horizon_for(world)
    async with world.uow.read() as tx:
        groups = [s.group for s in await tx.list_groups(EVERYTHING)]
    return {
        g.id: AgendaRange.of(g, g.today(MONDAY_MORNING), horizon(g.organisation_id)) for g in groups
    }


async def test_the_set_returns_what_each_group_read_on_its_own_returns(world: World) -> None:
    ids = await _seed(world)
    spans = await _spans(world)

    async with world.uow.read() as tx:
        together = await tx.get_agenda_records({**spans, 404: spans[ids["desk"]]}, MONDAY_MORNING)
        one_by_one = await records_one_by_one(tx, spans, MONDAY_MORNING)

    assert together == one_by_one
    desk, kassa = together[ids["desk"]], together[ids["kassa"]]
    assert desk.inputs.booked == Counter({SLOT_0900: 2, SLOT_0930: 2, TUESDAY_LATER: 1})
    assert desk.inputs.pending == Counter({TUESDAY_LATER: 1})
    assert [c.notices for c in desk.inputs.closures] == [{"nl": "Gesloten.", "en": "Closed."}]
    assert len(desk.inputs.acceptances) == 1
    assert [o.day for o in desk.inputs.overrides] == [date(2026, 1, 12)]
    assert desk.organisation_calendars
    assert desk.holidays.source is HolidaySource.INHERIT
    assert kassa.inputs.proposed == Counter({NEW_YORK_0900 + timedelta(minutes=30): 1})
    assert kassa.holidays.open_days == frozenset({date(2026, 1, 9)})


async def test_no_groups_no_records(world: World) -> None:
    async with world.uow.read() as tx:
        assert await tx.get_agenda_records({}, MONDAY_MORNING) == {}


async def test_the_summaries_equal_the_old_calculation_per_group(world: World) -> None:
    await _seed(world)
    clock = FixedClock(MONDAY_MORNING)
    horizon = _horizon_for(world)
    agenda = AgendaService(world.uow, clock, AdminService(world.uow, clock), horizon)

    for who in (SUPER, BETA_ADMIN):
        summaries = await agenda.summaries(who)
        assert summaries == await summaries_per_group(world.uow, who, MONDAY_MORNING, horizon)

    everything = await agenda.summaries(SUPER)
    assert (everything["desk"].count, everything["desk"].horizon_days) == (1, 14)
    assert everything["desk"].first is not None
    assert everything["desk"].first.start == SLOT_0900
    assert everything["kassa"].horizon_days == 7
    assert set(await agenda.summaries(BETA_ADMIN)) == {"loket", "kassa"}
