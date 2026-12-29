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
from app.adapters.group_check import PlatformChecker
from app.adapters.webex_auth import AuthorizedClient, ServiceAppConfig, WebexTokens
from app.adapters.webex_meetings import WebexMeetings
from app.adapters.webhook_checks import WebhookSide, WebhookTargets, organisation_targets
from app.adapters.webhook_registration import WEBEX_EVENTS
from app.adapters.wxcc_config import REGION_CHECK, parse_flow
from app.domain.call_client import call_page_rule
from app.domain.calls import EventKind
from app.domain.checks import CheckArea, CheckStatus, Finding
from app.domain.contact_center import TaskKind
from app.domain.ports import IntegrationError
from app.domain.scheduling import JoinClient
from app.domain.trial_account import TrialAccount
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeCheckSides, FakeDispatcher, FakeProbes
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
        self.app_read = 200
        """Answer to reading meetings without a host, asked after a refused probe."""
        self.host_read = 403
        """Answer to reading the host's meetings, asked after a refused probe."""
        self.people: list[dict[str, Any]] | None = None
        """The accounts Webex lists for the host; ``None``: the app may not read accounts."""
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
        if request.url.path == "/v1/meetings" and request.method == "GET":
            status = self.host_read if "hostEmail" in request.url.params else self.app_read
            return httpx.Response(status, json={"items": []})
        if request.url.path == "/v1/people":
            if self.people is None:
                return httpx.Response(403, json={"message": "Refused."})
            return httpx.Response(200, json={"items": self.people})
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
            webex = "/webhooks/webex" in url
            return _verify_webex(request) if webex else _verify_wxcc(request)
        return httpx.Response(404)


def _checker(
    platforms: Platforms,
    config: WebhookTargets = CONFIG,
    *,
    page: bool = False,
    account: TrialAccount | None = None,
) -> PlatformChecker:
    """The checker; ``page`` is the platform switch ``embedded_call_enabled`` the call-page rule
    reads (a group then uses the page when it chose ``embedded``)."""
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    rule = call_page_rule(lambda: page)
    return PlatformChecker(
        http,
        tokens,
        config,
        clock,
        uses_page=rule,
        provider_http=http,
        trial_account_of=lambda _: account,
    )


@pytest.fixture
def wxcc_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """WxCC's configuration matches the group (recorded shapes, OpenPlanner's schema)."""

    async def region(*_: object) -> tuple[CheckResult, str, str]:
        line = CheckResult(
            REGION_CHECK, 200, True, "ok", code="region.ok", params=(("host", WXCC),)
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
    findings = await _checker(Platforms()).check_group(GROUP, [GROUP], organisation="demo")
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
    await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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
    await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert [f.code for f in findings[:3]] == [
        "webex.host_ok",
        "webex.browser_link_ok",
        "webex.probe_left",
    ]
    assert findings[2].status is CheckStatus.WARN
    assert ("meeting", "probe-1") in findings[2].params


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "webex.host_unknown"), (400, "webex.schedule_refused"), (403, "webex.refused.host")],
)
@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_probe_fails_with_webexs_reason(status: int, code: str) -> None:
    platforms = Platforms()
    platforms.host_status = status

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert findings[0].code == code
    assert findings[0].status is CheckStatus.FAIL
    assert ("error", f"rejected_{status}") in findings[0].params
    assert ("reason", "Host *** is not a valid user.") in findings[0].params  # masked
    assert not any(r.method == "DELETE" for r in platforms.requests)


def _refused_probe(platforms: Platforms) -> Platforms:
    """Make Webex refuse the probe meeting with its one sentence for every cause."""
    platforms.host_status = 403
    platforms.reason = "The access token is missing required scopes or the user is missing roles."
    return platforms


