"""Meetings, tasks, timeline and call status in SQLite (ADR 0010, 0017, 0018)."""

from dataclasses import replace
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.uow import SqlUnitOfWork
from app.domain.booking import MeetingRef, TrialCall
from app.domain.calls import BookingEvent, CallState, EventKind, TaskState, apply_event, new_status
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef
from app.domain.job_plan import JobType
from app.domain.scheduling import Offer
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.support.domain import ADA, NOW, SLOT_0900, TEST_TOKEN_KEY, book
from tests.support.seed_rows import seed_group


async def _booking_id(engine: AsyncEngine) -> int:
    await seed_group(engine, slug="balie")
    service = BookingService(
        SqlUnitOfWork(engine), FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0
    )
    receipt = await book(service, SLOT_0900)
    assert receipt.booking.id is not None
    return receipt.booking.id


async def test_meeting_and_task_are_stored_and_found(engine: AsyncEngine) -> None:
    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)

    async with uow.locked() as tx:
        await tx.save_meeting(
            booking_id, MeetingRef("meeting-1", "https://site.webex.com/m/1"), connection=None
        )
        await tx.save_task(booking_id, ContactCenterTaskRef("task-1", ContactCenterKind.WEBEX_CC))
    async with uow.read() as tx:
        by_meeting = await tx.get_booking_by_meeting("meeting-1")
        by_task = await tx.get_booking_by_task("task-1", ContactCenterKind.WEBEX_CC)
        missing = await tx.get_booking_by_task("nope", ContactCenterKind.WEBEX_CC)

    assert by_meeting is not None
    assert by_meeting.meeting == MeetingRef("meeting-1", "https://site.webex.com/m/1")
    assert by_meeting.meeting.link == "https://site.webex.com/m/1"
    assert by_task is not None
    assert by_task.id == booking_id
    assert by_task.contact_center_task == ContactCenterTaskRef("task-1", ContactCenterKind.WEBEX_CC)
    assert missing is None


async def test_purge_removes_the_join_link_and_the_meeting_id(engine: AsyncEngine) -> None:
    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.save_meeting(
            booking_id, MeetingRef("meeting-1", "https://site.webex.com/m/1"), connection=None
        )
        await tx.purge_personal_data(booking_id, NOW + timedelta(days=2))
    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)

    assert booking is not None
    assert booking.meeting is None  # ADR 0102 point 11: the id is the key to a record at Cisco


async def test_timeline_and_status_round_trip(engine: AsyncEngine) -> None:
    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)
    events = [
        BookingEvent(booking_id, NOW, EventKind.TASK_CREATED),
        BookingEvent(
            booking_id, NOW + timedelta(minutes=1), EventKind.TASK_FAILED, "ENTRY_POINT_NOT_FOUND"
        ),
    ]
    status = apply_event(
        apply_event(new_status(booking_id), EventKind.MEETING_STARTED, NOW),
        EventKind.TASK_CREATED,
        NOW,
    )

    async with uow.locked() as tx:
        for event in events:
            await tx.add_booking_event(event)
        await tx.save_call_status(status)
    async with uow.locked() as tx:
        await tx.save_call_status(apply_event(status, EventKind.HOST_JOINED, NOW))
    async with uow.read() as tx:
        stored_events = await tx.get_booking_events(booking_id)
        stored_status = await tx.get_call_status(booking_id)
        nothing = await tx.get_call_status(booking_id + 1)

    assert stored_events == events
    assert stored_status is not None
    assert (stored_status.call, stored_status.task) == (CallState.IN_PROGRESS, TaskState.QUEUED)
    assert stored_status.host_joined
    assert stored_status.started_at == NOW
    assert nothing is None


async def test_bookings_are_listed_per_day_within_the_scope(engine: AsyncEngine) -> None:
    from app.domain.authorization import Scope

    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.save_call_status(apply_event(new_status(booking_id), EventKind.TASK_CREATED, NOW))
        group = await tx.get_group("balie")
    assert group is not None
    lower = SLOT_0900 - timedelta(hours=9)
    upper = lower + timedelta(days=1)

    async with uow.read() as tx:
        everything = await tx.list_bookings(Scope(everything=True), group.id, lower, upper)
        own = await tx.list_bookings(
            Scope(groups=frozenset({("org-balie", "balie")})), group.id, lower, upper
        )
        other = await tx.list_bookings(
            Scope(groups=frozenset({("org-balie", "other")})), group.id, lower, upper
        )
        next_day = await tx.list_bookings(
            Scope(everything=True), group.id, upper, upper + timedelta(days=1)
        )

    assert [(row.booking.id, row.status.task) for row in everything] == [
        (booking_id, TaskState.QUEUED)
    ]
    assert [row.booking.id for row in own] == [booking_id]
    assert other == []
    assert next_day == []


async def test_webhook_events_are_claimed_once_and_forgotten(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)

    async with uow.locked() as tx:
        first = await tx.claim_webhook_event("webex", "a" * 64, NOW)
        again = await tx.claim_webhook_event("webex", "a" * 64, NOW)
        other_source = await tx.claim_webhook_event("wxcc", "a" * 64, NOW)
    async with uow.locked() as tx:
        await tx.claim_webhook_event("webex", "b" * 64, NOW + timedelta(days=2))
        forgotten = await tx.forget_webhook_events(NOW + timedelta(days=1))
        after = await tx.claim_webhook_event("webex", "a" * 64, NOW + timedelta(days=2))

    assert (first, again, other_source) == (True, False, True)
    assert forgotten == 2
    assert after is True


