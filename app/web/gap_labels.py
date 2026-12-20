"""Catalogue keys and tone of the reasons a booking has no meeting (ADR 0139 point 3).

Written out literally so the catalogue test sees that every code has a Dutch and an English
sentence, and that no key is left unused. The tone is presentation: ``warning`` asks someone
to act, ``info`` is by design or still to come.
"""

from dataclasses import dataclass

from app.domain.meeting_gap import MeetingGap
from app.i18n import BoundGettext

GAP_LABELS: dict[MeetingGap, tuple[str, str]] = {
    MeetingGap.NOT_A_VIDEO_CALL: ("admin.booking.gap.not_a_video_call", "info"),
    MeetingGap.NO_VIDEO_HOST: ("admin.booking.gap.no_video_host", "warning"),
    MeetingGap.NO_PROVIDER: ("admin.booking.gap.no_provider", "warning"),
    MeetingGap.JOB_PENDING: ("admin.booking.gap.job_pending", "info"),
    MeetingGap.JOB_FAILED: ("admin.booking.gap.job_failed", "warning"),
    MeetingGap.JOB_DONE_WITHOUT_MEETING: ("admin.booking.gap.job_done_without_meeting", "warning"),
    MeetingGap.NO_JOB: ("admin.booking.gap.no_job", "warning"),
}
"""The sentence's key and tone per code; a test fails when a code is missing."""


@dataclass(frozen=True)
class GapView:
    """The sentence the booking page shows and its tone (``warning`` or ``info``)."""

    text: str
    tone: str


def gap_view(gap: MeetingGap | None, _: BoundGettext) -> GapView | None:
    """Return the sentence and tone of ``gap`` in the reader's language; ``None`` for no gap."""
    if gap is None:
        return None
    key, tone = GAP_LABELS[gap]
    return GapView(_(key), tone)