@pytest.mark.parametrize(
    ("app_read", "host_read", "people", "code"),
    [
        (403, 403, None, "webex.refused.not_authorised"),
        (200, 200, None, "webex.refused.write_scope"),
        (200, 403, None, "webex.refused.host"),
        (200, 404, [], "webex.refused.host_not_in_organisation"),
        (
            200,
            403,
            [{"id": "p", "siteUrls": ["a.webex.com#attendee"]}],
            "webex.refused.host_no_licence",
        ),
        (503, 403, None, "webex.host_refused"),
    ],
)
@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_probe_names_the_cause_the_reads_after_it_show(
    app_read: int, host_read: int, people: list[dict[str, Any]] | None, code: str
) -> None:
    platforms = _refused_probe(Platforms())
    platforms.app_read, platforms.host_read, platforms.people = app_read, host_read, people

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert (findings[0].code, findings[0].status) == (code, CheckStatus.FAIL)
    assert ("host", GROUP.video_host_email) in findings[0].params
    assert ("error", "rejected_403") in findings[0].params
    assert not any(r.method not in ("GET", "POST") for r in platforms.requests)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_host_on_a_site_the_app_may_not_use_names_that_site() -> None:
    platforms = _refused_probe(Platforms())
    platforms.people = [{"id": "p", "siteUrls": ["a.webex.com#host", "b.webex.com#host"]}]

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert findings[0].code == "webex.refused.host_site"
    assert ("sites", "a.webex.com, b.webex.com") in findings[0].params


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_that_works_asks_nothing_about_the_app_or_the_host() -> None:
    platforms = Platforms()

    await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert not any(r.url.path == "/v1/people" for r in platforms.requests)
    assert not any(r.url.path == "/v1/meetings" and r.method == "GET" for r in platforms.requests)


@pytest.mark.usefixtures("wxcc_ok")
async def test_without_host_or_wxcc_mapping_the_check_warns() -> None:
    bare = replace(GROUP, video_host_email=None, contact_center=None)

    codes = _codes(await _checker(Platforms()).check_group(bare, [bare], organisation="demo"))

    assert codes["webex.no_host"] is CheckStatus.WARN
    assert codes["wxcc.no_mapping"] is CheckStatus.WARN
    assert "webhooks.webex_ok" not in codes  # no host, so no host webhooks to expect


async def test_without_wxcc_the_routing_is_skipped() -> None:
    config = replace(CONFIG, wxcc_base_url=None)

    codes = _codes(
        await _checker(Platforms(), config).check_group(GROUP, [GROUP], organisation="demo")
    )

    assert codes["wxcc.not_configured"] is CheckStatus.SKIPPED
    assert "webhooks.wxcc_ok" not in codes


async def test_a_refused_wxcc_configuration_is_a_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refused(*_: object) -> object:
        raise IntegrationError("rejected_403", retryable=False)

    monkeypatch.setattr(group_check, "region_check", refused)

    codes = _codes(await _checker(Platforms()).check_group(GROUP, [GROUP], organisation="demo"))

    assert codes["wxcc.config_refused"] is CheckStatus.FAIL


@pytest.mark.usefixtures("wxcc_ok")
async def test_missing_and_stale_registrations_are_reported() -> None:
    platforms = Platforms()
    platforms.hooks = [h for h in _hooks() if h["resource"] == "meetings"]
    platforms.hooks.append(
        {**_hooks()[0], "id": "old", "targetUrl": "https://old.example/webhooks/webex"}
    )
    platforms.subscriptions = []

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")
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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")
    failed = [f for f in findings if f.code == "webhooks.delivery_failed"]

    assert failed
    assert ("outcome", "proxy_error") in failed[0].params
    assert "webhooks.delivery_ok" not in _codes(findings)


