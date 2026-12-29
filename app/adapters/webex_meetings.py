"""``VideoProvider`` on the Webex Meetings API (ADR 0017).

Meetings are scheduled by the Service App on behalf of the group's licensed host. Every
signed-in user of the organisation becomes cohost on joining (the agent); guests wait in the
lobby. Webex sends no invitations: OpenPlanner mails the participant itself. The request carries
the group's name and times only (``app.domain.calls.meeting_request``). Start and end are
sent in the group's time zone: Webex refuses a ``timezone`` whose offset differs from the one
in the times (ADR 0065), so UTC times next to ``Europe/Amsterdam`` would never schedule.

Two more rules of the Meetings API, found with a direct call (ADR 0072): a time with
microseconds is refused ("format is wrong"), and so is a start more than about a minute in the
past ("before current time"), while a start a few seconds ago is accepted. The body therefore
carries whole seconds, and a start that has passed (a direct call, or its retry by the worker)
becomes the moment of the request. The booking keeps its own start.
"""

from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any
from zoneinfo import ZoneInfo

from app.adapters.webex_auth import AuthorizedClient
from app.domain.booking import MeetingRef
from app.domain.calls import CallState, MeetingRequest, MeetingStatus
from app.domain.guest_access import GuestAccess
from app.domain.ports import Clock, IntegrationError
from app.domain.scheduling_refusal import (
    HOST_ANSWERED,
    HostAccount,
    RefusalCause,
    reads_account,
    reads_host,
    refusal_cause,
)

MEETING_OPTIONS: dict[str, Any] = {
    "allowAnyUserToBeCoHost": True,
    "enabledJoinBeforeHost": False,
    "unlockedMeetingJoinSecurity": "allowJoinWithLobby",
    "sendEmail": False,
    "meetingOptions": {"enabledChat": True, "enabledVideo": True, "enabledFileTransfer": False},
    "attendeePrivileges": {"enabledChatHost": True, "enabledChatOtherParticipants": True},
}
"""Defaults for every meeting (ADR 0017: cohost for staff, lobby for guests, chat on)."""

NO_CHAT_OPTIONS: dict[str, Any] = {
    "meetingOptions": {"enabledChat": False},
    "attendeePrivileges": {"enabledChatHost": False, "enabledChatOtherParticipants": False},
}
"""What a meeting for the call page changes (ADR 0123 point 8, step 6b): the platform's own chat
is off for everyone, because the participant's page cannot reach it (the chat beside the call
page is our own, step 7) and staff must not write into a panel nobody answers. Everything else of
``MEETING_OPTIONS`` stays: lobby, cohost, video, file transfer."""

CAPTIONS_OPTION = "enabledClosedCaptions"
"""The key of ``meetingOptions`` that asks the site for closed captions and that its answer
carries back (the group check's captions probe, ADR 0123 point 17). It is the site's closed-captions
option (ADR 0045: captions entered by a captioner), not the live captions that the call page shows
from the host's meeting (open decision O8): the finding reports the option, never that live
captions work in the page. Taken from the Meetings API's meeting object; a recorded real answer
comes with the first real meeting (step 8)."""

TRIAL_OPTIONS: dict[str, Any] = {
    "enabledJoinBeforeHost": True,
    "enableConnectAudioBeforeHost": True,
    "unlockedMeetingJoinSecurity": "allowJoin",
}
"""What a trial call (ADR 0071) changes: the participant enters alone, without waiting in the lobby.

Everything else, the site, the host, the chat and file settings, is the booking's own, so the
participant tries the call they will have."""

LOCK_OPTIONS: dict[str, Any] = {"enableAutomaticLock": True, "automaticLockMinutes": 0}
"""What a trial call on the trial account adds (ADR 0164): the meeting locks as it starts, which
is when the participant enters. Who follows the link after that waits in a lobby without a host
(or is refused, as the site has it), so two participants never meet."""

NOT_ISOLATED = "trial_not_isolated"
"""The site did not keep the lock or the site asked for: the trial call is not given out."""


@dataclass(frozen=True)
class ProbeMeeting:
    """A meeting the group check scheduled, with what the site stored of the trial options.

    Attributes:
        ref: The meeting's id and link, as a booking's meeting has them.
        stored: Webex's value for every key of ``TRIAL_OPTIONS`` its answer carried. A key the
            answer leaves out is absent here: no answer is not a refusal.
        captions: What the answer says about closed captions (``enabledClosedCaptions`` of its
            ``meetingOptions``): ``True`` or ``False``, ``None`` when the answer leaves it out
            (the site does not say, which is not the same as no).
        unguarded: What the answer says differently from the lock and the meeting site that a
            trial call on the trial account asked for (ADR 0164); empty when all was kept, when
            nothing was asked, and for a key the answer leaves out.
        unconfirmed: The names of those options the answer leaves out: the site does not say.
    """

    ref: MeetingRef
    stored: dict[str, Any]
    captions: bool | None = None
    unconfirmed: tuple[str, ...] = ()
    unguarded: dict[str, Any] = field(default_factory=dict)

    @property
    def ignored(self) -> dict[str, Any]:
        """The trial options the site stored differently from what was asked (ADR 0075)."""
        return {k: v for k, v in self.stored.items() if v != TRIAL_OPTIONS[k]}


