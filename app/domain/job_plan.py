"""Which background jobs a booking needs, and when (HANDOVER §5).

Planning is pure; the worker (WP4) executes the jobs. The dispatch lead (T−5 min by default)
is a per-group setting (``Group.dispatch_lead_minutes``). Time-based jobs carry ``pinned_start``:
on run, a job re-reads the booking and does nothing if it is no longer confirmed or its start
changed. ``purge_pii`` is not pinned: it must also run for cancelled bookings.

    pending ──► send_confirm_request (now) ──► send_confirm_reminder × n ──► expire_unconfirmed
               (confirm_by) ──► purge_pii (confirm_by + 24 h)            (ADR 0056)
    confirmed (participant clicked) ──► as booked below
    lapsed ──► send_unconfirmed_lapsed (now); the purge planned while pending stays
    refused (address limit) ──► send_refusal (now) ──► purge_pii (now + 24 h)  (ADR 0066)
    booked ──► create_video_room (now) ─► send_confirmation | send_change (now)
           ──► send_reminder × rules (start − offset, if still ahead and reachable)
           ──► dispatch_contact_center_task (start − dispatch lead) ──► purge_pii (end + 24 h)
    cancelled ──► end_wxcc_task, delete_video_room (now) ─► send_cancellation (now, unless
                  rescheduled) ──► purge_pii (now + 24 h)
    suspended ──► end_wxcc_task (now) ─► send_suspension (now) ──► purge_pii (the earlier of
                  closure end + 30 days and slot end + the maximum, ADR 0102)
              ──► send_closure_update (when an admin sends an update)
    reinstated ──► as booked, with send_reinstatement instead of the confirmation

Closure notices are not pinned (the booking is no longer confirmed); they only run while the
booking is still suspended (``is_stale``). Requests to confirm only run while the booking still
awaits confirmation.

A job type is a persisted name, renamed by expand/contract (ADR 0116 §5): a renamed member keeps
its old value for one minor, is then written under its new value while ``PREVIOUS_JOB_TYPES``
still reads the old one, and the minor after drops the old value. A query by type matches every
value the member is stored under (``stored_job_values``).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.booking import Booking, Contact
from app.domain.change_requests import ChangeRequest
from app.domain.channels import ChannelKind, ReminderRule, reachable
from app.domain.confirmation import ConfirmWindow
from app.domain.reschedule_proposal import HeldProposal


def dispatch_moment(start: datetime, dispatch_lead: timedelta) -> datetime:
    """Return the moment a booking's contact-center task is dispatched.

    From then on an agent may pick up the task and join the meeting. A booking cancelled or
    moved after it gets its task marked cancelled (ADR 0021); the participant's own change lead
    (``Group.change_deadline``, ADR 0069) is never shorter than the dispatch lead.
    """
    return start - dispatch_lead


PURGE_AFTER = timedelta(hours=24)
"""The longest personal data is kept after the slot end or the cancellation: where every plan puts
the purge. An organisation may choose a shorter period; ``app.domain.deletion_round`` then brings
the purge forward (ADR 0149)."""

MIN_PURGE_AFTER = timedelta(hours=1)
"""The shortest period an organisation may choose: past the half hour after the end in which the
meeting may still be joined (``calls.join_state``) and past every retry of a job (``BACKOFF``)."""


BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
"""Delay before attempt 2, 3 and 4 of a job (ADR 0068); after that it fails. Also the retries
of an alert delivery (ADR 0082 point 9)."""


def retry_delay(attempts: int, retries: int) -> timedelta | None:
    """Return the wait before the next try of a job that has been tried ``attempts`` times.

    ``None`` when the ``retries`` it may have are used up. Beyond the three delays of ``BACKOFF``
    the last one repeats, so a platform that allows more retries (``meeting_retry_attempts``,
    ADR 0139 point 9) spaces them as the third.
    """
    if attempts > retries:
        return None
    return BACKOFF[min(attempts, len(BACKOFF)) - 1]


class JobType(StrEnum):
    """Every kind of background job.

    A renamed member is written under its new value and still reads under the value it had
    before (``PREVIOUS_JOB_TYPES``, ADR 0116 §5).
    """

    CREATE_VIDEO_ROOM = "create_video_room"
    DELETE_VIDEO_ROOM = "delete_video_room"
    DELETE_TRIAL_CALL = "delete_trial_call"
    SEND_CONFIRMATION = "send_confirmation"
    SEND_CHANGE = "send_change"
    SEND_REMINDER = "send_reminder"
    SEND_CANCELLATION = "send_cancellation"
    DISPATCH_CONTACT_CENTER_TASK = "dispatch_contact_center_task"
    """Create the booking's task at its group's contact center (ADR 0032). Written under this
    value from 0.7; ``dispatch_wxcc_task`` is what 0.6 wrote and this image still reads. 0.6
    parses this value but its queue queries match only the old one, so a 0.6 worker does not claim
    such a job until 0.7 runs again; the minor after this one drops the old value."""
    END_WXCC_TASK = "end_wxcc_task"
    PURGE_PII = "purge_pii"
    SEND_SUSPENSION = "send_suspension"
    SEND_CLOSURE_UPDATE = "send_closure_update"
    SEND_REINSTATEMENT = "send_reinstatement"
    SEND_REBOOK_REQUEST = "send_rebook_request"
    SEND_REBOOK_REMINDER = "send_rebook_reminder"
    SEND_REBOOK_LAPSED = "send_rebook_lapsed"
    LAPSE_REBOOK = "lapse_rebook"
    SEND_CONFIRM_REQUEST = "send_confirm_request"
    SEND_CONFIRM_REMINDER = "send_confirm_reminder"
    EXPIRE_UNCONFIRMED = "expire_unconfirmed"
    SEND_UNCONFIRMED_LAPSED = "send_unconfirmed_lapsed"
    SEND_TEAM_INVITE = "send_team_invite"
    SEND_TEAM_CANCEL = "send_team_cancel"
    SEND_RESCHEDULE_PROPOSAL = "send_reschedule_proposal"
    SEND_PROPOSAL_REMINDER = "send_proposal_reminder"
    EXPIRE_PROPOSAL = "expire_proposal"
    SEND_PROPOSAL_RELEASED = "send_proposal_released"
    SEND_CHANGE_REQUEST = "send_change_request"
    SEND_REFUSAL = "send_refusal"
    RENAME_GUEST = "rename_guest"
    """Mint the booking's guest once more under the neutral term, after the purge (ADR 0123
    point 7). Added by the purge itself, never planned with the booking; carries the booking's id
    and nothing else."""

    @classmethod
    def _missing_(cls, value: object) -> "JobType | None":
        """Read the value a renamed member was stored under before (``PREVIOUS_JOB_TYPES``)."""
        return PREVIOUS_JOB_TYPES.get(str(value))


PREVIOUS_JOB_TYPES: Mapping[str, JobType] = {
    "dispatch_wxcc_task": JobType.DISPATCH_CONTACT_CENTER_TASK,
}
"""Stored values a renamed member had before, read as that member (ADR 0116).

