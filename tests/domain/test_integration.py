from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.audit import AuditEvent, Outcome, Source
from app.domain.booking import BookingStatus, MeetingRef, TrialCall
from app.domain.calls import (
    CallState,
    EventKind,
    TaskState,
    apply_event,
    contact_center_task,
    meeting_request,
    new_status,
    not_picked_up,
)
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef
from app.domain.errors import DomainError
from app.domain.integration import (
    WEBHOOK_MEMORY,
    EventOutcome,
    IntegrationService,
)
from app.domain.job_plan import JobStatus, JobType, PlannedJob
from app.domain.request_log import REQUEST_EVENT
from app.domain.webhook_replay import (
    INSTALLATION_SCOPE,
    body_identity,
    replay_key,
    scope_of,
)
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeProbes
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import GROUP_ADMIN, OTHER_TEAM, OUTSIDER, two_organisations
from tests.support.domain import NOW, SLOT_0900, webex_routing
from tests.support.integration import GROUP, make_booking
from tests.support.webhooks import WXCC

# --- what leaves OpenPlanner -------------------------------------------------------------


def test_meeting_request_carries_no_personal_data() -> None:
    request = meeting_request(make_booking(), GROUP)

    assert request.title == "Videogesprek Demo: videogesprek"
    assert (request.start, request.end) == (SLOT_0900, SLOT_0900 + timedelta(minutes=30))
    assert request.host_email == "host-demo@example.nl"
    assert request.timezone == "Europe/Amsterdam"
    assert "Ada" not in repr(request)


def test_work_item_carries_only_first_name_and_meeting_link() -> None:
    booking = make_booking(meeting=MeetingRef("m-1", "https://site.webex.com/meet/abc"))

    item = contact_center_task(
        booking, GROUP, start_label="5 jan 2026, 09:00", uses_call_page=False
    )

    assert item.reference == "OP-000123"
    assert item.first_name == "Ada"
    assert item.meeting_link == "https://site.webex.com/meet/abc"
    assert item.routing == GROUP.contact_center
    assert item.routing_value == "demo"
    assert item.kind == "scheduled"
    assert "Lovelace" not in repr(item)
    assert "ada@example.org" not in repr(item)


def test_task_needs_a_complete_routing() -> None:
    booking = make_booking(meeting=MeetingRef("m-1", "https://site.webex.com/meet/abc"))
    for group in (
        replace(GROUP, contact_center=None),
        replace(GROUP, contact_center=webex_routing(channel=None)),
    ):
        with pytest.raises(DomainError, match="integration_not_ready: contact_center"):
            contact_center_task(booking, group, start_label="x", uses_call_page=False)


def test_work_item_needs_a_meeting_and_contact_data() -> None:
    with pytest.raises(DomainError, match="integration_not_ready: meeting"):
        contact_center_task(make_booking(), GROUP, start_label="x", uses_call_page=False)
    with pytest.raises(DomainError, match="integration_not_ready: contact"):
        contact_center_task(
            make_booking(meeting=MeetingRef("m", "https://x.webex.com/m"), contact=None),
            GROUP,
            start_label="x",
            uses_call_page=False,
        )


# --- call status -------------------------------------------------------------------------


def test_status_follows_task_and_meeting_events() -> None:
    status = new_status(123)
    t = NOW
    status = apply_event(status, EventKind.TASK_CREATED, t)
    status = apply_event(status, EventKind.TASK_CONNECTED, t + timedelta(minutes=1))
    status = apply_event(status, EventKind.MEETING_STARTED, t + timedelta(minutes=2))
    status = apply_event(status, EventKind.HOST_JOINED, t + timedelta(minutes=2))
    status = apply_event(status, EventKind.GUEST_JOINED, t + timedelta(minutes=3))
    status = apply_event(status, EventKind.GUEST_JOINED, t + timedelta(minutes=4))

    assert status.task is TaskState.CONNECTED
    assert status.call is CallState.IN_PROGRESS
    assert (status.participants, status.host_joined) == (3, True)
    assert status.host_joined_at == t + timedelta(minutes=2)

    status = apply_event(status, EventKind.PARTICIPANT_LEFT, t + timedelta(minutes=20))
    status = apply_event(status, EventKind.MEETING_ENDED, t + timedelta(minutes=30))
    status = apply_event(status, EventKind.TASK_ENDED, t + timedelta(minutes=31))

    assert status.call is CallState.ENDED
    assert status.participants == 0
    assert status.ended_at == t + timedelta(minutes=30)
    assert status.task is TaskState.ENDED


