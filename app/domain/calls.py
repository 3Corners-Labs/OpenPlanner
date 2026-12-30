"""Calls: what leaves OpenPlanner for video and the contact center, and what comes back.

What leaves OpenPlanner is built here, so the privacy rules live in one place (ADR 0017, 0018,
0010, 0032): a meeting request carries the group's name and times only; a contact-center task
carries the booking reference, first name, start label, group name, meeting link, kind and the
routing variables of ADR 0081 (CLAUDE.md). Everything the platforms report back becomes
a ``BookingEvent`` and updates one aggregated ``CallStatus`` per booking.

    booked ─► meeting_created ─► task_created ─► task_connected ─► host_joined
          │                          │                                 guest_joined …
          └► meeting_failed (reason) └► task_failed (reason)        ─► meeting_ended
    cancelled ─► task_marked_cancelled (v2) ─► task_end_requested (v1) ─► task_ended
                                            └► end_not_possible (reason)       (ADR 0021)

No names, email addresses or IP addresses of participants are stored: only counts, whether a
host joined, and times. Pure Python, no I/O; ``app.domain.integration`` records and shows them.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.domain.booking import Booking, BookingKind
from app.domain.contact_center import (
    ContactCenterRouting,
    ContactCenterTaskRef,
    TaskKind,
    task_kind_chosen,
    task_kind_in_force,
    uncarried,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.interaction import InteractionKind
from app.domain.scheduling import Group

BROWSER_LINK_PARAMS: tuple[tuple[str, str], ...] = (("launchApp", "true"),)
"""What Webex's own *join from this browser* button adds to the meeting link (ADR 0075).

With it Webex's join page skips the choice between its app and the browser and opens the web
app's prepare-to-join screen. A constant, not a setting: it is Webex's mechanism, and the group
check tells us when Webex stops carrying it through."""


def keeps_browser_params(location: str) -> bool:
    """Return whether a redirect ``location`` still carries ``BROWSER_LINK_PARAMS`` (ADR 0075).

    The group check and the trial booking (ADR 0139) both ask it of Webex's redirect.
    """
    return set(BROWSER_LINK_PARAMS) <= set(parse_qsl(urlsplit(location).query))


class EventKind(StrEnum):
    """Everything that can happen to a booking's call, in order of a normal call."""

    MEETING_CREATED = "meeting_created"
    MEETING_FAILED = "meeting_failed"
    """The meeting could not be created (detail: the code, e.g. ``rejected_400``)."""
    MEETING_DELETED = "meeting_deleted"
    JOIN_PAGE_OPENED = "join_page_opened"
    JOIN_CLICKED = "join_clicked"
    """The participant pressed the button on the join page (detail: the page they were sent to,
    ``browser`` or ``choice``, ADR 0075)."""
    TRIAL_CREATED = "trial_created"
    """The participant opened a trial call on Webex (ADR 0071)."""
    TRIAL_JOINED = "trial_joined"
    """The participant followed the link into the trial call (detail: the page they were sent to,
    ``browser`` or ``choice``, ADR 0075)."""
    TRIAL_ENTERED = "trial_entered"
    """Webex reports that someone joined the trial meeting (detail ``host`` when a host did,
    which nobody from the team should). A click that is never followed by this means the
    guest did not get in, for example because they wait in the lobby."""
    TRIAL_LEFT = "trial_left"
    """Webex reports that someone left the trial meeting."""
    TRIAL_FAILED = "trial_failed"
    """The trial meeting could not be created (detail: the code, e.g. ``rejected_400``)."""
    TRIAL_DELETED = "trial_deleted"
    TASK_CREATED = "task_created"
    TASK_FAILED = "task_failed"
    TASK_CONNECTED = "task_connected"
    TASK_ENDED = "task_ended"
    TASK_END_REQUESTED = "task_end_requested"
    END_NOT_POSSIBLE = "end_not_possible"
    """The contact center refused to end the task (detail: the code, e.g. ``rejected_403``)."""
    TASK_MARKED_CANCELLED = "task_marked_cancelled"
    FALLBACK_QUEUED = "fallback_queued"
    """The booking went to the own queue instead of the contact center (ADR 0082 point 11;
    detail: ``dispatch_failed`` or ``contact_center_down``)."""
    FALLBACK_ENDED = "fallback_ended"
    """The fallback ended before the booking was claimed: it goes to the contact center."""
    WAITING_LEFT = "waiting_left"
    """The participant stopped waiting for a direct call (detail: ``waiting`` or ``agent``)."""
    MEETING_STARTED = "meeting_started"
    HOST_JOINED = "host_joined"
    GUEST_JOINED = "guest_joined"
    PARTICIPANT_LEFT = "participant_left"
    MEETING_ENDED = "meeting_ended"
    INTEGRATION_ERROR = "integration_error"