A pending job the previous minor wrote, or one written after a rollback to it, still carries the
old value. The minor after the one that writes the new value drops the entry."""


def stored_job_values(types: Iterable[JobType]) -> list[str]:
    """Return every stored value ``types`` are found under, sorted: a query by type uses this.

    A renamed member matches its new value and each value it had before
    (``PREVIOUS_JOB_TYPES``), so a pending job under the old name is neither missed nor left
    behind when its member is claimed or deleted.

    Args:
        types: The job types to match.

    Returns:
        The distinct stored values, sorted.
    """
    wanted = set(types)
    values = {t.value for t in wanted}
    values.update(old for old, member in PREVIOUS_JOB_TYPES.items() if member in wanted)
    return sorted(values)


OUTLIVES_PURGE = frozenset({JobType.RENAME_GUEST})
"""Job types that are added by a purge or must survive one: everything else pending for a purged
booking is deleted (``retention.purge_booking``, the sweep and ``replace_jobs`` all read this)."""


TEAM_INVITES = frozenset({JobType.SEND_TEAM_INVITE, JobType.SEND_TEAM_CANCEL})
"""The calendar invite to an own-queue team's address and its cancellation (ADR 0043)."""


CLOSURE_NOTICES = frozenset({JobType.SEND_SUSPENSION, JobType.SEND_CLOSURE_UPDATE})
"""Messages about an emergency closure; sent only while the booking is suspended."""

REBOOK_NOTICES = frozenset(
    {JobType.SEND_REBOOK_REQUEST, JobType.SEND_REBOOK_REMINDER, JobType.SEND_PROPOSAL_RELEASED}
)
"""A planner's request to choose a new time (ADR 0044), and the notice that a proposed time was
released while the participant can still choose (ADR 0057 point 9); sent only while unanswered."""

