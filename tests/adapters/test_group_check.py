"""PlatformChecker: one group's chain at Webex and WxCC, as findings (verify button).

The Webex link schedules a probe meeting exactly as a booking does and deletes it (ADR 0065).
"""

import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.adapters import group_check
from app.adapters.diagnostics import CheckResult
from app.adapters.group_check import OrganisationProbe, PlatformChecker
from app.adapters.registrations import Listing, ListingError
from app.adapters.webex_auth import AuthorizedClient, ServiceAppConfig, WebexTokens
from app.adapters.webex_meetings import WebexMeetings
from app.adapters.webhook_checks import WebhookTargets
from app.adapters.webhook_registration import WEBEX_EVENTS
from app.adapters.webhook_selftest import Delivery, Outcome
from app.adapters.wxcc_config import parse_flow
from app.domain.call_client import call_page_rule
from app.domain.calls import EventKind
from app.domain.checks import CheckArea, CheckStatus, Finding
from app.domain.ports import IntegrationError
from app.domain.scheduling import JoinClient
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import (
    FakeCheckSides,
    FakeDispatcher,
    FakeOrganisationWebhooks,
    FakeProbes,
)
from tests.fakes.tokens import MemoryTokenStore, webex_client
from tests.support.domain import make_group, webex_routing
from tests.support.wxcc_config import FLOW_DOC, recorded_config

BASE = "https://op.example.nl"
WEBEX = "https://webexapis.example/v1"
WXCC = "https://api.wxcc-eu2.cisco.com"
HOST = "host@example.nl"
WEBEX_SECRET = "webex-secret"
WXCC_SECRET = "wxcc-secret"
CONFIG = WebhookTargets(WEBEX, WXCC, BASE, WEBEX_SECRET, WXCC_SECRET)
NOW = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)

GROUP = make_group(
    id=1,
    organisation_id=1,
    slug="balie",
    name="Balie",
    video_host_email=HOST,
    contact_center=webex_routing("videoafspraak@example.video", "videoafspraak-prototype"),
)


def _hooks() -> list[dict[str, Any]]:
    return [
        {
            "id": f"h{i}",
            "name": f"OpenPlanner {resource} {event}",
            "targetUrl": f"{BASE}/webhooks/webex",
            "resource": resource,
            "event": event,
            "filter": f"hostEmail={HOST}",
            "secret": "x",
            "status": "active",
            "ownedBy": "org",
        }
        for i, (resource, event) in enumerate(WEBEX_EVENTS)
    ]


def _subscriptions() -> list[dict[str, Any]]:
    return [
        {
            "id": "s1",
            "name": "OpenPlanner task events",
            "destinationUrl": f"{BASE}/webhooks/wxcc",
            "eventTypes": ["task:new", "task:connected", "task:ended", "task:failed"],
            "status": "active",
            "secret": "x",
        }
    ]


def _verify_webex(request: httpx.Request) -> httpx.Response:
    expected = hmac.new(WEBEX_SECRET.encode(), request.content, hashlib.sha1).hexdigest()  # noqa: S324
    ok = hmac.compare_digest(expected, request.headers.get("x-spark-signature", ""))
    return httpx.Response(204 if ok else 401)


def _verify_wxcc(request: httpx.Request) -> httpx.Response:
    expected = hmac.new(WXCC_SECRET.encode(), request.content, hashlib.sha256).hexdigest()
    ok = hmac.compare_digest(expected, request.headers.get("x-webexcc-signature", ""))
    return httpx.Response(204 if ok else 401)


class Platforms:
    """A mock Webex, WxCC and OpenPlanner; tweak the attributes per test."""

    def __init__(self) -> None:
        self.host_status = 200
        self.delete_status = 204
        self.trial_status = 200
        self.trial_stored: dict[str, Any] = {}
        """Options Webex's answer to the trial probe carries (an empty answer says nothing)."""
        self.guest_status = 200
        self.captions_status = 200
        self.captions_stored: bool | None = True
        """What the answer to the captions probe says about closed captions (``None``: nothing)."""
        self.web_link = "https://w.example/j"
        self.browser_status = 302
        self.browser_keeps_parameter = True
        self.browser_unreachable = False
        self.reason = "Host host@example.nl is not a valid user."
        self.hooks = _hooks()
        self.subscriptions = _subscriptions()
        self.webhook_status: int | None = None
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        if url == f"{WEBEX}/guests/token":
            if self.guest_status != 200:
                return httpx.Response(self.guest_status, json={"message": "Refused."})
            return httpx.Response(200, json={"accessToken": "guest-token", "expiresIn": 3600})
        if url == f"{WEBEX}/meetings" and request.method == "POST":
            sent = json.loads(request.content)
            if sent.get("meetingOptions", {}).get("enabledClosedCaptions") is True:
                if self.captions_status != 200:
                    return httpx.Response(self.captions_status, json={"message": "Refused."})
                options = (
                    {}
                    if self.captions_stored is None
                    else {"enabledClosedCaptions": self.captions_stored}
                )
                return httpx.Response(
                    200, json={"id": "probe-1", "webLink": self.web_link, "meetingOptions": options}
                )
            trial = sent.get("enabledJoinBeforeHost") is True
            status = self.trial_status if trial else self.host_status
            if status != 200:
                refusal = {"message": "Refused.", "errors": [{"description": self.reason}]}
                return httpx.Response(status, json=refusal)
            stored = self.trial_stored if trial else {}
            return httpx.Response(200, json={"id": "probe-1", "webLink": self.web_link, **stored})
        if url.startswith("https://w.example/j") and request.method == "GET":
            if self.browser_unreachable:
                raise httpx.ConnectError("no route", request=request)
            kept = "&launchApp=true" if self.browser_keeps_parameter else ""
            where = f"https://w.example/wbxmjs/joinservice/meeting/probe-1?MTID=m1{kept}"
            return httpx.Response(self.browser_status, headers={"location": where})
        if url.startswith(f"{WEBEX}/meetings/probe-1") and request.method == "DELETE":
            return httpx.Response(self.delete_status)
        if url.startswith(f"{WEBEX}/webhooks"):
            return httpx.Response(200, json={"items": self.hooks})
        if url.startswith(f"{WXCC}/v2/subscriptions"):
            return httpx.Response(200, json={"data": self.subscriptions})
        if url.startswith(BASE):
            if self.webhook_status is not None:
                return httpx.Response(self.webhook_status)
            return _verify_webex(request) if url.endswith("/webex") else _verify_wxcc(request)
        return httpx.Response(404)


