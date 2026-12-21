from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Outcome
from app.domain.authorization import Role
from app.domain.booking import BookingStatus
from app.domain.closure import Closure
from app.domain.closure_service import ClosureInput, ClosureService
from app.domain.direct_queue import DirectAvailability
from app.domain.errors import DomainError, ErrorCode
from app.domain.job_plan import JobType
from app.domain.retention_limits import (
    DEFAULT_RETENTION_LIMITS,
    RETENTION_AFTER_CLOSURE,
    RetentionLimits,
)
from app.domain.scheduling import Offer
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.closures import NOTICES, three_groups
from tests.support.cross_group import booking_id_methods, refused_as_unknown
from tests.support.domain import (
    ADA,
    MONDAY,
    NOW,
    SLOT_0900,
    SLOT_0930,
    book_confirmed,
    book_pending,
    with_team_invite,
)
from tests.support.principals import principal

SUPER = principal("s-1", "S", frozenset({Role.SUPERUSER}), frozenset(), frozenset())
ORG_ADMIN = principal("o-1", "O", frozenset({Role.ORG_ADMIN}), frozenset({"demo"}), frozenset())
GROUP_ADMIN = principal("g-1", "G", frozenset({Role.GROUP_ADMIN}), frozenset(), frozenset({"demo"}))
OTHER_TEAM = principal(
    "g-2", "G2", frozenset({Role.GROUP_ADMIN}), frozenset(), frozenset({"andere-team"})
)
NEXT_MONDAY = SLOT_0900 + timedelta(days=7)
UNTIL_TUESDAY = ClosureInput(None, SLOT_0900 + timedelta(days=1), NOTICES)


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(three_groups())


async def _book(bookings: BookingService, start: datetime = SLOT_0900, slug: str = "demo") -> int:
    receipt = await book_confirmed(bookings, group_slug=slug, start=start, contact=ADA, locale="nl")
    return receipt.booking.id or 0


def _jobs(uow: InMemoryUnitOfWork, booking_id: int) -> list[JobType]:
    return [job.type for job in uow.state.jobs[booking_id]]


def _status(uow: InMemoryUnitOfWork, booking_id: int) -> BookingStatus:
    return uow.state.bookings[booking_id].status


# --- closing ------------------------------------------------------------------------------


async def test_closing_suspends_covered_bookings_and_keeps_their_data(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    inside = await _book(bookings)
    outside = await _book(bookings, NEXT_MONDAY)

    count = await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    assert count == 1
    booking = uow.state.bookings[inside]
    assert booking.status is BookingStatus.SUSPENDED
    assert booking.contact is not None  # nothing deleted (product owner, 2026-10-25)
    assert _jobs(uow, inside) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_TRIAL_CALL,
        JobType.SEND_SUSPENSION,
        JobType.PURGE_PII,
    ]
    purge = uow.state.jobs[inside][-1]
    assert purge.run_at == UNTIL_TUESDAY.ends_at + RETENTION_AFTER_CLOSURE  # type: ignore[operator]
    assert _status(uow, outside) is BookingStatus.CONFIRMED
    actions = [(e.action, e.detail, e.group) for e in uow.state.audit]
    assert actions == [("closure.manage", "closure.start,bookings:1", "demo")]


async def test_a_closure_suspends_a_pool_booking_as_well_as_a_legacy_one(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    legacy = await _book(bookings, SLOT_0900)
    pooled = await _book(bookings, SLOT_0930)
    slot = uow.state.slots[uow.state.bookings[pooled].slot_id]
    uow.state.slots[slot.id or 0] = replace(
        slot, capacity_pool_id=1, occupied_until=slot.end + timedelta(minutes=5)
    )

    count = await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    assert count == 2
    for booking_id in (legacy, pooled):
        assert _status(uow, booking_id) is BookingStatus.SUSPENDED
        purge = uow.state.jobs[booking_id][-1]
        assert purge.type is JobType.PURGE_PII
        assert purge.run_at == UNTIL_TUESDAY.ends_at + RETENTION_AFTER_CLOSURE  # type: ignore[operator]


async def test_open_ended_closure_purges_at_the_maximum_and_sooner_once_it_ends(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    booking_id = await _book(bookings, NEXT_MONDAY)

    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    assert _jobs(uow, booking_id) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_TRIAL_CALL,
        JobType.SEND_SUSPENSION,
        JobType.PURGE_PII,
    ]
    slot_end = uow.state.bookings[booking_id].end
    assert (
        uow.state.jobs[booking_id][-1].run_at == slot_end + DEFAULT_RETENTION_LIMITS.max_retention
    )

    await closures.lift(GROUP_ADMIN, "demo", reinstate=False)
    assert _jobs(uow, booking_id) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_TRIAL_CALL,
        JobType.SEND_SUSPENSION,
        JobType.PURGE_PII,
    ]
    assert uow.state.jobs[booking_id][-1].run_at == NOW + RETENTION_AFTER_CLOSURE


