"""Why an active booking has no meeting yet (ADR 0139 point 1).

``Booking.meeting`` is empty for six different reasons: the booking is not a video call, its
group has no host, nothing can make a meeting (no organisation connection and no installation
Service App), the job that makes it has not run, it failed, or it ran and made nothing. The
worker skips the first three without a trace, so a planner saw only "being prepared". This
module names the reason as a stable code from facts the caller already holds; the admin portal
chooses the words, the domain carries no user-facing text (CLAUDE.md). Nothing here is
personal data: the answer is a code.

    meeting_gap(booking, group, video_flow=..., provider=..., jobs=...) ─► MeetingGap | None
"""

from collections.abc import Sequence
from enum import StrEnum

from app.domain.booking import Booking
from app.domain.job_plan import OPEN_STATUSES, JobStatus, JobSummary, JobType
from app.domain.scheduling import Group


class MeetingGap(StrEnum):
    """The reason an active booking has no meeting; the value is the key the portal's text uses."""

    NOT_A_VIDEO_CALL = "not_a_video_call"
    """The booking's flow has no video: no meeting is intended."""

    NO_VIDEO_HOST = "no_video_host"
    """The group has no Webex host address, so no meeting is made for its bookings."""

    NO_PROVIDER = "no_provider"
    """Neither the organisation's own Webex connection nor the installation's Service App exists."""

    JOB_PENDING = "job_pending"
    """The job that makes the meeting is planned or running."""

    JOB_FAILED = "job_failed"
    """The job that makes the meeting failed; the jobs table has its reason."""

    JOB_DONE_WITHOUT_MEETING = "job_done_without_meeting"
    """The job ran and finished, but the booking has no meeting."""

    NO_JOB = "no_job"
    """Everything is in place but no job to make the meeting is on record."""


def meeting_blocker(group: Group, *, video_flow: bool, provider: bool) -> MeetingGap | None:
    """Return what keeps a meeting from being made for a booking of ``group``, or ``None``.

    The one rule the worker (``app.jobs.calls.nothing_to_do``), the planner's retry
    (``app.domain.call_retry``) and the booking page read, in the order the worker always
    tested: the group's host, then the booking's flow, then a provider.

    Args:
        group: The booking's group.
        video_flow: Whether the booking's flow is a video call (``flow_has_video``).
        provider: Whether a meeting could be made for the group's organisation now.
    """
    if not group.video_enabled:
        return MeetingGap.NO_VIDEO_HOST
    if not video_flow:
        return MeetingGap.NOT_A_VIDEO_CALL
    if not provider:
        return MeetingGap.NO_PROVIDER
    return None


def meeting_gap(
    booking: Booking,
    group: Group,
    *,
    video_flow: bool,
    provider: bool,
    jobs: Sequence[JobSummary],
) -> MeetingGap | None:
    """Return why ``booking`` has no meeting, or ``None`` when it has one or needs none.

    Args:
        booking: The booking.
        group: Its group.
        video_flow: Whether the booking's flow is a video call (``flow_has_video``).
        provider: Whether a meeting could be made for the group's organisation now
            (the ``VideoChoice`` of ``CallService.meeting_gap``).
        jobs: The booking's jobs, oldest first (``Transaction.get_booking_jobs``).
    """
    if booking.meeting is not None or not booking.is_active or booking.contact is None:
        return None  # has one, does not go ahead, or the purge emptied it (ADR 0102)
    if (blocker := meeting_blocker(group, video_flow=video_flow, provider=provider)) is not None:
        return blocker
    own = [job for job in jobs if job.type is JobType.CREATE_VIDEO_ROOM]
    if not own:
        return MeetingGap.NO_JOB
    if any(job.status in OPEN_STATUSES for job in own):
        return MeetingGap.JOB_PENDING
    if own[-1].status is JobStatus.FAILED:
        return MeetingGap.JOB_FAILED
    return MeetingGap.JOB_DONE_WITHOUT_MEETING