def _checker(
    platforms: Platforms, config: WebhookTargets = CONFIG, *, page: bool = False
) -> PlatformChecker:
    """The checker; ``page`` is the platform switch ``embedded_call_enabled`` the call-page rule
    reads (a group then uses the page when it chose ``embedded``)."""
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    rule = call_page_rule(lambda: page)
    return PlatformChecker(http, tokens, config, clock, uses_page=rule)


@pytest.fixture
def wxcc_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """WxCC's configuration matches the group (recorded shapes, OpenPlanner's schema)."""

    async def region(*_: object) -> tuple[CheckResult, str, str]:
        line = CheckResult(
            "WxCC region", 200, True, "ok", code="region.ok", params=(("host", WXCC),)
        )
        return line, WXCC, "org-1"

    async def fetch(*_: object) -> object:
        return recorded_config()

    monkeypatch.setattr(group_check, "region_check", region)
    monkeypatch.setattr(group_check, "fetch_config", fetch)


def _codes(findings: list[Finding]) -> dict[str, CheckStatus]:
    return {f.code: f.status for f in findings}


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_complete_chain_is_all_ok() -> None:
    findings = await _checker(Platforms()).check_group(GROUP, [GROUP])
    codes = _codes(findings)

    assert codes["webex.host_ok"] is CheckStatus.OK
    assert codes["wxcc.region.ok"] is CheckStatus.OK
    assert codes["wxcc.channel.ok"] is CheckStatus.OK
    assert codes["wxcc.schema.ok"] is CheckStatus.OK
    assert codes["webhooks.webex_ok"] is CheckStatus.OK
    assert codes["webhooks.wxcc_ok"] is CheckStatus.OK
    assert codes["webhooks.delivery_ok"] is CheckStatus.OK
    # Warnings only for what the recorded flow lacks (routing variable, Screen Pop).
    assert {c for c, s in codes.items() if s is CheckStatus.FAIL} == set()
    assert findings[0].params == (("host", HOST),)


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_probe_meeting_is_scheduled_as_a_booking_would_and_deleted_again() -> None:
    platforms = Platforms()
    await _checker(platforms).check_group(GROUP, [GROUP])

    webex = [r for r in platforms.requests if str(r.url).startswith(f"{WEBEX}/meetings")]
    assert [(r.method, r.url.path) for r in webex] == [
        ("POST", "/v1/meetings"),
        ("DELETE", "/v1/meetings/probe-1"),
        ("POST", "/v1/meetings"),  # then the trial call's probe (ADR 0071)
        ("DELETE", "/v1/meetings/probe-1"),
    ]
    body = json.loads(webex[0].content)
    assert body["title"] == "OpenPlanner controle"
    assert body["hostEmail"] == HOST
    assert body["sendEmail"] is False
    # A day ahead, in the group's zone: the same body a booking sends (time zone bug of 0065).
    assert (body["start"], body["end"]) == (
        "2026-01-02T09:00:00+01:00",
        "2026-01-02T09:30:00+01:00",
    )
    assert body["unlockedMeetingJoinSecurity"] == "allowJoinWithLobby"
    assert webex[1].url.params["sendEmail"] == "false"


@pytest.mark.usefixtures("wxcc_ok")
async def test_besides_the_probe_nothing_is_written_and_no_token_leaves_for_our_endpoints() -> None:
    platforms = Platforms()
    await _checker(platforms).check_group(GROUP, [GROUP])

    writes = [
        r
        for r in platforms.requests
        if r.method not in ("GET",)
        and not str(r.url).startswith(BASE)
        and not r.url.path.endswith("/access_token")
    ]
    assert [r.url.path for r in writes] == [
        "/v1/meetings",
        "/v1/meetings/probe-1",
        "/v1/meetings",
        "/v1/meetings/probe-1",
    ]
    assert not any(
        "authorization" in r.headers for r in platforms.requests if str(r.url).startswith(BASE)
    )


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_that_cannot_be_deleted_is_a_warning_naming_it() -> None:
    platforms = Platforms()
    platforms.delete_status = 500

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    assert [f.code for f in findings[:3]] == [
        "webex.host_ok",
        "webex.browser_link_ok",
        "webex.probe_left",
    ]
    assert findings[2].status is CheckStatus.WARN
    assert ("meeting", "probe-1") in findings[2].params


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "webex.host_unknown"), (400, "webex.schedule_refused"), (403, "webex.host_refused")],
)
@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_probe_fails_with_webexs_reason(status: int, code: str) -> None:
    platforms = Platforms()
    platforms.host_status = status

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    assert findings[0].code == code
    assert findings[0].status is CheckStatus.FAIL
    assert ("error", f"rejected_{status}") in findings[0].params
    assert ("reason", "Host *** is not a valid user.") in findings[0].params  # masked
    assert not any(r.method == "DELETE" for r in platforms.requests)