async def test_a_closure_leaves_an_unconfirmed_booking_to_its_deadline(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    # ADR 0056 §2: it is not suspended; it lapses or is confirmed, and then suspended.
    receipt = await book_pending(bookings, SLOT_0900, "demo")
    booking_id = receipt.booking.id or 0
    jobs = list(uow.state.jobs[booking_id])

    assert await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY) == 0

    assert _status(uow, booking_id) is BookingStatus.PENDING_CONFIRMATION
    assert uow.state.jobs[booking_id] == jobs


async def test_confirming_inside_a_closure_puts_the_booking_on_hold(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    # Release audit v0.4.0 P1: the email link must not let an appointment proceed during an
    # emergency closure that was declared after the booking was made.
    receipt = await book_pending(bookings, SLOT_0900, "demo")
    booking_id = receipt.booking.id or 0
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    held = await bookings.confirm(receipt.management_token)

    assert held.status is BookingStatus.SUSPENDED
    assert held.closure_id is not None
    assert _status(uow, booking_id) is BookingStatus.SUSPENDED
    planned = _jobs(uow, booking_id)
    assert JobType.SEND_SUSPENSION in planned
    assert JobType.CREATE_VIDEO_ROOM not in planned
    assert JobType.DISPATCH_CONTACT_CENTER_TASK not in planned
    assert JobType.SEND_CONFIRMATION not in planned


async def test_closed_group_offers_and_accepts_no_slots(
    closures: ClosureService, bookings: BookingService
) -> None:
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    assert await bookings.availability("demo", MONDAY, MONDAY) == []
    assert await bookings.availability(
        "demo", MONDAY + timedelta(days=7), MONDAY + timedelta(days=7)
    )
    with pytest.raises(DomainError, match="group_closed"):
        await _book(bookings)
    group = await bookings.get_group("demo")
    notice = await bookings.closure_notice(group)
    assert notice is not None
    assert notice.notice("en") == NOTICES["en"]


async def test_upcoming_closure_starts_later(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    early = await _book(bookings)
    starts = ClosureInput(SLOT_0930, SLOT_0930 + timedelta(hours=1), NOTICES)

    assert await closures.close_group(GROUP_ADMIN, "demo", starts) == 0
    assert _status(uow, early) is BookingStatus.CONFIRMED
    assert [s.start for s in await bookings.availability("demo", MONDAY, MONDAY)] == [SLOT_0900]


async def test_a_past_start_means_now(closures: ClosureService, uow: InMemoryUnitOfWork) -> None:
    await closures.close_group(
        GROUP_ADMIN, "demo", ClosureInput(NOW - timedelta(days=3), None, NOTICES)
    )

    assert next(iter(uow.state.closures.values())).starts_at == NOW


async def test_closing_twice_or_with_bad_input_is_refused(
    closures: ClosureService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError, match="ends_at"):
        await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, NOW, NOTICES))
    with pytest.raises(DomainError, match="notice_en"):
        await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, {"nl": "Dicht"}))
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    with pytest.raises(DomainError) as error:
        await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    assert error.value.code is ErrorCode.CLOSURE_EXISTS
    assert len(uow.state.closures) == 1