class RedirectClient(StrEnum):
    """How a redirect to the video platform is shaped (ADR 0075).

    Only two shapes exist: ``embedded`` is not one of them, because our own page is never a
    redirect. ``app.domain.call_client.redirect_client`` turns a service's client into one.
    """

    BROWSER = "browser"
    """The platform's web app straight away (``BROWSER_LINK_PARAMS``)."""
    CHOICE = "choice"
    """The platform's own choice page: the link as it is."""


def join_link(link: str | None, client: RedirectClient) -> str | None:
    """Return the link to send the participant to for ``client``, or ``None`` when there is none.

    The stored link comes from Webex and is personal data, so it is never altered in storage;
    this builds the redirect target. A link that is not ``https`` is refused, so a poisoned
    value can never become a redirect. ``RedirectClient.BROWSER`` sets the parameters of
    ``BROWSER_LINK_PARAMS`` (replacing a value that says the opposite) and keeps every other
    part of the link; applying it twice gives the same link.
    """
    if not link or not link.startswith("https://"):
        return None
    if client is RedirectClient.CHOICE:
        return link
    parts = urlsplit(link)
    names = {name for name, _ in BROWSER_LINK_PARAMS}
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in names]
    query.extend(BROWSER_LINK_PARAMS)
    return urlunsplit(parts._replace(query=urlencode(query)))


TRIAL_MEETING_EVENTS: dict[EventKind, EventKind] = {
    EventKind.GUEST_JOINED: EventKind.TRIAL_ENTERED,
    EventKind.HOST_JOINED: EventKind.TRIAL_ENTERED,
    EventKind.PARTICIPANT_LEFT: EventKind.TRIAL_LEFT,
}
"""How an event of a trial meeting (ADR 0071) is recorded: as its own kinds, so the
appointment's call status (participants, host joined) never counts the trial. The meeting's
start and end are left out: our own jobs open and delete it."""


class JoinState(StrEnum):
    """Whether the participant's join page can send them to the meeting now."""

    TOO_EARLY = "too_early"
    OPEN = "open"
    CLOSED = "closed"
    NO_MEETING = "no_meeting"
    INACTIVE = "inactive"


JOIN_OPENS_BEFORE = timedelta(minutes=15)
JOIN_CLOSES_AFTER_MINUTES = 30
"""How long after its end a call still counts as running, in minutes: for the group's queue of
direct calls, for the meeting status, and as the longest an appointment's own links may stay open
(the ceiling of ``join_closes_after_minutes``). A direct call's links keep this whole window,
because its end is nominal (the agent may accept late)."""
JOIN_CLOSES_AFTER = timedelta(minutes=JOIN_CLOSES_AFTER_MINUTES)


def join_state(booking: Booking, now: datetime, *, closes_after_minutes: int) -> JoinState:
    """Return whether ``booking``'s meeting can be joined at ``now``.

    The page opens 15 minutes before the start. An appointment's links close
    ``closes_after_minutes`` after its end (the organisation's ``join_closes_after_minutes``,
    bounded by ``JOIN_CLOSES_AFTER_MINUTES``); a direct call's links close ``JOIN_CLOSES_AFTER``
    after its end, whatever the setting. The caller passes a value the settings bounds already
    hold to 0 to ``JOIN_CLOSES_AFTER_MINUTES`` (pydantic for the environment, ``usable`` for the
    portal); this function does not clamp it again.
    """
    if not booking.is_active:
        return JoinState.INACTIVE
    if booking.meeting is None or booking.meeting.link is None:
        return JoinState.NO_MEETING
    if now < booking.start - JOIN_OPENS_BEFORE:
        return JoinState.TOO_EARLY
    direct = booking.kind is BookingKind.DIRECT
    after = JOIN_CLOSES_AFTER if direct else timedelta(minutes=closes_after_minutes)
    if now > booking.end + after:
        return JoinState.CLOSED
    return JoinState.OPEN


