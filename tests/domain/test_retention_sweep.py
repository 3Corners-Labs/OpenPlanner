"""The nightly sweep purges what the purge job missed (CLAUDE.md privacy rules, WP-A1)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.domain.audit import Outcome
from app.domain.authorization import Role
from app.domain.booking import Booking, BookingStatus
from app.domain.closure_service import ClosureInput, ClosureService
from app.domain.job_plan import JobStatus, JobSummary, JobType, PlannedJob
from app.domain.retention_limits import (
    DEFAULT_RETENTION_LIMITS,
    RETENTION_AFTER_CLOSURE,
    RetentionLimits,
)
from app.domain.retention_sweep import CLOSURE_NOTICE, RetentionSweep
from app.domain.services import BookingService, ContactInput
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryTransaction, InMemoryUnitOfWork
from tests.support.closures import NOTICES
from tests.support.domain import (
    ADA,
    NOW,
    SLOT_0900,
    SLOT_0930,
    book_confirmed,
    book_pending,
    retention_limits,
)
from tests.support.integration import make_booking
from tests.support.principals import principal

DAY = timedelta(hours=24)
SUPER = principal("s-1", "S", frozenset({Role.SUPERUSER}), frozenset(), frozenset())
GROUP_ADMIN = principal("g-1", "G", frozenset({Role.GROUP_ADMIN}), frozenset(), frozenset({"demo"}))


@pytest.fixture
def sweep(uow: InMemoryUnitOfWork, clock: FixedClock) -> RetentionSweep:
    return RetentionSweep(uow, clock)


async def _book(bookings: BookingService, contact: ContactInput = ADA) -> int:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=contact, locale="nl"
    )
    return receipt.booking.id or 0


def _holds_data(uow: InMemoryUnitOfWork, booking_id: int) -> bool:
    return uow.state.bookings[booking_id].contact is not None


async def test_a_booking_past_its_purge_moment_without_a_purge_is_purged(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    clock.advance(SLOT_0930 - NOW + DAY + timedelta(hours=2))

    result = await sweep.run()

    assert (result.overdue, result.purged, result.failed) == (1, 1, 0)
    assert not _holds_data(uow, booking_id)
    assert uow.state.purged_at[booking_id] == clock.now()
    assert JobType.PURGE_PII not in [j.type for j in uow.state.jobs[booking_id]]  # nothing left


async def test_the_sweep_keeps_the_rename_of_a_guest(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    """ADR 0123 point 7: the sweep deletes the pending jobs, but not the one the purge adds."""
    booking_id = await _book(bookings)
    async with uow.locked() as tx:
        await tx.mark_guest_minted(booking_id, NOW)
    clock.advance(SLOT_0930 - NOW + DAY + timedelta(hours=2))

    await sweep.run()
    await sweep.run()

    assert not _holds_data(uow, booking_id)
    assert [j.type for j in uow.state.jobs[booking_id]] == [JobType.RENAME_GUEST]


async def test_a_booking_whose_purge_job_failed_is_purged_too(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    uow.state.jobs[booking_id] = []  # the job ran out of attempts: no pending job any more
    clock.advance(SLOT_0930 - NOW + DAY + timedelta(hours=2))

    assert (await sweep.run()).purged == 1
    assert not _holds_data(uow, booking_id)


async def test_a_purge_that_is_merely_waiting_for_the_worker_is_left_alone(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    clock.advance(SLOT_0930 - NOW + DAY + timedelta(minutes=30))  # within PURGE_GRACE

    result = await sweep.run()

    assert result.overdue == 0
    assert _holds_data(uow, booking_id)


async def test_the_sweep_is_idempotent(
    sweep: RetentionSweep, bookings: BookingService, clock: FixedClock
) -> None:
    await _book(bookings)
    clock.advance(SLOT_0930 - NOW + 3 * DAY)

    first, second = await sweep.run(), await sweep.run()

    assert first.purged == 1
    assert (second.overdue, second.purged) == (0, 0)


async def test_an_old_backlog_is_reported_and_recorded_without_personal_data(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    await _book(bookings)
    clock.advance(SLOT_0930 - NOW + 3 * DAY)  # older than 48 h

    result = await sweep.run()

    assert result.backlog == 1
    [event] = [e for e in uow.state.audit if e.action == "retention.sweep"]
    assert event.outcome is Outcome.SUCCESS
    assert event.detail == "overdue:1,purged:1,failed:0,backlog:1"
    assert ADA.email not in repr(event)


async def test_a_quiet_night_writes_no_event(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    await _book(bookings)

    result = await sweep.run()

    assert (result.overdue, result.purged, result.failed, result.backlog) == (0, 0, 0, 0)
    assert uow.state.audit == []


async def test_a_dry_run_counts_per_group_and_changes_nothing(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    clock.advance(SLOT_0930 - NOW + 3 * DAY)

    result = await sweep.run(dry_run=True)

    assert (result.overdue, result.purged, result.failed) == (1, 0, 0)
    assert result.per_group == {"demo": 1}
    assert _holds_data(uow, booking_id)
    assert uow.state.audit == []


async def test_an_unconfirmed_booking_is_purged_after_its_deadline_not_its_slot(
    sweep: RetentionSweep, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    receipt = await book_pending(bookings, SLOT_0900, "demo")
    booking = uow.state.bookings[receipt.booking.id or 0]
    assert booking.status is BookingStatus.PENDING_CONFIRMATION
    assert booking.confirm_by is not None
    clock.advance(booking.confirm_by - NOW + DAY + timedelta(hours=2))
    assert clock.now() < booking.end  # the slot has not even started

    assert (await sweep.run()).purged == 1


async def test_a_suspended_booking_follows_its_closure_and_an_open_one_waits_for_the_maximum(
    sweep: RetentionSweep,
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    ended = await _book(bookings)
    receipt = await book_confirmed(
        bookings, group_slug="demo-twee", start=SLOT_0900, contact=ADA, locale="nl"
    )
    open_ended = receipt.booking.id or 0
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, SLOT_0930, NOTICES))
    await closures.close_group(SUPER, "demo-twee", ClosureInput(None, None, NOTICES))
    for planned in (ended, open_ended):
        assert uow.state.bookings[planned].status is BookingStatus.SUSPENDED
    clock.advance(SLOT_0930 - NOW + RETENTION_AFTER_CLOSURE + DAY + timedelta(hours=2))

    result = await sweep.run()

    assert result.purged == 1  # the open-ended one is not yet at its maximum
    assert not _holds_data(uow, ended)
    assert _holds_data(uow, open_ended)


async def test_an_open_closure_cannot_hold_data_past_the_maximum(
    sweep: RetentionSweep,
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    maximum = SLOT_0930 + DEFAULT_RETENTION_LIMITS.max_retention
    clock.advance(maximum - NOW + timedelta(minutes=30))  # within the grace
    assert (await sweep.run()).overdue == 0
    assert _holds_data(uow, booking_id)

    clock.advance(timedelta(hours=1))
    result = await sweep.run()

    assert (result.overdue, result.purged) == (1, 1)
    assert not _holds_data(uow, booking_id)


async def test_a_closure_extended_during_the_sweep_keeps_its_bookings(
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    """The moment is checked again under the lock, with the closure's end of that moment."""
    booking_id = await _book(bookings)
    ends = SLOT_0930 + DAY
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, ends, NOTICES))
    clock.advance(ends + RETENTION_AFTER_CLOSURE + timedelta(hours=2) - NOW)
    [closure_id] = uow.state.closures

    def extends_meanwhile(_organisation_id: int) -> RetentionLimits:
        """Limits read after the candidates and before the lock: an admin extends in between."""
        closure = uow.state.closures[closure_id]
        uow.state.closures[closure_id] = replace(closure, ends_at=ends + 10 * DAY)
        return DEFAULT_RETENTION_LIMITS

    result = await RetentionSweep(uow, clock, extends_meanwhile).run()

    assert (result.overdue, result.purged) == (1, 0)
    assert _holds_data(uow, booking_id)