async def test_a_base_url_without_https_stops_the_webhook_checks() -> None:
    config = replace(CONFIG, webhook_base="http://127.0.0.1:8000", wxcc_base_url=None)

    findings = await _checker(Platforms(), config).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(Platforms()).check_group(GROUP, [GROUP, twin], organisation="demo")
    shared = [f for f in findings if f.code == "wxcc.routing.shared"]

    assert shared
    assert shared[0].params == (("groups", "balie, helpdesk"),)
    assert json.dumps([f.params for f in findings])  # params are plain strings


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_trial_call_probe_follows_the_booking_probe_with_entry_before_the_host() -> None:
    platforms = Platforms()

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(group, [group], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    lost = next(f for f in findings if f.code == "webex.browser_link_lost")
    assert lost.status is CheckStatus.WARN  # participants still get Webex's page: nothing breaks
    assert ("status", str(status)) in lost.params
    assert "webex.browser_link_ok" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_an_unreachable_join_page_is_told_apart_from_a_lost_parameter() -> None:
    platforms = Platforms()
    platforms.browser_unreachable = True

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    unreachable = next(f for f in findings if f.code == "webex.browser_link_unreachable")
    assert unreachable.status is CheckStatus.WARN
    assert ("error", "ConnectError") in unreachable.params
    assert "webex.browser_link_lost" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_that_keeps_webexs_choice_is_not_asked_about_the_browser_link() -> None:
    platforms = Platforms()
    group = replace(GROUP, join_client=JoinClient.CHOICE)

    findings = await _checker(platforms).check_group(group, [group], organisation="demo")

    assert not _gets(platforms)
    assert not [f for f in findings if f.code.startswith("webex.browser_link")]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_link_that_is_not_https_is_never_visited() -> None:
    platforms = Platforms()
    platforms.web_link = "http://w.example/j"

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert _codes(findings)["webex.trial_ok"] is CheckStatus.OK
    assert "webex.trial_lobby" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_an_answer_without_the_options_is_not_taken_for_a_refusal() -> None:
    platforms = Platforms()  # the default answer carries no options at all

    findings = await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

    assert _codes(findings)["webex.trial_ok"] is CheckStatus.OK


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_trial_probe_is_still_deleted_when_the_options_were_ignored() -> None:
    platforms = Platforms()
    platforms.trial_stored = LOBBY

    await _checker(platforms).check_group(GROUP, [GROUP], organisation="demo")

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
        provider_http=http,
    )
    return checker, dispatcher


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_probe_work_item_is_a_bookings_work_item_without_a_participant() -> None:
    probes = FakeProbes([EventKind.TASK_CREATED, EventKind.TASK_ENDED])
    checker, dispatcher = _probing(Platforms(), probes)

    findings = await checker.check_group(GROUP, [GROUP], organisation="demo")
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

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))

    assert codes["wxcc.probe.no_events"] is CheckStatus.FAIL
    assert dispatcher.ended == ["task-1"]
    assert "wxcc.probe.left" not in codes


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_that_arrives_but_is_not_ended_warns_without_the_branch() -> None:
    """The recorded flow has no Case on ``probe``: OpenPlanner ends the probe and warns."""
    probes = FakeProbes([EventKind.TASK_CREATED])
    checker, dispatcher = _probing(Platforms(), probes, timeout=timedelta(0))

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))

    assert codes["wxcc.probe.missing"] is CheckStatus.WARN
    assert codes["wxcc.probe.ended_here"] is CheckStatus.WARN
    assert dispatcher.ended == ["task-1"]


@pytest.mark.usefixtures("wxcc_ok")
@pytest.mark.parametrize(
    ("arriving", "expected"),
    [
        ([EventKind.TASK_CREATED, EventKind.TASK_ENDED], ("wxcc.probe.ok", CheckStatus.OK)),
        ([EventKind.TASK_CREATED], ("wxcc.probe.not_ended", CheckStatus.FAIL)),
    ],
)
async def test_with_the_branch_openplanner_ends_the_probe_and_waits_for_the_event(
    monkeypatch: pytest.MonkeyPatch,
    arriving: list[EventKind],
    expected: tuple[str, CheckStatus],
) -> None:
    """A flow cannot end a work item (seen 2026-12-21): the branch only keeps it from staff."""
    flow = parse_flow(
        {
            **FLOW_DOC,
            "nodes": [*FLOW_DOC["nodes"], {"name": "Case", "properties": {"value": "probe"}}],
        }
    )

    async def fetch(*_: object) -> object:
        return recorded_config(flow=flow)

    monkeypatch.setattr(group_check, "fetch_config", fetch)
    timeout = timedelta(seconds=30 if len(arriving) > 1 else 0)
    checker, dispatcher = _probing(Platforms(), FakeProbes(arriving), timeout=timeout)

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))

    assert codes["wxcc.probe.branch"] is CheckStatus.OK
    results = {code: status for code, status in codes.items() if code.startswith("wxcc.probe.")}
    assert results == {"wxcc.probe.branch": CheckStatus.OK, expected[0]: expected[1]}
    assert dispatcher.ended == ["task-1"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_wxcc_reports_as_failed_is_a_failure() -> None:
    probes = FakeProbes([EventKind.TASK_CREATED, EventKind.TASK_FAILED])
    checker, dispatcher = _probing(Platforms(), probes)

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))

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

    refusal = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))
    not_ended = {
        f.code: f for f in await checker_left.check_group(GROUP, [GROUP], organisation="demo")
    }

    assert refusal["wxcc.probe.refused"] is CheckStatus.FAIL
    assert "wxcc.probe.no_events" not in refusal
    assert not_ended["wxcc.probe.left"].status is CheckStatus.WARN
    assert ("error", "rejected_403") in not_ended["wxcc.probe.left"].params


