"""Booking changes and their deadline boundaries (ADR 0044, 0056 and 0069)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.domain import booking_changes
from app.domain.booking import BookingKind, BookingStatus, ChangeReason, Claim
from app.domain.booking_changes import PlannerRule
from app.domain.channels import ChannelKind
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef
from app.domain.errors import DomainError, ErrorCode
from app.domain.job_plan import PURGE_AFTER, JobType, PlannedJob, is_stale
from app.domain.scheduling import DispatchKind
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import (
    ADA,
    NOW,
    SLOT_0900,
    SLOT_0930,
    book,
    book_confirmed,
    book_pending,
    make_group,
    participant,
)
from tests.support.integration import GROUP, make_booking

REASON = ChangeReason.STAFFING

TOO_LATE = SLOT_0900 - timedelta(minutes=59)
"""Inside the group's planner lead (60 minutes by default) of the 09:00 booking."""

PENDING = BookingStatus.PENDING_CONFIRMATION

REBOOK_REFUSALS = [
    pytest.param((("status", PENDING),), NOW, "booking_not_active", id="pending"),
    pytest.param(
        (("status", BookingStatus.AWAITING_REBOOK),), NOW, "booking_not_active", id="waits"
    ),
    pytest.param((("status", BookingStatus.SUSPENDED),), NOW, "booking_not_active", id="suspended"),
    pytest.param((("status", BookingStatus.CANCELLED),), NOW, "booking_not_active", id="cancelled"),
    pytest.param((("kind", BookingKind.DIRECT),), NOW, "booking_not_active", id="direct-call"),
    pytest.param((), TOO_LATE, "planner_too_late", id="too-late"),
    pytest.param(
        (("contact_center_task", ContactCenterTaskRef("t-1", ContactCenterKind.WEBEX_CC)),),
        NOW,
        "planner_too_late",
        id="dispatched",
    ),
    pytest.param({"claim": Claim(NOW, "pseudonym")}, NOW, "planner_too_late", id="picked-up"),
    # The limits of any change come first: a pending booking this close is too late, as for a move.
    pytest.param((("status", PENDING),), TOO_LATE, "planner_too_late", id="pending-too-late"),
]
"""Bookings a planner may not ask for a new time, with the moment and the refusal's code."""


async def _request(uow: InMemoryUnitOfWork, booking_id: int) -> None:
    async with uow.locked() as tx:
        booking = await tx.get_booking(booking_id)
        assert booking is not None
        group = await tx.get_group_by_id(booking.group_id)
        assert group is not None
        await booking_changes.request_rebook(
            tx, booking, group, NOW, reason=REASON, rebook_days=14, reminder_days=3
        )


