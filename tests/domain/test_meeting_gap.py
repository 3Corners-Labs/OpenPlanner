"""Why a booking has no meeting, in codes (ADR 0139 point 1)."""

from datetime import timedelta

import pytest

from app.domain.booking import Booking, BookingStatus, MeetingRef
from app.domain.job_plan import JobStatus, JobSummary, JobType
from app.domain.meeting_gap import MeetingGap, meeting_blocker, meeting_gap
from app.domain.scheduling import Group
from tests.support.domain import NOW, make_group
from tests.support.integration import make_booking


def _group(host: bool = True) -> Group:
    return make_group(video_host_email="host@example.nl" if host else None)


def _job(status: JobStatus, kind: JobType = JobType.CREATE_VIDEO_ROOM) -> JobSummary:
    return JobSummary(kind, status, NOW + timedelta(minutes=1))


def _gap(
    booking: Booking | None = None,
    group: Group | None = None,
    *,
    video_flow: bool = True,
    provider: bool = True,
    jobs: tuple[JobSummary, ...] = (),
) -> MeetingGap | None:
    return meeting_gap(
        booking or make_booking(),
        group or _group(),
        video_flow=video_flow,
        provider=provider,
        jobs=jobs,
    )


def test_a_booking_with_a_meeting_has_no_gap() -> None:
    booking = make_booking(meeting=MeetingRef("m1", "https://x.example/j"))
    assert _gap(booking, provider=False) is None


@pytest.mark.parametrize("status", [BookingStatus.CANCELLED, BookingStatus.SUSPENDED])
def test_a_booking_that_does_not_go_ahead_has_no_gap(status: BookingStatus) -> None:
    assert _gap(make_booking(status=status)) is None


def test_a_purged_booking_has_no_gap() -> None:
    assert _gap(make_booking(contact=None)) is None


def test_a_flow_without_video_is_by_design() -> None:
    assert _gap(video_flow=False) is MeetingGap.NOT_A_VIDEO_CALL


def test_a_group_without_a_host_makes_no_meeting() -> None:
    assert _gap(group=_group(host=False)) is MeetingGap.NO_VIDEO_HOST


def test_without_any_connection_no_meeting_can_be_made() -> None:
    assert _gap(provider=False) is MeetingGap.NO_PROVIDER


def test_a_job_that_has_not_run_yet_is_a_wait_not_a_fault() -> None:
    assert _gap(jobs=(_job(JobStatus.PENDING),)) is MeetingGap.JOB_PENDING
    assert _gap(jobs=(_job(JobStatus.RUNNING),)) is MeetingGap.JOB_PENDING


def test_a_failed_job_is_named() -> None:
    assert _gap(jobs=(_job(JobStatus.FAILED),)) is MeetingGap.JOB_FAILED


def test_a_pending_retry_after_a_failure_is_a_wait() -> None:
    jobs = (_job(JobStatus.FAILED), _job(JobStatus.PENDING))
    assert _gap(jobs=jobs) is MeetingGap.JOB_PENDING


def test_other_job_types_say_nothing_about_the_meeting() -> None:
    assert _gap(jobs=(_job(JobStatus.FAILED, JobType.SEND_CONFIRMATION),)) is MeetingGap.NO_JOB


def test_a_finished_job_without_a_meeting_is_named_as_such() -> None:
    assert _gap(jobs=(_job(JobStatus.DONE),)) is MeetingGap.JOB_DONE_WITHOUT_MEETING


def test_no_job_at_all_is_named() -> None:
    assert _gap() is MeetingGap.NO_JOB


def test_the_blocker_tests_the_host_first_as_the_worker_does() -> None:
    # A group without a host whose booking has a flow without video: the worker said no_video,
    # and the page now says the same (ADR 0139 point 1).
    group = _group(host=False)
    assert meeting_blocker(group, video_flow=False, provider=False) is MeetingGap.NO_VIDEO_HOST


def test_the_blocker_is_none_when_a_meeting_can_be_made() -> None:
    assert meeting_blocker(_group(), video_flow=True, provider=True) is None
