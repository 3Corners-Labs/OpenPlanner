"""How many SELECTs the admin overview's agenda figures cost on the SQL adapter.

The day totals (``AgendaService.counts_today``) and the shortfall summaries
(``AgendaService.summaries``) read every group in scope; their number of queries must not grow
with the number of groups. A listener counts only the statements that are
SELECTs: it keeps no statement text and no parameters.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.uow import SqlUnitOfWork
from app.domain.admin import AdminService
from app.domain.agenda_service import AgendaService
from app.domain.scheduling import Organisation, ScheduleRule
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.support.admin import ORG_ADMIN, SUPER
from tests.support.agenda_reference import counts_today_per_group, summaries_per_group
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

MONDAY_MORNING = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)
"""07:00 Amsterdam on the Monday the seeded appointments are on."""


@contextmanager
def counted_selects(engine: AsyncEngine) -> Iterator[list[int]]:
    """Count the SELECT statements run on ``engine``; the count is the list's one item."""
    count = [0]

    def _count(*arguments: Any) -> None:
        statement = arguments[2]
        if statement.lstrip()[:6].upper() == "SELECT":
            count[0] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", _count)
    try:
        yield count
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _count)


async def _seed(uow: SqlUnitOfWork, groups: int) -> None:
    """Seed ``groups`` services, alternately of ``acme`` and ``demo``, open on Mondays.

    Service ``n`` has ``n % 3`` confirmed appointments on the Monday and, when ``n`` is odd, one
    awaiting confirmation; so some count 0, some 1 and some 2.
    """
    async with uow.locked() as tx:
        organisations = [
            (await tx.add_organisation(Organisation(0, name.title(), name))).id
            for name in ("acme", "demo")
        ]
        for number in range(groups):
            added = await tx.add_group(
                make_group(id=0, organisation_id=organisations[number % 2], slug=f"team-{number}")
            )
            await tx.add_schedule_rule(added.id, ScheduleRule(weekday=0, window=window()))
    service = BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)
    people = iter(range(1, 4 * groups + 1))
    for number in range(groups):
        slug = f"team-{number}"
        for start in (SLOT_0900, SLOT_0930)[: number % 3]:
            await book(service, start, slug, participant(next(people)))
        if number % 2:
            await book_pending(service, SLOT_0930, slug, participant(next(people)))


@pytest.fixture
async def agenda(engine: AsyncEngine, request: pytest.FixtureRequest) -> AgendaService:
    uow = SqlUnitOfWork(engine)
    await _seed(uow, request.param)
    clock = FixedClock(MONDAY_MORNING)
    return AgendaService(uow, clock, AdminService(uow, clock), horizon_days=14)


@pytest.mark.parametrize("agenda", [3, 10, 30], indirect=True)
async def test_todays_counts_cost_at_most_three_selects(
    agenda: AgendaService, engine: AsyncEngine
) -> None:
    """Measured before: 4, 11 and 31 SELECTs, one per group and one for the groups."""
    with counted_selects(engine) as selects:
        counts = await agenda.counts_today(SUPER)

    assert selects[0] <= 3
    assert counts == await counts_today_per_group(SqlUnitOfWork(engine), SUPER, MONDAY_MORNING)
    assert set(counts.values()) == {0, 1, 2}


@pytest.mark.parametrize("agenda", [10], indirect=True)
async def test_todays_counts_match_the_old_calculation_across_timezones_and_rights(
    agenda: AgendaService, engine: AsyncEngine
) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        demo = await tx.get_organisation("demo")
        assert demo is not None
        far = await tx.add_group(
            make_group(id=0, organisation_id=demo.id, slug="team-far", timezone="America/New_York")
        )
        await tx.add_schedule_rule(far.id, ScheduleRule(weekday=0, window=window()))
    service = BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)
    await book(service, SLOT_0900 + timedelta(hours=6), "team-far", participant(999))

    for principal in (SUPER, ORG_ADMIN):
        counts = await agenda.counts_today(principal)
        assert counts == await counts_today_per_group(uow, principal, MONDAY_MORNING)
    assert (await agenda.counts_today(SUPER))["team-far"] == 1
    assert set(await agenda.counts_today(ORG_ADMIN)) == {f"team-{n}" for n in range(1, 10, 2)} | {
        "team-far"
    }


@pytest.mark.parametrize("agenda", [3, 10, 30], indirect=True)
async def test_the_shortfall_summaries_cost_at_most_fifteen_selects(
    agenda: AgendaService, engine: AsyncEngine
) -> None:
    """Measured before: 31, 101 and 301 SELECTs, about ten per group and one for the groups."""
    with counted_selects(engine) as selects:
        summaries = await agenda.summaries(SUPER)

    assert selects[0] <= 15
    old = await summaries_per_group(SqlUnitOfWork(engine), SUPER, MONDAY_MORNING, 14)
    assert summaries == old
    assert {s.count for s in summaries.values()} == {0}

