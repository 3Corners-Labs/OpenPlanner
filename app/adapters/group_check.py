"""``IntegrationChecker`` on Webex and WxCC: the "Koppeling controleren" button.

For one group it walks the chain a call depends on and turns every link into a ``Finding``:

    webex     a probe meeting is scheduled for the host exactly as a booking would schedule
              one (same adapter, same body: licence, scope, host, time zone and options in one
              go) and deleted at once (ADR 0065); a refusal carries Webex's reason, and after a
              401 or 403, which Webex words the same for every cause, up to three reads tell
              whether the Service App, its write scope or the host is refused. For a group
              that opens the web app (ADR 0075) the probe's link is visited once, anonymously,
              before it is deleted: Webex must carry ``launchApp=true`` through its redirect.
              Then a second probe with the trial call's options (entry before the host, ADR
              0071): a warning when the site refuses it, and one when it accepts the request
              but stores other values, since the participant would then wait in the lobby for nobody
    guest     only for a group that uses the call page of its own (``join_client = embedded``
              while ``embedded_call_enabled`` is on, ADR 0123 point 17): the one fixed guest of
              the checks is minted, which proves the Service App's guest scopes. A group that
              does not use the page, and every group while the switch is off, creates no guest.
              Such a group's probe meetings are made without the platform's own chat, as its
              bookings' meetings are (step 6b)
    captions  for the same groups only (ADR 0123 point 17): one more probe meeting asks the site
              for closed captions and reads back whether it keeps them: a warning when it does
              not, when it does not say, or when it refuses the request, since the participant's
              page then has no captions to show. Nothing of a participant is sent
    wxcc      region ─► channel ─► asset ─► schema ─► entry point ─► flow ─► queue ─► Screen Pop
              (``wxcc_config``, the same rules as ``wxcc-config-check``); then a probe work
              item (ADR 0082): created on the group's channel and business address with kind
              ``probe``, exactly as a booking's would be, and watched on the webhook until
              its ``task:new`` and ``task:ended`` arrive (``ProbeRegistry``), which proves the
              token, the scopes, the asset, the flow, the subscription and the webhook path
              in one go. The flow's ``probe`` branch ends it; without that branch OpenPlanner
              ends it itself (End Task) and warns. A service whose task is a conversation
              (ADR 0123 point 17, step 7d) gets the chain of ``wxcc_conversation_check``
              instead, with the same head: feature (not readable: a warning that points to
              Control Hub), channel, asset, entry point, the asset's
              message address, a flow that queues before any message, the queue's team and its
              staff's capacity and sessions. No probe task is sent for it: nothing a staff
              member sees is made
    webhooks  WEBHOOK_BASE_URL is https; this host's Webex webhooks and the WxCC subscription
              exist and are current (``registrations``); a signed test event is delivered and a
              wrongly signed one refused (``webhook_selftest``). For a conversation also: the
              subscription holds the message events, and the organisation's message address
              takes a test message signed with its secret

Each part goes through the connection the group's bookings use (ADR 0131 point 13): the
probe meetings, the guest and the captions through the organisation's own Webex connection once
it is complete, else the installation's Service App; the WxCC chain and the probe work item
through the organisation's own contact-center connection, else the installation's
(``CheckSides``). The webhooks part follows the same sides: the installation's addresses for
what goes through the installation, the organisation's own addresses, platforms and secrets
for what goes through its own connections (``WebhookSides``), each checked the same way.

Besides the probe meetings and the probe work item nothing is created or deleted at the
platforms, and the self-test events belong to no booking. A platform that refuses or cannot
be reached becomes a finding; the checker never raises for it. Findings carry names, ids,
status codes and Webex's masked reason only: no secrets, tokens or participant data.
"""

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.adapters.diagnostics import CheckResult
from app.adapters.registrations import Listing
from app.adapters.webex_auth import AuthorizedClient, WebexTokens
from app.adapters.webex_meetings import WebexMeetings, stored_text
from app.adapters.webhook_checks import (
    WebhookSide,
    WebhookTargets,
    installation_side,
    list_side,
    send_test_events,
)
from app.adapters.webhooks import WXCC_MESSAGES
from app.adapters.wxcc import channel_and_address
from app.adapters.wxcc_config import GroupRouting, check_group, fetch_config, region_check
from app.adapters.wxcc_conversation_check import SESSION_DEFAULT_DAYS, conversation_lines
from app.domain.call_client import UsesCallPage, chosen_client, never_call_page
from app.domain.calls import (
    EventKind,
    MeetingRequest,
    RedirectClient,
    join_link,
    keeps_browser_params,
    probe_task,
)
from app.domain.checks import CheckArea, CheckStatus, Finding
from app.domain.contact_center import TaskKind, task_kind_in_force
from app.domain.guest_access import CHECK_SUBJECT, NEUTRAL_TERM
from app.domain.ports import (
    Clock,
    ContactCenterDispatcher,
    IntegrationError,
    ProbeRegistry,
    RequestLog,
    RequestRecord,
)
from app.domain.scheduling import Group, JoinClient
from app.domain.scheduling_refusal import RefusalCause
from app.domain.trial_account import TrialAccountOf, no_trial_account
from app.domain.trial_call import as_trial
from app.domain.webex_connection import meeting_hosts