class CallState(StrEnum):
    """State of the video meeting."""

    NONE = "none"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    ENDED = "ended"
    FAILED = "failed"


class TaskState(StrEnum):
    """State of the contact-center task."""

    NONE = "none"
    QUEUED = "queued"
    CONNECTED = "connected"
    ENDED = "ended"
    FAILED = "failed"
    CANCELLED = "cancelled"
    """Marked cancelled by a task message; ended once the platform reports it (ADR 0021)."""


@dataclass(frozen=True)
class TaskSnapshot:
    """What the contact center says about a work item when asked (ADR 0082 point 1).

    Attributes:
        state: The task's state as OpenPlanner knows it; ``NONE`` when the platform does not
            know the task (or no longer does).
        status: The platform's own status word, lower case, for a finding or event; empty
            when unknown. Never the task's attributes or data.
        changed_at: When the platform last changed the task, if it says.
    """

    state: TaskState
    status: str = ""
    changed_at: datetime | None = None


@dataclass(frozen=True)
class BookingEvent:
    """One entry of a booking's timeline; ``detail`` is a reason code, never personal data.

    ``message`` is the provider's own reason for a failure (ADR 0065): masked, capped, and
    only from requests without participant data; empty for every other event. ``version`` is the
    ``APP_VERSION`` of the process that wrote the event (ADR 0068); empty in development and
    for events written before it was recorded.
    """

    booking_id: int
    at: datetime
    kind: EventKind
    detail: str = ""
    message: str = ""
    version: str = ""


@dataclass(frozen=True)
class CallStatus:
    """The aggregated state of a booking's meeting and work item (ADR 0010)."""

    booking_id: int
    call: CallState = CallState.NONE
    task: TaskState = TaskState.NONE
    participants: int = 0
    host_joined: bool = False
    host_joined_at: datetime | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    task_created_at: datetime | None = None
    connected_at: datetime | None = None
    updated_at: datetime | None = None
    fallback: bool = False
    """The booking is in the own queue as a fallback (ADR 0082 point 11)."""
    lobby_since: datetime | None = None
    """When the participant joined and started waiting for an agent (ADR 0043 point 6); cleared
    when everyone left or the meeting ended, so a rejoin waits from the rejoin."""
    not_picked_up_at: datetime | None = None
    """When the worker reported the booking as not picked up (ADR 0043 point 8); once only."""
    peak_participants: int = 0
    """The most people seen in the meeting at once; kept when the meeting ends (metric U11)."""
    guest_joined_at: datetime | None = None
    """When the first guest (not the host) was seen in the meeting (metric Q4)."""


def new_status(booking_id: int) -> CallStatus:
    """Return the status of a booking nothing has happened to yet."""
    return CallStatus(booking_id)


