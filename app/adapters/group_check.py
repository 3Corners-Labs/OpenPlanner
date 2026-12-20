"""``IntegrationChecker`` on Webex and WxCC: the "Koppeling controleren" button.

For one group it walks the chain a call depends on and turns every link into a ``Finding``:

    webex     a probe meeting is scheduled for the host exactly as a booking would schedule
              one (same adapter, same body: licence, scope, host, time zone and options in one
              go) and deleted at once (ADR 0065); a refusal carries Webex's reason. For a group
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
              ends it itself (End Task) and warns
    webhooks  WEBHOOK_BASE_URL is https; this host's Webex webhooks and the WxCC subscription
              exist and are current (``registrations``); a signed test event is delivered and a
              wrongly signed one refused (``webhook_selftest``)

Each part goes through the connection the group's bookings use (ADR 0131 point 13): the
probe meetings, the guest and the captions through the organisation's own Webex connection once
it is complete, else the installation's Service App; the WxCC chain and the probe work item
through the organisation's own contact-center connection, else the installation's
(``CheckSides``). The webhooks part checks the installation's addresses; a group that uses an
organisation's own connection is told that its own addresses are not checked here yet.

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
from urllib.parse import parse_qsl, urlsplit

import httpx

from app.adapters.diagnostics import CheckResult
from app.adapters.registrations import (
    Expected,
    Listing,
    list_registrations,
    list_wxcc_subscriptions,
)
from app.adapters.webex_auth import AuthorizedClient, WebexTokens
from app.adapters.webex_meetings import WebexMeetings
from app.adapters.webhook_checks import WebhookTargets
from app.adapters.webhook_selftest import Delivery, self_test
from app.adapters.wxcc import channel_and_address
from app.adapters.wxcc_config import GroupRouting, check_group, fetch_config, region_check
from app.domain.call_client import UsesCallPage, chosen_client
from app.domain.calls import (
    BROWSER_LINK_PARAMS,
    EventKind,
    MeetingRequest,
    RedirectClient,
    join_link,
    probe_task,
)
from app.domain.checks import CheckArea, CheckStatus, Finding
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


@dataclass(frozen=True)
class WxccSide:
    """Where a group's tasks go: the tokens, the WxCC API base and the dispatcher."""

    tokens: WebexTokens
    wxcc_base_url: str
    dispatcher: ContactCenterDispatcher | None


@dataclass(frozen=True)
class OrganisationProbe:
    """What an organisation's own Meetings address showed for one host account (point 13).

    Attributes:
        listing: The registrations at its Webex organisation, classified for its own address.
        deliveries: The signed and unsigned test events sent through that address.
        https: Whether the public webhook base is https, as Webex needs.
        base: The public webhook base the test went through.
    """

    listing: Listing
    deliveries: list[Delivery]
    https: bool
    base: str


class OrganisationWebhooks(Protocol):
    """An organisation's own webhook addresses, for the group check (ADR 0131 point 13)."""

    async def probe(
        self, organisation_id: int, host: str, now: datetime
    ) -> OrganisationProbe | None:
        """Return what its own Meetings address shows; ``None`` without a connection or secret."""
        ...


class CheckSides(Protocol):
    """An organisation's own sides for the group check (ADR 0131 point 13)."""

    async def video(self, organisation_id: int) -> WebexMeetings | None:
        """Return the organisation's own meetings; ``None`` without a complete connection."""
        ...

    async def wxcc_side(self, organisation_id: int) -> WxccSide | None:
        """Return the organisation's own contact-center side; ``None`` without one."""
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


def _value(value: object) -> str:
    """Return ``value`` as Webex writes it in JSON (``true``, ``false``, a word)."""
    return str(value).lower() if isinstance(value, bool) else str(value)