MEETING_STATES: dict[str, CallState] = {
    "inProgress": CallState.IN_PROGRESS,
    "ended": CallState.ENDED,
    "missed": CallState.ENDED,
    "expired": CallState.ENDED,
}
"""Webex meeting ``state`` to ours; every other state (``scheduled``, ``ready``, ``lobby``,
``active``) is a meeting that has not started."""

SHORTEST_MEETING = timedelta(minutes=10)
"""The shortest meeting Webex schedules: it refuses a shorter one ("Duration between 'start' and
'end' is less than 10 minutes", seen on 2026-12-22). A platform limit, not a setting. Only the
meeting's planned end moves; the appointment keeps its own length, and a call ends when its
people leave, not at the meeting's end."""

PARTICIPANT_LIMIT = "100"
"""Page size of the participant list; a group call has a handful of participants."""


HOST_ROLE = "host"
"""The account type of a user who may host on a meeting site (the other is ``attendee``)."""


@dataclass(frozen=True)
class SchedulingRefusal:
    """Why Webex refuses meetings for a host, as far as the reads after the refusal can tell.

    Attributes:
        cause: The cause ``app.domain.scheduling_refusal`` made of the answers.
        sites: The meeting sites the host is a host on, when the cause is the site.
    """

    cause: RefusalCause
    sites: tuple[str, ...] = ()


def _host_sites(person: dict[str, Any]) -> tuple[str, ...]:
    """Return the meeting sites a person of the People API is a host on.

    The People reference shows ``siteUrls`` as ``site#role`` and as ``{siteUrl, accountType}``,
    and no answer has been recorded yet (``docs/webhooks.md``): both are read until one has,
    and anything else is left out.
    """
    listed = person.get("siteUrls")
    found = []
    for entry in listed if isinstance(listed, list) else []:
        site: object = None
        role: object = None
        if isinstance(entry, str):
            site, _, role = entry.partition("#")
        elif isinstance(entry, dict):
            site, role = entry.get("siteUrl"), entry.get("accountType")
        if role == HOST_ROLE and isinstance(site, str) and site:
            found.append(site)
    return tuple(found)


def guest_token_request(subject: str, display_name: str) -> dict[str, str]:
    """Return the ``POST /guests/token`` body: the one place that builds it (ADR 0123).

    Used by the adapter and by the service-app check's probe, so both send the same shape.
    """
    return {"subject": subject, "displayName": display_name}


