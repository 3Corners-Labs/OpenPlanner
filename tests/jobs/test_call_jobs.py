"""Meeting and work item jobs (ADR 0017, 0018): idempotent, recorded, failures classified."""

from datetime import timedelta

import pytest

from app.domain.audit import Outcome
from app.domain.calls import CallState, EventKind, TaskState
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef, TaskKind
from app.domain.job_plan import JobType
from app.domain.ports import IntegrationError
from app.domain.scheduling import DispatchKind, JoinClient
from app.i18n import Translator, load_catalogues
from app.jobs.messages import MessageComposer
from app.jobs.runner import JobRunner
from tests.fakes.jobs import FakeQueue, job
from tests.support.call_jobs import WIRED, Setup, group_uow
from tests.support.domain import NOW, SLOT_0900, TEST_TOKEN_KEY, webex_routing


@pytest.fixture
def setup() -> Setup:
    return Setup(group_uow(**WIRED))


async def test_meeting_then_work_item(setup: Setup) -> None:
    bid = await setup.booking()

    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    await setup.runner(FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])).run_due()

    booking = setup.uow.state.bookings[bid]
    assert booking.meeting is not None
    assert booking.meeting.id == "meeting-1"
    assert booking.contact_center_task == ContactCenterTaskRef("task-1", ContactCenterKind.WEBEX_CC)
    assert setup.video.created[0].host_email == "host@example.nl"
    item = setup.dispatcher.items[0]
    assert (item.first_name, item.meeting_link) == ("Ada", "https://site.webex.com/m/1")
    assert item.start_label == "5 jan 2026, 09:00"  # agent's view, group time zone
    assert setup.events(bid) == [EventKind.MEETING_CREATED, EventKind.TASK_CREATED]
    assert setup.uow.state.call_status[bid].task is TaskState.QUEUED


async def test_jobs_are_idempotent(setup: Setup) -> None:
    bid = await setup.booking()
    for _ in range(2):
        await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
        await setup.runner(FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])).run_due()

    assert len(setup.video.created) == 1
    assert len(setup.dispatcher.items) == 1


async def test_cancellation_deletes_the_meeting(setup: Setup) -> None:
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()

    await setup.runner(FakeQueue([job(bid, JobType.DELETE_VIDEO_ROOM, pinned=None)])).run_due()

    assert setup.video.deleted == [("meeting-1", "host@example.nl")]
    assert setup.events(bid)[-1] is EventKind.MEETING_DELETED


async def test_groups_without_integrations_are_skipped() -> None:
    setup = Setup(group_uow())
    bid = await setup.booking()
    queue = FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])

    await setup.runner(queue).run_due()
    await setup.runner(FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])).run_due()

    assert queue.done == [1]
    assert setup.video.created == []
    assert setup.dispatcher.items == []


async def test_dispatch_waits_for_the_meeting(setup: Setup) -> None:
    bid = await setup.booking()
    queue = FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])

    await setup.runner(queue).run_due()

    assert [error for _, _, error in queue.retried] == ["meeting_missing"]
    assert setup.dispatcher.items == []


async def test_refusals_fail_at_once_and_show_on_the_timeline(setup: Setup) -> None:
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    setup.dispatcher.error = IntegrationError("rejected_400", retryable=False)
    queue = FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])

    await setup.runner(queue).run_due()

    assert queue.failed == [(1, "rejected_400")]
    assert queue.retried == []
    events = setup.uow.state.booking_events[bid]
    assert (events[-1].kind, events[-1].detail) == (EventKind.TASK_FAILED, "rejected_400")


async def test_transient_failures_are_retried(setup: Setup) -> None:
    bid = await setup.booking()
    setup.video.error = IntegrationError("server_error", retryable=True)
    queue = FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])

    await setup.runner(queue).run_due()

    assert queue.retried[0][1] == NOW + timedelta(minutes=1)
    assert queue.failed == []


async def test_an_unknown_outcome_of_a_create_is_skipped_never_retried(setup: Setup) -> None:
    """ADR 0123 point 8: the platform may have made the task; a retry would offer it twice."""
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    setup.dispatcher.error = IntegrationError("server_error", retryable=True, ambiguous=True)
    queue = FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])

    await setup.runner(queue).run_due()
    setup.dispatcher.error = None
    await setup.runner(FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])).run_due()

    assert (queue.retried, queue.failed, setup.dispatcher.items) == ([], [], [])
    assert _skips(setup) == [("job.dispatch_contact_center_task", "outcome_unknown")] * 2


