"""The trial call: a real Webex meeting the participant opens ahead of the appointment (ADR 0071).

A service that uses the call page of our own has no such meeting: its test call runs in the page,
in the participant's browser (ADR 0136), and ``page_test_state`` says whether it is on offer.

A first-time caller wants to know that camera, microphone, speakers and browser work, on the
same Webex site and with the same client as the appointment, not in a lookalike. So the trial
call is a meeting scheduled by the group's host exactly as a booking's meeting is
(``MeetingRequest``), with one difference: the participant can enter alone, without the lobby, and
nobody is waiting for them. It opens when the participant asks for it, closes after the group's
``trial_call_minutes`` and is deleted by a job. This module holds the rules; the service
(``app.domain.trial_call_service``) does the work.

    page ─► trial_state ─► AVAILABLE ─► create meeting ─► ACTIVE (link) ─► closes ─► deleted
                       └► ACTIVE (reuse the open one)    └► LIMIT_REACHED after N calls
"""

from dataclasses import replace
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.booking import Booking
from app.domain.calls import MeetingRequest
from app.domain.errors import DomainError, ErrorCode
from app.domain.scheduling import Group
from app.domain.trial_account import TrialAccount

TRIAL_TITLE_PREFIX = "Proefgesprek"
"""Title prefix of a trial meeting, followed by the group's name (no participant data)."""
CLEANUP_DELAY = timedelta(minutes=5)
"""The delete job runs this long after a trial call closes, so nobody is cut off."""


class TrialState(StrEnum):
    """What the trial call page can offer for a booking right now."""

    AVAILABLE = "available"
    ACTIVE = "active"
    LIMIT_REACHED = "limit_reached"
    TOO_LATE = "too_late"
    OFF = "off"
    INACTIVE = "inactive"


def _refusal(booking: Booking, group: Group, now: datetime) -> TrialState | None:
    """Return why no trial or test call is on offer, or ``None`` when the booking may have one.

    The one home of the rules both kinds share: a group with video and the trial switch on, a
    confirmed booking, and an appointment that has not started.
    """
    if not group.trial_call_enabled or not group.video_enabled:
        return TrialState.OFF
    if not booking.is_active:
        return TrialState.INACTIVE
    if now >= booking.start:
        return TrialState.TOO_LATE
    return None


def trial_state(booking: Booking, group: Group, now: datetime) -> TrialState:
    """Return what a participant can do with the trial call of ``booking`` at ``now``.

    Only a confirmed booking in a group with video and the trial call switched on gets one, and
    only before the appointment starts (from then on the real call is what counts).
    """
    refusal = _refusal(booking, group, now)
    if refusal is not None:
        return refusal
    if booking.trial is not None and now < booking.trial.expires_at:
        return TrialState.ACTIVE
    if booking.trial_count >= group.trial_calls_per_booking:
        return TrialState.LIMIT_REACHED
    return TrialState.AVAILABLE


def page_test_state(booking: Booking, group: Group, now: datetime) -> TrialState:
    """Return whether the booking's test call in the call page is on offer at ``now`` (ADR 0136).

    The rules of ``trial_state`` without a meeting: there is no open call to reuse and no count,
    so the state is ``AVAILABLE`` or one of the refusals.
    """
    return _refusal(booking, group, now) or TrialState.AVAILABLE


def can_start_again(booking: Booking, group: Group, now: datetime) -> bool:
    """Whether the participant may replace their open trial call by a new one (ADR 0164).

    A trial call on the trial account locks behind the participant, so one who drops out cannot
    return to it. A new one counts like any other. The group's own host locks nothing: there the
    open call is simply entered again.
    """
    return (
        trial_state(booking, group, now) is TrialState.ACTIVE
        and booking.trial is not None
        and booking.trial.host_email is not None
        and booking.trial_count < group.trial_calls_per_booking
    )


def as_trial(request: MeetingRequest, account: TrialAccount | None) -> MeetingRequest:
    """Return ``request`` as a trial call: entered before the host, on the trial account if any.

    The one place that says so; the group check makes its probe with it too, so what it tests is
    what a participant gets. Without an ``account`` the request keeps its host (ADR 0071); with
    one it moves there, on its site and for one guest only (ADR 0164).
    """
    if account is None:
        return replace(request, join_before_host=True)
    return replace(
        request,
        host_email=account.host_email,
        join_before_host=True,
        site_url=account.site_url,
        for_one_guest=True,
    )


def trial_request(
    group: Group, now: datetime, account: TrialAccount | None = None
) -> MeetingRequest:
    """Return the meeting to schedule for a trial call opened at ``now``.

    Starts at the minute ``now`` falls in, so Webex does not see a start in the past. ``as_trial``
    says where it is held.

    Raises:
        DomainError: ``integration_not_ready`` (``video_host_email``) without a host.
    """
    if group.video_host_email is None:
        raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "video_host_email")
    start = now.replace(second=0, microsecond=0)
    request = MeetingRequest(
        title=f"{TRIAL_TITLE_PREFIX} {group.name}",
        start=start,
        end=start + timedelta(minutes=group.trial_call_minutes),
        timezone=group.timezone,
        host_email=group.video_host_email,
    )
    return as_trial(request, account)