@pytest.mark.usefixtures("wxcc_ok")
async def test_without_a_dispatcher_or_registry_no_probe_work_item_is_created() -> None:
    codes = _codes(await _checker(Platforms()).check_group(GROUP, [GROUP], organisation="demo"))

    assert not any(
        code.startswith("wxcc.probe.") and code != "wxcc.probe.missing" for code in codes
    )


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_probe_without_a_probe_meeting_carries_a_placeholder_link() -> None:
    platforms = Platforms()
    platforms.host_status = 404
    probes = FakeProbes([EventKind.TASK_CREATED, EventKind.TASK_ENDED])
    checker, dispatcher = _probing(platforms, probes)

    await checker.check_group(GROUP, [GROUP], organisation="demo")

    assert dispatcher.items[0].meeting_link == "https://openplanner.invalid/probe"


# --- the guest finding for a group that uses the call page (ADR 0123 point 17) ------------------

EMBEDDED = replace(GROUP, join_client=JoinClient.EMBEDDED)


def _guest_requests(platforms: Platforms) -> list[httpx.Request]:
    return [r for r in platforms.requests if r.url.path.endswith("/guests/token")]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_that_uses_the_call_page_mints_the_one_fixed_guest() -> None:
    platforms = Platforms()

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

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

    findings = await _checker(platforms).check_group(EMBEDDED, [EMBEDDED], organisation="demo")

    (get,) = _gets(platforms)
    assert str(get.url) == "https://w.example/j?launchApp=true"
    assert _codes(findings)["webex.browser_link_ok"] is CheckStatus.OK
    assert _guest_requests(platforms) == []  # and no guest is made while the switch is off


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refusal_fails_with_the_code_and_no_token_is_in_a_finding() -> None:
    platforms = Platforms()
    platforms.guest_status = 403

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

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

    findings = await _checker(platforms, page=page).check_group(group, [group], organisation="demo")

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

    await _checker(on, page=True).check_group(EMBEDDED, [EMBEDDED], organisation="demo")
    await _checker(off, page=True).check_group(GROUP, [GROUP], organisation="demo")

    bodies = _meeting_bodies(on)
    assert len(bodies) == 3  # the booking's probe, the trial's, the captions'
    assert [b["meetingOptions"]["enabledChat"] for b in bodies] == [False, False, False]
    assert all(b["attendeePrivileges"]["enabledChatHost"] is False for b in bodies)
    assert [b["meetingOptions"]["enabledChat"] for b in _meeting_bodies(off)] == [True, True]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_keeps_closed_captions_is_ok() -> None:
    platforms = Platforms()

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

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

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

    assert _codes(findings)[code] is CheckStatus.WARN
    assert "webex.captions_ok" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_refused_captions_probe_is_a_warning_and_never_a_failure() -> None:
    platforms = Platforms()
    platforms.captions_status = 400

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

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

    findings = await _checker(platforms, page=page).check_group(group, [group], organisation="demo")

    assert not [f for f in findings if f.code.startswith("webex.captions")]
    assert not [
        b for b in _meeting_bodies(platforms) if "enabledClosedCaptions" in b["meetingOptions"]
    ]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_captions_probe_that_cannot_be_deleted_is_a_warning_naming_it() -> None:
    platforms = Platforms()
    platforms.delete_status = 500

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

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

    findings = await _checker(platforms, page=True).check_group(
        EMBEDDED, [EMBEDDED], organisation="demo"
    )

    assert not [f for f in findings if f.code.startswith("webex.captions")]
    assert len(_meeting_bodies(platforms)) == 1  # the base probe only: no second create call
    assert any(f.status is CheckStatus.FAIL for f in findings if f.code.startswith("webex."))


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_group_without_a_host_sends_no_captions_probe() -> None:
    platforms = Platforms()
    bare = replace(EMBEDDED, video_host_email=None)

    findings = await _checker(platforms, page=True).check_group(bare, [bare], organisation="demo")

    assert _codes(findings)["webex.no_host"] is CheckStatus.WARN
    assert _meeting_bodies(platforms) == []


# --- a group of an organisation with its own connection (ADR 0131 step 3) -----------------------


def _own_token(request: httpx.Request) -> httpx.Response:
    """The organisation's Service App hands out its own access token."""
    return httpx.Response(200, json={"access_token": "org-token", "expires_in": 3600})


class FakeWebhookSides:
    """``WebhookSides`` with one organisation's own addresses, remembering who asked."""

    def __init__(self, side: WebhookSide) -> None:
        self.side_of = side
        self.asked: list[tuple[int, str]] = []

    async def side(self, organisation_id: int, organisation: str) -> WebhookSide | None:
        self.asked.append((organisation_id, organisation))
        return self.side_of if organisation_id == GROUP.organisation_id else None