PROBE_TITLE = "OpenPlanner controle"
"""Title of the probe meeting; the host may see it for a second in the Webex calendar."""
PROBE_AHEAD = timedelta(days=1)
"""The probe is scheduled this far ahead, at the same clock time, so it is never 'now'."""
PROBE_LENGTH = timedelta(minutes=30)
"""Length of the probe meeting: the usual slot."""
PROBE_FIRST_NAME = "Probe"
"""The first name on the probe work item: no participant, so no personal data (ADR 0082)."""
PROBE_LINK = "https://openplanner.invalid/probe"
"""Meeting link of the probe work item when no probe meeting could be scheduled."""
PROBE_POLL = 1.0
"""Seconds between looks at the probe registry while waiting for the webhook: the wait's
resolution, not a tunable; the wait itself is ``integration_probe_timeout_seconds``."""
PROBE_TIMEOUT = timedelta(seconds=60)
"""Default wait for the probe's events (``integration_probe_timeout_seconds``)."""

Sleep = Callable[[float], Awaitable[None]]


def refusal_finding(cause: RefusalCause) -> str:
    """Return the finding for a cause of a refused probe meeting (``scheduling_refusal``).

    ``webex.refused.<cause>``; a cause that stayed unknown keeps the general
    ``webex.host_refused``. ``app.web.check_labels`` has a text for each, which a test checks.
    """
    return "webex.host_refused" if cause is RefusalCause.UNKNOWN else f"webex.refused.{cause}"


@dataclass(frozen=True)
class WxccSide:
    """Where a group's tasks go: the tokens, the WxCC API base and the dispatcher."""

    tokens: WebexTokens
    wxcc_base_url: str
    dispatcher: ContactCenterDispatcher | None


class CheckSides(Protocol):
    """An organisation's own sides for the group check (ADR 0131 point 13)."""

    async def video(self, organisation_id: int) -> WebexMeetings | None:
        """Return the organisation's own meetings; ``None`` without a complete connection."""
        ...

    async def wxcc_side(self, organisation_id: int) -> WxccSide | None:
        """Return the organisation's own contact-center side; ``None`` without one."""
        ...


class WebhookSides(Protocol):
    """An organisation's own webhook addresses for the group check (ADR 0131 point 13)."""

    async def side(self, organisation_id: int, organisation: str) -> WebhookSide | None:
        """Return its own targets and clients; ``None`` without a connection of its own."""
        ...


@dataclass(frozen=True)
class _Sides:
    """The two sides one check of one group goes through."""

    meetings: WebexMeetings | None
    wxcc: WxccSide | None
    own_meetings: bool
    """Whether the meetings side is the organisation's own Webex connection."""
    own_wxcc: bool
    """Whether the contact-center side is the organisation's own connection."""


def _status(result: CheckResult) -> CheckStatus:
    """Map a check line to a status: a failed optional check is a warning."""
    if result.ok:
        return CheckStatus.OK
    return CheckStatus.FAIL if result.required else CheckStatus.WARN


def _browser_finding(code: str, params: tuple[tuple[str, str], ...] = ()) -> Finding:
    """Return the finding for the browser link: a warning unless it works."""
    status = CheckStatus.OK if code.endswith("_ok") else CheckStatus.WARN
    return Finding(CheckArea.WEBEX, code, status, params)


_Walk = Callable[[str, str, str, str, GroupRouting], Awaitable[list[CheckResult]]]
"""Walks one kind of task's chain: ``walk(token, wxcc_base_url, host, org, routing)``."""


def _finding(area: CheckArea, result: CheckResult) -> Finding:
    """Turn a coded check line into a finding of ``area``."""
    return Finding(area, f"{area.value}.{result.code}", _status(result), result.params)