async def test_other_groups_admin_cannot_close_or_touch_bookings(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    with pytest.raises(DomainError, match="not_permitted"):
        await closures.close_group(OTHER_TEAM, "demo", UNTIL_TUESDAY)
    with pytest.raises(DomainError, match="not_permitted"):
        await closures.cancel(OTHER_TEAM, "demo", booking_id)
    assert _status(uow, booking_id) is BookingStatus.SUSPENDED
    denied = [e for e in uow.state.audit if e.outcome is Outcome.DENIED]
    assert len(denied) == 2


ON_ONE_BOOKING: dict[str, Callable[[ClosureService, int], Awaitable[object]]] = {
    "booking": lambda s, b: s.booking(GROUP_ADMIN, "demo", b),
    "reinstate": lambda s, b: s.reinstate(GROUP_ADMIN, "demo", b),
    "cancel": lambda s, b: s.cancel(GROUP_ADMIN, "demo", b),
    "move": lambda s, b: s.move(GROUP_ADMIN, "demo", b, NEXT_MONDAY),
}
"""Every use case on one booking, by the group admin of ``demo`` through their own group."""


def test_every_use_case_on_one_booking_is_tried_through_another_group() -> None:
    assert set(ON_ONE_BOOKING) == booking_id_methods(ClosureService)


@pytest.mark.parametrize("state", ["on_hold", "not_on_hold"])
@pytest.mark.parametrize("group", ["andere-team", "demo-twee"])
@pytest.mark.parametrize("action", list(ON_ONE_BOOKING))
async def test_another_groups_booking_is_not_found_through_this_group(
    action: str,
    group: str,
    state: str,
    closures: ClosureService,
    bookings: BookingService,
    uow: InMemoryUnitOfWork,
) -> None:
    """The group check comes first, before the rule that only a booking on hold is handled.

    The booking is in another organisation's group or in a sibling group of ``demo``. On hold,
    a use case would show, reinstate, cancel or move it, so a missing group check fails. Not on
    hold, that rule answers ``booking_not_active``, so a group check made after it fails too.
    """
    booking_id = await _book(bookings, slug=group)
    if state == "on_hold":
        await closures.close_group(SUPER, group, UNTIL_TUESDAY)

    await refused_as_unknown(uow, booking_id, ON_ONE_BOOKING[action](closures, booking_id))


# --- the participant --------------------------------------------------------------------------


async def test_participant_can_reschedule_a_suspended_booking_after_the_deadline(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=ADA, locale="nl"
    )
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    clock.advance(SLOT_0900 - NOW - timedelta(minutes=1))  # past the change deadline

    details = await bookings.find(receipt.management_token)
    assert details.changeable
    assert details.closure is not None
    assert details.closure.notice("nl") == NOTICES["nl"]

    moved = await bookings.reschedule(receipt.management_token, NEXT_MONDAY)
    assert moved.booking.status is BookingStatus.CONFIRMED
    assert moved.booking.contact == uow.state.bookings[receipt.booking.id or 0].contact
    assert _status(uow, receipt.booking.id or 0) is BookingStatus.CANCELLED


async def test_participant_can_cancel_a_suspended_booking(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=ADA, locale="nl"
    )
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    cancelled = await bookings.cancel(receipt.management_token)

    assert cancelled.status is BookingStatus.CANCELLED
    assert JobType.SEND_CANCELLATION in _jobs(uow, cancelled.id or 0)


async def test_no_direct_call_while_closed(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    uow.state.rules[1] = [
        replace(r, window=replace(r.window, offer=Offer.BOTH)) for r in uow.state.rules[1]
    ]
    clock.advance(SLOT_0900 - NOW)  # Monday 09:00, the group is open
    assert await bookings.direct_call_availability("demo") is DirectAvailability.AVAILABLE

    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))

    assert await bookings.direct_call_availability("demo") is DirectAvailability.UNAVAILABLE
    with pytest.raises(DomainError, match="direct_call_unavailable"):
        await bookings.start_direct(group_slug="demo", contact=ADA, locale="nl")


# --- updates and lifting ------------------------------------------------------------------