def _own_checker(
    platforms: Platforms, *, installation: bool = True, own_webhooks: bool = False
) -> tuple[PlatformChecker, FakeCheckSides]:
    """The checker with the installation's tokens (or none) and the organisation's own.

    With ``own_webhooks`` the organisation ``demo`` has its own address for the video platform,
    listed with its own client (``FakeWebhookSides``).
    """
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
        provider_http=http,
        webhooks=FakeWebhookSides(
            WebhookSide(
                organisation_targets(
                    BASE, "demo", WEBEX, None, webex_secret=WEBEX_SECRET, wxcc_secret=None
                ),
                own_client,
                None,
            )
        )
        if own_webhooks
        else None,
    )
    return checker, sides


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_probe_meetings_go_through_the_organisations_own_connection() -> None:
    platforms = Platforms()
    checker, sides = _own_checker(platforms)

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))

    meetings = [r for r in platforms.requests if str(r.url).startswith(f"{WEBEX}/meetings")]
    assert meetings
    assert {r.headers["authorization"] for r in meetings} == {"Bearer org-token"}
    assert sides.asked == [GROUP.organisation_id]
    assert codes["webex.host_ok"] is CheckStatus.OK
    # Without its own addresses at hand it is told so, never checked against the installation's.
    assert codes["webhooks.organisation_unchecked"] is CheckStatus.WARN
    assert "webhooks.webex_ok" not in codes
    assert not [r for r in platforms.requests if str(r.url).startswith(f"{BASE}/webhooks/webex")]


async def test_without_the_installation_a_group_on_its_own_connection_is_still_checked() -> None:
    platforms = Platforms()
    checker, _ = _own_checker(platforms, installation=False)

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo"))

    assert codes["webex.host_ok"] is CheckStatus.OK
    assert codes["wxcc.not_configured"] is CheckStatus.SKIPPED


async def test_with_no_connection_at_all_nothing_is_checked() -> None:
    clock = FixedClock(NOW)
    _, http = webex_client(Platforms(), clock)
    checker = PlatformChecker(
        http, None, CONFIG, clock, organisations=FakeCheckSides({}), provider_http=http
    )

    findings = await checker.check_group(GROUP, [GROUP], organisation="demo")

    assert findings is None  # the admin's run shows ``platform.not_configured`` for it
    own_only, _ = _own_checker(Platforms(), installation=False)
    assert (
        await own_only.check_group(
            replace(GROUP, organisation_id=2), [GROUP], organisation="andere"
        )
        is None
    )


@pytest.mark.usefixtures("wxcc_ok")
async def test_with_only_its_contact_center_its_own_the_installations_webex_side_is_checked() -> (
    None
):
    """Meetings through the installation, tasks through the organisation's own contact center."""
    platforms = Platforms()
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    own = {GROUP.organisation_id: group_check.WxccSide(tokens, WXCC, None)}
    checker = PlatformChecker(
        http, tokens, CONFIG, clock, organisations=FakeCheckSides({}, own), provider_http=http
    )

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo") or [])

    assert codes["webhooks.webex_ok"] is CheckStatus.OK  # the installation's Webex side
    assert codes["webhooks.organisation_unchecked"] is CheckStatus.WARN  # its own contact center
    assert "webhooks.wxcc_ok" not in codes
    assert not [r for r in platforms.requests if str(r.url) == f"{BASE}/webhooks/wxcc"]
    # Its contact center cannot sign in yet: no dispatcher, so no probe, and the check says so.
    assert codes["wxcc.probe.no_dispatcher"] is CheckStatus.SKIPPED


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_join_link_is_visited_through_the_guarded_client_not_the_plain_one() -> None:
    # The probe meeting's link comes from the host an organisation typed in the portal, so it may
    # name any address: the visit goes where the platform calls go (ADR 0124 point 12).
    platforms, clock = Platforms(), FixedClock(NOW)
    tokens, plain = webex_client(platforms, clock)
    visited: list[httpx.Request] = []

    def guarded(request: httpx.Request) -> httpx.Response:
        if request.url.host == "w.example":
            visited.append(request)
            return httpx.Response(200, headers={"location": "https://w.example/j?launchApp=true"})
        return plain._transport.handle_request(request)  # type: ignore[attr-defined,no-any-return]

    provider = httpx.AsyncClient(transport=httpx.MockTransport(guarded))
    checker = PlatformChecker(
        plain,
        tokens,
        CONFIG,
        clock,
        uses_page=call_page_rule(lambda: False),
        provider_http=provider,
    )

    await checker.check_group(GROUP, [GROUP], organisation="demo")

    assert [r.url.path for r in visited] == ["/j"]
    assert [r for r in _gets(platforms) if r.url.path == "/j"] == []