class PlatformChecker:
    """Checks a group against Webex and WxCC through the connections its bookings use.

    Args:
        http: Shared HTTP client.
        tokens: The installation's Service App tokens; ``None`` without its Service App.
        config: Platform addresses, webhook base and secrets.
        clock: Current time, for the signed test events.
        request_log: Where the probe meeting's requests are reported (ADR 0068).
        dispatcher: Creates and ends the probe work item (ADR 0082); ``None`` without WxCC.
        probes: Where the probe's webhook events arrive; ``None`` skips the probe work item.
        probe_timeout: How long to wait for the probe's events
            (``integration_probe_timeout_seconds``).
        uses_page: Whether a group's participant gets the call page now
            (``app.domain.call_client.call_page_rule``, ADR 0123 point 17); without it, never.
        sleep: Waits between looks at the registry (tests pass one that does not wait).
        organisations: Each organisation's own sides (ADR 0131 point 13); ``None`` checks every
            group through the installation's.
        webhooks: Each organisation's own webhook addresses (ADR 0131 point 13); ``None``: a
            group on its organisation's own connection is told they were not checked.
        session_days: How many days of staff sessions the chain of a conversation looks at
            (``contact_center_check_session_days``, ADR 0123 step 7d).
        trial_account_of: Each organisation's account for trial calls (ADR 0164).
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        tokens: WebexTokens | None,
        config: WebhookTargets,
        clock: Clock,
        request_log: RequestLog | None = None,
        *,
        dispatcher: ContactCenterDispatcher | None = None,
        probes: ProbeRegistry | None = None,
        probe_timeout: Callable[[], timedelta] = lambda: PROBE_TIMEOUT,
        sleep: Sleep = asyncio.sleep,
        uses_page: UsesCallPage | None = None,
        organisations: CheckSides | None = None,
        provider_http: httpx.AsyncClient,
        webhooks: WebhookSides | None = None,
        session_days: Callable[[], int] = lambda: SESSION_DEFAULT_DAYS,
        trial_account_of: TrialAccountOf = no_trial_account,
    ) -> None:
        """Store the collaborators.

        ``provider_http`` is the client of the platform APIs, whose host an organisation may type
        in the portal (the outbound guard, ADR 0124 point 12); ``http`` stays the client of the
        installation's own webhook address (the delivery test).
        """
        self._session_days = session_days
        self._trial_account_of = trial_account_of
        self._http = http
        self._provider_http = provider_http
        self._tokens = tokens
        self._client = (
            AuthorizedClient(self._provider_http, tokens, request_log) if tokens else None
        )
        self._organisations = organisations
        self._webhooks = webhooks
        self._config = config
        self._clock = clock
        self._request_log = request_log
        self._dispatcher = dispatcher
        self._probes = probes
        self._probe_timeout = probe_timeout
        self._sleep = sleep
        self._uses_page = uses_page or never_call_page

    async def check_group(
        self, group: Group, peers: Sequence[Group], *, organisation: str
    ) -> list[Finding] | None:
        """Return the findings for ``group``, in the order of the chain; ``None`` unreached.

        ``organisation`` is the slug of the group's organisation, which its own webhook
        addresses are built from.
        """
        sides = await self._sides(group.organisation_id)
        if sides.meetings is None and sides.wxcc is None:
            return None
        webex, link = await self._webex(group, sides.meetings)
        conversation = self._task_kind(group) is TaskKind.CONVERSATION
        if conversation:
            wxcc = await self._conversation(group, sides.wxcc, organisation, own=sides.own_wxcc)
        else:
            wxcc = await self._wxcc(group, peers, link, sides.wxcc, own=sides.own_wxcc)
        return [
            *webex,
            *await self._guest(group, sides.meetings),
            *await self._captions(group, link, sides.meetings),
            *wxcc,
            *await self._webhook_findings(group, sides, organisation, conversation=conversation),
        ]

    async def _sides(self, organisation_id: int) -> _Sides:
        """Return the sides the organisation's bookings use: its own, else the installation's."""
        meetings = wxcc = None
        if self._organisations is not None:
            meetings = await self._organisations.video(organisation_id)
            wxcc = await self._organisations.wxcc_side(organisation_id)
        own_meetings, own_wxcc = meetings is not None, wxcc is not None
        if meetings is None and self._client is not None:
            meetings = WebexMeetings(self._client, self._config.webex_base_url, self._clock)
        if wxcc is None and self._tokens is not None and self._config.wxcc_base_url:
            wxcc = WxccSide(self._tokens, self._config.wxcc_base_url, self._dispatcher)
        return _Sides(meetings, wxcc, own_meetings, own_wxcc)

    async def _webex(
        self, group: Group, meetings: WebexMeetings | None
    ) -> tuple[list[Finding], str | None]:
        """Schedule a probe meeting for the group's host as a booking would, then delete it.

        Returns the findings and the probe meeting's link, which the probe work item carries.
        """
        if meetings is None:
            return [Finding(CheckArea.WEBEX, "webex.no_connection", CheckStatus.SKIPPED)], None
        host = group.video_host_email
        if not host:
            return [Finding(CheckArea.WEBEX, "webex.no_host", CheckStatus.WARN)], None
        start = self._clock.now().replace(second=0, microsecond=0) + PROBE_AHEAD
        request = MeetingRequest(
            PROBE_TITLE,
            start,
            start + PROBE_LENGTH,
            group.timezone,
            host,
            chat_enabled=not self._uses_page(group),
        )
        try:
            probe = await meetings.create_meeting(request)
        except IntegrationError as error:
            return [await self._refused_probe(meetings, host, error)], None
        findings = [Finding(CheckArea.WEBEX, "webex.host_ok", CheckStatus.OK, (("host", host),))]
        findings += await self._browser_link(group, probe.link)
        findings += await self._delete_probe(meetings, probe.id, host, "webex.probe_left")
        if group.trial_call_enabled:
            findings += await self._trial_probe(meetings, group, host, start)
        return findings, probe.link

    async def _refused_probe(
        self, meetings: WebexMeetings, host: str, error: IntegrationError
    ) -> Finding:
        """Return the finding for a probe meeting that was not scheduled.

        Webex's 401 and 403 say the same for a missing scope, a missing authorisation and a host
        it may not act for, so after one of them the adapter's reads work out which it is
        (``scheduling_refusal``) and the finding names that cause. A cause that stays unknown
        keeps the general finding.
        """
        params: tuple[tuple[str, str], ...] = (
            ("host", host),
            ("error", error.code),
            ("reason", error.reason or "-"),
        )
        if error.code == "rejected_404":
            code = "webex.host_unknown"
        elif error.code in ("rejected_403", "unauthorized"):
            refusal = await meetings.scheduling_refusal(host)
            code = refusal_finding(refusal.cause)
            if refusal.sites:
                params += (("sites", ", ".join(refusal.sites)),)
        elif error.code.startswith("rejected_") or error.code == "unexpected_response":
            code = "webex.schedule_refused"
        else:
            code = "webex.unreachable"
        return Finding(CheckArea.WEBEX, code, CheckStatus.FAIL, params)

    async def _guest(self, group: Group, meetings: WebexMeetings | None) -> list[Finding]:
        """Mint the one fixed guest of the checks for a group that uses the call page (point 17).

        A guest at the video platform is made only for such a group and only while the platform
        switch is on; the subject is fixed, so repeating the check makes no further guest. No
        participant data is sent, and no token is kept or shown.
        """
        if not self._uses_page(group) or meetings is None:
            return []
        try:
            await meetings.guest_access(CHECK_SUBJECT, NEUTRAL_TERM)
        except IntegrationError as error:
            return [
                Finding(
                    CheckArea.WEBEX,
                    "webex.guest_refused",
                    CheckStatus.FAIL,
                    (("error", error.code),),
                )
            ]
        return [Finding(CheckArea.WEBEX, "webex.guest_ok", CheckStatus.OK)]

    async def _captions(
        self, group: Group, probe_link: str | None, meetings: WebexMeetings | None
    ) -> list[Finding]:
        """Report whether the site keeps closed captions, for a group that uses the call page.

        The call page shows captions only when the meeting offers them, which is the
        organisation's setting at the video platform (ADR 0123 points 12 and 17). A probe meeting
        asks for them and the answer says whether the site kept the request. Always a warning when
        not: the call works without captions, the participant simply has none. The probe meeting
        is deleted at once; nothing of a participant is sent.
        """
        host = group.video_host_email
        if not host or probe_link is None or meetings is None or not self._uses_page(group):
            return []  # no host or no probe meeting: the finding of the base probe says why
        start = self._clock.now().replace(second=0, microsecond=0) + PROBE_AHEAD
        request = MeetingRequest(
            PROBE_TITLE,
            start,
            start + PROBE_LENGTH,
            group.timezone,
            host,
            chat_enabled=False,
            closed_captions=True,
        )
        try:
            probe = await meetings.probe_meeting(request)
        except IntegrationError as error:
            params = (("host", host), ("error", error.code))
            return [Finding(CheckArea.WEBEX, "webex.captions_refused", CheckStatus.WARN, params)]
        if probe.captions is True:
            outcome = Finding(CheckArea.WEBEX, "webex.captions_ok", CheckStatus.OK)
        elif probe.captions is False:
            outcome = Finding(CheckArea.WEBEX, "webex.captions_off", CheckStatus.WARN)
        else:
            outcome = Finding(CheckArea.WEBEX, "webex.captions_unknown", CheckStatus.WARN)
        return [
            outcome,
            *await self._delete_probe(meetings, probe.ref.id, host, "webex.captions_left"),
        ]

    async def _trial_probe(
        self, meetings: WebexMeetings, group: Group, host: str, start: datetime
    ) -> list[Finding]:
        """Schedule a trial-call probe, the meeting a participant's trial call is (ADR 0071).

        Webex may refuse entry before the host on a site; that is a warning, since the booking's
        own meeting works without it. With the organisation's trial account (ADR 0164) the probe
        is made there, on its site and with its lock, not under the group's ``host``.
        """
        plain = MeetingRequest(
            PROBE_TITLE,
            start,
            start + PROBE_LENGTH,
            group.timezone,
            host,
            chat_enabled=not self._uses_page(group),
        )
        request = as_trial(plain, self._trial_account_of(group.organisation_id))
        host = request.host_email
        try:
            probe = await meetings.probe_meeting(request)
        except IntegrationError as error:
            params = (("host", host), ("error", error.code), ("reason", error.reason or "-"))
            return [Finding(CheckArea.WEBEX, "webex.trial_refused", CheckStatus.WARN, params)]
        findings = []
        if probe.ignored:  # accepted, not kept: the participant waits in the lobby (ADR 0075)
            findings.append(_trial_warning("webex.trial_lobby", host, stored_text(probe.ignored)))
        if probe.unguarded:  # a second guest could enter: no trial call is given out (ADR 0164)
            kept = stored_text(probe.unguarded)
            findings.append(_trial_warning("webex.trial_not_isolated", host, kept))
        elif probe.unconfirmed:  # the site does not say: a person has to try it
            names = ", ".join(probe.unconfirmed)
            findings.append(_trial_warning("webex.trial_isolation_unknown", host, names))
        if not findings:
            ok = Finding(CheckArea.WEBEX, "webex.trial_ok", CheckStatus.OK, (("host", host),))
            findings.append(ok)
        return [
            *findings,
            *await self._delete_probe(meetings, probe.ref.id, host, "webex.trial_left"),
        ]

    async def _browser_link(self, group: Group, link: str | None) -> list[Finding]:
        """Visit the probe's browser link once and see whether Webex still carries the parameter.

        Only for a group that opens the web app (ADR 0075). The visit is anonymous, follows no
        redirect and sends nothing of a participant: Webex answers the short link with a redirect to
        its join page, and that redirect must still contain ``launchApp=true``. A warning, never
        a failure: without the parameter the participant gets Webex's own choice page.
        """
        if self._uses_page(group) or chosen_client(group) is JoinClient.CHOICE:
            return []  # choice has no parameter to lose; the call page has no link of this kind
        url = join_link(link, RedirectClient.BROWSER)
        if url is None:  # not an https link: never visited
            return [_browser_finding("webex.browser_link_lost", (("status", "-"),))]
        started = time.monotonic()
        try:
            response = await self._provider_http.get(url, follow_redirects=False)
        except httpx.HTTPError as error:
            await self._record(url, 0, "unreachable", started)
            name = type(error).__name__
            return [_browser_finding("webex.browser_link_unreachable", (("error", name),))]
        await self._record(url, response.status_code, "", started)
        kept = keeps_browser_params(response.headers.get("location", ""))
        if 300 <= response.status_code < 400 and kept:
            return [_browser_finding("webex.browser_link_ok")]
        return [
            _browser_finding("webex.browser_link_lost", (("status", str(response.status_code)),))
        ]

    async def _record(self, url: str, status: int, error: str, started: float) -> None:
        """Report the visit to the request log without its query (ADR 0068)."""
        if self._request_log is not None:
            path = urlsplit(url).path
            millis = int((time.monotonic() - started) * 1000)
            await self._request_log.record(RequestRecord("GET", path, status, error, "", millis))

    async def _delete_probe(
        self, meetings: WebexMeetings, meeting_id: str, host: str, code: str
    ) -> list[Finding]:
        """Delete a probe meeting; one that stays is a warning naming it."""
        try:
            await meetings.delete_meeting(meeting_id, host)
        except IntegrationError as error:
            params = (("host", host), ("meeting", meeting_id), ("error", error.code))
            return [Finding(CheckArea.WEBEX, code, CheckStatus.WARN, params)]
        return []

    async def _wxcc(
        self,
        group: Group,
        peers: Sequence[Group],
        link: str | None,
        side: WxccSide | None,
        *,
        own: bool,
    ) -> list[Finding]:
        """Walk the WxCC routing chain of the group's work items, then send a probe through it.

        An organisation's own contact center without a dispatcher (its sign-in is incomplete)
        says that the probe was not sent; the installation's sends none when dispatching is off.
        """

        async def walk(
            token: str, base: str, host: str, org: str, routing: GroupRouting
        ) -> list[CheckResult]:
            del base  # the work item's chain reads the configuration API only
            sharing = sorted(
                p.slug
                for p in [group, *(p for p in peers if p.id != group.id)]
                # The same asset: the same channel and business address (``shares_asset``).
                if channel_and_address(p.contact_center)
                == (routing.channel, routing.business_address)
            )
            config = await fetch_config(self._provider_http, token, host, org)
            return check_group(routing, config, sharing)

        routing, findings = await self._wxcc_chain(group, side, walk)
        if routing is None or side is None:
            return findings
        branch = any(f.code == "wxcc.probe.branch" for f in findings)
        if own and side.dispatcher is None:
            return [
                *findings,
                Finding(CheckArea.WXCC, "wxcc.probe.no_dispatcher", CheckStatus.SKIPPED),
            ]
        return findings + await self._probe_task(group, link, branch, side.dispatcher)

    async def _conversation(
        self, group: Group, side: WxccSide | None, organisation: str, *, own: bool
    ) -> list[Finding]:
        """Walk the chain of a conversation task (ADR 0123 step 7d); no probe is sent.

        The asset must deliver to the organisation's message address, which exists only for
        its own connection (ADR 0124 point 15).
        """
        message = f"{self._config.base}{WXCC_MESSAGES.messages_path(organisation)}"

        async def walk(
            token: str, base: str, host: str, org: str, routing: GroupRouting
        ) -> list[CheckResult]:
            del base  # the conversation's chain reads the configuration and search APIs only
            return await conversation_lines(
                self._provider_http,
                token,
                host,
                org,
                routing,
                message_url=message if own else None,
                now=self._clock.now(),
                session_days=self._session_days(),
            )

        _, findings = await self._wxcc_chain(group, side, walk)
        return findings

    async def _wxcc_chain(
        self, group: Group, side: WxccSide | None, walk: _Walk
    ) -> tuple[GroupRouting | None, list[Finding]]:
        """Sign in, find the region and walk one kind of task's chain with ``walk``.

        The part every kind of task shares. The routing is ``None`` when the chain stopped
        before the region: no contact center, no mapping, or a refused listing.
        """
        if side is None:
            return None, [Finding(CheckArea.WXCC, "wxcc.not_configured", CheckStatus.SKIPPED)]
        mapping = channel_and_address(group.contact_center)
        if mapping is None:
            return None, [Finding(CheckArea.WXCC, "wxcc.no_mapping", CheckStatus.WARN)]
        channel, address = mapping
        routing = GroupRouting(group.slug, channel, address, group.routing_value)
        try:
            token = await side.tokens.access_token()
            region, host, org = await region_check(self._provider_http, token, side.wxcc_base_url)
            findings = [_finding(CheckArea.WXCC, region)]
            if host and org:
                lines = await walk(token, side.wxcc_base_url, host, org, routing)
                findings += [_finding(CheckArea.WXCC, line) for line in lines]
        except IntegrationError as error:
            refused = Finding(
                CheckArea.WXCC, "wxcc.config_refused", CheckStatus.FAIL, (("error", error.code),)
            )
            return None, [refused]
        return routing, findings

    def _task_kind(self, group: Group) -> TaskKind:
        """Return the kind of task the group's bookings make now (ADR 0123 point 8)."""
        routing = group.contact_center
        kind = routing.task_kind if routing is not None else TaskKind.FORM
        return task_kind_in_force(kind, self._uses_page(group))

    async def _probe_task(
        self,
        group: Group,
        link: str | None,
        branch: bool,
        dispatcher: ContactCenterDispatcher | None,
    ) -> list[Finding]:
        """Create a probe work item as a booking's would be and wait for its events (ADR 0082).

        ``branch`` says whether the flow has the Case on ``probe`` that keeps it from staff. A
        flow cannot end a work item, so with the branch OpenPlanner ends the probe as soon as it
        is reported and waits for the end to be reported too. The probe carries no participant
        data: a fixed first name, a reference that is no booking's, and the probe meeting's link
        (already deleted) or a placeholder.
        """
        if dispatcher is None or self._probes is None:
            return []
        now = self._clock.now()
        item = probe_task(
            group,
            reference=f"probe-{uuid.uuid4().hex[:12]}",
            first_name=PROBE_FIRST_NAME,
            start_label=now.astimezone(group.tz).strftime("%Y-%m-%d %H:%M"),
            meeting_link=link or PROBE_LINK,
        )
        area = CheckArea.WXCC
        try:
            task_id = await dispatcher.create_task(item)
        except IntegrationError as error:
            params = (("error", error.code), ("reason", error.reason or "-"))
            return [Finding(area, "wxcc.probe.refused", CheckStatus.FAIL, params)]
        await self._probes.open(task_id, now)
        timeout = self._probe_timeout()
        started = time.monotonic()
        seen: tuple[EventKind, ...] = ()
        asked = False
        while True:
            seen = await self._probes.events(task_id)
            if EventKind.TASK_ENDED in seen or EventKind.TASK_FAILED in seen:
                break
            if branch and not asked and EventKind.TASK_CREATED in seen:
                asked = True
                if left := await _end_probe(dispatcher, task_id):
                    return [left]
            if time.monotonic() - started >= timeout.total_seconds():
                break
            await self._sleep(PROBE_POLL)
        seconds = str(int(time.monotonic() - started))
        task = (("task", task_id), ("seconds", seconds))
        if EventKind.TASK_ENDED in seen:
            return [Finding(area, "wxcc.probe.ok", CheckStatus.OK, task)]
        if EventKind.TASK_FAILED in seen:
            return [Finding(area, "wxcc.probe.failed", CheckStatus.FAIL, task)]
        findings = []
        if EventKind.TASK_CREATED not in seen:
            findings.append(Finding(area, "wxcc.probe.no_events", CheckStatus.FAIL, task))
        elif branch:
            findings.append(Finding(area, "wxcc.probe.not_ended", CheckStatus.FAIL, task))
        else:
            findings.append(Finding(area, "wxcc.probe.ended_here", CheckStatus.WARN, task))
        if not asked and (left := await _end_probe(dispatcher, task_id)):
            findings.append(left)
        return findings

    async def _webhook_findings(
        self, group: Group, sides: _Sides, organisation: str, *, conversation: bool
    ) -> list[Finding]:
        """Check this group's registrations and that signed events reach OpenPlanner.

        Through the sides its bookings use (ADR 0131 point 13): the installation's addresses for
        what goes through the installation, its organisation's own for what goes through its own
        connections; each scope is listed with its own clients and tested at its own addresses.
        For a ``conversation`` (ADR 0123 step 7d) the message events and address count too.
        """
        findings: list[Finding] = []
        installation = self._installation_side(sides)
        scopes = [installation] if installation is not None else []
        if sides.own_meetings or sides.own_wxcc:
            own = (
                await self._webhooks.side(group.organisation_id, organisation)
                if self._webhooks is not None
                else None
            )
            if own is None:
                findings.append(
                    Finding(CheckArea.WEBHOOKS, "webhooks.organisation_unchecked", CheckStatus.WARN)
                )
            else:
                scopes.append(_only(own, meetings=sides.own_meetings, wxcc=sides.own_wxcc))
        for scope in scopes:
            findings += await self._scope_findings(group, scope, conversation=conversation)
        return findings

    def _installation_side(self, sides: _Sides) -> WebhookSide | None:
        """Return the installation's webhook side, without the parts that are the organisation's.

        ``None`` without the installation's Service App, or when both parts are the
        organisation's own.
        """
        if self._client is None or (sides.own_meetings and sides.own_wxcc):
            return None
        installation = installation_side(self._config, self._client)
        return _only(installation, meetings=not sides.own_meetings, wxcc=not sides.own_wxcc)

    async def _scope_findings(
        self, group: Group, side: WebhookSide, *, conversation: bool
    ) -> list[Finding]:
        """List one scope's registrations for the group's host and test its addresses.

        For a ``conversation`` the current subscription must hold the message events, and the
        scope's message address (an organisation's own) its secret and a signed test message.
        """
        config = side.targets
        base = config.base
        if not config.https:
            return [
                Finding(
                    CheckArea.WEBHOOKS, "webhooks.not_https", CheckStatus.FAIL, (("base", base),)
                )
            ]
        hosts = meeting_hosts([group], self._trial_account_of) if side.webex else ()
        listing = await list_side(side, hosts, messages=conversation)
        findings = _registration_findings(listing, hosts, config.wxcc_target is not None)
        if listing.lacking:
            events = (("events", ", ".join(listing.lacking)),)
            findings.append(
                Finding(CheckArea.WEBHOOKS, "webhooks.wxcc_no_messages", CheckStatus.WARN, events)
            )
        if conversation and config.message_path is not None and config.message_secret is None:
            address = (("address", f"{base}{config.message_path}"),)
            findings.append(
                Finding(CheckArea.WEBHOOKS, "webhooks.no_message_secret", CheckStatus.FAIL, address)
            )
        deliveries = await send_test_events(
            self._http, config, self._clock.now(), messages=conversation
        )
        if not deliveries:
            findings.append(Finding(CheckArea.WEBHOOKS, "webhooks.no_secret", CheckStatus.WARN))
        failed = [d for d in deliveries if not d.ok]
        findings += [
            Finding(
                CheckArea.WEBHOOKS,
                "webhooks.delivery_failed",
                CheckStatus.FAIL,
                (("endpoint", d.address), ("outcome", d.outcome.value)),
            )
            for d in failed
        ]
        if deliveries and not failed:
            findings.append(Finding(CheckArea.WEBHOOKS, "webhooks.delivery_ok", CheckStatus.OK))
        return findings