async def test_update_mails_everyone_on_hold_and_suspends_newly_covered(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    first = await _book(bookings)
    later = await _book(bookings, NEXT_MONDAY)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    new_end = NEXT_MONDAY + timedelta(days=1)
    texts = {"nl": "Nog steeds dicht.", "en": "Still closed."}

    outcome = await closures.update(GROUP_ADMIN, "demo", new_end, texts, notify=True)

    assert (outcome.notified, outcome.suspended) == (1, 1)
    assert _jobs(uow, first) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_TRIAL_CALL,
        JobType.SEND_SUSPENSION,
        JobType.PURGE_PII,
        JobType.SEND_CLOSURE_UPDATE,
    ]
    assert uow.state.jobs[first][3].run_at == new_end + RETENTION_AFTER_CLOSURE
    assert _status(uow, later) is BookingStatus.SUSPENDED
    assert _jobs(uow, later) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_TRIAL_CALL,
        JobType.SEND_SUSPENSION,
        JobType.PURGE_PII,
    ]
    stored = next(iter(uow.state.closures.values()))
    assert stored.notices == texts


async def test_update_without_notify_sends_nothing_and_checks_the_end(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    first = await _book(bookings)
    with pytest.raises(DomainError, match="closure_not_found"):
        await closures.update(GROUP_ADMIN, "demo", None, NOTICES, notify=True)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    outcome = await closures.update(GROUP_ADMIN, "demo", None, NOTICES, notify=False)
    assert outcome.notified == 0
    assert _jobs(uow, first) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_TRIAL_CALL,
        JobType.SEND_SUSPENSION,
        JobType.PURGE_PII,
    ]
    purge = [j for j in uow.state.jobs[first] if j.type is JobType.PURGE_PII]
    assert [j.run_at for j in purge] == [
        uow.state.bookings[first].end + DEFAULT_RETENTION_LIMITS.max_retention
    ]  # open-ended again: the purge moves to the maximum
    with pytest.raises(DomainError, match="ends_at"):
        await closures.update(GROUP_ADMIN, "demo", NOW, NOTICES, notify=False)


async def test_lifting_can_reinstate_what_still_goes_ahead(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    booking_id = await _book(bookings, NEXT_MONDAY)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))

    outcome = await closures.lift(GROUP_ADMIN, "demo", reinstate=True)

    assert (outcome.done, outcome.skipped) == (1, 0)
    assert _status(uow, booking_id) is BookingStatus.CONFIRMED
    assert _jobs(uow, booking_id)[1] == JobType.SEND_REINSTATEMENT
    assert await bookings.closure_notice(await bookings.get_group("demo")) is None


async def test_lifting_an_upcoming_closure_empties_it(
    closures: ClosureService, uow: InMemoryUnitOfWork
) -> None:
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(NEXT_MONDAY, None, NOTICES))

    await closures.lift(GROUP_ADMIN, "demo", reinstate=False)

    stored = next(iter(uow.state.closures.values()))
    assert stored.starts_at == stored.ends_at == NOW
    with pytest.raises(DomainError, match="closure_not_found"):
        await closures.lift(GROUP_ADMIN, "demo", reinstate=False)


# --- handling bookings on hold -------------------------------------------------------------