async def test_a_request_to_rebook_frees_the_place_and_plans_its_messages(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    receipt = await book(bookings, SLOT_0900, "demo")
    booking_id = receipt.booking.id or 0

    await _request(uow, booking_id)

    waiting = uow.state.bookings[booking_id]
    rebook_by = SLOT_0900 + timedelta(days=14)
    assert (waiting.status, waiting.change_reason, waiting.rebook_by) == (
        BookingStatus.AWAITING_REBOOK,
        REASON,
        rebook_by,
    )
    assert not waiting.holds_place
    assert waiting.on_hold
    assert uow.state.jobs[booking_id] == [
        PlannedJob(JobType.END_WXCC_TASK, NOW, None),
        PlannedJob(JobType.DELETE_VIDEO_ROOM, NOW, None),
        PlannedJob(JobType.DELETE_TRIAL_CALL, NOW, None),
        PlannedJob(JobType.SEND_REBOOK_REQUEST, NOW, None, ChannelKind.EMAIL),
        PlannedJob(JobType.SEND_REBOOK_REQUEST, NOW, None, ChannelKind.SMS),
        PlannedJob(
            JobType.SEND_REBOOK_REMINDER, rebook_by - timedelta(days=3), None, ChannelKind.EMAIL
        ),
        PlannedJob(
            JobType.SEND_REBOOK_REMINDER, rebook_by - timedelta(days=3), None, ChannelKind.SMS
        ),
        PlannedJob(JobType.LAPSE_REBOOK, rebook_by, None),
        PlannedJob(JobType.PURGE_PII, rebook_by + PURGE_AFTER, None),
    ]
    # The freed place can be booked again at once.
    await book(bookings, SLOT_0900, "demo", participant(2))
    await book(bookings, SLOT_0900, "demo", participant(3))


async def test_without_a_phone_number_the_request_goes_by_email_only(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=replace(ADA, phone=None), locale="nl"
    )
    await _request(uow, receipt.booking.id or 0)

    channels = {j.channel for j in uow.state.jobs[receipt.booking.id or 0] if j.channel}
    assert channels == {ChannelKind.EMAIL}


async def test_only_a_confirmed_booking_can_be_asked_to_rebook(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    receipt = await book(bookings, SLOT_0900, "demo")
    await bookings.cancel(receipt.management_token)

    with pytest.raises(DomainError) as caught:
        await _request(uow, receipt.booking.id or 0)

    assert caught.value.code is ErrorCode.BOOKING_NOT_ACTIVE


def test_a_planner_may_ask_a_confirmed_booking_in_time_for_a_new_time() -> None:
    booking = make_booking()

    booking_changes.ensure_planner_may_request_rebook(booking, GROUP, NOW)
    assert booking_changes.planner_may_request_rebook(booking, GROUP, NOW)


@pytest.mark.parametrize(("changes", "now", "refusal"), REBOOK_REFUSALS)
def test_a_planner_asks_no_other_booking_for_a_new_time(
    changes: tuple[tuple[str, object], ...], now: datetime, refusal: str
) -> None:
    """One rule for the request, its form and the agenda's link (ADR 0056 point 11)."""
    booking = make_booking(**dict(changes))

    with pytest.raises(DomainError) as caught:
        booking_changes.ensure_planner_may_request_rebook(booking, GROUP, now)
    assert caught.value.code.value == refusal
    assert not booking_changes.planner_may_request_rebook(booking, GROUP, now)


def test_a_planner_leaves_a_booking_an_agent_picked_up_alone() -> None:
    """ADR 0044 point 6: the queue may show it before the planner lead starts."""
    picked_up = make_booking(claim=Claim(NOW, "pseudonym"))

    with pytest.raises(DomainError, match="planner_too_late"):
        booking_changes.ensure_planner_may_change(picked_up, GROUP, NOW)
    released = replace(picked_up, claim=None)
    assert booking_changes.planner_may_change(released, GROUP, NOW)


async def test_the_participant_chooses_a_new_time_without_a_deadline(
    uow: InMemoryUnitOfWork, bookings: BookingService, clock: FixedClock
) -> None:
    receipt = await book(bookings, SLOT_0900, "demo")
    await _request(uow, receipt.booking.id or 0)
    clock.advance(SLOT_0900 + timedelta(days=2) - NOW)  # past the original time

    details = await bookings.find(receipt.management_token)
    moved = await bookings.reschedule(receipt.management_token, SLOT_0930 + timedelta(days=7))

    assert details.changeable
    assert moved.booking.status is BookingStatus.CONFIRMED
    old = uow.state.bookings[receipt.booking.id or 0]
    assert old.status is BookingStatus.CANCELLED
    assert not any(j.type is JobType.LAPSE_REBOOK for j in uow.state.jobs[old.id or 0])


async def test_a_booking_awaiting_a_new_time_cannot_move_into_an_archived_group(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    # Release audit v0.4.0 P2 (#517): archiving passes while the last booking awaits a new time,
    # and an already open reschedule form must not place a confirmed booking afterwards.
    receipt = await book(bookings, SLOT_0900, "demo")
    booking_id = receipt.booking.id or 0
    await _request(uow, booking_id)
    uow.state.groups[1] = replace(uow.state.groups[1], archived_at=NOW)
    bookings_before = dict(uow.state.bookings)

    with pytest.raises(DomainError) as caught:
        await bookings.reschedule(receipt.management_token, SLOT_0930 + timedelta(days=7))

    assert caught.value.code is ErrorCode.GROUP_NOT_FOUND
    assert uow.state.bookings == bookings_before  # nothing placed, the old one untouched


async def test_the_participant_can_cancel_a_request_to_rebook(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    receipt = await book(bookings, SLOT_0900, "demo")
    await _request(uow, receipt.booking.id or 0)

    cancelled = await bookings.cancel(receipt.management_token)

    assert cancelled.status is BookingStatus.CANCELLED
    assert cancelled.change_reason is REASON


async def test_an_unanswered_request_lapses_with_a_message(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    receipt = await book(bookings, SLOT_0900, "demo")
    booking_id = receipt.booking.id or 0
    await _request(uow, booking_id)
    later = SLOT_0900 + timedelta(days=14)

    async with uow.locked() as tx:
        booking = await tx.get_booking(booking_id)
        assert booking is not None
        assert await booking_changes.lapse(tx, booking, later)

    lapsed = uow.state.bookings[booking_id]
    assert (lapsed.status, lapsed.cancelled_at) == (BookingStatus.CANCELLED, later)
    messages = [(j.type, j.channel) for j in uow.state.jobs[booking_id] if j.run_at == later]
    assert (JobType.SEND_REBOOK_LAPSED, ChannelKind.EMAIL) in messages
    assert (JobType.SEND_REBOOK_LAPSED, ChannelKind.SMS) in messages


async def test_a_lapse_after_the_participant_acted_does_nothing(
    uow: InMemoryUnitOfWork, bookings: BookingService
) -> None:
    receipt = await book(bookings, SLOT_0900, "demo")
    booking_id = receipt.booking.id or 0
    await _request(uow, booking_id)
    await bookings.cancel(receipt.management_token)

    async with uow.locked() as tx:
        booking = await tx.get_booking(booking_id)
        assert booking is not None
        assert not await booking_changes.lapse(tx, booking, NOW)


def test_rebook_notices_go_only_while_the_request_is_open(
    uow: InMemoryUnitOfWork,
) -> None:
    from tests.support.closures import confirmed_booking

    waiting = confirmed_booking().request_rebook(REASON, SLOT_0900 + timedelta(days=14))

    assert not is_stale(None, waiting, JobType.SEND_REBOOK_REMINDER)
    assert is_stale(None, waiting.cancel(NOW), JobType.SEND_REBOOK_REMINDER)
    assert is_stale(None, confirmed_booking(), JobType.SEND_REBOOK_REQUEST)


@pytest.mark.parametrize("kind", [DispatchKind.CONTACT_CENTER, DispatchKind.OPENPLANNER_QUEUE])
@pytest.mark.parametrize(
    ("moment", "refused"),
    [
        ("2026-01-05T06:29:59.999999+00:00", False),
        ("2026-01-05T06:30:00+00:00", True),
        ("2026-01-05T06:30:00.000001+00:00", True),
    ],
    ids=["just-before", "at-deadline", "just-after"],
)
def test_participant_move_obeys_the_configured_lead_boundary(
    kind: DispatchKind, moment: str, refused: bool
) -> None:
    """ADR 0069: both kinds use the configured 90 minutes, not the default or dispatch lead."""
    group = make_group(dispatch_kind=kind, participant_change_lead_minutes=90)
    booking = make_booking()
    now = datetime.fromisoformat(moment)

    if refused:
        with pytest.raises(DomainError) as caught:
            booking_changes.ensure_participant_may_move(booking, group, now)
        assert caught.value.code is ErrorCode.BOOKING_LOCKED
    else:
        booking_changes.ensure_participant_may_move(booking, group, now)


@pytest.mark.parametrize("kind", [DispatchKind.CONTACT_CENTER, DispatchKind.OPENPLANNER_QUEUE])
@pytest.mark.parametrize(
    ("moment", "refused"),
    [
        ("2026-01-05T07:59:59.999999+00:00", False),
        ("2026-01-05T08:00:00+00:00", True),
        ("2026-01-05T08:00:00.000001+00:00", True),
    ],
    ids=["just-before", "at-start", "just-after"],
)
def test_participant_cancellation_obeys_the_start_boundary_even_after_dispatch(
    kind: DispatchKind, moment: str, refused: bool
) -> None:
    """ADR 0069: an existing task does not bring the cancellation deadline forward."""
    group = make_group(dispatch_kind=kind)
    booking = make_booking(
        contact_center_task=ContactCenterTaskRef("demo", ContactCenterKind.WEBEX_CC)
    )
    now = datetime.fromisoformat(moment)

    if refused:
        with pytest.raises(DomainError) as caught:
            booking_changes.ensure_participant_may_cancel(booking, group, now)
        assert caught.value.code is ErrorCode.BOOKING_LOCKED
    else:
        booking_changes.ensure_participant_may_cancel(booking, group, now)


@pytest.mark.parametrize("status", [BookingStatus.CONFIRMED, BookingStatus.PENDING_CONFIRMATION])
@pytest.mark.parametrize(
    ("moment", "allowed"),
    [
        ("2026-01-05T06:29:59.999999+00:00", True),
        ("2026-01-05T06:30:00+00:00", False),
        ("2026-01-05T06:30:00.000001+00:00", False),
    ],
    ids=["just-before", "at-deadline", "just-after"],
)
def test_planner_changes_obey_the_configured_lead_boundary(
    status: BookingStatus, moment: str, allowed: bool
) -> None:
    """ADR 0044 and 0056: pending and confirmed bookings share the planner's limit."""
    group = make_group(planner_change_min_lead_minutes=90)
    booking = make_booking(status=status)
    now = datetime.fromisoformat(moment)

    assert booking_changes.planner_may_change(booking, group, now) is allowed
    if allowed:
        booking_changes.ensure_planner_may_change(booking, group, now)
    else:
        with pytest.raises(DomainError) as caught:
            booking_changes.ensure_planner_may_change(booking, group, now)
        assert caught.value.code is ErrorCode.PLANNER_TOO_LATE


@pytest.mark.parametrize(
    ("moment", "allowed"),
    [
        ("2026-01-05T06:29:59.999999+00:00", True),
        ("2026-01-05T06:30:00+00:00", False),
        ("2026-01-05T06:30:00.000001+00:00", False),
    ],
    ids=["just-before", "at-deadline", "just-after"],
)
def test_planner_rebook_request_obeys_the_same_lead_boundary(moment: str, allowed: bool) -> None:
    """The request-to-rebook path must not lose the planner's change deadline."""
    group = make_group(planner_change_min_lead_minutes=90)
    booking = make_booking()
    now = datetime.fromisoformat(moment)

    assert booking_changes.planner_may_request_rebook(booking, group, now) is allowed
    if allowed:
        booking_changes.ensure_planner_may_request_rebook(booking, group, now)
    else:
        with pytest.raises(DomainError) as caught:
            booking_changes.ensure_planner_may_request_rebook(booking, group, now)
        assert caught.value.code is ErrorCode.PLANNER_TOO_LATE


@pytest.mark.parametrize("status", [BookingStatus.SUSPENDED, BookingStatus.AWAITING_REBOOK])
@pytest.mark.parametrize(
    "action",
    [booking_changes.ensure_participant_may_move, booking_changes.ensure_participant_may_cancel],
    ids=["move", "cancel"],
)
def test_a_participant_hold_has_no_deadline_even_after_the_original_start(
    status: BookingStatus, action: PlannerRule
) -> None:
    """ADR 0069 point 5: either hold removes the participant's time limit."""
    booking = make_booking(status=status)

    action(booking, GROUP, datetime.fromisoformat("2026-01-06T08:00:00+00:00"))


@pytest.mark.parametrize("microseconds", [0, 1], ids=["at-deadline", "just-after"])
async def test_unconfirmed_lapse_records_the_deadline_even_when_run_late(
    uow: InMemoryUnitOfWork, bookings: BookingService, microseconds: int
) -> None:
    """ADR 0056: cancellation time stays at confirm_by so the retention clock does not drift."""
    receipt = await book_pending(bookings, SLOT_0900, "demo")
    booking = receipt.booking
    now = datetime.fromisoformat("2026-01-02T08:00:00+00:00") + timedelta(microseconds=microseconds)

    async with uow.locked() as tx:
        assert await booking_changes.lapse_unconfirmed(tx, booking, now)

    assert uow.state.bookings[booking.id].cancelled_at == datetime.fromisoformat(
        "2026-01-02T08:00:00+00:00"
    )
