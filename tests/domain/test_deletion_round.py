"""The deletion round applies the organisation's period to every booking (ADR 0149)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.domain import deletion_round
from app.domain.audit import Outcome
from app.domain.authorization import Role
from app.domain.closure_service import ClosureInput, ClosureService
from app.domain.deletion_round import DeletionRound, RoundResult
from app.domain.job_plan import PURGE_AFTER, JobStatus, JobSummary, JobType, PlannedJob, plan_purge
from app.domain.ports import Transaction
from app.domain.retention_limits import RETENTION_AFTER_CLOSURE, RetentionLimits
from app.domain.retention_sweep import SWEPT, RetentionSweep
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.closures import NOTICES
from tests.support.domain import ADA, NOW, SLOT_0900, SLOT_0930, book_confirmed, retention_limits
from tests.support.principals import principal

HOUR = timedelta(hours=1)
GROUP_ADMIN = principal("g-1", "G", frozenset({Role.GROUP_ADMIN}), frozenset(), frozenset({"demo"}))
ALL = frozenset(JobType)
"""A worker with every integration."""


def limits(hours: int) -> Callable[[int], RetentionLimits]:
    """Return every organisation's limits with ``hours`` as the period."""
    return lambda _organisation_id: retention_limits(hours)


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
    assert await deletion.run() == RoundResult()
    assert [p.run_at for p in _purges(uow, booking_id)] == [SLOT_0930 + PURGE_AFTER]

    clock.advance(timedelta(seconds=2))
    assert await deletion.run() == RoundResult(1)
    assert [p.run_at for p in _purges(uow, booking_id)] == [clock.now()]
    assert await deletion.run() == RoundResult()  # due now: the worker's next loop runs it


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

    assert await DeletionRound(uow, clock, limits(2), ALL).run() == RoundResult(1)


async def test_the_longest_period_leaves_the_planned_purge_alone(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    _only_the_purge_is_left(uow, booking_id)
    before = _purges(uow, booking_id)
    clock.advance(SLOT_0930 - NOW + PURGE_AFTER)

    assert await DeletionRound(uow, clock, limits(24), ALL).run() == RoundResult()
    assert _purges(uow, booking_id) == before


async def test_a_change_of_the_setting_applies_to_a_booking_already_made(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    _only_the_purge_is_left(uow, booking_id)
    hours = 24
    deletion = DeletionRound(uow, clock, lambda org: limits(hours)(org), ALL)
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)
    assert await deletion.run() == RoundResult()

    hours = 2

    assert await deletion.run() == RoundResult(1)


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

    assert await DeletionRound(uow, clock, limits(1), ALL).run() == RoundResult()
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

    assert await DeletionRound(uow, clock, limits(1), ALL).run() == RoundResult()
    assert await DeletionRound(uow, clock, limits(1), {JobType.PURGE_PII}).run() == RoundResult(1)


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

    assert await DeletionRound(uow, clock, limits(1), ALL).run() == RoundResult()
    assert _purges(uow, booking_id) == []

    assert (await RetentionSweep(uow, clock, limits(1)).run()).purged == 1
    [event] = [e for e in uow.state.audit if e.action == SWEPT]
    assert event.outcome is Outcome.SUCCESS


@pytest.mark.parametrize("hours", [1, 24])
async def test_a_booking_ahead_is_never_touched(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock, hours: int
) -> None:
    booking_id = await _book(bookings)

    assert await DeletionRound(uow, clock, limits(hours), ALL).run() == RoundResult()
    assert uow.state.bookings[booking_id].contact is not None


async def test_a_booking_that_fails_holds_up_no_other(
    bookings: BookingService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = await _book(bookings)
    second = (
        await book_confirmed(bookings, group_slug="demo", start=SLOT_0930, contact=ADA, locale="nl")
    ).booking.id or 0
    for booking_id in (first, second):
        _only_the_purge_is_left(uow, booking_id)
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)
    real = deletion_round.move_purge

    async def broken(tx: Transaction, booking_id: int, at: datetime) -> None:
        if booking_id == first:
            raise RuntimeError("database locked")
        await real(tx, booking_id, at)

    monkeypatch.setattr(deletion_round, "move_purge", broken)

    result = await DeletionRound(uow, clock, limits(1), ALL).run()

    assert result == RoundResult(1, ("RuntimeError",))
    assert [p.run_at for p in _purges(uow, first)] == [SLOT_0930 + PURGE_AFTER]
    assert [p.run_at for p in _purges(uow, second)] == [clock.now()]


async def test_an_organisation_whose_limits_cannot_be_read_holds_up_no_other(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    first = await _book(bookings)
    second = (
        await book_confirmed(bookings, group_slug="demo", start=SLOT_0930, contact=ADA, locale="nl")
    ).booking.id or 0
    for booking_id in (first, second):
        _only_the_purge_is_left(uow, booking_id)
    clock.advance(SLOT_0930 - NOW + 3 * HOUR)
    answers = iter([None, retention_limits(1)])

    def unreadable_once(_organisation_id: int) -> RetentionLimits:
        found = next(answers)
        if found is None:
            raise LookupError("no settings")
        return found

    result = await DeletionRound(uow, clock, unreadable_once, ALL).run()

    assert result == RoundResult(1, ("LookupError",))
    assert [p.run_at for p in _purges(uow, second)] == [clock.now()]


async def test_a_closure_extended_during_the_round_keeps_its_purge(
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    booking_id = await _book(bookings)
    ends = SLOT_0930 + PURGE_AFTER
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, ends, NOTICES))
    clock.advance(ends + RETENTION_AFTER_CLOSURE + HOUR - NOW)
    [closure_id] = uow.state.closures
    later = clock.now() + 10 * PURGE_AFTER

    def extends_meanwhile(_organisation_id: int) -> RetentionLimits:
        """Read after the candidates and before the lock: an admin extends the closure."""
        closure = uow.state.closures[closure_id]
        uow.state.closures[closure_id] = replace(closure, ends_at=ends + 10 * PURGE_AFTER)
        uow.state.jobs[booking_id] = plan_purge(later)
        return retention_limits()

    assert await DeletionRound(uow, clock, extends_meanwhile, ALL).run() == RoundResult()
    assert [p.run_at for p in _purges(uow, booking_id)] == [later]