def apply_event(status: CallStatus, kind: EventKind, at: datetime) -> CallStatus:
    """Return ``status`` after ``kind`` happened at ``at``; unrelated events change nothing."""
    changes: dict[str, object] = {"updated_at": at}
    if kind is EventKind.MEETING_CREATED:
        changes["call"] = CallState.SCHEDULED
    elif kind is EventKind.MEETING_FAILED:
        changes["call"] = CallState.FAILED
    elif kind is EventKind.MEETING_STARTED:
        changes |= {"call": CallState.IN_PROGRESS, "started_at": status.started_at or at}
    elif kind in (EventKind.HOST_JOINED, EventKind.GUEST_JOINED):
        changes["participants"] = status.participants + 1
        if not (kind is EventKind.HOST_JOINED and status.host_joined):  # a repeat is no new person
            changes["peak_participants"] = max(status.peak_participants, status.participants + 1)
        if kind is EventKind.HOST_JOINED:
            changes |= {"host_joined": True, "host_joined_at": status.host_joined_at or at}
        else:
            changes["guest_joined_at"] = status.guest_joined_at or at
            if not status.host_joined:
                changes["lobby_since"] = status.lobby_since or at
    elif kind is EventKind.PARTICIPANT_LEFT:
        changes["participants"] = max(0, status.participants - 1)
        if changes["participants"] == 0:
            changes["lobby_since"] = None
    elif kind is EventKind.MEETING_ENDED:
        changes |= {"call": CallState.ENDED, "ended_at": at, "participants": 0}
        changes["lobby_since"] = None
    elif kind is EventKind.TASK_CREATED:
        changes |= {"task": TaskState.QUEUED, "task_created_at": at}
    elif kind is EventKind.TASK_CONNECTED:
        changes |= {"task": TaskState.CONNECTED, "connected_at": status.connected_at or at}
    elif kind is EventKind.TASK_ENDED:
        changes["task"] = TaskState.ENDED
    elif kind is EventKind.TASK_FAILED:
        changes["task"] = TaskState.FAILED
    elif kind is EventKind.TASK_MARKED_CANCELLED:
        changes["task"] = TaskState.CANCELLED
    elif kind is EventKind.FALLBACK_QUEUED:
        changes["fallback"] = True
    elif kind is EventKind.FALLBACK_ENDED:
        changes["fallback"] = False
    return replace(status, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class MeetingStatus:
    """What the video provider reports about a meeting right now (ADR 0010 point 1).

    Aggregates only: the provider's participant list is reduced to a count and to whether the
    host (an agent) is in it before it leaves the adapter; names and addresses never get here.
    ``state`` is ``SCHEDULED``, ``IN_PROGRESS`` or ``ENDED``.
    """

    state: CallState
    participants: int = 0
    host_joined: bool = False
    started_at: datetime | None = None
    ended_at: datetime | None = None


def apply_polled(status: CallStatus, polled: MeetingStatus, at: datetime) -> CallStatus:
    """Return ``status`` after the provider reported ``polled`` at ``at`` (polling fallback).

    What the provider says now wins over counts built from webhooks, which drift when an event
    is lost. A meeting that has ended stays ended, and a host who joined once stays joined.
    """
    ended = polled.state is CallState.ENDED
    participants = 0 if ended else polled.participants
    host_joined = status.host_joined or polled.host_joined
    lobby_since = None
    if participants > 0 and not host_joined:
        lobby_since = status.lobby_since or at
    guests = polled.participants - (1 if polled.host_joined else 0)
    return replace(
        status,
        call=CallState.ENDED if status.call is CallState.ENDED else polled.state,
        participants=participants,
        host_joined=host_joined,
        lobby_since=lobby_since if participants > 0 else None,
        host_joined_at=status.host_joined_at or (at if polled.host_joined else None),
        peak_participants=max(status.peak_participants, polled.participants),
        guest_joined_at=status.guest_joined_at or (at if guests > 0 else None),
        started_at=status.started_at or polled.started_at,
        ended_at=status.ended_at or polled.ended_at or (at if ended else None),
        updated_at=at,
    )


def polled_events(before: CallStatus, after: CallStatus) -> list[EventKind]:
    """Return the timeline events a poll adds: only what changed since ``before``.

    A webhook would have recorded these; the poll records each transition once, so a quiet
    provider does not fill the timeline every 30 seconds.
    """
    events = []
    if before.call is not CallState.IN_PROGRESS and after.call is CallState.IN_PROGRESS:
        events.append(EventKind.MEETING_STARTED)
    if after.host_joined and not before.host_joined:
        events.append(EventKind.HOST_JOINED)
    if after.call is CallState.ENDED and before.call is not CallState.ENDED:
        events.append(EventKind.MEETING_ENDED)
    return events


def not_picked_up(status: CallStatus, start: datetime, now: datetime, limit: timedelta) -> bool:
    """Return whether a dispatched call is still without a host ``limit`` after its start."""
    return (
        status.task in (TaskState.QUEUED, TaskState.CONNECTED)
        and not status.host_joined
        and now - start > limit
    )


TRIAL_HOST_DETAIL = "host"
"""The detail of ``trial_entered`` when the one who joined is a host or cohost."""

TRIAL_ENTRY_SLACK = timedelta(seconds=60)
"""How long before the recorded click an entry still answers it. Webex's event and our own
redirect are written by different processes, so the entry can carry an earlier time than the
click. Fixed on purpose (ADR 0076 step 2): it covers clock and delivery skew, not a policy."""


def trial_unanswered_click(
    events: Sequence[BookingEvent], now: datetime, limit: timedelta
) -> datetime | None:
    """Return when the trial link was followed, if nobody entered ``limit`` after it.

    The signal of ADR 0076 step 2: the participant pressed the link of the trial call
    (``trial_joined``, the latest click decides) and Webex has not reported them in the meeting
    ``limit`` later, the first hint of a guest in the lobby or on an app question. A host in the
    trial call (``trial_entered`` with detail ``host``) is not the participant and answers
    nothing. Once the trial meeting is deleted after the click (``trial_deleted``) the signal
    is over: nobody can be waiting in it, and the timeline keeps the facts. Derived from the
    timeline at render, never stored.

    Returns:
        The time of the latest click while the signal holds, else ``None``.
    """
    clicks = [e.at for e in events if e.kind is EventKind.TRIAL_JOINED]
    if not clicks or now - max(clicks) < limit:
        return None
    click = max(clicks)
    earlier = [at for at in clicks if at < click]
    since = click - TRIAL_ENTRY_SLACK

    def answers(event: BookingEvent) -> bool:
        if event.kind is EventKind.TRIAL_DELETED:
            return event.at >= click
        if event.kind is not EventKind.TRIAL_ENTERED or event.detail == TRIAL_HOST_DETAIL:
            return False
        # An entry a moment before the click may still be the answer to it (clock skew), but
        # one that follows an earlier click belongs to that earlier visit.
        return event.at >= click or (
            event.at >= since and not any(at <= event.at for at in earlier)
        )

    return None if any(answers(e) for e in events) else click


@dataclass(frozen=True)
class BookingOverview:
    """A booking with its call status, for the admin agenda."""

    booking: Booking
    status: CallStatus


@dataclass(frozen=True)
class MeetingRequest:
    """What the video provider needs to schedule a booking's meeting (no participant data)."""

    title: str
    start: datetime
    end: datetime
    timezone: str
    host_email: str
    join_before_host: bool = False
    """A trial call (ADR 0071): the participant can enter alone, without the lobby."""
    site_url: str | None = None
    """The meeting site to schedule on; ``None`` leaves it to the host's preferred site."""
    for_one_guest: bool = False
    """A trial call on the organisation's trial account (ADR 0164): the meeting locks once it
    starts, so nobody can enter after the participant, and a site that does not keep the lock or
    the site asked for gets no meeting at all."""
    chat_enabled: bool = True
    """Whether the platform's own chat is on in the meeting. Off for a service that uses the call
    page (ADR 0123 point 8 and step 6b): the chat beside that page is our own, so staff must not
    write into a panel the participant cannot see. Every other meeting keeps the chat as ADR 0017
    has it."""
    closed_captions: bool = False
    """Ask the site to switch closed captions on (ADR 0123 point 17): only the group check's
    captions probe sets it, to read back whether the site keeps it. No booking asks for it."""


PROBE_KIND = "probe"
"""``kind`` of a group check's probe task (ADR 0082 point 2); the flow's Case branch on it ends
the probe before an agent sees it. Fixed on purpose: the flow and OpenPlanner agree."""


@dataclass(frozen=True)
class ContactCenterTask:
    """What a contact-center platform receives for a booking (ADR 0032 point 5, ADR 0081 §6).

    Only the fields CLAUDE.md allows: booking reference, first name, start label, group name,
    meeting link and kind, plus the group's routing. The adapter of ``routing.kind`` maps it
    to its own API.

    Attributes:
        routing: The group's routing at the platform; complete (every required attribute).
        routing_value: What the platform's flow routes on (the routing value or the slug).
        variables: The routing variables of ADR 0081: the mapped codes of the participant's
            subject and attributes, ``{name: value}``, never a label, a form answer or another
            field.
        skills: The contact-center codes of the skills the booking requires (ADR 0121 step 4b),
            sorted; empty when it requires none. Only codes from the organisation's catalogue.
        interaction: The interaction kind of the flow the booking was made under (ADR 0121 step
            6): what the agent does with the task. A value of a closed list, never personal
            data; an adapter that does not declare it in its capabilities refuses the task.
        task_kind: What the task is to the agent (ADR 0123 point 8), from the routing: the form
            (the work item) or the conversation. An adapter that does not declare the
            conversation in its capabilities refuses the task.
        first_message: For a conversation, the text that opens it, composed at the edge from
            the catalogue and filled with the fields above only (``message_texts``); empty for
            a form, which has no text.
    """

    reference: str
    first_name: str = field(repr=False)
    start_label: str
    group_name: str
    meeting_link: str = field(repr=False)
    kind: str
    routing: ContactCenterRouting
    routing_value: str
    variables: tuple[tuple[str, str], ...] = ()
    skills: tuple[str, ...] = ()
    interaction: InteractionKind = InteractionKind.VIDEO
    task_kind: TaskKind = TaskKind.FORM
    first_message: str = field(default="", repr=False)

    def ref(self, task_id: str) -> ContactCenterTaskRef:
        """Return the reference to the task the platform made of this, kind included.

        The one constructor of a reference to a created task: what is stored with the task is
        what it was created as, never what the routing says later.
        """
        return ContactCenterTaskRef(task_id, self.routing.kind, self.task_kind)


MESSAGE_ID_MAX_LENGTH = 64
"""Longest identifier of a conversation message; a fixed rule of the contact-center contract."""
MESSAGE_TEXT_MAX_LENGTH = 20_000
"""Longest text of one conversation message the platform accepts; fixed by the platform (ADR
0123 point 8), so a constant and not a setting. The chat's own, shorter limit is step 7b's."""
_MESSAGE_ID = re.compile(r"^[A-Za-z0-9_.:-]+$")


@dataclass(frozen=True)
class ParticipantMessage:
    """One message of the participant in a conversation task (ADR 0123 point 8).

    Its text is personal data by nature (free text), so it is never shown in a repr, a log
    line, an event or an error.

    Attributes:
        message_id: Identifier of this message, chosen by the caller and kept for a retry: the
            same identifier twice is one message at the platform.
        text: What the participant wrote.

    Raises:
        DomainError: ``invalid_configuration`` naming ``message_id`` or ``text`` (blank, too
            long or, for the identifier, outside ``A-Z a-z 0-9 _ . : -``).
    """

    message_id: str
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        """Refuse a malformed identifier or text."""
        if len(self.message_id) > MESSAGE_ID_MAX_LENGTH or not _MESSAGE_ID.fullmatch(
            self.message_id
        ):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "message_id")
        if not self.text.strip() or len(self.text) > MESSAGE_TEXT_MAX_LENGTH:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "text")