def _trial_warning(code: str, host: str, stored: str) -> Finding:
    """Return the warning ``code`` about what the site of ``host`` made of a trial probe."""
    return Finding(CheckArea.WEBEX, code, CheckStatus.WARN, (("host", host), ("stored", stored)))


async def _end_probe(dispatcher: ContactCenterDispatcher, task_id: str) -> Finding | None:
    """End the probe work item; the finding of a refused end, else ``None``."""
    try:
        await dispatcher.end_task(task_id)
    except IntegrationError as error:
        params = (("task", task_id), ("error", error.code))
        return Finding(CheckArea.WXCC, "wxcc.probe.left", CheckStatus.WARN, params)
    return None


def _only(side: WebhookSide, *, meetings: bool, wxcc: bool) -> WebhookSide:
    """Return ``side`` with only the parts the group's bookings use through it.

    A part left out is neither listed nor tested: its registrations are another scope's.
    """
    targets = side.targets
    if not meetings:
        targets = replace(targets, webex_secret=None)
    if not wxcc:
        targets = replace(
            targets, wxcc_base_url=None, wxcc_secret=None, message_path=None, message_secret=None
        )
    return replace(
        side,
        targets=targets,
        webex=side.webex if meetings else None,
        wxcc=side.wxcc if wxcc else None,
    )