async def test_the_sweep_uses_the_maximum_of_the_bookings_organisation(
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    clock.advance(SLOT_0930 - NOW + 31 * DAY)
    shorter = RetentionSweep(
        uow,
        clock,
        lambda _org: RetentionLimits.of(after_hours=24, max_retention_days=30, notice_days=3),
    )

    assert (await RetentionSweep(uow, clock).run(dry_run=True)).overdue == 0
    assert (await shorter.run()).purged == 1
    assert not _holds_data(uow, booking_id)


def _notices(uow: InMemoryUnitOfWork) -> list[tuple[str | None, str]]:
    return [(e.group, e.detail) for e in uow.state.audit if e.action == CLOSURE_NOTICE]


async def test_the_administrators_are_told_before_the_maximum_with_counts_and_a_date(
    sweep: RetentionSweep,
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    maximum = SLOT_0930 + DEFAULT_RETENTION_LIMITS.max_retention
    clock.advance(maximum - timedelta(days=15) - NOW)
    assert (await sweep.run()).notices == 0
    assert _notices(uow) == []

    clock.advance(timedelta(days=1))  # 14 days left: the notice period
    # An ordinary overdue booking of another group comes first: it is purged in the same round
    # and does not keep the closure from being announced.
    uow.state.bookings[0] = make_booking(id=0, group_id=2)
    result = await sweep.run()

    assert (result.overdue, result.purged, result.notices) == (1, 1, 1)
    [(group, detail)] = _notices(uow)
    assert group == "demo"
    [closure_id] = uow.state.closures
    assert detail == f"closure:{closure_id},bookings:1,delete_by:{maximum.date().isoformat()}"
    assert "@" not in detail  # counts and a date, no participant data


async def test_the_notice_is_given_once_a_day_and_not_for_a_dry_run(
    sweep: RetentionSweep,
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    clock.advance(SLOT_0930 + DEFAULT_RETENTION_LIMITS.max_retention - NOW - timedelta(days=10))

    await sweep.run(dry_run=True)
    assert _notices(uow) == []
    await sweep.run()
    await sweep.run()
    assert len(_notices(uow)) == 1
    clock.advance(DAY)
    await sweep.run()

    assert len(_notices(uow)) == 2


async def test_a_closure_that_ends_before_the_maximum_needs_no_notice(
    sweep: RetentionSweep,
    bookings: BookingService,
    closures: ClosureService,
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
) -> None:
    await _book(bookings)
    ends = SLOT_0930 + timedelta(days=60)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, ends, NOTICES))
    clock.advance(ends + RETENTION_AFTER_CLOSURE - NOW - timedelta(days=5))  # before the maximum

    assert (await sweep.run()).notices == 0
    assert _notices(uow) == []


@pytest.fixture(
    params=["confirmed", "cancelled", "awaiting_rebook", "pending_confirmation", "refused"]
)
def retention_booking(request: pytest.FixtureRequest, uow: InMemoryUnitOfWork) -> Booking:
    """Store a booking whose retention event is 5 January at 08:30 UTC, independent of status."""
    status = BookingStatus(request.param)
    event = datetime.fromisoformat("2026-01-05T08:30:00+00:00")
    fields: dict[str, object] = {"status": status}
    if status is BookingStatus.CANCELLED:
        fields.update(
            start=datetime.fromisoformat("2026-01-12T08:00:00+00:00"),
            end=datetime.fromisoformat("2026-01-12T08:30:00+00:00"),
            cancelled_at=event,
        )
    elif status is BookingStatus.AWAITING_REBOOK:
        fields.update(
            start=datetime.fromisoformat("2025-12-29T08:00:00+00:00"),
            end=datetime.fromisoformat("2025-12-29T08:30:00+00:00"),
            rebook_by=event,
        )
    elif status is BookingStatus.PENDING_CONFIRMATION:
        fields.update(
            start=datetime.fromisoformat("2026-01-12T08:00:00+00:00"),
            end=datetime.fromisoformat("2026-01-12T08:30:00+00:00"),
            confirm_by=event,
        )
    elif status is BookingStatus.REFUSED:
        fields.update(
            start=datetime.fromisoformat("2026-01-12T08:00:00+00:00"),
            end=datetime.fromisoformat("2026-01-12T08:30:00+00:00"),
            created_at=event,
        )
    booking = make_booking(**fields)
    uow.state.bookings[123] = booking
    return booking


@pytest.mark.parametrize(
    ("hours", "moment", "count"),
    [
        (1, "2026-01-05T10:29:59.999999+00:00", 0),
        (1, "2026-01-05T10:30:00+00:00", 0),
        (1, "2026-01-05T10:30:00.000001+00:00", 1),
        (24, "2026-01-06T09:29:59.999999+00:00", 0),
        (24, "2026-01-06T09:30:00+00:00", 0),
        (24, "2026-01-06T09:30:00.000001+00:00", 1),
    ],
    ids=[
        "short-before",
        "short-at",
        "short-after",
        "default-before",
        "default-at",
        "default-after",
    ],
)
async def test_sweep_due_boundary_follows_each_status_event_and_organisation_period(
    retention_booking: Booking, uow: InMemoryUnitOfWork, hours: int, moment: str, count: int
) -> None:
    """The sweep deletes only past the event's period and the one-hour grace (ADR 0149)."""
    sweep = RetentionSweep(
        uow, FixedClock(datetime.fromisoformat(moment)), lambda _org: retention_limits(hours)
    )

    result = await sweep.run()

    assert (result.overdue, result.purged) == (count, count)
    assert (uow.state.bookings[123].contact is None) is bool(count)


@pytest.mark.parametrize("hours", [1, 24])
@pytest.mark.parametrize(
    ("moment", "backlog"),
    [
        ("2026-01-07T08:29:59.999999+00:00", 0),
        ("2026-01-07T08:30:00.000001+00:00", 1),
    ],
    ids=["just-before-48-hours", "just-after-48-hours"],
)
async def test_sweep_alert_counts_from_each_status_event_regardless_of_shorter_retention(
    retention_booking: Booking, uow: InMemoryUnitOfWork, hours: int, moment: str, backlog: int
) -> None:
    """ADR 0149 point 6: shortening retention must not move the 48-hour alarm."""
    sweep = RetentionSweep(
        uow, FixedClock(datetime.fromisoformat(moment)), lambda _org: retention_limits(hours)
    )

    result = await sweep.run(dry_run=True)

    assert result.backlog == backlog


@pytest.mark.parametrize(
    ("status", "handled", "purged"),
    [
        (JobStatus.PENDING, True, 0),
        (JobStatus.RUNNING, True, 0),
        (JobStatus.DONE, True, 1),
        (JobStatus.FAILED, True, 1),
        (JobStatus.PENDING, False, 1),
        (JobStatus.RUNNING, False, 1),
    ],
)
async def test_only_unfinished_work_the_worker_handles_delays_the_sweep(
    uow: InMemoryUnitOfWork, status: JobStatus, handled: bool, purged: int
) -> None:
    """ADR 0149 point 5: terminal jobs and unavailable integrations are not retention holds."""
    uow.state.bookings[123] = make_booking()
    uow.state.failed_jobs[123] = [JobSummary(JobType.SEND_CANCELLATION, status, NOW)]
    types = frozenset({JobType.SEND_CANCELLATION}) if handled else frozenset({JobType.PURGE_PII})
    sweep = RetentionSweep(
        uow,
        FixedClock(datetime.fromisoformat("2026-01-05T11:30:00+00:00")),
        lambda _org: retention_limits(1),
        types,
    )

    result = await sweep.run()

    assert (result.overdue, result.purged, result.failed) == (1, purged, 0)


@pytest.mark.parametrize(
    ("moment", "purged"),
    [
        ("2026-01-06T09:29:59.999999+00:00", 0),
        ("2026-01-06T09:30:00.000001+00:00", 1),
    ],
    ids=["before-maximum-and-grace", "after-maximum-and-grace"],
)
async def test_open_work_cannot_delay_the_sweep_past_the_longest_period_and_grace(
    uow: InMemoryUnitOfWork, moment: str, purged: int
) -> None:
    """Short retention may wait for a message, but the 24-hour maximum still applies."""
    uow.state.bookings[123] = make_booking()
    uow.state.jobs[123] = [PlannedJob(JobType.SEND_CANCELLATION, NOW, None)]
    sweep = RetentionSweep(
        uow,
        FixedClock(datetime.fromisoformat(moment)),
        lambda _org: retention_limits(1),
        frozenset({JobType.SEND_CANCELLATION}),
    )

    result = await sweep.run()

    assert result.purged == purged


@pytest.mark.parametrize(
    ("ends", "moment", "purged"),
    [
        ("2026-01-05T08:30:00+00:00", "2026-02-04T09:29:59.999999+00:00", 0),
        ("2026-01-05T08:30:00+00:00", "2026-02-04T09:30:00+00:00", 0),
        ("2026-01-05T08:30:00+00:00", "2026-02-04T09:30:00.000001+00:00", 1),
        (None, "2026-04-05T09:29:59.999999+00:00", 0),
        (None, "2026-04-05T09:30:00+00:00", 0),
        (None, "2026-04-05T09:30:00.000001+00:00", 1),
    ],
    ids=["ended-before", "ended-at", "ended-after", "open-before", "open-at", "open-after"],
)
async def test_short_retention_does_not_override_either_closure_hold_boundary(
    uow: InMemoryUnitOfWork,
    bookings: BookingService,
    closures: ClosureService,
    ends: str | None,
    moment: str,
    purged: int,
) -> None:
    """ADR 0102 and 0149: closed holds last 30 days, open holds at most 90 days by default."""
    booking_id = await _book(bookings)
    await closures.close_group(
        GROUP_ADMIN,
        "demo",
        ClosureInput(None, datetime.fromisoformat(ends) if ends else None, NOTICES),
    )
    sweep = RetentionSweep(
        uow, FixedClock(datetime.fromisoformat(moment)), lambda _org: retention_limits(1)
    )

    result = await sweep.run()

    assert result.purged == purged
    assert (uow.state.bookings[booking_id].contact is None) is bool(purged)


async def test_a_failed_purge_is_counted_without_stopping_the_other_bookings(
    uow: InMemoryUnitOfWork, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The alert must see a failed deletion even when the rest of the sweep succeeds."""
    uow.state.bookings[123] = make_booking()
    uow.state.bookings[124] = make_booking(id=124)
    purge = InMemoryTransaction.purge_personal_data

    async def fail_one(tx: InMemoryTransaction, booking_id: int, now: datetime) -> None:
        """Fail one booking's write and delegate the other to the existing fake."""
        if booking_id == 123:
            raise OSError
        await purge(tx, booking_id, now)

    monkeypatch.setattr(InMemoryTransaction, "purge_personal_data", fail_one)
    sweep = RetentionSweep(uow, FixedClock(datetime.fromisoformat("2026-01-06T10:30:00+00:00")))

    result = await sweep.run()

    assert (result.overdue, result.purged, result.failed, result.backlog) == (2, 1, 1, 0)
    assert uow.state.bookings[123].contact is not None
    assert uow.state.bookings[124].contact is None
    assert [(e.outcome, e.reason) for e in uow.state.audit if e.action == "retention.sweep"] == [
        (Outcome.FAILURE, "OSError")
    ]


async def test_the_sweep_applies_each_organisations_shorter_period_separately(
    uow: InMemoryUnitOfWork,
) -> None:
    """One organisation choosing an hour must not shorten another organisation's period."""
    uow.state.bookings[123] = make_booking()
    uow.state.bookings[124] = make_booking(id=124, group_id=2)
    sweep = RetentionSweep(
        uow,
        FixedClock(datetime.fromisoformat("2026-01-05T11:30:00+00:00")),
        lambda org: retention_limits(1 if org == 1 else 24),
    )

    result = await sweep.run()

    assert result.per_group == {"demo": 1}
    assert uow.state.bookings[123].contact is None
    assert uow.state.bookings[124].contact is not None


async def test_every_kind_of_failure_is_named_once_in_the_event(
    uow: InMemoryUnitOfWork, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The alert names each kind of error, separated by commas, without booking data."""
    uow.state.bookings[123] = make_booking()
    uow.state.bookings[124] = make_booking(id=124)
    uow.state.bookings[125] = make_booking(id=125)
    errors = {123: OSError, 124: ValueError, 125: OSError}

    async def fail(tx: InMemoryTransaction, booking_id: int, now: datetime) -> None:
        """Fail every booking's write, with an error that depends on the booking."""
        raise errors[booking_id]

    monkeypatch.setattr(InMemoryTransaction, "purge_personal_data", fail)
    sweep = RetentionSweep(uow, FixedClock(datetime.fromisoformat("2026-01-06T10:30:00+00:00")))

    result = await sweep.run()

    assert (result.overdue, result.purged, result.failed) == (3, 0, 3)
    assert [(e.outcome, e.reason) for e in uow.state.audit if e.action == "retention.sweep"] == [
        (Outcome.FAILURE, "OSError,ValueError")
    ]