class OpeningTextError(ValueError):
    """The catalogue's first-message text of a conversation cannot be used (ADR 0123 step 7a).

    A mistake in the shipped catalogue (a placeholder outside the allow-list, a malformed text),
    found by a test; raised by the edge's function that composes the text and turned by the
    call service into the refusal ``integration_not_ready`` (``opening_message``).
    """


MESSAGING_NOT_CONFIGURED = "messaging_not_configured"
"""``IntegrationError`` code: the platform refused a conversation because its messaging feature
or channel is not set up for the organisation (a 403). Never a reason to send a form task."""
OWN_PAGE = "own_page"
"""The detail of the ``trial_joined`` event of a test call in the call page (ADR 0136): no meeting
was joined, so it makes no trial fact."""

CONVERSATION_OPEN = "conversation_open"
"""``IntegrationError`` code: the platform already holds an open conversation for this
appointment's participant identifier and refused a second one (ADR 0123 point 8)."""


def meeting_request(booking: Booking, group: Group, *, call_page: bool = False) -> MeetingRequest:
    """Return the meeting to schedule for ``booking`` in ``group``.

    ``call_page`` says that the booking's participant joins in the call page of our own
    (``app.domain.call_client.uses_call_page``, asked by the caller): the meeting is then created
    without the platform's own chat (ADR 0123 step 6b). Every other meeting is as before.

    Raises:
        DomainError: ``integration_not_ready`` (``video_host_email``) without a host.
    """
    if group.video_host_email is None:
        raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "video_host_email")
    return MeetingRequest(
        title=f"Videogesprek {group.name}",
        start=booking.start,
        end=booking.end,
        timezone=group.timezone,
        host_email=group.video_host_email,
        chat_enabled=not call_page,
    )