async def test_final_failure_is_recorded(setup: Setup) -> None:
    bid = await setup.booking()
    setup.video.error = IntegrationError("server_error", retryable=True)
    queue = FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM, attempts=4)])

    await setup.runner(queue).run_due()

    assert queue.failed == [(1, "server_error")]
    events = setup.uow.state.booking_events[bid]
    assert (events[-1].kind, events[-1].detail) == (EventKind.MEETING_FAILED, "server_error")
    assert setup.uow.state.call_status[bid].call is CallState.FAILED


async def test_a_refused_meeting_fails_at_once_as_meeting_failed(setup: Setup) -> None:
    bid = await setup.booking()
    setup.video.error = IntegrationError("rejected_400", retryable=False)

    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()

    events = setup.uow.state.booking_events[bid]
    assert (events[-1].kind, events[-1].detail) == (EventKind.MEETING_FAILED, "rejected_400")


async def test_webexs_reason_goes_with_the_failure_to_the_timeline_and_the_system_event(
    setup: Setup,
) -> None:
    # ADR 0065: the admin reads why on the page, not in the worker log.
    bid = await setup.booking()
    reason = "timezone 'Europe/Amsterdam' and timezone offset in '+00:00' do not match"
    setup.video.error = IntegrationError("rejected_400", retryable=False, reason=reason)

    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()

    events = setup.uow.state.booking_events[bid]
    assert (events[-1].detail, events[-1].message) == ("rejected_400", reason)
    failure = next(e for e in setup.uow.state.audit if e.action == "job.create_video_room")
    assert (failure.reason, failure.message) == ("rejected_400", reason)


async def test_stale_dispatch_does_nothing(setup: Setup) -> None:
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    moved = SLOT_0900 + timedelta(hours=1)

    await setup.runner(
        FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK, pinned=moved)])
    ).run_due()

    assert setup.dispatcher.items == []


async def test_only_configured_integrations_are_claimed(setup: Setup) -> None:
    composer = MessageComposer(Translator(load_catalogues()), TEST_TOKEN_KEY, "http://x")
    queue = FakeQueue([])
    runner = JobRunner(
        queue,
        setup.uow,
        setup.clock,
        None,
        composer,
        video=setup.video,
        integration=setup.integration,
    )
    await runner.run_due()

    assert JobType.CREATE_VIDEO_ROOM in queue.requested_types
    assert JobType.DISPATCH_CONTACT_CENTER_TASK not in queue.requested_types


async def _dispatched(setup: Setup) -> int:
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    await setup.runner(FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])).run_due()
    return bid


async def test_a_cancelled_work_item_is_marked_by_v2_then_ended(setup: Setup) -> None:
    bid = await _dispatched(setup)

    await setup.runner(FakeQueue([job(bid, JobType.END_WXCC_TASK, pinned=None)])).run_due()

    reference = setup.uow.state.bookings[bid].reference
    assert setup.dispatcher.marked == [("task-1", reference)]
    assert setup.dispatcher.ended == ["task-1"]
    assert setup.events(bid)[-2:] == [EventKind.TASK_MARKED_CANCELLED, EventKind.TASK_END_REQUESTED]
    assert setup.uow.state.call_status[bid].task is TaskState.CANCELLED


@pytest.mark.parametrize(
    ("mark_error", "first"),
    [
        (None, (EventKind.TASK_MARKED_CANCELLED, "")),  # the v2 mark stands
        ("rejected_400", (EventKind.INTEGRATION_ERROR, "rejected_400")),  # v1 is still tried
    ],
)
async def test_a_refused_v1_end_is_recorded_after_the_v2_step(
    setup: Setup, mark_error: str | None, first: tuple[EventKind, str]
) -> None:
    bid = await _dispatched(setup)
    if mark_error:
        setup.dispatcher.mark_error = IntegrationError(mark_error, retryable=False)
    setup.dispatcher.end_error = IntegrationError("rejected_403", retryable=False)
    queue = FakeQueue([job(bid, JobType.END_WXCC_TASK, pinned=None)])

    await setup.runner(queue).run_due()

    assert queue.done == [1]
    events = setup.uow.state.booking_events[bid][-2:]
    assert [(e.kind, e.detail) for e in events] == [
        first,
        (EventKind.END_NOT_POSSIBLE, "rejected_403"),
    ]