def _registration_findings(
    listing: Listing, hosts: Sequence[str], wxcc_expected: bool
) -> list[Finding]:
    """Turn the registration listing into findings for the group's host accounts.

    With more than one account, each missing event names the account that lacks it.
    """
    area = CheckArea.WEBHOOKS
    findings = [
        Finding(
            area,
            "webhooks.listing_refused",
            CheckStatus.FAIL,
            (("platform", e.platform), ("error", e.code)),
        )
        for e in listing.errors
    ]
    if hosts and not any(e.platform == "webex" for e in listing.errors):
        # Next to a trial account (ADR 0164) an event alone does not say whose webhook is missing.
        missing = [
            m.split()[1] if len(hosts) == 1 else m.removeprefix("webex ")
            for m in listing.missing
            if m.startswith("webex") and any(f"[{host}]" in m for host in hosts)
        ]
        if missing:
            findings.append(
                Finding(
                    area,
                    "webhooks.webex_missing",
                    CheckStatus.WARN,
                    (("events", ", ".join(missing)),),
                )
            )
        else:
            findings.append(Finding(area, "webhooks.webex_ok", CheckStatus.OK))
    if wxcc_expected and not any(e.platform == "wxcc" for e in listing.errors):
        if "wxcc task events" in listing.missing:
            findings.append(Finding(area, "webhooks.wxcc_missing", CheckStatus.FAIL))
        else:
            findings.append(Finding(area, "webhooks.wxcc_ok", CheckStatus.OK))
    if listing.stale:
        findings.append(
            Finding(area, "webhooks.stale", CheckStatus.WARN, (("count", str(len(listing.stale))),))
        )
    return findings