async def test_its_own_webhook_addresses_are_checked_with_its_own_connection() -> None:
    """ADR 0131 point 13: the registrations and delivery of the organisation's own address."""
    platforms = Platforms()
    platforms.hooks = [
        {**hook, "targetUrl": f"{BASE}/webhooks/webex/demo"} for hook in platforms.hooks
    ]
    checker, _ = _own_checker(platforms, own_webhooks=True)

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo") or [])

    assert codes["webhooks.webex_ok"] is CheckStatus.OK
    assert codes["webhooks.delivery_ok"] is CheckStatus.OK
    assert "webhooks.organisation_unchecked" not in codes
    listed = [r for r in platforms.requests if str(r.url).startswith(f"{WEBEX}/webhooks")]
    assert {r.headers["authorization"] for r in listed} == {"Bearer org-token"}
    posted = {str(r.url) for r in platforms.requests if str(r.url).startswith(BASE)}
    assert f"{BASE}/webhooks/webex/demo" in posted
    assert f"{BASE}/webhooks/webex" not in posted


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_installations_registration_does_not_count_for_its_own_address() -> None:
    platforms = Platforms()  # every webhook points at the installation's address
    checker, _ = _own_checker(platforms, own_webhooks=True)

    codes = _codes(await checker.check_group(GROUP, [GROUP], organisation="demo") or [])

    assert codes.get("webhooks.webex_ok") is not CheckStatus.OK


# --- a conversation task (ADR 0123 step 7d) -------------------------------------------------

CONVERSATION = replace(
    GROUP,
    join_client=JoinClient.EMBEDDED,
    contact_center=webex_routing(
        "chat@example.video", "acme-chat", task_kind=TaskKind.CONVERSATION
    ),
)
MESSAGES = f"{BASE}/webhooks/contact-center/webex_cc/demo/messages"
CHAT_EVENTS = ["task-message:appended", "task-message:append-failed"]