async def test_a_retry_after_the_mark_does_not_mark_twice(setup: Setup) -> None:
    bid = await _dispatched(setup)
    setup.dispatcher.end_error = IntegrationError("server_error", retryable=True)
    end = job(bid, JobType.END_WXCC_TASK, pinned=None)
    queue = FakeQueue([end])

    await setup.runner(queue).run_due()
    setup.dispatcher.end_error = None
    await setup.runner(FakeQueue([end])).run_due()

    assert [error for _, _, error in queue.retried] == ["server_error"]
    assert len(setup.dispatcher.marked) == 1
    assert setup.dispatcher.ended == ["task-1"]
    assert EventKind.END_NOT_POSSIBLE not in setup.events(bid)


async def test_a_retryable_v2_failure_is_retried_before_v1(setup: Setup) -> None:
    bid = await _dispatched(setup)
    setup.dispatcher.mark_error = IntegrationError("server_error", retryable=True)
    queue = FakeQueue([job(bid, JobType.END_WXCC_TASK, pinned=None, attempts=4)])

    await setup.runner(queue).run_due()

    assert setup.dispatcher.ended == []
    events = setup.uow.state.booking_events[bid]
    assert (events[-1].kind, events[-1].detail) == (EventKind.INTEGRATION_ERROR, "server_error")
    assert setup.uow.state.call_status[bid].task is TaskState.QUEUED


async def test_nothing_to_end_without_a_task_or_after_it_ended(setup: Setup) -> None:
    bid = await setup.booking()
    end = job(bid, JobType.END_WXCC_TASK, pinned=None)
    await setup.runner(FakeQueue([end])).run_due()  # no task yet
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    await setup.runner(FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])).run_due()
    await setup.integration.record(bid, EventKind.TASK_ENDED)

    await setup.runner(FakeQueue([end])).run_due()  # the agent already ended it

    assert setup.dispatcher.ended == []
    assert setup.dispatcher.marked == []


def _skips(setup: Setup) -> list[tuple[str, str]]:
    return [
        (e.action, e.reason)
        for e in setup.uow.state.audit
        if e.outcome is Outcome.SKIPPED and e.action.startswith("job.")
    ]


async def test_a_job_with_nothing_to_do_is_skipped_with_its_reason(setup: Setup) -> None:
    # ADR 0068: never "succeeded" for a meeting or work item that was not made.
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()

    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()

    assert _skips(setup) == [("job.create_video_room", "already_done")]


@pytest.mark.parametrize(
    ("group", "job_type", "reason"),
    [
        ({}, JobType.CREATE_VIDEO_ROOM, "no_video"),
        ({"video_host_email": "h@example.nl"}, JobType.DISPATCH_CONTACT_CENTER_TASK, "no_dispatch"),
        (
            {**WIRED, "dispatch_kind": DispatchKind.OPENPLANNER_QUEUE},
            JobType.DISPATCH_CONTACT_CENTER_TASK,
            "own_queue",
        ),
    ],
)
async def test_a_group_that_wants_no_meeting_or_task_skips_the_job(
    group: dict[str, object], job_type: JobType, reason: str
) -> None:
    setup = Setup(group_uow(**group))
    bid = await setup.booking()

    await setup.runner(FakeQueue([job(bid, job_type)])).run_due()

    assert _skips(setup) == [(f"job.{job_type.value}", reason)]


async def test_the_trial_meeting_is_deleted_and_forgotten(setup: Setup) -> None:
    from app.domain.booking import MeetingRef, TrialCall

    bid = await setup.booking()
    async with setup.uow.locked() as tx:
        await tx.save_trial_call(
            bid, TrialCall(MeetingRef("trial-1", "https://x/1"), NOW), connection=None
        )

    await setup.runner(FakeQueue([job(bid, JobType.DELETE_TRIAL_CALL, pinned=None)])).run_due()

    assert setup.video.deleted == [("trial-1", "host@example.nl")]
    stored = setup.uow.state.bookings[bid]
    assert stored.trial is None
    assert stored.trial_count == 1  # the count stays: deleting must not give a fresh allowance
    assert setup.events(bid)[-1] is EventKind.TRIAL_DELETED