def test_a_failed_meeting_shows_as_failed() -> None:
    status = apply_event(new_status(123), EventKind.MEETING_FAILED, NOW)

    assert status.call is CallState.FAILED


def test_participants_never_go_below_zero_and_failures_are_kept() -> None:
    status = apply_event(new_status(1), EventKind.PARTICIPANT_LEFT, NOW)
    failed = apply_event(new_status(1), EventKind.TASK_FAILED, NOW)

    assert status.participants == 0
    assert failed.task is TaskState.FAILED


def test_not_picked_up_after_the_group_limit_without_host() -> None:
    queued = apply_event(new_status(1), EventKind.TASK_CREATED, NOW)
    joined = apply_event(queued, EventKind.HOST_JOINED, NOW)
    limit = timedelta(minutes=10)

    assert not not_picked_up(queued, SLOT_0900, SLOT_0900 + timedelta(minutes=9), limit)
    assert not_picked_up(queued, SLOT_0900, SLOT_0900 + timedelta(minutes=11), limit)
    assert not not_picked_up(joined, SLOT_0900, SLOT_0900 + timedelta(minutes=11), limit)
    assert not not_picked_up(new_status(1), SLOT_0900, SLOT_0900 + timedelta(hours=1), limit)


# --- recording events --------------------------------------------------------------------


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = two_organisations()
    state.groups[1] = GROUP
    state.bookings[123] = make_booking(
        meeting=MeetingRef("meeting-1", "https://site.webex.com/m"),
        contact_center_task=ContactCenterTaskRef("task-1", ContactCenterKind.WEBEX_CC),
    )
    return InMemoryUnitOfWork(state)


@pytest.fixture
def service(uow: InMemoryUnitOfWork) -> IntegrationService:
    clock = FixedClock(NOW)
    return IntegrationService(uow, clock, AdminService(uow, clock))