@pytest.mark.usefixtures("wxcc_ok")
async def test_without_host_or_wxcc_mapping_the_check_warns() -> None:
    bare = replace(GROUP, video_host_email=None, contact_center=None)

    codes = _codes(await _checker(Platforms()).check_group(bare, [bare]))

    assert codes["webex.no_host"] is CheckStatus.WARN
    assert codes["wxcc.no_mapping"] is CheckStatus.WARN
    assert "webhooks.webex_ok" not in codes  # no host, so no host webhooks to expect


async def test_without_wxcc_the_routing_is_skipped() -> None:
    config = replace(CONFIG, wxcc_base_url=None)

    codes = _codes(await _checker(Platforms(), config).check_group(GROUP, [GROUP]))

    assert codes["wxcc.not_configured"] is CheckStatus.SKIPPED
    assert "webhooks.wxcc_ok" not in codes


async def test_a_refused_wxcc_configuration_is_a_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refused(*_: object) -> object:
        raise IntegrationError("rejected_403", retryable=False)

    monkeypatch.setattr(group_check, "region_check", refused)

    codes = _codes(await _checker(Platforms()).check_group(GROUP, [GROUP]))

    assert codes["wxcc.config_refused"] is CheckStatus.FAIL


@pytest.mark.usefixtures("wxcc_ok")
async def test_missing_and_stale_registrations_are_reported() -> None:
    platforms = Platforms()
    platforms.hooks = [h for h in _hooks() if h["resource"] == "meetings"]
    platforms.hooks.append(
        {**_hooks()[0], "id": "old", "targetUrl": "https://old.example/webhooks/webex"}
    )
    platforms.subscriptions = []

    findings = await _checker(platforms).check_group(GROUP, [GROUP])
    by_code = {f.code: f for f in findings}

    assert by_code["webhooks.webex_missing"].status is CheckStatus.WARN
    assert by_code["webhooks.webex_missing"].params == (
        ("events", "meetingParticipants/joined, meetingParticipants/left"),
    )
    assert by_code["webhooks.wxcc_missing"].status is CheckStatus.FAIL
    assert by_code["webhooks.stale"].params == (("count", "1"),)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_dead_tunnel_fails_the_delivery() -> None:
    platforms = Platforms()
    platforms.webhook_status = 502

    findings = await _checker(platforms).check_group(GROUP, [GROUP])
    failed = [f for f in findings if f.code == "webhooks.delivery_failed"]

    assert failed
    assert ("outcome", "proxy_error") in failed[0].params
    assert "webhooks.delivery_ok" not in _codes(findings)


