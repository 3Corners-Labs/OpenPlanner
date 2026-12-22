"""The agenda's set queries on the SQL adapter and on the fake (ADR 0061 day totals).

``count_confirmed_bookings`` counts per group in the window the caller gives each group: every
group asked for is in the answer, 0 when it has none, and no other group is.
"""

from dataclasses import dataclass
from datetime import timedelta

import pytest

from app.adapters.db import agenda_queries
from app.domain.scheduling import ScheduleRule
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.support.domain import (
    MONDAY,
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
from tests.support.flow_world import World

MONDAY_WINDOW = (SLOT_0900 - timedelta(hours=9), SLOT_0900 + timedelta(hours=15))
"""Monday 5 January, midnight to midnight in Amsterdam, in UTC."""
TUESDAY_WINDOW = (MONDAY_WINDOW[1], MONDAY_WINDOW[1] + timedelta(days=1))


@dataclass(frozen=True)
class Two:
    """Two services open on Mondays, in different organisations, and a booking service."""

    desk: int
    kassa: int
    service: BookingService


async def _open_on_monday(world: World) -> Two:
    """Add ``desk`` (Acme) and ``kassa`` (Beta), plain services open on Monday mornings."""
    ids = []
    async with world.uow.locked() as tx:
        for organisation_id, slug in ((world.acme, "desk"), (world.beta, "kassa")):
            added = await tx.add_group(make_group(id=0, organisation_id=organisation_id, slug=slug))
            await tx.add_schedule_rule(added.id, ScheduleRule(weekday=0, window=window()))
            ids.append(int(added.id))
    service = BookingService(world.uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)
    return Two(ids[0], ids[1], service)


async def _count(world: World, windows: dict[int, tuple]) -> dict[int, int]:  # type: ignore[type-arg]
    async with world.uow.read() as tx:
        return await tx.count_confirmed_bookings(windows)


async def test_no_groups_no_counts(world: World) -> None:
    assert await _count(world, {}) == {}


async def test_counts_confirmed_bookings_per_group_with_zero_for_the_others(world: World) -> None:
    two = await _open_on_monday(world)
    await book(two.service, SLOT_0900, "desk", participant(1))
    await book(two.service, SLOT_0930, "desk", participant(2))
    await book_pending(two.service, SLOT_0900, "kassa", participant(3))  # awaits confirmation

    counted = await _count(world, {two.desk: MONDAY_WINDOW, two.kassa: MONDAY_WINDOW})

    assert counted == {two.desk: 2, two.kassa: 0}


async def test_never_returns_a_group_not_asked_for(world: World) -> None:
    two = await _open_on_monday(world)
    await book(two.service, SLOT_0900, "kassa", participant(1))

    assert await _count(world, {two.desk: MONDAY_WINDOW}) == {two.desk: 0}
    assert await _count(world, {404: MONDAY_WINDOW}) == {404: 0}


async def test_each_group_is_counted_in_its_own_window(world: World) -> None:
    two = await _open_on_monday(world)
    await book(two.service, SLOT_0900, "desk", participant(1))
    await book(two.service, SLOT_0900, "kassa", participant(2))

    counted = await _count(world, {two.desk: MONDAY_WINDOW, two.kassa: TUESDAY_WINDOW})

    assert counted == {two.desk: 1, two.kassa: 0}


async def test_the_window_includes_its_start_and_excludes_its_end(world: World) -> None:
    two = await _open_on_monday(world)
    await book(two.service, SLOT_0900, "desk", participant(1))

    assert await _count(world, {two.desk: (SLOT_0900, SLOT_0930)}) == {two.desk: 1}
    assert await _count(world, {two.desk: (SLOT_0930, SLOT_0930 + timedelta(hours=1))}) == {
        two.desk: 0
    }
    assert await _count(world, {two.desk: (SLOT_0900 - timedelta(hours=1), SLOT_0900)}) == {
        two.desk: 0
    }


async def test_a_long_list_of_groups_is_counted_in_parts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agenda_queries, "IN_LIST_SIZE", 1)
    two = await _open_on_monday(world)
    await book(two.service, SLOT_0900, "desk", participant(1))
    await book(two.service, SLOT_0900, "kassa", participant(2))
    windows = {two.desk: MONDAY_WINDOW, two.kassa: MONDAY_WINDOW, 404: MONDAY_WINDOW}

    assert await _count(world, windows) == {two.desk: 1, two.kassa: 1, 404: 0}


def test_monday_window_is_amsterdam_midnight() -> None:
    assert MONDAY_WINDOW[0].isoformat() == f"{MONDAY - timedelta(days=1)}T23:00:00+00:00"
