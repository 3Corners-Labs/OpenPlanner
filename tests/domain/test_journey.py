"""The merged journey of a booking and its *problems only* view (ADR 0076 step 3)."""

from datetime import timedelta

from app.domain.audit import AuditEvent, Outcome
from app.domain.calls import BookingEvent, EventKind
from app.domain.job_plan import JobStatus, JobSummary, JobType
from app.domain.journey import JourneySource, journey, problems_only
from tests.support.domain import NOW

LIMIT = timedelta(minutes=3)


def _event(kind: EventKind, minutes: int = 0) -> BookingEvent:
    return BookingEvent(booking_id=1, at=NOW + timedelta(minutes=minutes), kind=kind)


def _job(
    status: JobStatus, minutes: int = 0, kind: JobType = JobType.SEND_CONFIRMATION
) -> JobSummary:
    return JobSummary(type=kind, status=status, run_at=NOW + timedelta(minutes=minutes))


def _request(outcome: Outcome, minutes: int = 0) -> AuditEvent:
    return AuditEvent(NOW + timedelta(minutes=minutes), "system", "webex.request", outcome)


def test_events_jobs_and_requests_are_merged_in_time_order() -> None:
    steps = journey(
        [_event(EventKind.MEETING_CREATED, 0), _event(EventKind.JOIN_PAGE_OPENED, 30)],
        [_job(JobStatus.DONE, 10)],
        [_request(Outcome.SUCCESS, 20)],
    )

    assert [s.source for s in steps] == [
        JourneySource.EVENT,
        JourneySource.JOB,
        JourneySource.REQUEST,
        JourneySource.EVENT,
    ]
    assert steps[0].entry == _event(EventKind.MEETING_CREATED, 0)
    assert not any(s.problem for s in steps)


def test_a_failed_call_event_is_a_problem() -> None:
    kinds = [
        EventKind.MEETING_FAILED,
        EventKind.TRIAL_FAILED,
        EventKind.TASK_FAILED,
        EventKind.END_NOT_POSSIBLE,
        EventKind.FALLBACK_QUEUED,
        EventKind.INTEGRATION_ERROR,
    ]
    steps = journey([_event(kind) for kind in kinds], [], [])

    assert all(s.problem for s in steps)


def test_normal_call_events_are_no_problem() -> None:
    kinds = [EventKind.MEETING_CREATED, EventKind.GUEST_JOINED, EventKind.TRIAL_ENTERED]

    assert not any(s.problem for s in journey([_event(k) for k in kinds], [], []))


def test_a_failed_job_is_a_problem_and_a_done_or_pending_one_is_not() -> None:
    steps = journey(
        [],
        [_job(JobStatus.FAILED), _job(JobStatus.DONE), _job(JobStatus.PENDING)],
        [],
    )

    assert [s.problem for s in steps] == [True, False, False]


def test_a_refused_or_failed_request_is_a_problem() -> None:
    outcomes = [Outcome.FAILURE, Outcome.DENIED, Outcome.RETRY, Outcome.SUCCESS, Outcome.SKIPPED]
    steps = journey([], [], [_request(o) for o in outcomes])

    assert [s.problem for s in steps] == [True, True, True, False, False]


def test_a_followed_link_nobody_entered_is_a_problem_at_the_end_of_the_wait() -> None:
    click = NOW + timedelta(minutes=5)
    steps = journey([_event(EventKind.TRIAL_JOINED, 5)], [], [], signal_at=click + LIMIT)

    assert [s.source for s in steps] == [JourneySource.EVENT, JourneySource.SIGNAL]
    assert steps[1].at == click + LIMIT
    assert steps[1].problem
    assert not steps[0].problem


def test_problems_only_keeps_the_problems_in_order() -> None:
    steps = journey(
        [_event(EventKind.MEETING_CREATED, 0), _event(EventKind.TASK_FAILED, 5)],
        [_job(JobStatus.DONE, 1), _job(JobStatus.FAILED, 6)],
        [],
    )

    kept = problems_only(steps)

    assert [s.source for s in kept] == [JourneySource.EVENT, JourneySource.JOB]
    assert [s.entry for s in kept] == [_event(EventKind.TASK_FAILED, 5), _job(JobStatus.FAILED, 6)]