async def test_a_trial_call_on_the_trial_account_is_deleted_there(setup: Setup) -> None:
    """The booking remembers the account, whatever the setting says by now (ADR 0164)."""
    from app.domain.booking import MeetingRef, TrialCall

    bid = await setup.booking()
    trial = TrialCall(MeetingRef("trial-1", "https://x/1"), NOW, "trial@example.nl")
    async with setup.uow.locked() as tx:
        await tx.save_trial_call(bid, trial, connection=None)

    await setup.runner(FakeQueue([job(bid, JobType.DELETE_TRIAL_CALL, pinned=None)])).run_due()

    assert setup.video.deleted == [("trial-1", "trial@example.nl")]
    assert setup.uow.state.bookings[bid].trial is None


async def test_deleting_a_trial_meeting_that_is_not_there_does_nothing(setup: Setup) -> None:
    bid = await setup.booking()

    await setup.runner(FakeQueue([job(bid, JobType.DELETE_TRIAL_CALL, pinned=None)])).run_due()

    assert setup.video.deleted == []
    assert setup.events(bid) == []


async def test_a_cleanup_bound_to_an_older_trial_leaves_the_newer_one(setup: Setup) -> None:
    # Release audit v0.4.0 P2 (#500): the job reloads the booking, which now holds a newer trial.
    from app.domain.booking import MeetingRef, TrialCall

    bid = await setup.booking()
    async with setup.uow.locked() as tx:
        await tx.save_trial_call(
            bid,
            TrialCall(MeetingRef("trial-2", "https://x/2"), NOW + timedelta(minutes=40)),
            connection=None,
        )

    older = NOW + timedelta(minutes=30)
    await setup.runner(FakeQueue([job(bid, JobType.DELETE_TRIAL_CALL, pinned=older)])).run_due()

    assert setup.video.deleted == []
    assert setup.uow.state.bookings[bid].trial is not None


async def test_a_bad_opening_text_fails_the_dispatch_once_with_its_code() -> None:
    """ADR 0123 step 7a: a catalogue mistake is not retried and is shown with its code."""
    broken = Translator(
        {
            "nl": {
                "message.conversation.opening_video": "{reference} {email}",
                "message.conversation.opening": "{reference} {email}",
            }
        }
    )
    setup = Setup(
        group_uow(
            video_host_email="host@example.nl",
            contact_center=webex_routing(task_kind=TaskKind.CONVERSATION),
            join_client=JoinClient.EMBEDDED,
        )
    )
    bid = await setup.booking()
    await setup.runner(FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM)])).run_due()
    queue = FakeQueue([job(bid, JobType.DISPATCH_CONTACT_CENTER_TASK)])

    await setup.runner(queue, translator=broken, uses_page=lambda group, flow=None: True).run_due()

    assert queue.failed == [(1, "integration_not_ready")]
    assert queue.retried == []
    assert setup.dispatcher.items == []
    events = setup.uow.state.booking_events[bid]
    assert (events[-1].kind, events[-1].detail) == (EventKind.TASK_FAILED, "integration_not_ready")


@pytest.mark.parametrize(
    ("retries", "attempt", "retried"), [(1, 2, False), (5, 2, True), (5, 5, True), (5, 6, False)]
)
async def test_a_meeting_is_retried_as_often_as_the_platform_allows(
    setup: Setup, retries: int, attempt: int, retried: bool
) -> None:
    # ADR 0139 point 9: ``meeting_retry_attempts`` retries after the first try; the delay after
    # the third repeats the last of BACKOFF.
    bid = await setup.booking()
    setup.video.error = IntegrationError("server_error", retryable=True)
    queue = FakeQueue([job(bid, JobType.CREATE_VIDEO_ROOM, attempts=attempt)])

    await setup.runner(queue, meeting_retries=lambda: retries).run_due()

    assert bool(queue.retried) is retried
    assert bool(queue.failed) is (not retried)
    if retried:
        assert queue.retried[0][1] <= NOW + timedelta(minutes=15)


async def test_another_job_keeps_the_three_retries_whatever_the_meeting_setting(
    setup: Setup,
) -> None:
    bid = await setup.booking()
    setup.video.error = IntegrationError("server_error", retryable=True)
    queue = FakeQueue([job(bid, JobType.DELETE_VIDEO_ROOM, attempts=4)])

    await setup.runner(queue, meeting_retries=lambda: 10).run_due()

    assert queue.retried == []