def _browser_finding(code: str, params: tuple[tuple[str, str], ...] = ()) -> Finding:
    """Return the finding for the browser link: a warning unless it works."""
    status = CheckStatus.OK if code.endswith("_ok") else CheckStatus.WARN
    return Finding(CheckArea.WEBEX, code, status, params)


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
        organisation_webhooks: OrganisationWebhooks | None = None,
    ) -> None:
        """Store the collaborators."""
        self._http = http
        self._tokens = tokens
        self._client = AuthorizedClient(http, tokens, request_log) if tokens else None
        self._organisations = organisations
        self._organisation_webhooks = organisation_webhooks
        self._config = config
        self._clock = clock
        self._request_log = request_log
        self._dispatcher = dispatcher
        self._probes = probes
        self._probe_timeout = probe_timeout
        self._sleep = sleep
        self._uses_page = uses_page or (lambda group: False)

    async def check_group(self, group: Group, peers: Sequence[Group]) -> list[Finding] | None:
        """Return the findings for ``group``, in the order of the chain; ``None`` unreached."""
        sides = await self._sides(group.organisation_id)
        if sides.meetings is None and sides.wxcc is None:
            return None
        webex, link = await self._webex(group, sides.meetings)
        return [
            *webex,
            *await self._guest(group, sides.meetings),
            *await self._captions(group, link, sides.meetings),
            *await self._wxcc(group, peers, link, sides.wxcc, own=sides.own_wxcc),
            *await self._webhooks(group, sides),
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
            if error.code == "rejected_404":
                code = "webex.host_unknown"
            elif error.code in ("rejected_403", "unauthorized"):
                code = "webex.host_refused"
            elif error.code.startswith("rejected_") or error.code == "unexpected_response":
                code = "webex.schedule_refused"
            else:
                code = "webex.unreachable"
            params = (("host", host), ("error", error.code), ("reason", error.reason or "-"))
            return [Finding(CheckArea.WEBEX, code, CheckStatus.FAIL, params)], None
        findings = [Finding(CheckArea.WEBEX, "webex.host_ok", CheckStatus.OK, (("host", host),))]
        findings += await self._browser_link(group, probe.link)
        findings += await self._delete_probe(meetings, probe.id, host, "webex.probe_left")
        if group.trial_call_enabled:
            findings += await self._trial_probe(meetings, group, host, start)
        return findings, probe.link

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
        own meeting works without it.
        """
        request = replace(
            MeetingRequest(
                PROBE_TITLE,
                start,
                start + PROBE_LENGTH,
                group.timezone,
                host,
                chat_enabled=not self._uses_page(group),
            ),
            join_before_host=True,
        )
        try:
            probe = await meetings.probe_meeting(request)
        except IntegrationError as error:
            params = (("host", host), ("error", error.code), ("reason", error.reason or "-"))
            return [Finding(CheckArea.WEBEX, "webex.trial_refused", CheckStatus.WARN, params)]
        if probe.ignored:  # accepted, not kept: the participant waits in the lobby (ADR 0075)
            stored = ", ".join(f"{key}={_value(value)}" for key, value in probe.ignored.items())
            lobby = (("host", host), ("stored", stored))
            outcome = Finding(CheckArea.WEBEX, "webex.trial_lobby", CheckStatus.WARN, lobby)
        else:
            outcome = Finding(CheckArea.WEBEX, "webex.trial_ok", CheckStatus.OK, (("host", host),))
        return [
            outcome,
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
            response = await self._http.get(url, follow_redirects=False)
        except httpx.HTTPError as error:
            await self._record(url, 0, "unreachable", started)
            name = type(error).__name__
            return [_browser_finding("webex.browser_link_unreachable", (("error", name),))]
        await self._record(url, response.status_code, "", started)
        kept = set(BROWSER_LINK_PARAMS) <= set(
            parse_qsl(urlsplit(response.headers.get("location", "")).query)
        )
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
        if side is None:
            return [Finding(CheckArea.WXCC, "wxcc.not_configured", CheckStatus.SKIPPED)]
        base = side.wxcc_base_url
        mapping = channel_and_address(group.contact_center)
        if mapping is None:
            return [Finding(CheckArea.WXCC, "wxcc.no_mapping", CheckStatus.WARN)]
        channel, address = mapping
        routing = GroupRouting(group.slug, channel, address, group.routing_value)
        sharing = sorted(
            p.slug
            for p in [group, *(p for p in peers if p.id != group.id)]
            if (peer := channel_and_address(p.contact_center)) and peer[1] == address
        )
        try:
            token = await side.tokens.access_token()
            region, host, org = await region_check(self._http, token, base)
            findings = [_finding(CheckArea.WXCC, region)]
            if host and org:
                config = await fetch_config(self._http, token, host, org)
                findings += [
                    _finding(CheckArea.WXCC, r) for r in check_group(routing, config, sharing)
                ]
        except IntegrationError as error:
            return [
                Finding(
                    CheckArea.WXCC,
                    "wxcc.config_refused",
                    CheckStatus.FAIL,
                    (("error", error.code),),
                )
            ]
        branch = any(f.code == "wxcc.probe.ok" for f in findings)
        if own and side.dispatcher is None:
            return [
                *findings,
                Finding(CheckArea.WXCC, "wxcc.probe.no_dispatcher", CheckStatus.SKIPPED),
            ]
        return findings + await self._probe_task(group, link, branch, side.dispatcher)

    async def _probe_task(
        self,
        group: Group,
        link: str | None,
        branch: bool,
        dispatcher: ContactCenterDispatcher | None,
    ) -> list[Finding]:
        """Create a probe work item as a booking's would be and wait for its events (ADR 0082).

        ``branch`` says whether the flow has the Case on ``probe`` that ends it. The probe
        carries no participant data: a fixed first name, a reference that is no booking's,
        and the probe meeting's link (already deleted) or a placeholder.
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
        while True:
            seen = await self._probes.events(task_id)
            if EventKind.TASK_ENDED in seen or EventKind.TASK_FAILED in seen:
                break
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
        try:
            await dispatcher.end_task(task_id)
        except IntegrationError as error:
            params = (("task", task_id), ("error", error.code))
            findings.append(Finding(area, "wxcc.probe.left", CheckStatus.WARN, params))
        return findings

    async def _webhooks(self, group: Group, sides: _Sides) -> list[Finding]:
        """Check this group's registrations and that signed events reach OpenPlanner.

        A group on its organisation's own Meetings connection is checked at the organisation's own
        address and secret (ADR 0131 point 13). Otherwise the installation's addresses: with only
        its contact center the organisation's own, the installation's Webex side is still checked,
        without the installation's contact-center registration and test event, and the finding
        says that the contact center's own registrations are checked on *Koppelingen*.
        """
        later = Finding(CheckArea.WEBHOOKS, "webhooks.organisation_later", CheckStatus.WARN)
        if sides.own_meetings:
            own = await self._own_webhooks(group)
            if sides.own_wxcc:
                return [*own, later]
            return [*own, *await self._installation_wxcc_webhooks()]
        if self._client is None:
            return [later]
        client, config = self._client, self._config
        if sides.own_wxcc:
            config = replace(config, wxcc_base_url=None, wxcc_secret=None)  # not its contact center
        base = config.base
        if not config.https:
            return [
                Finding(
                    CheckArea.WEBHOOKS, "webhooks.not_https", CheckStatus.FAIL, (("base", base),)
                )
            ]
        host = (group.video_host_email or "").strip().lower()
        wxcc_target = config.wxcc_target
        expected = Expected(config.webex_target, wxcc_target, (host,) if host else ())
        listing = await list_registrations(
            client, config.webex_base_url, config.wxcc_base_url, expected
        )
        findings = _registration_findings(listing, host, wxcc_target is not None)
        deliveries = await self_test(
            self._http,
            base,
            webex_secret=config.webex_secret,
            wxcc_secret=config.wxcc_secret,
            now=self._clock.now(),
        )
        findings += _delivery_findings(deliveries)
        return [*findings, later] if sides.own_wxcc else findings

    async def _installation_wxcc_webhooks(self) -> list[Finding]:
        """Check the installation's contact-center side only (not this group's Meetings).

        For a group whose Meetings run on the organisation's own connection but whose contact
        center is the installation's: that subscription and its test event still matter.
        """
        config = self._config
        if self._client is None or not config.https or config.wxcc_base_url is None:
            return []
        wxcc_target = config.wxcc_target
        listing = await list_wxcc_subscriptions(
            self._client, config.wxcc_base_url, Expected(config.webex_target, wxcc_target, ())
        )
        findings = _registration_findings(listing, "", wxcc_target is not None)
        if config.wxcc_secret:
            deliveries = await self_test(
                self._http,
                config.base,
                webex_secret=None,
                wxcc_secret=config.wxcc_secret,
                now=self._clock.now(),
            )
            findings += _delivery_findings(deliveries)
        return findings

    async def _own_webhooks(self, group: Group) -> list[Finding]:
        """Check the organisation's own Meetings address for this group's host account."""
        host = (group.video_host_email or "").strip().lower()
        probe = (
            await self._organisation_webhooks.probe(group.organisation_id, host, self._clock.now())
            if self._organisation_webhooks
            else None
        )
        if probe is None:
            return [Finding(CheckArea.WEBHOOKS, "webhooks.no_secret", CheckStatus.WARN)]
        if not probe.https:
            return [
                Finding(
                    CheckArea.WEBHOOKS,
                    "webhooks.not_https",
                    CheckStatus.FAIL,
                    (("base", probe.base),),
                )
            ]
        return [
            *_registration_findings(probe.listing, host, False),
            *_delivery_findings(probe.deliveries),
        ]


def _delivery_findings(deliveries: list[Delivery]) -> list[Finding]:
    """Turn the test events' results into findings: none sent, which failed, or all well."""
    area = CheckArea.WEBHOOKS
    if not deliveries:
        return [Finding(area, "webhooks.no_secret", CheckStatus.WARN)]
    failed = [d for d in deliveries if not d.ok]
    if not failed:
        return [Finding(area, "webhooks.delivery_ok", CheckStatus.OK)]
    return [
        Finding(
            area,
            "webhooks.delivery_failed",
            CheckStatus.FAIL,
            (("endpoint", d.endpoint), ("outcome", d.outcome.value)),
        )
        for d in failed
    ]


def _registration_findings(listing: Listing, host: str, wxcc_expected: bool) -> list[Finding]:
    """Turn the registration listing into findings for one host account."""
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
    if host and not any(e.platform == "webex" for e in listing.errors):
        missing = [
            m.split()[1] for m in listing.missing if m.startswith("webex") and f"[{host}]" in m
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