class WebexMeetings:
    """Creates, deletes and reports on meetings.

    Args:
        client: Authorised API client.
        base_url: Webex API base, e.g. ``https://webexapis.com/v1``.
        clock: Current time; a start that has passed is moved to it.
    """

    def __init__(self, client: AuthorizedClient, base_url: str, clock: Clock) -> None:
        """Store the collaborators."""
        self._client = client
        self._base = base_url.rstrip("/")
        self._clock = clock

    async def create_meeting(self, request: MeetingRequest) -> MeetingRef:
        """Schedule the meeting on behalf of its host and return its id and link.

        A trial call for one guest (ADR 0164) that the site did not keep to itself is deleted
        again and refused: a meeting a second participant could enter is never given out.

        Raises:
            IntegrationError: Webex refuses or cannot be reached; ``trial_not_isolated`` as above.
        """
        made = await self.probe_meeting(request)
        if made.unguarded:
            with suppress(IntegrationError):  # the refusal is the news; its link is never given out
                await self.delete_meeting(made.ref.id, request.host_email)
            raise IntegrationError(
                NOT_ISOLATED, retryable=False, reason=stored_text(made.unguarded)
            )
        return made.ref

    async def probe_meeting(self, request: MeetingRequest) -> ProbeMeeting:
        """Schedule the meeting like ``create_meeting`` and also return what the site stored.

        The group check uses it: Webex accepts the trial call's options on a site that does not
        honour them and answers with the values it kept (ADR 0075).
        """
        body = meeting_body(request, self._clock.now())
        response = await self._client.request(
            "POST", f"{self._base}/meetings", json=body, explain=True
        )
        data = response.json()
        if not isinstance(data.get("id"), str) or not isinstance(data.get("webLink"), str):
            raise IntegrationError("unexpected_response", retryable=False)
        stored = {key: data[key] for key in TRIAL_OPTIONS if key in data}
        options = data.get("meetingOptions")
        captions = options.get(CAPTIONS_OPTION) if isinstance(options, dict) else None
        return ProbeMeeting(
            MeetingRef(data["id"], data["webLink"]),
            stored,
            captions if isinstance(captions, bool) else None,
            tuple(key for key in _isolation_options(request) if key not in data),
            _unguarded(request, data),
        )

    async def delete_meeting(self, meeting_id: str, host_email: str) -> None:
        """Delete the meeting; one that no longer exists counts as deleted."""
        await self._client.request(
            "DELETE",
            f"{self._base}/meetings/{meeting_id}",
            params={"hostEmail": host_email, "sendEmail": "false"},
            ok=(200, 204, 404),
        )

    async def meeting_status(self, meeting_id: str, host_email: str) -> MeetingStatus:
        """Return the meeting's state and, once it started, who is in it, as aggregates (ADR 0010).

        Two reads on behalf of the group's host: the meeting (``state``) and, if it started,
        its participants. Names and addresses in the participant list are not looked at: the
        answer is a count, whether a host or cohost joined, and the first join and last leave.

        Raises:
            IntegrationError: If Webex refuses or cannot be reached.
        """
        params = {"hostEmail": host_email}
        meeting = await self._client.request(
            "GET", f"{self._base}/meetings/{meeting_id}", params=params, explain=True
        )
        state = MEETING_STATES.get(str(meeting.json().get("state")), CallState.SCHEDULED)
        if state is CallState.SCHEDULED:
            return MeetingStatus(state)
        participants = await self._client.request(
            "GET",
            f"{self._base}/meetingParticipants",
            params={"meetingId": meeting_id, "max": PARTICIPANT_LIMIT, **params},
            ok=(200, 404),
            explain=True,
        )
        items = participants.json().get("items", []) if participants.status_code == 200 else []
        return _aggregate(state, [i for i in items if isinstance(i, dict)])

    async def scheduling_refusal(self, host_email: str) -> SchedulingRefusal:
        """Work out why Webex refused a meeting for ``host_email``; asked only after a refusal.

        Webex's 403 is one sentence for a missing scope, a missing authorisation and a host it
        may not act for, and a token's scopes cannot be read. Up to three reads that change
        nothing tell the causes apart (``refusal_cause``, which also says which read follows
        which answer): meetings without a host, the host's meetings, and the host's account.
        The last needs the optional scope ``spark-admin:people_read``; without it the cause
        is the host or the write scope, without more. Only the account's meeting sites are
        read from the answer; nothing of it is logged or kept. No read raises: an answer that
        is not clear leaves the cause unknown.
        """
        app_read, _ = await self._read("meetings", {"max": "1"})
        host_read = account = None
        if reads_host(app_read):
            host_read, _ = await self._read("meetings", {"max": "1", "hostEmail": host_email})
        if reads_account(host_read):
            account = await self._account(host_email)
        cause = refusal_cause(app_read, host_read, account)
        sites = account.host_sites if account and cause is RefusalCause.HOST_SITE else ()
        return SchedulingRefusal(cause, sites)

    async def _read(self, resource: str, params: dict[str, str]) -> tuple[int | None, object]:
        """Send one read after a refusal; return its status and its body, if that is JSON.

        A token Webex refuses also after a refresh ends the client's request as
        ``unauthorized``: that is the 401 it got, and it is returned as such. Without a clear
        answer (busy, unreachable) the status is ``None``. A refusal is what the read asks
        about, so the statuses of ``HOST_ANSWERED`` are answers, not failures, and the read is
        sent uncounted: neither a healthy nor a failed request of the connection (ADR 0082
        point 7); the refused meeting itself already counted.
        """
        try:
            response = await self._client.request(
                "GET",
                f"{self._base}/{resource}",
                params=params,
                ok=tuple(sorted(HOST_ANSWERED)),
                counted=False,
            )
        except IntegrationError as error:
            return (HTTPStatus.UNAUTHORIZED if error.code == "unauthorized" else None), None
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None

    async def _account(self, host_email: str) -> HostAccount | None:
        """Return the account Webex lists for the address; ``None`` when it may not be read."""
        status, body = await self._read("people", {"email": host_email, "max": "1"})
        items = body.get("items") if isinstance(body, dict) else None
        if status != HTTPStatus.OK or not isinstance(items, list):
            return None
        people = [item for item in items if isinstance(item, dict)]
        return HostAccount(bool(people), _host_sites(people[0]) if people else ())

    async def guest_access(self, subject: str, display_name: str) -> GuestAccess:
        """Mint a guest token for ``subject``: the one place that calls ``POST /guests/token``.

        The service app needs the scopes ``guest-issuer:read`` and ``guest-issuer:write``; without
        them Webex answers 401 or 403, which arrives as ``unauthorized`` or ``rejected_403``. The
        request carries a name that may be a first name, so Webex's own reason is not asked for,
        logged or kept (ADR 0065 reasons are for requests without participant data), and neither
        the token, the subject nor the name is logged or put in an error.

        Raises:
            IntegrationError: If Webex refuses, answers without a token or cannot be reached.
        """
        response = await self._client.request(
            "POST",
            f"{self._base}/guests/token",
            json=guest_token_request(subject, display_name),
        )
        try:
            data = response.json()
        except ValueError:
            raise IntegrationError("unexpected_response", retryable=False) from None
        token = data.get("accessToken") if isinstance(data, dict) else None
        lifetime = data.get("expiresIn") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token or type(lifetime) is not int or lifetime <= 0:
            raise IntegrationError("unexpected_response", retryable=False)
        return GuestAccess(token, self._clock.now() + timedelta(seconds=lifetime))


