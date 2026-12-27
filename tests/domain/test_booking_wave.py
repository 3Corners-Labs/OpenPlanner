"""The watch on far more new bookings than usual (ADR 0160 step 1)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.domain.alerts import BOOKING_WAVE_EVENT, BOOKING_WAVE_REASON
from app.domain.audit import Outcome, Source
from app.domain.booking import Booking, BookingStatus
from app.domain.booking_wave import (
    CHECK_EVERY,
    BookingWaveWatch,
    WaveLimits,
    day_edges,
    is_wave,
    usual_day,
)
from app.domain.scheduling import Organisation
from app.domain.system_log import SystemLog
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import make_group

LIMITS = WaveLimits(minimum=20, factor=3)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State(
        organisation_slugs={1: "acme"}, organisations={1: Organisation(1, "Acme", "acme")}
    )
    for group_id, slug in enumerate(("balie", "loket"), start=1):
        state.groups[group_id] = make_group(id=group_id, organisation_id=1, slug=slug)
    return InMemoryUnitOfWork(state)


def _made(uow: InMemoryUnitOfWork, at: datetime, count: int, group_id: int = 1) -> None:
    """Add ``count`` bookings made at ``at``."""
    bookings = uow.state.bookings
    for _ in range(count):
        booking_id = len(bookings) + 1
        bookings[booking_id] = Booking(
            booking_id,
            group_id,
            1,
            at + 7 * DAY,
            at + 7 * DAY + HOUR,
            BookingStatus.CONFIRMED,
            None,
            "nl",
            f"hash{booking_id}",
            at,
        )


def _usual(uow: InMemoryUnitOfWork, now: datetime, per_day: int) -> None:
    """Add ``per_day`` bookings to each of the 28 days before the last one."""
    for back in range(1, 29):
        _made(uow, now - back * DAY - HOUR, per_day)


def _watch(
    uow: InMemoryUnitOfWork, clock: FixedClock, reported: set[str] | None = None
) -> BookingWaveWatch:
    async def open_groups() -> set[str]:
        return set(reported or ())

    return BookingWaveWatch(uow, clock, SystemLog(uow, clock), lambda slug: LIMITS, open_groups)


def _events(uow: InMemoryUnitOfWork) -> list[tuple[Outcome, str | None, str, str]]:
    return [
        (e.outcome, e.group, e.reason, e.detail)
        for e in uow.state.audit
        if e.action == BOOKING_WAVE_EVENT
    ]


def test_the_limit_is_the_higher_of_the_minimum_and_the_factor() -> None:
    assert LIMITS.limit(usual=0) == 20
    assert LIMITS.limit(usual=6) == 20
    assert LIMITS.limit(usual=10) == 30


@pytest.mark.parametrize(
    ("count", "already", "wave"),
    [(20, False, False), (21, False, True), (16, True, True), (15, True, False)],
)
def test_a_wave_starts_above_the_limit_and_ends_halfway_to_usual(
    count: int, already: bool, wave: bool
) -> None:
    """With factor 2 the end still lies well above the usual 10, so an ordinary day ends it."""
    assert is_wave(count, usual=10, limit=20, already=already) is wave


def test_the_last_day_ends_now_and_28_days_lie_before_it(clock: FixedClock) -> None:
    edges = day_edges(clock.now())

    assert len(edges) == 30
    assert edges[-1] == clock.now()
    assert edges[0] == clock.now() - 29 * DAY


async def test_a_wave_is_one_alert_at_its_service_and_ends_by_itself(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    _usual(uow, clock.now(), per_day=10)
    _made(uow, clock.now() - HOUR, 30)
    watch = _watch(uow, clock)

    assert await watch.check() == []  # three times the usual number: not above the limit
    _made(uow, clock.now(), 1)
    clock.advance(CHECK_EVERY)
    assert await watch.check() == ["balie"]
    clock.advance(CHECK_EVERY)
    assert await watch.check() == []  # still going on: no second alert
    clock.advance(DAY)
    assert await watch.check() == ["balie"]

    assert _events(uow) == [
        (Outcome.FAILURE, "balie", BOOKING_WAVE_REASON, "count:31,usual:10"),
        (Outcome.SUCCESS, "balie", "", "count:0,usual:10"),
    ]
    assert {(e.source, e.organisation) for e in uow.state.audit} == {(Source.SYSTEM, "acme")}


async def test_an_attack_of_days_does_not_make_itself_usual(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    _usual(uow, clock.now(), per_day=10)
    for back in range(13):
        _made(uow, clock.now() - back * DAY - HOUR, 200)

    assert await _watch(uow, clock).check() == ["balie"]
    assert _events(uow)[0][3].endswith("usual:10")


async def test_a_new_service_is_quiet_up_to_the_minimum(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    _made(uow, clock.now() - HOUR, 20, group_id=1)
    _made(uow, clock.now() - HOUR, 21, group_id=2)

    assert await _watch(uow, clock).check() == ["loket"]


@pytest.mark.parametrize(
    ("days", "usual"),
    [
        ([], 0),
        ([0] * 28, 0),
        ([0] * 25 + [40] * 3, 0),  # three days of an attack on a quiet service: not usual yet
        ([0] * 24 + [40] * 4, 40),
        ([0] * 18 + [40] * 10, 40),  # open for ten days: the weeks before do not count
        ([1] + [0] * 24 + [40] * 3, 0),
        ([10] * 15 + [200] * 13, 10),
    ],
)
def test_usual_counts_from_the_first_booking_but_always_a_week(days: list[int], usual: int) -> None:
    assert usual_day(days) == usual


async def test_an_attack_on_a_quiet_service_stays_visible_for_days(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    watch = _watch(uow, clock)
    changes = []
    for _ in range(4):
        _made(uow, clock.now(), 200)
        clock.advance(DAY)
        changes += await watch.check()

    assert changes == ["balie"]  # opened on the first day, not closed since


async def test_archiving_the_service_ends_its_alert(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    _made(uow, clock.now() - HOUR, 60)
    watch = _watch(uow, clock)
    await watch.check()
    uow.state.groups[1] = replace(uow.state.groups[1], archived_at=clock.now())

    clock.advance(CHECK_EVERY)
    assert await watch.check() == ["balie"]
    clock.advance(CHECK_EVERY)
    assert await watch.check() == []
    assert [(outcome, group) for outcome, group, _, _ in _events(uow)] == [
        (Outcome.FAILURE, "balie"),
        (Outcome.SUCCESS, "balie"),
    ]


async def test_moves_and_refused_bookings_do_not_count(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    _made(uow, clock.now() - HOUR, 60)
    for number, booking in list(uow.state.bookings.items()):
        if number > 40:
            continue
        change = {"rescheduled_from_id": 99} if number % 2 else {"status": BookingStatus.REFUSED}
        uow.state.bookings[number] = replace(booking, **change)

    assert await _watch(uow, clock).check() == []


async def test_a_cancelled_booking_still_counts(uow: InMemoryUnitOfWork, clock: FixedClock) -> None:
    _made(uow, clock.now() - HOUR, 21)
    for number, booking in list(uow.state.bookings.items()):
        uow.state.bookings[number] = replace(booking, status=BookingStatus.CANCELLED)

    assert await _watch(uow, clock).check() == ["balie"]


async def test_it_counts_at_most_once_per_five_minutes(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    watch = _watch(uow, clock)
    await watch.check()
    _made(uow, clock.now(), 21)
    clock.advance(CHECK_EVERY - timedelta(seconds=1))
    assert await watch.check() == []
    clock.advance(timedelta(seconds=1))
    assert await watch.check() == ["balie"]


async def test_a_restart_continues_from_the_open_alert(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    _made(uow, clock.now() - HOUR, 11)  # under the limit of 20, above halfway
    assert await _watch(uow, clock, reported={"balie"}).check() == []
    assert _events(uow) == []

    clock.advance(DAY)
    assert await _watch(uow, clock, reported={"balie"}).check() == ["balie"]
    assert _events(uow) == [(Outcome.SUCCESS, "balie", "", "count:0,usual:0")]