async def test_a_base_url_without_https_stops_the_webhook_checks() -> None:
    config = replace(CONFIG, webhook_base="http://127.0.0.1:8000", wxcc_base_url=None)

    findings = await _checker(Platforms(), config).check_group(GROUP, [GROUP])

    assert [f.code for f in findings if f.area.value == "webhooks"] == ["webhooks.not_https"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_groups_sharing_an_asset_are_named_only_from_the_peers_given() -> None:
    twin = replace(
        GROUP,
        id=2,
        slug="helpdesk",
        contact_center=webex_routing(
            "videoafspraak@example.video", "videoafspraak-prototype", "helpdesk"
        ),
    )

    findings = await _checker(Platforms()).check_group(GROUP, [GROUP, twin])
    shared = [f for f in findings if f.code == "wxcc.routing.shared"]

    assert shared
    assert shared[0].params == (("groups", "balie, helpdesk"),)
    assert json.dumps([f.params for f in findings])  # params are plain strings


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_trial_call_probe_follows_the_booking_probe_with_entry_before_the_host() -> None:
    platforms = Platforms()

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    webex = [f for f in findings if f.area is CheckArea.WEBEX]
    assert [f.code for f in webex] == ["webex.host_ok", "webex.browser_link_ok", "webex.trial_ok"]
    bodies = [
        json.loads(r.content)
        for r in platforms.requests
        if r.method == "POST" and str(r.url) == f"{WEBEX}/meetings"
    ]
    assert [b["enabledJoinBeforeHost"] for b in bodies] == [False, True]
    assert [b["unlockedMeetingJoinSecurity"] for b in bodies] == ["allowJoinWithLobby", "allowJoin"]
    assert bodies[0]["title"] == bodies[1]["title"] == "OpenPlanner controle"


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_refuses_entry_before_the_host_is_a_warning_with_the_reason() -> None:
    platforms = Platforms()
    platforms.trial_status = 400

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    webex = [f for f in findings if f.area is CheckArea.WEBEX]
    assert [f.code for f in webex] == [
        "webex.host_ok",
        "webex.browser_link_ok",
        "webex.trial_refused",
    ]
    assert webex[2].status is CheckStatus.WARN  # the appointment's own meeting still works
    assert ("reason", "Host *** is not a valid user.") in webex[2].params  # addresses masked


@pytest.mark.usefixtures("wxcc_ok")
async def test_no_trial_probe_when_the_group_has_no_trial_call() -> None:
    platforms = Platforms()
    group = replace(GROUP, trial_call_enabled=False)

    findings = await _checker(platforms).check_group(group, [group])

    assert [f.code for f in findings if f.area is CheckArea.WEBEX] == [
        "webex.host_ok",
        "webex.browser_link_ok",
    ]
    assert (
        sum(1 for r in platforms.requests if r.method == "POST" and r.url.path == "/v1/meetings")
        == 1
    )


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_trial_probe_that_cannot_be_deleted_is_a_warning_naming_it() -> None:
    platforms = Platforms()
    platforms.delete_status = 500

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    codes = [f.code for f in findings if f.area is CheckArea.WEBEX]
    assert codes == [
        "webex.host_ok",
        "webex.browser_link_ok",
        "webex.probe_left",
        "webex.trial_ok",
        "webex.trial_left",
    ]


def _gets(platforms: Platforms) -> list[httpx.Request]:
    return [r for r in platforms.requests if r.method == "GET" and r.url.host == "w.example"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_browser_link_is_followed_once_before_the_probe_is_deleted() -> None:
    platforms = Platforms()

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    (get,) = _gets(platforms)
    assert str(get.url) == "https://w.example/j?launchApp=true"
    assert "authorization" not in get.headers  # an anonymous visit, like the participant's
    assert [f.code for f in findings if f.area is CheckArea.WEBEX][:2] == [
        "webex.host_ok",
        "webex.browser_link_ok",
    ]
    order = [
        r.method for r in platforms.requests if r.url.host in ("w.example", "webexapis.example")
    ]
    assert order.index("GET") < order.index("DELETE")


@pytest.mark.usefixtures("wxcc_ok")
@pytest.mark.parametrize(("status", "keeps"), [(302, False), (200, True), (404, True)])
async def test_a_browser_link_webex_no_longer_carries_through_is_a_warning(
    status: int, keeps: bool
) -> None:
    platforms = Platforms()
    platforms.browser_status = status
    platforms.browser_keeps_parameter = keeps

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    lost = next(f for f in findings if f.code == "webex.browser_link_lost")
    assert lost.status is CheckStatus.WARN  # participants still get Webex's page: nothing breaks
    assert ("status", str(status)) in lost.params
    assert "webex.browser_link_ok" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_an_unreachable_join_page_is_told_apart_from_a_lost_parameter() -> None:
    platforms = Platforms()
    platforms.browser_unreachable = True

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    unreachable = next(f for f in findings if f.code == "webex.browser_link_unreachable")
    assert unreachable.status is CheckStatus.WARN
    assert ("error", "ConnectError") in unreachable.params
    assert "webex.browser_link_lost" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_that_keeps_webexs_choice_is_not_asked_about_the_browser_link() -> None:
    platforms = Platforms()
    group = replace(GROUP, join_client=JoinClient.CHOICE)

    findings = await _checker(platforms).check_group(group, [group])

    assert not _gets(platforms)
    assert not [f for f in findings if f.code.startswith("webex.browser_link")]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_link_that_is_not_https_is_never_visited() -> None:
    platforms = Platforms()
    platforms.web_link = "http://w.example/j"

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    assert not _gets(platforms)
    assert _codes(findings)["webex.browser_link_lost"] is CheckStatus.WARN


LOBBY = {
    "enabledJoinBeforeHost": False,
    "enableConnectAudioBeforeHost": False,
    "unlockedMeetingJoinSecurity": "allowJoinWithLobby",
}


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_ignores_the_trial_options_is_a_warning_naming_what_it_stored() -> None:
    platforms = Platforms()
    platforms.trial_stored = LOBBY

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    webex = [f for f in findings if f.area is CheckArea.WEBEX]
    assert [f.code for f in webex] == [
        "webex.host_ok",
        "webex.browser_link_ok",
        "webex.trial_lobby",
    ]
    lobby = webex[2]
    assert lobby.status is CheckStatus.WARN
    assert dict(lobby.params)["stored"] == (
        "enabledJoinBeforeHost=false, enableConnectAudioBeforeHost=false, "
        "unlockedMeetingJoinSecurity=allowJoinWithLobby"
    )
    assert "webex.trial_ok" not in _codes(findings)  # created is not the same as let in


@pytest.mark.usefixtures("wxcc_ok")
async def test_one_ignored_trial_option_is_enough_for_the_warning() -> None:
    platforms = Platforms()
    platforms.trial_stored = {
        **LOBBY,
        "enabledJoinBeforeHost": True,
        "enableConnectAudioBeforeHost": True,
    }

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    lobby = next(f for f in findings if f.code == "webex.trial_lobby")
    assert dict(lobby.params)["stored"] == "unlockedMeetingJoinSecurity=allowJoinWithLobby"


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_keeps_the_trial_options_is_ok() -> None:
    platforms = Platforms()
    platforms.trial_stored = {
        "enabledJoinBeforeHost": True,
        "enableConnectAudioBeforeHost": True,
        "unlockedMeetingJoinSecurity": "allowJoin",
    }

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    assert _codes(findings)["webex.trial_ok"] is CheckStatus.OK
    assert "webex.trial_lobby" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_an_answer_without_the_options_is_not_taken_for_a_refusal() -> None:
    platforms = Platforms()  # the default answer carries no options at all

    findings = await _checker(platforms).check_group(GROUP, [GROUP])

    assert _codes(findings)["webex.trial_ok"] is CheckStatus.OK


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_trial_probe_is_still_deleted_when_the_options_were_ignored() -> None:
    platforms = Platforms()
    platforms.trial_stored = LOBBY

    await _checker(platforms).check_group(GROUP, [GROUP])

    deletes = [r for r in platforms.requests if r.method == "DELETE"]
    assert len(deletes) == 2  # the booking probe and the trial probe


# --- the probe work item (ADR 0082) ---------------------------------------------------------


async def _no_sleep(seconds: float) -> None:
    """The checker's wait between looks: the fake registry hands out events per look."""


def _probing(
    platforms: Platforms,
    probes: FakeProbes,
    dispatcher: FakeDispatcher | None = None,
    timeout: timedelta = timedelta(seconds=30),
) -> tuple[PlatformChecker, FakeDispatcher]:
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    dispatcher = dispatcher or FakeDispatcher()
    checker = PlatformChecker(
        http,
        tokens,
        CONFIG,
        clock,
        dispatcher=dispatcher,
        probes=probes,
        probe_timeout=lambda: timeout,
        sleep=_no_sleep,
    )
    return checker, dispatcher


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_probe_work_item_is_a_bookings_work_item_without_a_participant() -> None:
    probes = FakeProbes([EventKind.TASK_CREATED, EventKind.TASK_ENDED])
    checker, dispatcher = _probing(Platforms(), probes)

    findings = await checker.check_group(GROUP, [GROUP])
    codes = _codes(findings)

    assert codes["wxcc.probe.ok"] is CheckStatus.OK
    assert probes.opened == ["task-1"]
    [item] = dispatcher.items
    assert item.kind == "probe"
    assert item.first_name == "Probe"
    assert item.reference.startswith("probe-")
    assert item.meeting_link == "https://w.example/j"  # the probe meeting's link
    assert item.routing == GROUP.contact_center
    assert item.routing_value == "balie"
    assert item.group_name == GROUP.name
    assert dispatcher.ended == []  # the flow ended it; nothing left to clean up
    ok = next(f for f in findings if f.code == "wxcc.probe.ok")
    assert ("task", "task-1") in ok.params


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_that_gets_no_events_fails_and_is_ended_by_openplanner() -> None:
    checker, dispatcher = _probing(Platforms(), FakeProbes(), timeout=timedelta(0))

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["wxcc.probe.no_events"] is CheckStatus.FAIL
    assert dispatcher.ended == ["task-1"]
    assert "wxcc.probe.left" not in codes


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_that_arrives_but_is_not_ended_warns_without_the_branch() -> None:
    """The recorded flow has no Case on ``probe``: OpenPlanner ends the probe and warns."""
    probes = FakeProbes([EventKind.TASK_CREATED])
    checker, dispatcher = _probing(Platforms(), probes, timeout=timedelta(0))

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["wxcc.probe.missing"] is CheckStatus.WARN
    assert codes["wxcc.probe.ended_here"] is CheckStatus.WARN
    assert dispatcher.ended == ["task-1"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_that_arrives_but_is_not_ended_fails_when_the_flow_has_the_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = parse_flow(
        {
            **FLOW_DOC,
            "nodes": [*FLOW_DOC["nodes"], {"name": "Case", "properties": {"value": "probe"}}],
        }
    )

    async def fetch(*_: object) -> object:
        return recorded_config(flow=flow)

    monkeypatch.setattr(group_check, "fetch_config", fetch)
    probes = FakeProbes([EventKind.TASK_CREATED])
    checker, dispatcher = _probing(Platforms(), probes, timeout=timedelta(0))

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["wxcc.probe.ok"] is CheckStatus.OK  # the branch rule
    assert codes["wxcc.probe.not_ended"] is CheckStatus.FAIL
    assert dispatcher.ended == ["task-1"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_wxcc_reports_as_failed_is_a_failure() -> None:
    probes = FakeProbes([EventKind.TASK_CREATED, EventKind.TASK_FAILED])
    checker, dispatcher = _probing(Platforms(), probes)

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["wxcc.probe.failed"] is CheckStatus.FAIL
    assert dispatcher.ended == []


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_probe_and_a_probe_that_cannot_be_ended_are_named() -> None:
    refused = FakeDispatcher()
    refused.error = IntegrationError("rejected_400", retryable=False, reason="INVALID_CONTENT")
    checker, _ = _probing(Platforms(), FakeProbes(), refused)
    left = FakeDispatcher()
    left.end_error = IntegrationError("rejected_403", retryable=False)
    checker_left, _ = _probing(Platforms(), FakeProbes(), left, timeout=timedelta(0))

    refusal = _codes(await checker.check_group(GROUP, [GROUP]))
    not_ended = {f.code: f for f in await checker_left.check_group(GROUP, [GROUP])}

    assert refusal["wxcc.probe.refused"] is CheckStatus.FAIL
    assert "wxcc.probe.no_events" not in refusal
    assert not_ended["wxcc.probe.left"].status is CheckStatus.WARN
    assert ("error", "rejected_403") in not_ended["wxcc.probe.left"].params


@pytest.mark.usefixtures("wxcc_ok")
async def test_without_a_dispatcher_or_registry_no_probe_work_item_is_created() -> None:
    codes = _codes(await _checker(Platforms()).check_group(GROUP, [GROUP]))

    assert not any(
        code.startswith("wxcc.probe.") and code != "wxcc.probe.missing" for code in codes
    )


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_without_a_probe_meeting_carries_a_placeholder_link() -> None:
    platforms = Platforms()
    platforms.host_status = 404
    probes = FakeProbes([EventKind.TASK_CREATED, EventKind.TASK_ENDED])
    checker, dispatcher = _probing(platforms, probes)

    await checker.check_group(GROUP, [GROUP])

    assert dispatcher.items[0].meeting_link == "https://openplanner.invalid/probe"


# --- the guest finding for a group that uses the call page (ADR 0123 point 17) ------------------

EMBEDDED = replace(GROUP, join_client=JoinClient.EMBEDDED)


def _guest_requests(platforms: Platforms) -> list[httpx.Request]:
    return [r for r in platforms.requests if r.url.path.endswith("/guests/token")]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_that_uses_the_call_page_mints_the_one_fixed_guest() -> None:
    platforms = Platforms()

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    assert _codes(findings)["webex.guest_ok"] is CheckStatus.OK
    (request,) = _guest_requests(platforms)
    body = json.loads(request.content)
    assert body["subject"] == "openplanner-check"  # one guest in all, whatever the group
    assert "Ada" not in request.content.decode()
    assert "webex.browser_link_ok" not in _codes(findings)  # nothing of the redirect to prove


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_held_embedded_group_acts_as_browser_while_the_switch_is_off() -> None:
    """Its participants get the redirect then, so the browser link is checked like a browser's."""
    platforms = Platforms()

    findings = await _checker(platforms).check_group(EMBEDDED, [EMBEDDED])

    (get,) = _gets(platforms)
    assert str(get.url) == "https://w.example/j?launchApp=true"
    assert _codes(findings)["webex.browser_link_ok"] is CheckStatus.OK
    assert _guest_requests(platforms) == []  # and no guest is made while the switch is off


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refusal_fails_with_the_code_and_no_token_is_in_a_finding() -> None:
    platforms = Platforms()
    platforms.guest_status = 403

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    refused = next(f for f in findings if f.code == "webex.guest_refused")
    assert refused.status is CheckStatus.FAIL
    assert refused.params == (("error", "rejected_403"),)
    assert "guest-token" not in repr(findings)


@pytest.mark.parametrize(
    ("group", "page"),
    [
        (EMBEDDED, False),  # the switch is off: no guest is made at the supplier
        (GROUP, True),  # the switch is on, but this service did not choose the page
        (replace(GROUP, join_client=JoinClient.CHOICE), True),
    ],
)
@pytest.mark.usefixtures("wxcc_ok")
async def test_any_other_group_creates_no_guest_and_sees_no_finding(group: Any, page: bool) -> None:
    platforms = Platforms()

    findings = await _checker(platforms, page=page).check_group(group, [group])

    assert _guest_requests(platforms) == []
    assert not [f for f in findings if f.code.startswith("webex.guest")]


# --- chat off for a group that uses the call page, and the captions report (ADR 0123 6b) -----


def _meeting_bodies(platforms: Platforms) -> list[dict[str, Any]]:
    return [
        json.loads(r.content)
        for r in platforms.requests
        if r.method == "POST" and r.url.path == "/v1/meetings"
    ]


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_probe_meetings_of_a_group_that_uses_the_call_page_have_no_chat() -> None:
    """Exactly what a booking of that service sends (step 6b): chat off in the booking probe and
    the trial probe; a service that did not choose the page keeps the chat as before."""
    on, off = Platforms(), Platforms()

    await _checker(on, page=True).check_group(EMBEDDED, [EMBEDDED])
    await _checker(off, page=True).check_group(GROUP, [GROUP])

    bodies = _meeting_bodies(on)
    assert len(bodies) == 3  # the booking's probe, the trial's, the captions'
    assert [b["meetingOptions"]["enabledChat"] for b in bodies] == [False, False, False]
    assert all(b["attendeePrivileges"]["enabledChatHost"] is False for b in bodies)
    assert [b["meetingOptions"]["enabledChat"] for b in _meeting_bodies(off)] == [True, True]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_keeps_closed_captions_is_ok() -> None:
    platforms = Platforms()

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    assert _codes(findings)["webex.captions_ok"] is CheckStatus.OK
    asked = [
        b for b in _meeting_bodies(platforms) if "enabledClosedCaptions" in b["meetingOptions"]
    ]
    assert len(asked) == 1
    deleted = [r for r in platforms.requests if r.method == "DELETE"]
    assert len(deleted) == 3  # every probe meeting is deleted again, the captions' too


@pytest.mark.parametrize(
    ("stored", "code"),
    [(False, "webex.captions_off"), (None, "webex.captions_unknown")],
)
@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_without_closed_captions_is_a_warning(stored: bool | None, code: str) -> None:
    platforms = Platforms()
    platforms.captions_stored = stored

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    assert _codes(findings)[code] is CheckStatus.WARN
    assert "webex.captions_ok" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_captions_probe_is_a_warning_and_never_a_failure() -> None:
    platforms = Platforms()
    platforms.captions_status = 400

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    refused = next(f for f in findings if f.code == "webex.captions_refused")
    assert refused.status is CheckStatus.WARN
    assert ("error", "rejected_400") in refused.params
    assert _codes(findings)["webex.guest_ok"] is CheckStatus.OK  # the rest of the check goes on


@pytest.mark.parametrize(
    ("group", "page"),
    [(EMBEDDED, False), (GROUP, True), (replace(GROUP, join_client=JoinClient.CHOICE), True)],
)
@pytest.mark.usefixtures("wxcc_ok")
async def test_any_other_group_sends_no_captions_probe_and_sees_no_finding(
    group: Any, page: bool
) -> None:
    platforms = Platforms()

    findings = await _checker(platforms, page=page).check_group(group, [group])

    assert not [f for f in findings if f.code.startswith("webex.captions")]
    assert not [
        b for b in _meeting_bodies(platforms) if "enabledClosedCaptions" in b["meetingOptions"]
    ]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_captions_probe_that_cannot_be_deleted_is_a_warning_naming_it() -> None:
    platforms = Platforms()
    platforms.delete_status = 500

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    left = next(f for f in findings if f.code == "webex.captions_left")
    assert left.status is CheckStatus.WARN
    assert ("meeting", "probe-1") in left.params


@pytest.mark.parametrize("status", [400, 403, 404])
@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_base_probe_sends_no_captions_probe_and_gives_no_captions_finding(
    status: int,
) -> None:
    """The captions probe is a second create call: when the first was refused it would only
    repeat the cause (and one more request), so it is left out."""
    platforms = Platforms()
    platforms.host_status = status

    findings = await _checker(platforms, page=True).check_group(EMBEDDED, [EMBEDDED])

    assert not [f for f in findings if f.code.startswith("webex.captions")]
    assert len(_meeting_bodies(platforms)) == 1  # the base probe only: no second create call
    assert any(f.status is CheckStatus.FAIL for f in findings if f.code.startswith("webex."))


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_without_a_host_sends_no_captions_probe() -> None:
    platforms = Platforms()
    bare = replace(EMBEDDED, video_host_email=None)

    findings = await _checker(platforms, page=True).check_group(bare, [bare])

    assert _codes(findings)["webex.no_host"] is CheckStatus.WARN
    assert _meeting_bodies(platforms) == []


# --- a group of an organisation with its own connection (ADR 0131 step 3) -----------------------


def _own_token(request: httpx.Request) -> httpx.Response:
    """The organisation's Service App hands out its own access token."""
    return httpx.Response(200, json={"access_token": "org-token", "expires_in": 3600})


def _own_checker(
    platforms: Platforms, *, installation: bool = True
) -> tuple[PlatformChecker, FakeCheckSides]:
    """The checker with the installation's tokens (or none) and the organisation's own."""
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    own_http = httpx.AsyncClient(transport=httpx.MockTransport(_own_token))
    own_tokens = WebexTokens(
        ServiceAppConfig("org-client", "s", "r"), own_http, MemoryTokenStore(), clock
    )
    own_client = AuthorizedClient(http, own_tokens)
    sides = FakeCheckSides({GROUP.organisation_id: WebexMeetings(own_client, WEBEX, clock)})
    checker = PlatformChecker(
        http,
        tokens if installation else None,
        CONFIG,
        clock,
        uses_page=call_page_rule(lambda: False),
        organisations=sides,
    )
    return checker, sides


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_probe_meetings_go_through_the_organisations_own_connection() -> None:
    platforms = Platforms()
    checker, sides = _own_checker(platforms)

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    meetings = [r for r in platforms.requests if str(r.url).startswith(f"{WEBEX}/meetings")]
    assert meetings
    assert {r.headers["authorization"] for r in meetings} == {"Bearer org-token"}
    assert sides.asked == [GROUP.organisation_id]
    assert codes["webex.host_ok"] is CheckStatus.OK
    # Its own address is unknown to this checker: told, never checked at the installation's.
    assert codes["webhooks.no_secret"] is CheckStatus.WARN
    assert "webhooks.webex_ok" not in codes
    # Nothing at the installation's Meetings address; only its contact center is checked there.
    assert {r.url.path for r in platforms.requests if str(r.url).startswith(BASE)} <= {
        "/webhooks/wxcc"
    }


def _own_webhooks_checker(
    probe: OrganisationProbe | None,
) -> tuple[PlatformChecker, FakeOrganisationWebhooks, Platforms]:
    """The checker of an organisation on its own connection, with its webhook address's probe."""
    platforms = Platforms()
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    own_tokens = WebexTokens(
        ServiceAppConfig("org-client", "s", "r"),
        httpx.AsyncClient(transport=httpx.MockTransport(_own_token)),
        MemoryTokenStore(),
        clock,
    )
    sides = FakeCheckSides(
        {GROUP.organisation_id: WebexMeetings(AuthorizedClient(http, own_tokens), WEBEX, clock)}
    )
    webhooks = FakeOrganisationWebhooks({} if probe is None else {GROUP.organisation_id: probe})
    checker = PlatformChecker(
        http,
        tokens,
        CONFIG,
        clock,
        uses_page=call_page_rule(lambda: False),
        organisations=sides,
        organisation_webhooks=webhooks,
    )
    return checker, webhooks, platforms


def _delivered(signed_ok: bool = True) -> list[Delivery]:
    """The two test events of the organisation's Meetings address."""
    return [
        Delivery(
            "webex/demo",
            True,
            204 if signed_ok else 401,
            Outcome.DELIVERED if signed_ok else Outcome.SIGNATURE_REFUSED,
        ),
        Delivery("webex/demo", False, 401, Outcome.REFUSED),
    ]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_on_its_own_connection_is_checked_at_its_organisations_own_address() -> None:
    probe = OrganisationProbe(Listing(), _delivered(), True, "https://hooks.voorbeeld.nl")
    checker, webhooks, platforms = _own_webhooks_checker(probe)

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert webhooks.asked == [(GROUP.organisation_id, (GROUP.video_host_email or "").lower())]
    assert codes["webhooks.webex_ok"] is CheckStatus.OK
    assert codes["webhooks.delivery_ok"] is CheckStatus.OK
    assert "webhooks.organisation_later" not in codes
    # The installation's Meetings address is not touched; its contact center, which this group
    # still uses, is checked there (the organisation has no connection of its own for it).
    sent = [r.url.path for r in platforms.requests if str(r.url).startswith(BASE)]
    assert sent
    assert set(sent) == {"/webhooks/wxcc"}
    assert codes["webhooks.wxcc_ok"] is CheckStatus.OK


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_failing_delivery_or_a_missing_registration_at_its_own_address_is_reported() -> (
    None
):
    probe = OrganisationProbe(
        Listing(missing=[f"webex meetings.started [{GROUP.video_host_email}]"]),
        _delivered(signed_ok=False),
        True,
        "https://hooks.voorbeeld.nl",
    )
    checker, _, _ = _own_webhooks_checker(probe)

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["webhooks.webex_missing"] is CheckStatus.WARN
    assert codes["webhooks.delivery_failed"] is CheckStatus.FAIL


@pytest.mark.usefixtures("wxcc_ok")
async def test_its_own_address_needs_https_and_a_secret_to_be_checked() -> None:
    plain = OrganisationProbe(Listing(), _delivered(), False, "http://hooks.voorbeeld.nl")
    checker, _, _ = _own_webhooks_checker(plain)
    assert _codes(await checker.check_group(GROUP, [GROUP]))["webhooks.not_https"] is (
        CheckStatus.FAIL
    )

    bare, _, _ = _own_webhooks_checker(None)  # no secret yet: nothing to test with
    assert _codes(await bare.check_group(GROUP, [GROUP]))["webhooks.no_secret"] is (
        CheckStatus.WARN
    )


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_listing_that_failed_at_its_own_address_is_reported() -> None:
    probe = OrganisationProbe(
        Listing(errors=[ListingError("webex", "http_401")]),
        _delivered(),
        True,
        "https://hooks.voorbeeld.nl",
    )
    checker, _, _ = _own_webhooks_checker(probe)

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["webhooks.listing_refused"] is CheckStatus.FAIL


async def test_without_the_installation_a_group_on_its_own_connection_is_still_checked() -> None:
    platforms = Platforms()
    checker, _ = _own_checker(platforms, installation=False)

    codes = _codes(await checker.check_group(GROUP, [GROUP]))

    assert codes["webex.host_ok"] is CheckStatus.OK
    assert codes["wxcc.not_configured"] is CheckStatus.SKIPPED


async def test_with_no_connection_at_all_nothing_is_checked() -> None:
    clock = FixedClock(NOW)
    _, http = webex_client(Platforms(), clock)
    checker = PlatformChecker(http, None, CONFIG, clock, organisations=FakeCheckSides({}))

    findings = await checker.check_group(GROUP, [GROUP])

    assert findings is None  # the admin's run shows ``platform.not_configured`` for it
    own_only, _ = _own_checker(Platforms(), installation=False)
    assert await own_only.check_group(replace(GROUP, organisation_id=2), [GROUP]) is None


@pytest.mark.usefixtures("wxcc_ok")
async def test_with_only_its_contact_center_its_own_the_installations_webex_side_is_checked() -> (
    None
):
    """Meetings through the installation, tasks through the organisation's own contact center."""
    platforms = Platforms()
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    own = {GROUP.organisation_id: group_check.WxccSide(tokens, WXCC, None)}
    checker = PlatformChecker(http, tokens, CONFIG, clock, organisations=FakeCheckSides({}, own))

    codes = _codes(await checker.check_group(GROUP, [GROUP]) or [])

    assert codes["webhooks.webex_ok"] is CheckStatus.OK  # the installation's Webex side
    assert codes["webhooks.organisation_later"] is CheckStatus.WARN  # its own contact center
    assert "webhooks.wxcc_ok" not in codes
    assert not [r for r in platforms.requests if str(r.url) == f"{BASE}/webhooks/wxcc"]
    # Its contact center cannot sign in yet: no dispatcher, so no probe, and the check says so.
    assert codes["wxcc.probe.no_dispatcher"] is CheckStatus.SKIPPED