def _isolation_options(request: MeetingRequest) -> dict[str, Any]:
    """Return what keeps a trial call on the trial account to itself (ADR 0164): lock and site.

    The one list: the request sends it and the answer is compared with it.
    """
    options: dict[str, Any] = dict(LOCK_OPTIONS) if request.for_one_guest else {}
    if request.site_url:
        options["siteUrl"] = request.site_url
    return options


def _unguarded(request: MeetingRequest, answer: dict[str, Any]) -> dict[str, Any]:
    """Return what ``answer`` stores differently from the lock and the site ``request`` asks."""

    def same(kept: object, asked: object) -> bool:
        if isinstance(kept, str) and isinstance(asked, str):  # a site: host names have no case
            return kept.lower() == asked.lower()
        return kept == asked

    asked = _isolation_options(request)
    return {k: answer[k] for k, v in asked.items() if k in answer and not same(answer[k], v)}


def stored_text(stored: dict[str, Any]) -> str:
    """Write options a site stored as ``name=value, ...``; the values as JSON writes them."""
    return ", ".join(
        f"{key}={str(value).lower() if isinstance(value, bool) else value}"
        for key, value in stored.items()
    )


def _aggregate(state: CallState, items: list[dict[str, Any]]) -> MeetingStatus:
    """Reduce Webex's participant list to counts and times; nothing else is read."""
    present = [i for i in items if i.get("state") == "joined"]
    joined = [i for i in items if i.get("state") in ("joined", "end")]
    host = any(i.get("host") is True or i.get("coHost") is True for i in joined)
    started = [t for t in (_time(i.get("joinedTime")) for i in joined) if t]
    left = [t for t in (_time(i.get("leftTime")) for i in items) if t]
    return MeetingStatus(
        state,
        participants=0 if state is CallState.ENDED else len(present),
        host_joined=host,
        started_at=min(started, default=None),
        ended_at=max(left, default=None) if state is CallState.ENDED else None,
    )


def _time(value: object) -> datetime | None:
    """Return a Webex timestamp (ISO 8601, ``Z``) as an aware datetime, or ``None``."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def meeting_body(request: MeetingRequest, now: datetime) -> dict[str, Any]:
    """Return the ``POST /meetings`` body: the request in its own time zone plus the defaults.

    Times are sent in whole seconds, and a start before ``now`` becomes ``now`` (a direct
    call's meeting runs from the moment it is created). The end is at least
    ``SHORTEST_MEETING`` after that start: a short slot, or a direct call whose meeting is made
    a moment after its booking, would otherwise be refused. Shared with the group check, whose
    probe meeting must be exactly what a booking sends.
    """
    zone = ZoneInfo(request.timezone)
    start = max(request.start, now).replace(microsecond=0)
    end = max(request.end.replace(microsecond=0), start + SHORTEST_MEETING)
    options = _merge(MEETING_OPTIONS, TRIAL_OPTIONS if request.join_before_host else {})
    options = _merge(options, _isolation_options(request))
    if not request.chat_enabled:
        options = _merge(options, NO_CHAT_OPTIONS)
    if request.closed_captions:
        options = _merge(options, {"meetingOptions": {CAPTIONS_OPTION: True}})
    return {
        "title": request.title,
        "start": start.astimezone(zone).isoformat(),
        "end": end.astimezone(zone).isoformat(),
        "timezone": request.timezone,
        "hostEmail": request.host_email,
        **options,
    }


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Return ``base`` with ``over`` laid over it; a nested object (``meetingOptions``) merges."""
    merged = dict(base)
    for key, value in over.items():
        inner = merged.get(key)
        if isinstance(inner, dict) and isinstance(value, dict):
            merged[key] = {**inner, **value}
        else:
            merged[key] = value
    return merged