async def test_reinstate_is_refused_while_still_closed_or_too_late(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    with pytest.raises(DomainError, match="group_closed"):
        await closures.reinstate(GROUP_ADMIN, "demo", booking_id)
    outcome = await closures.reinstate_all(GROUP_ADMIN, "demo")
    assert (outcome.done, outcome.skipped) == (0, 1)
    await closures.lift(GROUP_ADMIN, "demo", reinstate=False)
    clock.advance(SLOT_0900 - NOW)
    with pytest.raises(DomainError, match="booking_locked"):
        await closures.reinstate(GROUP_ADMIN, "demo", booking_id)


async def test_reinstate_one_booking(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    await closures.lift(GROUP_ADMIN, "demo", reinstate=False)

    await closures.reinstate(GROUP_ADMIN, "demo", booking_id)

    assert _status(uow, booking_id) is BookingStatus.CONFIRMED
    with pytest.raises(DomainError, match="booking_not_active"):
        await closures.reinstate(GROUP_ADMIN, "demo", booking_id)


async def test_admin_moves_a_suspended_booking(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    assert (await closures.booking(GROUP_ADMIN, "demo", booking_id)).id == booking_id

    moved = await closures.move(GROUP_ADMIN, "demo", booking_id, NEXT_MONDAY)

    assert moved.start == NEXT_MONDAY
    assert moved.status is BookingStatus.CONFIRMED
    assert moved.rescheduled_from_id == booking_id
    assert JobType.SEND_CHANGE in _jobs(uow, moved.id or 0)
    assert _status(uow, booking_id) is BookingStatus.CANCELLED
    assert _jobs(uow, booking_id) == [
        JobType.END_WXCC_TASK,
        JobType.DELETE_VIDEO_ROOM,
        JobType.DELETE_TRIAL_CALL,
        JobType.PURGE_PII,
    ]
    with pytest.raises(DomainError, match="booking_not_active"):
        await closures.move(GROUP_ADMIN, "demo", moved.id or 0, SLOT_0930)


async def test_cancel_one_or_all(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    first = await _book(bookings)
    second = await _book(bookings, SLOT_0930)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    await closures.cancel(GROUP_ADMIN, "demo", first)
    outcome = await closures.cancel_all(GROUP_ADMIN, "demo")

    assert outcome.done == 1
    assert {_status(uow, first), _status(uow, second)} == {BookingStatus.CANCELLED}
    assert JobType.SEND_CANCELLATION in _jobs(uow, second)


async def test_cancelling_a_booking_on_hold_withdraws_the_team_invite(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.groups[1] = with_team_invite(uow.state.groups[1])
    booking_id = await _book(bookings)
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)

    await closures.cancel(GROUP_ADMIN, "demo", booking_id)

    assert JobType.SEND_TEAM_CANCEL in _jobs(uow, booking_id)


async def test_overview_lists_bookings_on_hold(
    closures: ClosureService, bookings: BookingService
) -> None:
    await _book(bookings)
    await _book(bookings, NEXT_MONDAY)

    before = await closures.overview(GROUP_ADMIN, "demo")
    assert before.closure is None
    assert before.confirmed_ahead == 2
    await closures.close_group(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    after = await closures.overview(GROUP_ADMIN, "demo")
    assert after.closure is not None
    assert [b.start for b in after.suspended] == [SLOT_0900]
    assert after.confirmed_ahead == 1


# --- a whole organisation -------------------------------------------------------------------


async def test_org_admin_closes_and_lifts_every_group_of_the_organisation(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    await _book(bookings)
    await _book(bookings, slug="demo-twee")
    await _book(bookings, slug="andere-team")
    await closures.close_group(ORG_ADMIN, "demo-twee", UNTIL_TUESDAY)

    outcomes = await closures.close_organisation(ORG_ADMIN, "demo", UNTIL_TUESDAY)

    assert [(o.slug, o.changed, o.bookings) for o in outcomes] == [
        ("demo", True, 1),
        ("demo-twee", False, 0),  # already closed: left as it is
    ]
    states = await closures.organisation_overview(ORG_ADMIN, "demo")
    assert [(s.summary.group.slug, s.closure is not None, s.suspended) for s in states] == [
        ("demo", True, 1),
        ("demo-twee", True, 1),
    ]
    assert not uow.state.closures.keys() - {c.id for c in uow.state.closures.values()}
    assert all(c.group_id != 2 for c in uow.state.closures.values())  # other organisation

    lifted = await closures.lift_organisation(ORG_ADMIN, "demo", reinstate=False)
    assert [(o.slug, o.changed) for o in lifted] == [("demo", True), ("demo-twee", True)]
    again = await closures.lift_organisation(ORG_ADMIN, "demo", reinstate=False)
    assert [o.changed for o in again] == [False, False]
    audited = {(e.action, e.group) for e in uow.state.audit if e.outcome is Outcome.SUCCESS}
    assert ("organisation.closure", "demo") in audited


async def test_group_admin_cannot_close_the_organisation(closures: ClosureService) -> None:
    with pytest.raises(DomainError, match="not_permitted"):
        await closures.close_organisation(GROUP_ADMIN, "demo", UNTIL_TUESDAY)
    with pytest.raises(DomainError, match="not_permitted"):
        await closures.organisation_overview(ORG_ADMIN, "andere")


async def test_the_overview_of_an_unknown_organisation_is_not_found(
    closures: ClosureService,
) -> None:
    with pytest.raises(DomainError) as unknown:
        await closures.organisation_overview(SUPER, "nope")

    assert unknown.value.code is ErrorCode.ORGANISATION_NOT_FOUND


async def test_superuser_closes_any_organisation(
    closures: ClosureService, uow: InMemoryUnitOfWork
) -> None:
    outcomes = await closures.close_organisation(SUPER, "andere", UNTIL_TUESDAY)

    assert [o.slug for o in outcomes] == ["andere-team"]
    assert datetime.now(UTC) > NOW  # sanity: tests use the fixed clock, not the wall clock


async def test_the_organisations_own_maximum_decides_the_purge(
    bookings: BookingService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    short = ClosureService(
        uow,
        clock,
        AdminService(uow, clock),
        bookings,
        lambda _organisation_id: RetentionLimits.of(
            after_hours=24, max_retention_days=30, notice_days=3
        ),
    )
    booking_id = await _book(bookings, NEXT_MONDAY)
    end = uow.state.bookings[booking_id].end

    await short.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    assert uow.state.jobs[booking_id][-1].run_at == end + timedelta(days=30)

    far = NEXT_MONDAY + timedelta(days=400)
    await short.update(GROUP_ADMIN, "demo", far, NOTICES, notify=False)
    assert uow.state.jobs[booking_id][-1].run_at == end + timedelta(days=30)  # not far + 30 d

    soon = NEXT_MONDAY - timedelta(days=1)
    await short.update(GROUP_ADMIN, "demo", soon, NOTICES, notify=False)
    assert uow.state.jobs[booking_id][-1].run_at == soon + RETENTION_AFTER_CLOSURE


async def test_the_closure_page_date_is_that_of_the_latest_booking_on_hold(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    await _book(bookings, SLOT_0900)
    later = await _book(bookings, NEXT_MONDAY)
    group = await bookings.get_group("demo")
    unstored = Closure(None, group.id, NOW, None, NOTICES, NOW)
    assert await bookings.closure_delete_by(group, unstored) is None

    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    closure = await bookings.closure_notice(group)
    assert closure is not None

    expected = uow.state.bookings[later].end + DEFAULT_RETENTION_LIMITS.max_retention
    assert await bookings.closure_delete_by(group, closure) == expected


async def test_the_details_of_a_booking_on_hold_say_when_its_data_is_deleted_at_the_latest(
    closures: ClosureService, bookings: BookingService, uow: InMemoryUnitOfWork
) -> None:
    receipt = await book_confirmed(
        bookings, group_slug="demo", start=SLOT_0900, contact=ADA, locale="nl"
    )
    assert (await bookings.find(receipt.management_token)).delete_by is None  # not on hold

    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    details = await bookings.find(receipt.management_token)

    end = uow.state.bookings[receipt.booking.id or 0].end
    assert details.delete_by == end + DEFAULT_RETENTION_LIMITS.max_retention  # open closure

    await closures.update(GROUP_ADMIN, "demo", NEXT_MONDAY, NOTICES, notify=False)
    soon = await bookings.find(receipt.management_token)
    assert soon.delete_by == NEXT_MONDAY + RETENTION_AFTER_CLOSURE  # the earlier of the two


async def test_active_names_only_groups_closed_now(
    closures: ClosureService, uow: InMemoryUnitOfWork
) -> None:
    """ADR 0047 §4: the overview's filter; an upcoming closure is not active yet."""
    groups = list(uow.state.groups.values())
    assert await closures.active(groups) == frozenset()

    await closures.close_group(
        GROUP_ADMIN, "demo", ClosureInput(SLOT_0930, SLOT_0930 + timedelta(hours=1), NOTICES)
    )
    assert await closures.active(groups) == frozenset()

    await closures.lift(GROUP_ADMIN, "demo", reinstate=False)
    await closures.close_group(GROUP_ADMIN, "demo", ClosureInput(None, None, NOTICES))
    assert await closures.active(groups) == {"demo"}