def contact_center_task(
    booking: Booking,
    group: Group,
    *,
    start_label: str,
    skills: tuple[str, ...] = (),
    interaction: InteractionKind = InteractionKind.VIDEO,
    uses_call_page: bool,
    flow_task_kind: TaskKind | None = None,
) -> ContactCenterTask:
    """Return the contact-center task to dispatch for ``booking``.

    ``start_label`` is the start time as the agent reads it (formatted at the edge), ``skills``
    the mapped codes of the skills it requires (``skills.mapped_skill_codes``), ``interaction``
    the interaction kind of the flow revision recorded on it (video for a booking without one),
    ``flow_task_kind`` that revision's own task kind (``None``: as the routing, ADR 0123 step 12).
    Only a video task needs a meeting; any other kind carries no meeting link (step 6b).

    Raises:
        DomainError: ``integration_not_ready`` naming what is missing (``contact_center``,
            ``meeting`` or ``contact``) or what the group's platform cannot carry
            (``interaction_kind``, ``skill_codes`` or ``task_kind``, ADR 0121 step 6, ADR 0123
            step 7a). The task is of the chosen kind in force (``task_kind_chosen``, then
            ``task_kind_in_force``: a
            conversation only while ``uses_call_page``: the one question "does this booking's
            service use the call page", ADR 0123 step 6b); a conversation still lacks its
            ``first_message``, which the caller composes.
    """
    routing = _complete_routing(group)
    task_kind = task_kind_in_force(
        task_kind_chosen(routing.task_kind, flow_task_kind), uses_call_page
    )
    gap = uncarried(routing.descriptor.capabilities, interaction, bool(skills), task_kind)
    if gap is not None:
        raise DomainError(ErrorCode.INTEGRATION_NOT_READY, gap)
    link = booking.meeting.link if booking.meeting else None
    if interaction is InteractionKind.VIDEO and link is None:
        raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "meeting")
    if booking.contact is None:
        raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "contact")
    return ContactCenterTask(
        reference=booking.reference,
        first_name=booking.contact.first_name,
        start_label=start_label,
        group_name=group.name,
        meeting_link=link if interaction is InteractionKind.VIDEO and link else "",
        kind=booking.kind.value,
        routing=routing,
        routing_value=group.routing_value,
        variables=tuple(sorted(group.routing.variables(booking.routing).items())),
        skills=skills,
        interaction=interaction,
        task_kind=task_kind,
    )


def probe_task(
    group: Group, *, reference: str, first_name: str, start_label: str, meeting_link: str
) -> ContactCenterTask:
    """Return the probe task of a group check (ADR 0082 point 2): no participant data at all.

    ``reference`` is no booking's, ``first_name`` a fixed stand-in and ``meeting_link`` the
    probe meeting's (already deleted) or a placeholder; the kind is ``probe``, which the flow
    ends before an agent sees it.

    Raises:
        DomainError: ``integration_not_ready`` (``contact_center``) without a complete routing.
    """
    return ContactCenterTask(
        reference=reference,
        first_name=first_name,
        start_label=start_label,
        group_name=group.name,
        meeting_link=meeting_link,
        kind=PROBE_KIND,
        routing=_complete_routing(group),
        routing_value=group.routing_value,
        interaction=InteractionKind.VIDEO,  # the probe checks the video path the group runs
    )


def _complete_routing(group: Group) -> ContactCenterRouting:
    """Return the group's routing if it is complete.

    Raises:
        DomainError: ``integration_not_ready`` (``contact_center``) otherwise.
    """
    routing = group.contact_center
    if routing is None or not routing.complete:
        raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "contact_center")
    return routing