async def test_a_webhook_event_can_be_looked_up_without_remembering_it(
    engine: AsyncEngine,
) -> None:
    """The old shape of a key is only read (ADR 0124 step 3a): asking never writes."""
    uow = SqlUnitOfWork(engine)

    async with uow.locked() as tx:
        before = await tx.webhook_event_seen("webex", "a" * 64)
        await tx.claim_webhook_event("webex", "a" * 64, NOW)
        after = await tx.webhook_event_seen("webex", "a" * 64)
        other_source = await tx.webhook_event_seen("wxcc", "a" * 64)
        still_new = await tx.claim_webhook_event("webex", "b" * 64, NOW)
        asked = await tx.webhook_event_seen("webex", "b" * 64)

    assert (before, after, other_source, still_new, asked) == (False, True, False, True, True)


async def test_direct_calls_are_listed_with_their_status_and_cap(engine: AsyncEngine) -> None:
    await seed_group(engine, slug="balie", capacity=2)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        await tx.save_group(replace(group, direct_call_max_concurrent=3))
        rules, _overrides = await tx.get_schedule_items(group.id)
        for rule in rules:  # ADR 0072: direct calls are offered per block
            await tx.update_schedule_rule(
                group.id, rule.id or 0, replace(rule, window=replace(rule.window, offer=Offer.BOTH))
            )
    clock = FixedClock(NOW)
    service = BookingService(uow, clock, TEST_TOKEN_KEY, treatment_buffer=0)
    await book(service, SLOT_0900)  # scheduled: not a direct call
    clock.advance(SLOT_0900 + timedelta(minutes=5) - NOW)
    first = await service.start_direct(group_slug="balie", contact=ADA, locale="nl")
    second = await service.start_direct(group_slug="balie", contact=ADA, locale="nl")
    first_id, second_id = first.booking.id or 0, second.booking.id or 0
    connected = apply_event(new_status(first_id), EventKind.TASK_CONNECTED, clock.now())
    async with uow.locked() as tx:
        await tx.save_call_status(connected)
        await tx.save_booking(second.booking.cancel(clock.now()))

    async with uow.read() as tx:
        calls = await tx.get_direct_calls(group.id, SLOT_0900)
        later = await tx.get_direct_calls(group.id, clock.now() + timedelta(minutes=1))
        stored = await tx.get_group("balie")

    assert [(c.booking_id, c.active, c.status.task) for c in calls] == [
        (first_id, True, TaskState.CONNECTED),
        (second_id, False, TaskState.NONE),
    ]
    assert calls[0].start == SLOT_0900 + timedelta(minutes=5)
    assert calls[0].end == calls[0].start + timedelta(minutes=30)
    assert later == []
    assert stored is not None
    assert stored.direct_call_max_concurrent == 3


async def test_a_booking_job_is_claimed_once_and_settled(engine: AsyncEngine) -> None:
    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)
    job_type = JobType.SEND_CONFIRMATION  # planned by the booking itself

    async with uow.locked() as tx:
        first = await tx.claim_booking_job(booking_id, job_type, NOW)
        second = await tx.claim_booking_job(booking_id, job_type, NOW)
        await tx.finish_booking_job(booking_id, job_type, done=False)
        again = await tx.claim_booking_job(booking_id, job_type, NOW)
        await tx.finish_booking_job(booking_id, job_type, done=True)
        after = await tx.claim_booking_job(booking_id, job_type, NOW)

    assert (first, second, again, after) == (True, False, True, False)


async def test_the_meetings_connection_is_stored_and_kept_by_the_purge(engine: AsyncEngine) -> None:
    """ADR 0131 point 5: the guest is renamed after the purge through the same connection."""
    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)
        assert booking is not None
        group = await tx.get_group_by_id(booking.group_id)
    assert group is not None
    org = group.organisation_id

    async with uow.locked() as tx:
        await tx.save_meeting(booking_id, MeetingRef("m-1", "https://x/1"), connection=org)
    async with uow.read() as tx:
        elsewhere = await tx.count_meetings_elsewhere(org, None, NOW)
        here = await tx.count_meetings_elsewhere(org, org, NOW)
        other_org = await tx.count_meetings_elsewhere(org + 1, None, NOW)
        later = await tx.count_meetings_elsewhere(org, None, SLOT_0900 + timedelta(hours=1))
    async with uow.locked() as tx:
        await tx.purge_personal_data(booking_id, NOW + timedelta(days=2))
    async with uow.read() as tx:
        purged = await tx.get_booking(booking_id)

    assert (elsewhere, here, other_org, later) == (1, 0, 0, 0)
    assert purged is not None
    assert purged.meeting is None
    assert purged.video_connection == org


async def test_a_booking_with_only_its_trial_call_counts_as_a_meeting_elsewhere(
    engine: AsyncEngine,
) -> None:
    """A trial call made through the organisation's own connection, before the booking's meeting.

    The card counts it as made elsewhere once the installation is the connection in use, and not
    while the organisation's own connection is.
    """
    booking_id = await _booking_id(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)
        assert booking is not None
        group = await tx.get_group_by_id(booking.group_id)
    assert group is not None
    trial = TrialCall(MeetingRef("t-1", "https://x/t"), NOW + timedelta(minutes=30))

    org = group.organisation_id
    async with uow.locked() as tx:
        await tx.save_trial_call(booking_id, trial, connection=org)
    async with uow.read() as tx:
        stored = await tx.get_booking(booking_id)
        elsewhere = await tx.count_meetings_elsewhere(org, None, NOW)
        here = await tx.count_meetings_elsewhere(org, org, NOW)

    assert stored is not None
    assert (stored.meeting, stored.video_connection) == (None, org)  # the trial's is the booking's
    assert (elsewhere, here) == (1, 0)
