"""The deletion round applies the organisation's period to every booking (ADR 0149)."""

from collections.abc import Callable
from datetime import timedelta

import pytest

from app.domain.audit import Outcome
from app.domain.deletion_round import DeletionRound
from app.domain.job_plan import PURGE_AFTER, JobStatus, JobSummary, JobType, PlannedJob
from app.domain.retention_limits import RetentionLimits
from app.domain.retention_sweep import SWEPT, RetentionSweep
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import ADA, NOW, SLOT_0900, SLOT_0930, book_confirmed

HOUR = timedelta(hours=1)
ALL = frozenset(JobType)
"""A worker with every integration."""


def limits(hours: int) -> Callable[[int], RetentionLimits]:
    """Return every organisation's limits with ``hours`` as the period."""
    return lambda _organisation_id: RetentionLimits.of(
        after_hours=hours, max_retention_days=90, notice_days=14
    )


async def _book(bookings: BookingService) -> int:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=ADA, locale="nl"
    )
    return receipt.booking.id or 0


def _purges(uow: InMemoryUnitOfWork, booking_id: int) -> list[PlannedJob]:
    return [j for j in uow.state.jobs[booking_id] if j.type is JobType.PURGE_PII]


def _only_the_purge_is_left(uow: InMemoryUnitOfWork, booking_id: int) -> None:
    """Let the worker have done everything else, as it has an hour after an appointment."""
    uow.state.jobs[booking_id] = _purges(uow, booking_id)


async def test_the_purge_comes_forward_once_the_period_is_over(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    _only_the_purge_is_left(uow, booking_id)
    deletion = DeletionRound(uow, clock, limits(1), ALL)

    clock.advance(SLOT_0930 - NOW + HOUR - timedelta(seconds=1))
    assert await deletion.run() == 0
    assert [p.run_at for p in _purges(uow, booking_id)] == [SLOT_0930 + PURGE_AFTER]

    clock.advance(timedelta(seconds=2))
    assert await deletion.run() == 1
    assert [p.run_at for p in _purges(uow, booking_id)] == [clock.now()]
    assert await deletion.run() == 0  # due now: the worker's next loop runs it


async def test_a_cancelled_booking_counts_from_the_cancellation(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=ADA, locale="nl"
    )
    await bookings.cancel(receipt.management_token)
    booking_id = receipt.booking.id or 0
    _only_the_purge_is_left(uow, booking_id)

    clock.advance(2 * HOUR)

    assert await DeletionRound(uow, clock, limits(2), ALL).run() == 1


async def test_the_longest_period_leaves_the_planned_purge_alone(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    _only_the_purge_is_left(uow, booking_id)
    before = _purges(uow, booking_id)
    clock.advance(SLOT_0930 - NOW + PURGE_AFTER)

    assert await DeletionRound(uow, clock, limits(24), ALL).run() == 0
    assert _purges(uow, booking_id) == before


async def test_a_change_of_the_setting_applies_to_a_booking_already_made(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    _only_the_purge_is_left(uow, booking_id)
    hours = 24
    deletion = DeletionRound(uow, clock, lambda org: limits(hours)(org), ALL)
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)
    assert await deletion.run() == 0

    hours = 2

    assert await deletion.run() == 1


async def test_a_message_that_still_has_to_go_is_not_lost(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    """After an outage the cancellation email goes first; the longest period still holds."""
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=ADA, locale="nl"
    )
    await bookings.cancel(receipt.management_token)
    booking_id = receipt.booking.id or 0
    clock.advance(3 * HOUR)

    assert await DeletionRound(uow, clock, limits(1), ALL).run() == 0
    swept = await RetentionSweep(uow, clock, limits(1), ALL).run()

    assert (swept.overdue, swept.purged) == (1, 0)
    kept = {j.type for j in uow.state.jobs[booking_id]}
    assert JobType.SEND_CANCELLATION in kept
    assert [p.run_at for p in _purges(uow, booking_id)] == [NOW + PURGE_AFTER]

    clock.advance(PURGE_AFTER)  # past the longest period and its grace: it goes all the same
    assert (await RetentionSweep(uow, clock, limits(1), ALL).run()).purged == 1
    assert uow.state.bookings[booking_id].contact is None


async def test_work_this_installation_cannot_do_holds_nothing_up(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    """Without a contact center or video its jobs stay planned for ever; the data still goes."""
    booking_id = await _book(bookings)
    assert len(uow.state.jobs[booking_id]) > 1
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)

    assert await DeletionRound(uow, clock, limits(1), ALL).run() == 0
    assert await DeletionRound(uow, clock, limits(1), {JobType.PURGE_PII}).run() == 1


async def test_purge_overdue_after_a_restore_waits_for_nothing(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)

    assert (await RetentionSweep(uow, clock, limits(1)).run()).purged == 1
    assert uow.state.bookings[booking_id].contact is None


async def test_a_failed_purge_is_left_to_the_sweep(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    """The round never plans a second purge, or a failing one would be tried without end."""
    booking_id = await _book(bookings)
    uow.state.jobs[booking_id] = []
    uow.state.failed_jobs[booking_id] = [
        JobSummary(JobType.PURGE_PII, JobStatus.FAILED, SLOT_0930 + HOUR)
    ]
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)

    assert await DeletionRound(uow, clock, limits(1), ALL).run() == 0
    assert _purges(uow, booking_id) == []

    assert (await RetentionSweep(uow, clock, limits(1)).run()).purged == 1
    [event] = [e for e in uow.state.audit if e.action == SWEPT]
    assert event.outcome is Outcome.SUCCESS


@pytest.mark.parametrize("hours", [1, 24])
async def test_a_booking_ahead_is_never_touched(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock, hours: int
) -> None:
    booking_id = await _book(bookings)

    assert await DeletionRound(uow, clock, limits(hours), ALL).run() == 0
    assert uow.state.bookings[booking_id].contact is not None