@pytest.fixture
def conversation_chain(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The conversation's chain answers one OK line; each call's arguments are kept."""
    calls: list[dict[str, Any]] = []

    async def lines(*args: object, **kwargs: Any) -> list[CheckResult]:
        calls.append({"routing": args[4], **kwargs})
        return [CheckResult("[balie] flow queues", None, True, "ok", code="conversation.queues.ok")]

    monkeypatch.setattr(group_check, "conversation_lines", lines)
    return calls


def _conversation_checker(
    platforms: Platforms,
    *,
    page: bool = True,
    message_secret: str | None = WXCC_SECRET,
    wxcc_secret: str | None = WXCC_SECRET,
) -> tuple[PlatformChecker, FakeDispatcher]:
    """The checker of a group on its organisation's own contact center, with its own addresses.

    The receiver checks the message address's signature under ``WXCC_SECRET``.
    """
    clock = FixedClock(NOW)
    tokens, http = webex_client(platforms, clock)
    dispatcher = FakeDispatcher()
    own = organisation_targets(
        BASE,
        "demo",
        WEBEX,
        WXCC,
        webex_secret=None,
        wxcc_secret=wxcc_secret,
        message_secret=message_secret,
    )
    checker = PlatformChecker(
        http,
        None,
        CONFIG,
        clock,
        dispatcher=dispatcher,
        probes=FakeProbes(),
        probe_timeout=lambda: timedelta(0),
        sleep=_no_sleep,
        uses_page=call_page_rule(lambda: page),
        organisations=FakeCheckSides({}, {1: group_check.WxccSide(tokens, WXCC, dispatcher)}),
        webhooks=FakeWebhookSides(WebhookSide(own, None, AuthorizedClient(http, tokens))),
        provider_http=http,
    )
    return checker, dispatcher


def _own_subscription(platforms: Platforms, events: list[str]) -> None:
    platforms.subscriptions = [
        {
            **_subscriptions()[0],
            "destinationUrl": f"{BASE}/webhooks/contact-center/webex_cc/demo",
            "eventTypes": events,
        }
    ]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_conversation_walks_its_own_chain_and_sends_no_probe(
    conversation_chain: list[dict[str, Any]],
) -> None:
    platforms = Platforms()
    _own_subscription(platforms, [*_subscriptions()[0]["eventTypes"], *CHAT_EVENTS])
    checker, dispatcher = _conversation_checker(platforms)

    codes = _codes(
        await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []
    )

    assert codes["wxcc.conversation.queues.ok"] is CheckStatus.OK
    assert not [c for c in codes if c.startswith(("wxcc.channel.", "wxcc.probe."))]
    assert dispatcher.items == []
    [call] = conversation_chain
    assert call["message_url"] == MESSAGES
    assert call["routing"].channel == "acme-chat"
    assert call["session_days"] == 7
    # Links 3 and 4 in the webhooks area: the subscription holds the message events and the
    # message address takes the signed test message and refuses the wrongly signed one.
    assert codes["webhooks.wxcc_ok"] is CheckStatus.OK
    assert "webhooks.wxcc_no_messages" not in codes
    assert codes["webhooks.delivery_ok"] is CheckStatus.OK
    sent = [r for r in platforms.requests if str(r.url) == MESSAGES]
    assert len(sent) == 2
    assert json.loads(sent[0].content)["type"] == "task-message:append-failed"


@pytest.mark.usefixtures("wxcc_ok", "conversation_chain")
async def test_link_4_a_subscription_without_the_message_events_is_a_warning() -> None:
    platforms = Platforms()
    _own_subscription(platforms, _subscriptions()[0]["eventTypes"])
    checker, _ = _conversation_checker(platforms)

    found = await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []

    [lacking] = [f for f in found if f.code == "webhooks.wxcc_no_messages"]
    assert lacking.status is CheckStatus.WARN
    assert dict(lacking.params) == {"events": ", ".join(CHAT_EVENTS)}
    assert _codes(found)["webhooks.wxcc_ok"] is CheckStatus.OK  # it does deliver task events


@pytest.mark.usefixtures("wxcc_ok", "conversation_chain")
async def test_link_4_without_any_subscription_the_message_events_are_missing_too() -> None:
    """The subscription a conversation needs lacks both its task and its message events."""
    platforms = Platforms()
    platforms.subscriptions = []
    checker, _ = _conversation_checker(platforms)

    found = await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []

    assert _codes(found)["webhooks.wxcc_missing"] is CheckStatus.FAIL
    [lacking] = [f for f in found if f.code == "webhooks.wxcc_no_messages"]
    assert dict(lacking.params) == {"events": ", ".join(CHAT_EVENTS)}


@pytest.mark.usefixtures("wxcc_ok", "conversation_chain")
async def test_link_3_a_message_address_that_refuses_the_signed_test_fails() -> None:
    platforms = Platforms()
    _own_subscription(platforms, [*_subscriptions()[0]["eventTypes"], *CHAT_EVENTS])
    checker, _ = _conversation_checker(platforms, message_secret="another-secret-than-the-web's")

    found = await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []

    failed = [f for f in found if f.code == "webhooks.delivery_failed"]
    assert [dict(f.params) for f in failed] == [
        {
            "endpoint": "/webhooks/contact-center/webex_cc/demo/messages",
            "outcome": "signature_refused",
        }
    ]


@pytest.mark.usefixtures("wxcc_ok", "conversation_chain")
async def test_link_3_without_a_message_secret_nothing_is_sent_to_it_and_it_fails() -> None:
    platforms = Platforms()
    checker, _ = _conversation_checker(platforms, message_secret=None)

    codes = _codes(
        await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []
    )

    assert codes["webhooks.no_message_secret"] is CheckStatus.FAIL
    assert not [r for r in platforms.requests if str(r.url) == MESSAGES]


@pytest.mark.usefixtures("wxcc_ok", "conversation_chain")
async def test_a_form_service_sends_nothing_to_the_message_address() -> None:
    """A work item's check is unchanged: no message events asked, no test message sent."""
    platforms = Platforms()
    _own_subscription(platforms, _subscriptions()[0]["eventTypes"])
    checker, dispatcher = _conversation_checker(platforms)
    form = replace(CONVERSATION, contact_center=webex_routing("chat@example.video", "acme-chat"))

    codes = _codes(await checker.check_group(form, [form], organisation="demo") or [])

    assert "webhooks.wxcc_no_messages" not in codes
    assert not [r for r in platforms.requests if str(r.url) == MESSAGES]
    assert [item.kind for item in dispatcher.items] == ["probe"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_while_the_call_page_is_off_a_conversation_service_keeps_the_work_items_chain(
    conversation_chain: list[dict[str, Any]],
) -> None:
    """``conversation`` is in force only with the call page: otherwise a work item is made."""
    checker, dispatcher = _conversation_checker(Platforms(), page=False)

    codes = _codes(
        await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []
    )

    assert conversation_chain == []
    assert not [c for c in codes if c.startswith("wxcc.conversation.")]
    assert [item.kind for item in dispatcher.items] == ["probe"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_conversation_on_the_installations_connection_has_no_message_address(
    conversation_chain: list[dict[str, Any]],
) -> None:
    clock = FixedClock(NOW)
    tokens, http = webex_client(Platforms(), clock)
    checker = PlatformChecker(
        http, tokens, CONFIG, clock, uses_page=call_page_rule(lambda: True), provider_http=http
    )

    await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo")

    [call] = conversation_chain
    assert call["message_url"] is None


@pytest.mark.usefixtures("wxcc_ok", "conversation_chain")
async def test_without_an_expected_subscription_no_message_events_are_asked() -> None:
    """Before the contact center's webhook secret is made no subscription is expected at all."""
    platforms = Platforms()
    _own_subscription(platforms, _subscriptions()[0]["eventTypes"])
    checker, _ = _conversation_checker(platforms, wxcc_secret=None)

    codes = _codes(
        await checker.check_group(CONVERSATION, [CONVERSATION], organisation="demo") or []
    )

    assert "webhooks.wxcc_no_messages" not in codes


ACCOUNT = TrialAccount("trial@example.nl", "trial.webex.com")
KEPT = {"enableAutomaticLock": True, "automaticLockMinutes": 0, "siteUrl": "trial.webex.com"}


@pytest.mark.usefixtures("wxcc_ok")
async def test_the_trial_probe_is_made_on_the_organisations_trial_account() -> None:
    platforms = Platforms()
    platforms.trial_stored = KEPT

    findings = await _checker(platforms, account=ACCOUNT).check_group(
        GROUP, [GROUP], organisation="demo"
    )

    booking, trial = (
        json.loads(r.content)
        for r in platforms.requests
        if r.method == "POST" and str(r.url) == f"{WEBEX}/meetings"
    )
    assert (booking["hostEmail"], "siteUrl" in booking) == (HOST, False)
    assert booking["unlockedMeetingJoinSecurity"] == "allowJoinWithLobby"
    assert (trial["hostEmail"], trial["siteUrl"]) == ("trial@example.nl", "trial.webex.com")
    ok = next(f for f in findings if f.code == "webex.trial_ok")
    assert ok.params == (("host", "trial@example.nl"),)
    deleted = [
        r.url.params["hostEmail"]
        for r in platforms.requests
        if r.method == "DELETE" and r.url.path.startswith("/v1/meetings/")
    ]
    assert deleted == [HOST, "trial@example.nl"]
    # Its events tell that the participant entered, so its missing webhooks are reported, by name.
    missing = next(f for f in findings if f.code == "webhooks.webex_missing")
    assert missing.status is CheckStatus.WARN
    assert "meetingParticipants/joined [trial@example.nl]" in dict(missing.params)["events"]
    assert HOST not in dict(missing.params)["events"]


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_trial_account_whose_site_does_not_lock_is_a_warning() -> None:
    platforms = Platforms()
    platforms.trial_stored = {"automaticLockMinutes": 10}

    findings = await _checker(platforms, account=ACCOUNT).check_group(
        GROUP, [GROUP], organisation="demo"
    )

    found = next(f for f in findings if f.code == "webex.trial_not_isolated")
    assert found.status is CheckStatus.WARN
    assert dict(found.params)["stored"] == "automaticLockMinutes=10"
    assert "webex.trial_ok" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_does_not_say_whether_it_locks_is_never_called_fine() -> None:
    findings = await _checker(Platforms(), account=ACCOUNT).check_group(
        GROUP, [GROUP], organisation="demo"
    )

    found = next(f for f in findings if f.code == "webex.trial_isolation_unknown")
    assert found.status is CheckStatus.WARN
    assert dict(found.params)["stored"] == "enableAutomaticLock, automaticLockMinutes, siteUrl"
    assert "webex.trial_ok" not in _codes(findings)


@pytest.mark.usefixtures("wxcc_ok")
async def test_a_site_that_keeps_the_lobby_and_not_the_lock_shows_both() -> None:
    platforms = Platforms()
    platforms.trial_stored = {**LOBBY, **KEPT, "enableAutomaticLock": False}

    codes = _codes(
        await _checker(platforms, account=ACCOUNT).check_group(GROUP, [GROUP], organisation="demo")
    )

    assert {"webex.trial_lobby", "webex.trial_not_isolated"} <= codes.keys()