async def test_an_organisations_address_finds_only_its_own_bookings_tasks(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    """ADR 0032 point 10: another organisation's secret never reaches this booking."""
    connected = EventKind.TASK_CONNECTED
    own = uow.state.groups[uow.state.bookings[123].group_id].organisation_id

    other = await service.record_task_event(
        "task-1", connected, NOW, **WXCC, organisation_id=own + 1
    )
    mine = await service.record_task_event("task-1", connected, NOW, **WXCC, organisation_id=own)

    assert other is EventOutcome.UNKNOWN
    assert mine is EventOutcome.RECORDED


async def test_events_are_correlated_by_meeting_and_task(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    recorded, unknown = EventOutcome.RECORDED, EventOutcome.UNKNOWN
    started = EventKind.MEETING_STARTED
    assert (
        await service.record_meeting_event(
            "meeting-1_I_42", started, NOW, scope=INSTALLATION_SCOPE, body_identity=""
        )
        is recorded
    )
    connected = EventKind.TASK_CONNECTED
    assert await service.record_task_event("task-1", connected, NOW, **WXCC) is recorded
    assert (
        await service.record_meeting_event(
            "unknown", started, NOW, scope=INSTALLATION_SCOPE, body_identity=""
        )
        is unknown
    )
    assert await service.record_task_event("unknown", EventKind.TASK_ENDED, NOW, **WXCC) is unknown

    assert [e.kind for e in uow.state.booking_events[123]] == [
        EventKind.MEETING_STARTED,
        EventKind.TASK_CONNECTED,
    ]
    assert uow.state.call_status[123].call is CallState.IN_PROGRESS
    assert uow.state.call_status[123].task is TaskState.CONNECTED


async def test_failure_reasons_are_kept_as_detail(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    await service.record_task_event(
        "task-1", EventKind.TASK_FAILED, NOW, "ENTRY_POINT_NOT_FOUND", **WXCC
    )

    assert uow.state.booking_events[123][0].detail == "ENTRY_POINT_NOT_FOUND"


async def test_timeline_needs_bookings_view_on_the_group(service: IntegrationService) -> None:
    await service.record(123, EventKind.MEETING_CREATED)

    timeline = await service.timeline(GROUP_ADMIN, "demo", 123)

    assert [e.kind for e in timeline.events] == [EventKind.MEETING_CREATED]
    assert timeline.booking.id == 123
    with pytest.raises(DomainError, match="not_permitted"):
        await service.timeline(OUTSIDER, "demo", 123)
    with pytest.raises(DomainError, match="booking_not_found"):
        await service.timeline(GROUP_ADMIN, "demo", 999)


async def test_another_groups_booking_is_not_found_through_this_groups_address(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    """``bookings.view`` is decided on the group of the address, never on the booking's own.

    It once was the booking's own group: another group's id was refused where an unknown id
    was not found, and the refusal was filed under the other organisation in the prober's name.
    """
    uow.state.bookings[124] = make_booking(id=124, group_id=2)  # of group andere-team

    for booking_id in (124, 999):
        with pytest.raises(DomainError, match="booking_not_found"):
            await service.timeline(GROUP_ADMIN, "demo", booking_id)
    with pytest.raises(DomainError, match="not_permitted"):
        await service.timeline(OTHER_TEAM, "demo", 124)  # its own booking, through demo's address

    assert [(e.actor, e.outcome, e.organisation, e.group) for e in uow.state.audit] == [
        (OTHER_TEAM.subject, Outcome.DENIED, "demo", "demo")
    ]


@pytest.mark.parametrize(
    ("day", "first", "last"),
    [
        # 25 October 2026 has 25 hours: 00:00 CEST is 22:00 UTC, 23:30 CET is 22:30 UTC.
        (date(2026, 10, 25), datetime(2026, 10, 24, 22, 0), datetime(2026, 10, 25, 22, 30)),
        # 29 March 2026 has 23 hours: 00:00 CET is 23:00 UTC, 23:30 CEST is 21:30 UTC.
        (date(2026, 3, 29), datetime(2026, 3, 28, 23, 0), datetime(2026, 3, 29, 21, 30)),
    ],
)
async def test_day_overview_covers_the_whole_local_day_across_dst(
    service: IntegrationService,
    uow: InMemoryUnitOfWork,
    day: date,
    first: datetime,
    last: datetime,
) -> None:
    before, after = first - timedelta(minutes=30), last + timedelta(minutes=30)
    for booking_id, start in enumerate((before, first, last, after), start=200):
        uow.state.bookings[booking_id] = make_booking(
            id=booking_id, start=start.replace(tzinfo=UTC)
        )

    overview = await service.day_overview(GROUP_ADMIN, "demo", day)

    assert [row.booking.id for row in overview] == [201, 202]


def test_join_window_opens_fifteen_minutes_before_and_closes_after_the_end() -> None:
    from app.domain.calls import JoinState, join_state

    booking = make_booking(meeting=MeetingRef("m", "https://site.webex.com/m"))
    start, end = booking.start, booking.end
    five = timedelta(minutes=5)
    m = 5

    assert join_state(booking, start - timedelta(minutes=16), closes_after_minutes=m) is (
        JoinState.TOO_EARLY
    )
    assert (
        join_state(booking, start - timedelta(minutes=15), closes_after_minutes=m) is JoinState.OPEN
    )
    assert join_state(booking, end + five, closes_after_minutes=m) is JoinState.OPEN
    assert (
        join_state(booking, end + timedelta(minutes=6), closes_after_minutes=m) is JoinState.CLOSED
    )
    no_meeting = replace(booking, meeting=None)
    assert join_state(no_meeting, start, closes_after_minutes=m) is JoinState.NO_MEETING
    cancelled = replace(booking, status=BookingStatus.CANCELLED)
    assert join_state(cancelled, start, closes_after_minutes=m) is JoinState.INACTIVE


def test_an_appointment_closes_at_once_with_zero() -> None:
    from app.domain.calls import JoinState, join_state

    booking = make_booking(meeting=MeetingRef("m", "https://site.webex.com/m"))
    end = booking.end
    second = timedelta(seconds=1)

    assert join_state(booking, end, closes_after_minutes=0) is JoinState.OPEN
    assert join_state(booking, end + second, closes_after_minutes=0) is JoinState.CLOSED


def test_the_setting_is_bounded_by_the_window_a_call_still_runs_in() -> None:
    from app.domain.calls import JOIN_CLOSES_AFTER_MINUTES
    from app.domain.settings_registry import lookup

    found = lookup("join_closes_after_minutes")
    assert found is not None
    assert found.maximum == JOIN_CLOSES_AFTER_MINUTES


def test_a_direct_call_keeps_its_own_window_whatever_the_setting() -> None:
    from app.domain.booking import BookingKind
    from app.domain.calls import JOIN_CLOSES_AFTER, JoinState, join_state

    direct = make_booking(
        meeting=MeetingRef("m", "https://site.webex.com/m"), kind=BookingKind.DIRECT
    )

    assert (
        join_state(direct, direct.end + JOIN_CLOSES_AFTER, closes_after_minutes=0) is JoinState.OPEN
    )
    late = direct.end + JOIN_CLOSES_AFTER + timedelta(seconds=1)
    assert join_state(direct, late, closes_after_minutes=0) is JoinState.CLOSED


async def test_status_of_a_booking_for_the_waiting_page(service: IntegrationService) -> None:
    from app.domain.calls import CallState, TaskState

    assert (await service.status(123)).task is TaskState.NONE
    await service.record(123, EventKind.TASK_CREATED)
    status = await service.status(123)
    assert status.task is TaskState.QUEUED
    assert status.call is CallState.NONE


async def test_day_overview_lists_the_groups_bookings_with_status(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    await service.record(123, EventKind.TASK_CREATED)

    overview = await service.day_overview(GROUP_ADMIN, "demo", SLOT_0900.date())

    assert [(row.booking.id, row.status.task) for row in overview] == [(123, TaskState.QUEUED)]
    assert (
        await service.day_overview(GROUP_ADMIN, "demo", SLOT_0900.date() + timedelta(days=1)) == []
    )
    with pytest.raises(DomainError, match="not_permitted"):
        await service.day_overview(OUTSIDER, "demo", SLOT_0900.date())


async def test_a_replayed_webex_event_changes_the_counts_once(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    joined = EventKind.GUEST_JOINED

    first = await service.record_meeting_event(
        "meeting-1", joined, NOW, event_key="k1", scope=INSTALLATION_SCOPE, body_identity=""
    )
    replay = await service.record_meeting_event(
        "meeting-1", joined, NOW, event_key="k1", scope=INSTALLATION_SCOPE, body_identity=""
    )
    other = await service.record_meeting_event(
        "meeting-1", joined, NOW, event_key="k2", scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert (first, replay, other) == (
        EventOutcome.RECORDED,
        EventOutcome.DUPLICATE,
        EventOutcome.RECORDED,
    )
    assert uow.state.call_status[123].participants == 2
    assert len(uow.state.booking_events[123]) == 2


async def test_events_of_unknown_meetings_are_not_remembered(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    outcome = await service.record_meeting_event(
        "someone-elses-meeting",
        EventKind.GUEST_JOINED,
        NOW,
        event_key="k1",
        scope=INSTALLATION_SCOPE,
        body_identity="",
    )

    assert outcome is EventOutcome.UNKNOWN
    assert uow.state.webhook_events == {}


async def test_remembered_events_are_forgotten_after_the_retention(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    later = NOW + WEBHOOK_MEMORY + timedelta(minutes=1)
    await service.record_meeting_event(
        "meeting-1",
        EventKind.GUEST_JOINED,
        NOW,
        event_key="old",
        scope=INSTALLATION_SCOPE,
        body_identity="",
    )

    await service.record_meeting_event(
        "meeting-1",
        EventKind.GUEST_JOINED,
        later,
        event_key="new",
        scope=INSTALLATION_SCOPE,
        body_identity="",
    )

    assert set(uow.state.webhook_events) == {
        ("webex", replay_key("webex", INSTALLATION_SCOPE, "new"))
    }


ACME, DEMO = scope_of(1), scope_of(2)
JOINED = EventKind.GUEST_JOINED


async def _meeting(
    service: IntegrationService,
    *,
    scope: str = INSTALLATION_SCOPE,
    body: str = "",
    key: str = "",
    at: datetime = NOW,
) -> EventOutcome:
    """Record a guest joining ``meeting-1`` as a delivery at ``scope`` would."""
    return await service.record_meeting_event(
        "meeting-1", JOINED, at, event_key=key, scope=scope, body_identity=body
    )


async def test_the_same_event_at_two_organisations_is_two_events(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    """ADR 0124 point 7: delivered to two organisations it is two events; twice to one, a replay."""
    first = await _meeting(service, scope=ACME, key="k")
    other = await _meeting(service, scope=DEMO, key="k")
    again = await _meeting(service, scope=ACME, key="k")
    bare = await _meeting(service, key="k")

    assert (first, other, again, bare) == (
        EventOutcome.RECORDED,
        EventOutcome.RECORDED,
        EventOutcome.DUPLICATE,
        EventOutcome.RECORDED,
    )
    assert len(uow.state.webhook_events) == 3


async def test_an_event_without_an_identifier_is_remembered_by_its_verified_body(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    same = body_identity(b'{"signed":"body"}')
    other = body_identity(b'{"signed":"other"}')

    first = await _meeting(service, scope=ACME, body=same)
    replay = await _meeting(service, scope=ACME, body=same)
    different = await _meeting(service, scope=ACME, body=other)
    moved = await _meeting(service, scope=DEMO, body=same)

    assert (first, replay, different, moved) == (
        EventOutcome.RECORDED,
        EventOutcome.DUPLICATE,
        EventOutcome.RECORDED,
        EventOutcome.RECORDED,
    )
    assert all("signed" not in key for _, key in uow.state.webhook_events)  # digests only


async def test_an_event_with_neither_identifier_nor_body_always_counts(
    service: IntegrationService,
) -> None:
    assert (await _meeting(service), await _meeting(service)) == (
        EventOutcome.RECORDED,
        EventOutcome.RECORDED,
    )


async def test_an_event_remembered_before_the_upgrade_is_still_a_replay(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    """ADR 0116: the old shape (the adapter's digest under the platform) is read until 0.7.0."""
    uow.state.webhook_events[("webex", "k-before")] = NOW - timedelta(days=1)

    replay = await _meeting(service, scope=ACME, key="k-before")
    fresh = await _meeting(service, scope=ACME, key="k-after")

    assert (replay, fresh) == (EventOutcome.DUPLICATE, EventOutcome.RECORDED)


async def test_an_event_remembered_in_the_old_shape_is_a_replay_at_every_address(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    """By design: the old key has no organisation, so it hides the event wherever it returns.

    A narrower reading would let an event remembered before the upgrade be replayed once at an
    organisation's address. Release 0.7.0 removes the reading with the port method.
    """
    uow.state.webhook_events[("webex", "k-before")] = NOW - timedelta(days=1)

    at_acme = await _meeting(service, scope=ACME, key="k-before")
    at_demo = await _meeting(service, scope=DEMO, key="k-before")
    at_installation = await _meeting(service, key="k-before")

    assert (at_acme, at_demo, at_installation) == (EventOutcome.DUPLICATE,) * 3
    assert len(uow.state.webhook_events) == 1  # nothing new was remembered


async def test_the_old_shape_is_not_looked_for_under_a_body_identity(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    identity = body_identity(b"{}")
    uow.state.webhook_events[("webex", identity)] = NOW

    assert await _meeting(service, scope=ACME, body=identity) is EventOutcome.RECORDED


async def test_day_overview_covers_the_25_hour_day_when_clocks_go_back(
    service: IntegrationService, uow: InMemoryUnitOfWork
) -> None:
    # 25 October 2026 lasts 25 hours in Europe/Amsterdam; 23:30 local is 22:30 UTC.
    late = datetime(2026, 10, 25, 22, 30, tzinfo=UTC)
    uow.state.bookings[123] = make_booking(start=late, end=late + timedelta(minutes=30))

    on_the_day = await service.day_overview(GROUP_ADMIN, "demo", date(2026, 10, 25))
    next_day = await service.day_overview(GROUP_ADMIN, "demo", date(2026, 10, 26))

    assert [row.booking.id for row in on_the_day] == [123]
    assert next_day == []


async def test_the_timeline_carries_versions_jobs_and_the_bookings_requests(
    uow: InMemoryUnitOfWork,
) -> None:
    # ADR 0068: what ran, what failed, what Webex answered, and which version wrote it.
    clock = FixedClock(NOW)
    service = IntegrationService(uow, clock, AdminService(uow, clock), "0.4.0-rc.7")
    uow.state.jobs[123] = [PlannedJob(JobType.SEND_REMINDER, NOW, SLOT_0900)]
    mine = AuditEvent(
        NOW,
        "system",
        REQUEST_EVENT,
        Outcome.FAILURE,
        "rejected_400",
        "demo",
        "demo",
        "method:POST",
        Source.SYSTEM,
        123,
    )
    other = replace(mine, booking_id=124)
    job_event = replace(mine, action="job.create_video_room")
    uow.state.audit += [mine, other, job_event]

    await service.record(123, EventKind.MEETING_FAILED, detail="rejected_400")
    timeline = await service.timeline(GROUP_ADMIN, "demo", 123)

    assert timeline.events[-1].version == "0.4.0-rc.7"
    assert [(j.type, j.status) for j in timeline.jobs] == [
        (JobType.SEND_REMINDER, JobStatus.PENDING)
    ]
    assert timeline.requests == [mine]


# --- the trial call's own meeting (ADR 0071): its Webex events reach the timeline --------


TRIAL_ROOM = "trial-1"


@pytest.fixture
def trial_uow(uow: InMemoryUnitOfWork) -> InMemoryUnitOfWork:
    """The booking with an open trial call next to its own meeting."""
    booking = uow.state.bookings[123]
    trial = TrialCall(
        MeetingRef(TRIAL_ROOM, "https://site.webex.com/t"), NOW + timedelta(minutes=30)
    )
    uow.state.bookings[123] = replace(booking, trial=trial)
    return uow


def _kinds(uow: InMemoryUnitOfWork) -> list[EventKind]:
    return [e.kind for e in uow.state.booking_events.get(123, [])]


async def test_a_guest_entering_the_trial_call_is_on_the_timeline_not_in_the_call_status(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    outcome = await service.record_meeting_event(
        TRIAL_ROOM, EventKind.GUEST_JOINED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert outcome is EventOutcome.RECORDED
    assert _kinds(trial_uow) == [EventKind.TRIAL_ENTERED]
    status = trial_uow.state.call_status[123]
    assert (status.participants, status.host_joined, status.call) == (0, False, CallState.NONE)


async def test_someone_leaving_the_trial_call_is_on_the_timeline(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    await service.record_meeting_event(
        TRIAL_ROOM, EventKind.GUEST_JOINED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )
    await service.record_meeting_event(
        TRIAL_ROOM, EventKind.PARTICIPANT_LEFT, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert _kinds(trial_uow) == [EventKind.TRIAL_ENTERED, EventKind.TRIAL_LEFT]
    assert trial_uow.state.call_status[123].participants == 0


async def test_a_host_in_the_trial_call_is_noted_because_nobody_from_the_team_should_be_there(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    await service.record_meeting_event(
        TRIAL_ROOM, EventKind.HOST_JOINED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )

    (event,) = trial_uow.state.booking_events[123]
    assert (event.kind, event.detail) == (EventKind.TRIAL_ENTERED, "host")
    assert trial_uow.state.call_status[123].host_joined is False  # the appointment is not started


async def test_the_trial_meetings_start_and_end_are_ignored(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    started = await service.record_meeting_event(
        TRIAL_ROOM, EventKind.MEETING_STARTED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )
    ended = await service.record_meeting_event(
        TRIAL_ROOM, EventKind.MEETING_ENDED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert (started, ended) == (EventOutcome.IGNORED, EventOutcome.IGNORED)
    assert _kinds(trial_uow) == []
    assert 123 not in trial_uow.state.call_status  # the appointment's call is untouched


async def test_an_instance_id_and_a_replay_of_a_trial_event_count_once(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    joined = EventKind.GUEST_JOINED

    first = await service.record_meeting_event(
        f"{TRIAL_ROOM}_I_9", joined, NOW, event_key="t1", scope=INSTALLATION_SCOPE, body_identity=""
    )
    replay = await service.record_meeting_event(
        TRIAL_ROOM, joined, NOW, event_key="t1", scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert (first, replay) == (EventOutcome.RECORDED, EventOutcome.DUPLICATE)
    assert _kinds(trial_uow) == [EventKind.TRIAL_ENTERED]


async def test_a_closed_trial_call_no_longer_matches(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    booking = trial_uow.state.bookings[123]
    trial_uow.state.bookings[123] = replace(booking, trial=None)

    outcome = await service.record_meeting_event(
        TRIAL_ROOM, EventKind.GUEST_JOINED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert outcome is EventOutcome.UNKNOWN
    assert _kinds(trial_uow) == []


async def test_the_appointments_own_meeting_still_counts_the_participant(
    service: IntegrationService, trial_uow: InMemoryUnitOfWork
) -> None:
    await service.record_meeting_event(
        "meeting-1", EventKind.GUEST_JOINED, NOW, scope=INSTALLATION_SCOPE, body_identity=""
    )

    assert _kinds(trial_uow) == [EventKind.GUEST_JOINED]
    assert trial_uow.state.call_status[123].participants == 1


# --- the group check's probe work item (ADR 0082) -------------------------------------------


async def test_a_bookings_task_new_is_ignored_and_a_probes_events_are_noted(
    uow: InMemoryUnitOfWork,
) -> None:
    clock = FixedClock(NOW)
    probes = FakeProbes()
    await probes.open("probe-task", NOW)
    service = IntegrationService(uow, clock, AdminService(uow, clock), probes=probes)

    ignored = await service.record_task_event("task-1", EventKind.TASK_CREATED, NOW, **WXCC)
    noted = await service.record_task_event("probe-task", EventKind.TASK_CREATED, NOW, **WXCC)
    ended = await service.record_task_event("probe-task", EventKind.TASK_ENDED, NOW, **WXCC)
    unknown = await service.record_task_event("someone-else", EventKind.TASK_ENDED, NOW, **WXCC)

    assert (ignored, noted, ended, unknown) == (
        EventOutcome.IGNORED,
        EventOutcome.PROBE,
        EventOutcome.PROBE,
        EventOutcome.UNKNOWN,
    )
    assert uow.state.booking_events.get(123, []) == []  # nothing on the booking's timeline
    assert await probes.events("probe-task") == (EventKind.TASK_CREATED, EventKind.TASK_ENDED)


def test_the_lobby_wait_starts_at_the_first_join_and_ends_when_everyone_left() -> None:
    """ADR 0043 point 6: ``lobby_since`` is the join, kept on a second guest, cleared on leave."""
    later = NOW + timedelta(minutes=2)
    status = apply_event(new_status(1), EventKind.GUEST_JOINED, NOW)
    status = apply_event(status, EventKind.GUEST_JOINED, later)
    assert status.lobby_since == NOW
    status = apply_event(status, EventKind.PARTICIPANT_LEFT, later)
    assert status.lobby_since == NOW
    status = apply_event(status, EventKind.PARTICIPANT_LEFT, later)
    assert status.lobby_since is None
    status = apply_event(status, EventKind.HOST_JOINED, later)
    assert apply_event(status, EventKind.GUEST_JOINED, later).lobby_since is None