PROPOSAL_NOTICES = frozenset({JobType.SEND_RESCHEDULE_PROPOSAL, JobType.SEND_PROPOSAL_REMINDER})
"""A proposed new time and its reminder (ADR 0057 point 8), pinned to the proposed start: sent
only while the booking awaits a new time and that proposal still holds its place."""

CHANGE_REQUEST_NOTICES = frozenset({JobType.SEND_CHANGE_REQUEST})
"""A bot's change request to confirm (ADR 0023 step 2), pinned to the booking's start: sent only
while the booking is confirmed at that start and the request is still open."""

CONFIRM_NOTICES = frozenset({JobType.SEND_CONFIRM_REQUEST, JobType.SEND_CONFIRM_REMINDER})
"""Requests to confirm a booking by email link (ADR 0056); sent only while it is pending."""


@dataclass(frozen=True)
class PlannedJob:
    """A job to store for a booking. Carries no personal data (CLAUDE.md)."""

    type: JobType
    run_at: datetime
    pinned_start: datetime | None
    channel: ChannelKind | None = None


class JobStatus(StrEnum):
    """Where a stored job is in its life (``app.adapters.db.jobs``)."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


OPEN_STATUSES = frozenset({JobStatus.PENDING, JobStatus.RUNNING})
"""A job that has not finished: planned or running."""


@dataclass(frozen=True)
class JobSummary:
    """One stored job as the booking page shows it (ADR 0068): ids and codes only."""

    type: JobType
    status: JobStatus
    run_at: datetime
    attempts: int = 0
    last_error: str = ""
    channel: ChannelKind | None = None


@dataclass(frozen=True)
class JobCounts:
    """What the group check reports about a group's queue (ADR 0068).

    Attributes:
        failed: Jobs that failed after their last attempt.
        overdue: Pending jobs whose planned time lies longer ago than the overdue threshold.
    """

    failed: int = 0
    overdue: int = 0


@dataclass(frozen=True)
class QueueCounts:
    """How the job queue of the whole installation stands (ADR 0159): counts only.

    Attributes:
        pending: Jobs waiting for their moment, overdue ones included.
        overdue: Of those, the ones planned longer ago than the overdue threshold.
        running: Jobs the worker is carrying out.
        failed: Jobs that failed after their last attempt.
    """

    pending: int = 0
    overdue: int = 0
    running: int = 0
    failed: int = 0


RETRYABLE_JOBS = frozenset({JobType.CREATE_VIDEO_ROOM, JobType.DISPATCH_CONTACT_CENTER_TASK})
"""Jobs an admin may plan again from the booking page (ADR 0068): the ones that create
something at a platform. Messages are not among them: the participant must not be mailed twice."""


def plan_for_booking(
    *,
    start: datetime,
    end: datetime,
    contact: Contact,
    consents: frozenset[ChannelKind],
    rules: Iterable[ReminderRule],
    now: datetime,
    dispatch_lead: timedelta,
    message: JobType = JobType.SEND_CONFIRMATION,
    sms: bool = False,
    team_invite: bool = False,
) -> list[PlannedJob]:
    """Return the jobs of a newly confirmed booking, in execution order.

    ``message`` is the first email: the confirmation, ``send_change`` after a reschedule or
    ``send_reinstatement`` when a suspended booking goes ahead after all. ``sms`` sends it as
    an SMS as well when the participant is reachable there (a planner's move, ADR 0044). Reminders
    are skipped
    when disabled, duplicated, not strictly in the future, or when the booking is not reachable
    on the channel. ``team_invite`` adds the invite to the team's address (ADR 0043).
    """
    jobs = [
        PlannedJob(JobType.CREATE_VIDEO_ROOM, now, start),
        PlannedJob(message, now, start, ChannelKind.EMAIL),
    ]
    if sms and reachable(ChannelKind.SMS, contact, consents):
        jobs.append(PlannedJob(message, now, start, ChannelKind.SMS))
    if team_invite:
        jobs.append(PlannedJob(JobType.SEND_TEAM_INVITE, now, start, ChannelKind.EMAIL))
    seen: set[tuple[ChannelKind, int]] = set()
    reminders: list[PlannedJob] = []
    for rule in rules:
        key = (rule.channel, rule.minutes_before)
        run_at = start - timedelta(minutes=rule.minutes_before)
        if (
            not rule.enabled
            or key in seen
            or run_at <= now
            or not reachable(rule.channel, contact, consents)
        ):
            continue
        seen.add(key)
        reminders.append(PlannedJob(JobType.SEND_REMINDER, run_at, start, rule.channel))
    jobs.extend(sorted(reminders, key=lambda job: job.run_at))
    dispatch_at = max(now, dispatch_moment(start, dispatch_lead))
    jobs.append(PlannedJob(JobType.DISPATCH_CONTACT_CENTER_TASK, dispatch_at, start))
    jobs.append(PlannedJob(JobType.PURGE_PII, end + PURGE_AFTER, None))
    return jobs


def is_stale(
    pinned_start: datetime | None,
    booking: Booking,
    job_type: JobType | None = None,
    *,
    proposal: HeldProposal | None = None,
    change: ChangeRequest | None = None,
    now: datetime | None = None,
) -> bool:
    """Return whether a job pinned to ``pinned_start`` must do nothing for ``booking``.

    Pinned jobs only act on a confirmed booking whose start is unchanged and whose personal
    data still exists (CLAUDE.md). Closure notices only act on a booking that is still
    suspended; requests to rebook only while the booking still awaits a new time; requests to
    confirm only while it still awaits confirmation; a proposed new time and its reminder only
    while that ``proposal`` is open, in time and the one the job was pinned to (ADR 0057); a
    bot's change request only while that ``change`` is open for the booking (ADR 0023).
    Other unpinned jobs (cancellation mail, lapse, purge) always run.
    """
    if job_type in CLOSURE_NOTICES:
        return not booking.is_suspended or booking.contact is None
    if job_type in PROPOSAL_NOTICES:
        current = (
            proposal is not None and now is not None and proposal.is_current(pinned_start, now)
        )
        return not booking.awaits_rebook or booking.contact is None or not current
    if job_type in REBOOK_NOTICES:
        return not booking.awaits_rebook or booking.contact is None
    if job_type in CONFIRM_NOTICES:
        return not booking.awaits_confirmation or booking.contact is None
    if job_type in CHANGE_REQUEST_NOTICES:
        current = (
            change is not None
            and now is not None
            and pinned_start is not None
            and change.is_current(pinned_start, now)
        )
        moved = booking.start != pinned_start
        return not booking.is_active or booking.contact is None or moved or not current
    if pinned_start is None:
        return False
    return not booking.is_active or booking.start != pinned_start or booking.contact is None


def plan_for_cancellation(
    *, cancelled_at: datetime, notify: bool = True, sms: bool = False, team_invite: bool = False
) -> list[PlannedJob]:
    """Return the jobs that replace all pending jobs of a cancelled booking.

    ``notify=False`` for the old booking of a reschedule: the participant gets a change message
    for the new booking instead of a cancellation. ``sms`` adds the SMS form of the
    cancellation (a planner's change, ADR 0044; the caller checks the participant is reachable).
    The work item is ended and the meeting removed first (ADR 0021); those jobs do nothing
    when the booking never got them.
    ``team_invite`` withdraws the team's calendar invite, also on a reschedule (ADR 0043).
    """
    end = PlannedJob(JobType.END_WXCC_TASK, cancelled_at, None)
    delete = PlannedJob(JobType.DELETE_VIDEO_ROOM, cancelled_at, None)
    trial = PlannedJob(JobType.DELETE_TRIAL_CALL, cancelled_at, None)
    message = PlannedJob(JobType.SEND_CANCELLATION, cancelled_at, None, ChannelKind.EMAIL)
    text = PlannedJob(JobType.SEND_CANCELLATION, cancelled_at, None, ChannelKind.SMS)
    purge = PlannedJob(JobType.PURGE_PII, cancelled_at + PURGE_AFTER, None)
    notices = ([message, text] if sms else [message]) if notify else []
    return [end, delete, trial, *notices, *_team_cancel(cancelled_at, team_invite), purge]


def plan_for_direct(*, start: datetime, end: datetime) -> list[PlannedJob]:
    """Return the jobs of a direct call: meeting, confirmation and work item now, then the purge.

    The web request usually creates the meeting and the work item itself (ADR 0019), but only
    after claiming these jobs (``CallService.create_now``), so the worker never repeats it;
    the jobs are the fallback when the request fails or never ran.
    """
    return [
        PlannedJob(JobType.CREATE_VIDEO_ROOM, start, start),
        PlannedJob(JobType.SEND_CONFIRMATION, start, start, ChannelKind.EMAIL),
        PlannedJob(JobType.DISPATCH_CONTACT_CENTER_TASK, start, start),
        PlannedJob(JobType.PURGE_PII, end + PURGE_AFTER, None),
    ]


def plan_for_rebook(
    *,
    now: datetime,
    rebook_by: datetime,
    reminder_at: datetime | None,
    sms: bool,
    team_invite: bool = False,
) -> list[PlannedJob]:
    """Return the jobs that replace all pending jobs of a booking awaiting a new time.

    A planner asked the participant to choose a new time (ADR 0044). The meeting goes (the
    booking never goes ahead at this time) and so do the reminders and the planned task. The
    participant gets the request now and one reminder at ``reminder_at`` if that lies ahead; at
    ``rebook_by`` an unanswered request lapses (``LAPSE_REBOOK`` cancels the booking and
    sends the lapse message) and the personal data is purged ``PURGE_AFTER`` later. ``sms``
    adds the SMS forms (the caller checks the participant is reachable). Choosing a new time or
    cancelling replaces all of these jobs. ``team_invite`` withdraws the team's calendar
    invite (ADR 0043).
    """
    channels = [ChannelKind.EMAIL, ChannelKind.SMS] if sms else [ChannelKind.EMAIL]
    jobs = [
        PlannedJob(JobType.END_WXCC_TASK, now, None),
        PlannedJob(JobType.DELETE_VIDEO_ROOM, now, None),
        PlannedJob(JobType.DELETE_TRIAL_CALL, now, None),
        *(PlannedJob(JobType.SEND_REBOOK_REQUEST, now, None, c) for c in channels),
        *_team_cancel(now, team_invite),
    ]
    if reminder_at is not None and reminder_at > now:
        jobs.extend(
            PlannedJob(JobType.SEND_REBOOK_REMINDER, reminder_at, None, c) for c in channels
        )
    jobs.append(PlannedJob(JobType.LAPSE_REBOOK, rebook_by, None))
    jobs.append(PlannedJob(JobType.PURGE_PII, rebook_by + PURGE_AFTER, None))
    return jobs


def plan_for_proposal(
    *,
    now: datetime,
    rebook_by: datetime,
    rebook_reminder_at: datetime | None,
    proposed_start: datetime,
    confirm_by: datetime,
    proposal_reminder_at: datetime | None,
    sms: bool,
    team_invite: bool = False,
) -> list[PlannedJob]:
    """Return the jobs that replace all pending jobs of a booking with a held proposal (ADR 0057).

    The booking awaits a new time as after ``plan_for_rebook`` (meeting, task and reminders go;
    its reminder and lapse at ``rebook_by`` stay, point 9), but instead of the plain request the
    participant gets the proposal now, one reminder at ``proposal_reminder_at`` and, at
    ``confirm_by``, ``EXPIRE_PROPOSAL`` releases the held place if nobody answered. The proposal
    jobs are pinned to ``proposed_start``; they carry no personal data and no proposal id.
    """
    channels = [ChannelKind.EMAIL, ChannelKind.SMS] if sms else [ChannelKind.EMAIL]
    rebook = plan_for_rebook(
        now=now,
        rebook_by=rebook_by,
        reminder_at=rebook_reminder_at,
        sms=sms,
        team_invite=team_invite,
    )
    jobs = [job for job in rebook if job.type is not JobType.SEND_REBOOK_REQUEST]
    jobs.extend(
        PlannedJob(JobType.SEND_RESCHEDULE_PROPOSAL, now, proposed_start, c) for c in channels
    )
    if proposal_reminder_at is not None and proposal_reminder_at > now:
        jobs.extend(
            PlannedJob(JobType.SEND_PROPOSAL_REMINDER, proposal_reminder_at, proposed_start, c)
            for c in channels
        )
    jobs.append(PlannedJob(JobType.EXPIRE_PROPOSAL, confirm_by, proposed_start))
    return jobs


def plan_for_released_proposal(*, now: datetime, sms: bool) -> list[PlannedJob]:
    """Return the message jobs when a held proposal expires unanswered (ADR 0057 point 9).

    The booking still awaits a new time; its reminder, lapse and purge stay planned.
    """
    channels = [ChannelKind.EMAIL, ChannelKind.SMS] if sms else [ChannelKind.EMAIL]
    return [PlannedJob(JobType.SEND_PROPOSAL_RELEASED, now, None, c) for c in channels]


def plan_for_lapse(*, now: datetime, sms: bool) -> list[PlannedJob]:
    """Return the message jobs when an unanswered request to rebook lapses (ADR 0044).

    The purge planned with the request stays.
    """
    channels = [ChannelKind.EMAIL, ChannelKind.SMS] if sms else [ChannelKind.EMAIL]
    return [PlannedJob(JobType.SEND_REBOOK_LAPSED, now, None, c) for c in channels]


def plan_for_pending(*, now: datetime, window: ConfirmWindow) -> list[PlannedJob]:
    """Return the jobs of a booking that awaits the participant's confirmation (ADR 0056).

    The request to confirm goes now, the reminders at ``window.reminders``, all by email (the
    point is to verify that address). At ``window.confirm_by`` ``EXPIRE_UNCONFIRMED`` cancels
    a booking that is still pending, and its personal data is purged ``PURGE_AFTER`` later.
    No meeting, reminder of the appointment or contact-center task yet: confirming replaces all of
    these jobs with ``plan_for_booking``.
    """
    return [
        PlannedJob(JobType.SEND_CONFIRM_REQUEST, now, None, ChannelKind.EMAIL),
        *(
            PlannedJob(JobType.SEND_CONFIRM_REMINDER, at, None, ChannelKind.EMAIL)
            for at in window.reminders
        ),
        PlannedJob(JobType.EXPIRE_UNCONFIRMED, window.confirm_by, None),
        PlannedJob(JobType.PURGE_PII, window.confirm_by + PURGE_AFTER, None),
    ]


def plan_for_unconfirmed_lapse(*, now: datetime) -> list[PlannedJob]:
    """Return the message job when an unconfirmed booking lapses (ADR 0056).

    The purge planned with the request to confirm stays.
    """
    return [PlannedJob(JobType.SEND_UNCONFIRMED_LAPSED, now, None, ChannelKind.EMAIL)]


def plan_for_refusal(*, now: datetime) -> list[PlannedJob]:
    """Return the jobs of a booking refused for its address's limit (ADR 0066 step 8).

    The page said "check your email" as for any booking; this email explains the refusal, and
    the personal data goes ``PURGE_AFTER`` after the attempt.
    """
    return [
        PlannedJob(JobType.SEND_REFUSAL, now, None, ChannelKind.EMAIL),
        PlannedJob(JobType.PURGE_PII, now + PURGE_AFTER, None),
    ]


def plan_for_suspension(
    *, now: datetime, purge_at: datetime, team_invite: bool = False
) -> list[PlannedJob]:
    """Return the jobs that replace all pending jobs of a booking put on hold (ADR 0024).

    Reminders and the planned contact-center task go, and a work item that already exists is ended;
    the meeting stays, so a reinstated booking keeps its link. An open trial call is deleted
    (ADR 0071): replacing the jobs would otherwise drop its pending clean-up. The purge is at
    ``Closure.purge_at``, which has a moment also while the closure is open-ended (ADR 0102);
    ``plan_purge`` replaces it when the end is known.
    """
    jobs = [
        PlannedJob(JobType.END_WXCC_TASK, now, None),
        PlannedJob(JobType.DELETE_TRIAL_CALL, now, None),
        PlannedJob(JobType.SEND_SUSPENSION, now, None, ChannelKind.EMAIL),
    ]
    return jobs + _team_cancel(now, team_invite) + plan_purge(purge_at)


def _team_cancel(now: datetime, team_invite: bool) -> list[PlannedJob]:
    """Return the withdrawal of the team's calendar invite, if the group sends one."""
    return (
        [PlannedJob(JobType.SEND_TEAM_CANCEL, now, None, ChannelKind.EMAIL)] if team_invite else []
    )


def plan_purge(purge_at: datetime) -> list[PlannedJob]:
    """Return a booking's purge at ``purge_at``: the end of a hold, or a shorter period."""
    return [PlannedJob(JobType.PURGE_PII, purge_at, None)]


def plan_closure_update(*, now: datetime) -> list[PlannedJob]:
    """Return the job that mails a suspended booking the closure's updated notice."""
    return [PlannedJob(JobType.SEND_CLOSURE_UPDATE, now, None, ChannelKind.EMAIL)]


def plan_for_change_request(*, now: datetime, start: datetime, sms: bool) -> list[PlannedJob]:
    """Return the message asking the participant to confirm a bot's change (ADR 0023 step 2).

    Pinned to the booking's ``start``; added next to the booking's jobs, which stay until the
    participant confirms. ``sms`` adds the SMS form where the participant agreed to it.
    """
    channels = [ChannelKind.EMAIL, ChannelKind.SMS] if sms else [ChannelKind.EMAIL]
    return [PlannedJob(JobType.SEND_CHANGE_REQUEST, now, start, c) for c in channels]
