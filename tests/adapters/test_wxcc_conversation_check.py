"""The group check's chain of a conversation task, link by link (ADR 0123 step 7d).

The tenant is ``FakeTenant``, which answers as Cisco's reference describes; the conversation's
objects are those *Apply* makes (``wxcc_provisioning``) and OpenPlanner's own messaging flow
(``wxcc_sample_flow``). OpenPlanner's message address is a receiver that checks WxCC's signature.
"""

import hashlib
import hmac
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.adapters import group_check
from app.adapters.diagnostics import CheckResult
from app.adapters.group_check import PlatformChecker, WxccSide
from app.adapters.webhook_checks import WebhookSide, organisation_targets
from app.adapters.webhooks import SELFTEST_PREFIX, WXCC_MESSAGES, is_self_test
from app.adapters.wxcc_config import REGION_CHECK
from app.adapters.wxcc_conversation_check import (
    ConversationTargets,
    Staff,
    conversation_findings,
    flow_path,
    read_conversation,
)
from app.adapters.wxcc_sample_flow import Route, sample_flow
from app.domain.call_client import call_page_rule
from app.domain.checks import CheckStatus, Finding
from app.domain.contact_center import TaskKind
from app.domain.scheduling import JoinClient
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import (
    FakeCheckSides,
    FakeDispatcher,
    FakeOrganisationWebhooks,
    FakeProbes,
)
from tests.fakes.tokens import webex_client
from tests.fakes.wxcc_config_api import ORG, TOKEN, FakeTenant
from tests.support.domain import make_group, webex_routing

HOST = "https://api.wxcc-eu2.cisco.com"
BASE = "https://op.example.nl"
ORGANISATION = "demo"
CHANNEL = "acme-openplanner-chat"
ADDRESS = "chat@voorbeeld.nl"
QUEUE = "acme_openplanner_balie"
MESSAGE_SECRET = "message-secret-0123456789abcdef"  # noqa: S105 - test value
WXCC_SECRET = "wxcc-secret-0123456789abcdef"  # noqa: S105 - test value
MESSAGES = WXCC_MESSAGES.messages_path(ORGANISATION)
SUBSCRIPTION = f"{BASE}/webhooks/contact-center/webex_cc/{ORGANISATION}"
ALL_EVENTS = [
    "task:new",
    "task:connected",
    "task:ended",
    "task:failed",
    "task-message:appended",
    "task-message:append-failed",
]
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def conversation_tenant() -> FakeTenant:
    """A tenant with the whole chain of a conversation, as *Apply* makes it, in order."""
    tenant = FakeTenant()
    channel = tenant.add("channel", name=CHANNEL, channelType="CUSTOM_MESSAGING")
    asset = tenant.add(
        "asset",
        name="acme_openplanner_chat",
        channelId=channel["id"],
        businessAddress=ADDRESS,
        webhookConfig={"webhookUrl": f"{BASE}{MESSAGES}", "webhookSecret": "never-read"},
    )
    profile = tenant.add("multimedia-profile", name="acme_openplanner", customMessaging=2)
    team = tenant.add("team", name="acme_balie", multiMediaProfileId=profile["id"])
    queue = tenant.add(
        "contact-service-queue",
        name=QUEUE,
        channelType="CUSTOM_MESSAGING",
        callDistributionGroups=[{"agentGroups": [{"teamId": team["id"]}], "order": 1}],
    )
    flow = sample_flow(
        "acme_openplanner_chat_flow",
        [Route("balie", QUEUE)],
        None,
        {QUEUE: queue["id"]},
        [(channel["id"], CHANNEL)],
        TaskKind.CONVERSATION,
    )
    tenant.flows["fl-chat"] = flow
    tenant.add(
        "entry-point",
        name="acme_openplanner_chat",
        channelType="CUSTOM_MESSAGING",
        channelAssetId=asset["id"],
        flowId="fl-chat",
        active=True,
    )
    tenant.add(
        "user",
        firstName="Jan",
        email="jan@voorbeeld.nl",
        teamIds=[team["id"]],
        multimediaProfileId=None,
    )
    tenant.subscriptions = [
        {"destinationUrl": SUBSCRIPTION, "eventTypes": ALL_EVENTS, "status": "active"}
    ]
    tenant.sessions = {team["id"]: [{"channelInfo": [{"channelType": "customMessaging"}]}]}
    return tenant


class Network:
    """The tenant, the token endpoint and OpenPlanner's own addresses behind one transport."""

    def __init__(self, tenant: FakeTenant, message_secret: str = MESSAGE_SECRET) -> None:
        self.tenant = tenant
        self.message_secret = message_secret
        self.received: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3600})
        if str(request.url).startswith(BASE):
            self.received.append(request)
            secret = self.message_secret if request.url.path == MESSAGES else WXCC_SECRET
            expected = hmac.new(secret.encode(), request.content, hashlib.sha256).hexdigest()
            signed = hmac.compare_digest(expected, request.headers.get("x-webexcc-signature", ""))
            return httpx.Response(204 if signed else 401)
        return self.tenant.transport().handle_request(request)


def targets(**changes: Any) -> ConversationTargets:
    """The service's names and the organisation's own addresses, with ``changes``."""
    base = ConversationTargets(
        channel=CHANNEL,
        business_address=ADDRESS,
        wxcc_base_url=HOST,
        webhook_base=BASE,
        subscription=SUBSCRIPTION,
        message_path=MESSAGES,
        message_secret=MESSAGE_SECRET,
    )
    return replace(base, **changes)


async def findings(
    tenant: FakeTenant, chain: ConversationTargets | None = None, network: Network | None = None
) -> dict[str, Finding]:
    """Run the chain against ``tenant``; return the findings by code."""
    route = network or Network(tenant)
    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        found = await conversation_findings(
            http, TOKEN, HOST, ORG, chain or targets(), now=NOW, session_days=7
        )
    return {f.code.removeprefix("wxcc.conversation."): f for f in found}


def statuses(found: dict[str, Finding]) -> dict[str, CheckStatus]:
    return {code: f.status for code, f in found.items()}


async def test_a_complete_chain_reports_every_link_ok_and_makes_nothing() -> None:
    tenant = conversation_tenant()

    found = await findings(tenant)

    assert statuses(found) == {
        "feature.ok": CheckStatus.OK,
        "channel.ok": CheckStatus.OK,
        "asset.ok": CheckStatus.OK,
        "entry.ok": CheckStatus.OK,
        "address.ok": CheckStatus.OK,
        "delivery.ok": CheckStatus.OK,
        "subscription.ok": CheckStatus.OK,
        "flow.ok": CheckStatus.OK,
        "team.ok": CheckStatus.OK,
        "staff.ok": CheckStatus.OK,
        "sessions.ok": CheckStatus.OK,
    }
    assert dict(found["team.ok"].params) == {"queue": QUEUE, "teams": "acme_balie"}
    # Read only: the one create is a body no platform can take, and nothing was written.
    assert tenant.tasks == [{"channelType": "customMessaging"}]
    assert tenant.writes == []


async def test_link_1_a_contact_center_without_the_messaging_feature_fails() -> None:
    tenant = conversation_tenant()
    tenant.task_status = 403

    found = await findings(tenant)

    assert found["feature.off"].status is CheckStatus.FAIL


async def test_link_1_an_answer_that_says_nothing_is_a_warning_not_an_ok() -> None:
    tenant = conversation_tenant()
    tenant.task_status = 500

    found = await findings(tenant)

    assert found["feature.unknown"].status is CheckStatus.WARN
    assert dict(found["feature.unknown"].params) == {"status": "500"}


async def test_link_2_a_work_item_channel_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["channel"][0]["channelType"] = "WORK_ITEM"

    found = await findings(tenant)

    assert found["channel.wrong_type"].status is CheckStatus.FAIL
    assert dict(found["channel.wrong_type"].params) == {"channel": CHANNEL, "type": "WORK_ITEM"}


async def test_link_2_without_an_asset_for_the_address_the_chain_stops_there() -> None:
    tenant = conversation_tenant()
    tenant.objects["asset"][0]["businessAddress"] = "other@voorbeeld.nl"

    found = await findings(tenant)

    assert found["asset.missing"].status is CheckStatus.FAIL
    assert not {"entry.ok", "flow.ok", "team.ok", "staff.ok"} & found.keys()


async def test_link_2_an_entry_point_that_is_switched_off_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["entry-point"][0]["active"] = False

    found = await findings(tenant)

    assert found["entry.inactive"].status is CheckStatus.FAIL


async def test_link_3_an_asset_that_delivers_elsewhere_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["asset"][0]["webhookConfig"]["webhookUrl"] = "https://www.voorbeeld.nl/hook"

    found = await findings(tenant)

    assert found["address.other"].status is CheckStatus.FAIL
    assert dict(found["address.other"].params)["address"] == f"{BASE}{MESSAGES}"


async def test_link_3_an_address_that_refuses_the_signed_test_message_fails() -> None:
    tenant = conversation_tenant()
    network = Network(tenant, message_secret="another-secret-in-the-web-container")

    found = await findings(tenant, network=network)

    assert found["delivery.failed"].status is CheckStatus.FAIL
    assert dict(found["delivery.failed"].params)["outcome"] == "signature_refused"
    # A signed and a wrongly signed test went to the message address only.
    assert [r.url.path for r in network.received] == [MESSAGES, MESSAGES]


async def test_link_3_without_a_message_secret_nothing_is_sent_and_it_fails() -> None:
    tenant = conversation_tenant()
    network = Network(tenant)

    found = await findings(tenant, targets(message_secret=None), network)

    assert found["delivery.no_secret"].status is CheckStatus.FAIL
    assert network.received == []


async def test_link_3_on_the_installations_connection_there_is_no_message_address() -> None:
    found = await findings(conversation_tenant(), targets(message_path=None, message_secret=None))

    assert found["address.no_connection"].status is CheckStatus.FAIL
    assert "delivery.ok" not in found


async def test_the_test_message_is_recognised_as_a_test_at_the_message_address() -> None:
    payload = {
        "type": "task-message:append-failed",
        "comciscotimestamp": 1,
        "data": {"taskId": f"{SELFTEST_PREFIX}abc"},
    }

    assert is_self_test(WXCC_MESSAGES, payload)
    assert not is_self_test(WXCC_MESSAGES, {**payload, "data": {"taskId": "task-1"}})


async def test_link_4_a_subscription_without_the_message_events_is_a_warning() -> None:
    tenant = conversation_tenant()
    tenant.subscriptions[0]["eventTypes"] = ALL_EVENTS[:4]

    found = await findings(tenant)

    assert found["subscription.no_messages"].status is CheckStatus.WARN
    assert dict(found["subscription.no_messages"].params) == {
        "events": "task-message:appended, task-message:append-failed"
    }


async def test_link_4_a_subscription_at_another_address_fails() -> None:
    tenant = conversation_tenant()
    tenant.subscriptions[0]["destinationUrl"] = f"{BASE}/webhooks/wxcc"

    found = await findings(tenant)

    assert found["subscription.missing"].status is CheckStatus.FAIL


def _greeting_first(queue_id: str) -> dict[str, Any]:
    """A flow that greets and waits for a first message before it queues (Cisco's sample)."""
    activities = {
        "s": {"name": "NewContact", "properties": {"activityName": "NewContact"}},
        "g": {"name": "Greeting", "properties": {"activityName": "SendCustomMessage"}},
        "q": {"name": "Queue", "properties": {"activityName": "queue-contact", "q": queue_id}},
    }
    links = [
        {"sourceActivityId": "s", "targetActivityId": "g"},
        {"sourceActivityId": "g", "targetActivityId": "q"},
    ]
    return {"process": {"activities": activities, "links": links}}


async def test_link_5_a_flow_that_sends_a_message_before_the_queue_fails() -> None:
    tenant = conversation_tenant()
    tenant.flows["fl-chat"] = _greeting_first(tenant.objects["contact-service-queue"][0]["id"])

    found = await findings(tenant)

    assert found["flow.messages_first"].status is CheckStatus.FAIL
    assert "team.ok" not in found


async def test_link_5_a_flow_that_queues_to_a_work_item_queue_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["contact-service-queue"][0]["channelType"] = "WORK_ITEM"

    found = await findings(tenant)

    assert found["flow.wrong_queue"].status is CheckStatus.FAIL


async def test_link_5_a_flow_in_another_shape_is_a_warning_not_an_ok() -> None:
    tenant = conversation_tenant()
    tenant.flows["fl-chat"] = {"nodes": [{"properties": {"activityName": "queue-contact"}}]}

    found = await findings(tenant)

    assert found["flow.unknown"].status is CheckStatus.WARN


async def test_link_6_a_queue_without_a_team_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["contact-service-queue"][0]["callDistributionGroups"] = []

    found = await findings(tenant)

    assert found["team.missing"].status is CheckStatus.FAIL
    assert dict(found["team.missing"].params) == {"queue": QUEUE}
    assert "staff.ok" not in found


async def test_link_7_staff_whose_profile_takes_no_conversation_fail() -> None:
    tenant = conversation_tenant()
    tenant.objects["multimedia-profile"][0]["customMessaging"] = 0

    found = await findings(tenant)

    assert found["staff.no_capacity"].status is CheckStatus.FAIL


async def test_link_7_an_own_profile_counts_before_the_teams() -> None:
    tenant = conversation_tenant()
    tenant.objects["multimedia-profile"][0]["customMessaging"] = 0
    own = tenant.add("multimedia-profile", name="own", customMessaging=1)
    tenant.objects["user"][0]["multimediaProfileId"] = own["id"]

    found = await findings(tenant)

    assert dict(found["staff.ok"].params)["count"] == "1"


async def test_link_7_no_session_logged_in_to_the_channel_is_a_warning() -> None:
    tenant = conversation_tenant()
    team = tenant.objects["team"][0]["id"]
    tenant.sessions = {team: [{"channelInfo": [{"channelType": "telephony"}]}]}

    found = await findings(tenant)

    assert found["sessions.none"].status is CheckStatus.WARN
    assert dict(found["sessions.none"].params)["days"] == "7"


async def test_link_7_a_refused_search_is_a_warning_not_an_ok() -> None:
    tenant = conversation_tenant()
    tenant.search_status = 403

    found = await findings(tenant)

    assert found["sessions.unknown"].status is CheckStatus.WARN


async def test_link_7_an_unreadable_staff_listing_is_a_warning() -> None:
    tenant = conversation_tenant()
    tenant.forbidden.add("user")

    found = await findings(tenant)

    assert found["staff.unknown"].status is CheckStatus.WARN


async def test_staff_are_kept_by_their_teams_and_profile_only() -> None:
    tenant = conversation_tenant()
    async with httpx.AsyncClient(transport=tenant.transport()) as http:
        config = await read_conversation(
            http, TOKEN, HOST, ORG, wxcc_base_url=HOST, now=NOW, session_days=7
        )

    assert config.staff == (Staff((tenant.objects["team"][0]["id"],), None),)
    assert "never-read" not in repr(config)
    assert "jan@voorbeeld.nl" not in repr(config)


def test_openplanners_own_messaging_flow_queues_at_once() -> None:
    doc = sample_flow("f", [Route("balie", QUEUE)], None, kind=TaskKind.CONVERSATION)

    path = flow_path(doc)

    assert path.readable
    assert not path.message_first
    assert path.queue_steps == 1
    assert QUEUE in path.queue_strings


def test_a_message_step_after_the_queue_is_no_message_first() -> None:
    doc = _greeting_first("q-1")
    doc["process"]["links"] = [
        {"sourceActivityId": "s", "targetActivityId": "q"},
        {"sourceActivityId": "q", "targetActivityId": "g"},
    ]

    assert not flow_path(doc).message_first


# The group check: the conversation's chain replaces the work item's for such a service.

CONVERSATION_GROUP = make_group(
    id=1,
    organisation_id=1,
    slug="balie",
    name="Balie",
    join_client=JoinClient.EMBEDDED,
    contact_center=webex_routing(ADDRESS, CHANNEL, task_kind=TaskKind.CONVERSATION),
)


async def _no_wait(_: float) -> None:
    """Do not wait between looks at the probe registry."""


def _checker(
    network: Network, *, page: bool, dispatcher: FakeDispatcher, monkeypatch: pytest.MonkeyPatch
) -> PlatformChecker:
    """The group check on the organisation's own contact center with its own addresses."""

    async def region(*_: object) -> tuple[CheckResult, str, str]:
        line = CheckResult(
            REGION_CHECK, 200, True, "ok", code="region.ok", params=(("host", HOST),)
        )
        return line, HOST, ORG

    monkeypatch.setattr(group_check, "region_check", region)
    clock = FixedClock(NOW)
    tokens, http = webex_client(network, clock)
    own = organisation_targets(
        BASE,
        ORGANISATION,
        "https://webexapis.example/v1",
        HOST,
        webex_secret=None,
        wxcc_secret=WXCC_SECRET,
        message_secret=MESSAGE_SECRET,
    )
    return PlatformChecker(
        http,
        None,
        own,
        clock,
        dispatcher=dispatcher,
        probes=FakeProbes(),
        probe_timeout=lambda: timedelta(0),
        sleep=_no_wait,
        uses_page=call_page_rule(lambda: page),
        organisations=FakeCheckSides({}, {1: WxccSide(tokens, HOST, dispatcher)}),
        webhooks=FakeOrganisationWebhooks(side=WebhookSide(own, None, None)),
    )


async def test_the_group_check_walks_the_conversations_chain_and_sends_no_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = FakeDispatcher()
    checker = _checker(
        Network(conversation_tenant()), page=True, dispatcher=dispatcher, monkeypatch=monkeypatch
    )

    found = await checker.check_group(
        CONVERSATION_GROUP, [CONVERSATION_GROUP], organisation=ORGANISATION
    )

    codes = {f.code: f.status for f in found}
    assert codes["wxcc.conversation.delivery.ok"] is CheckStatus.OK
    assert codes["wxcc.conversation.sessions.ok"] is CheckStatus.OK
    assert not [c for c in codes if c.startswith("wxcc.channel.") or c.startswith("wxcc.probe.")]
    assert dispatcher.items == []


async def test_while_the_call_page_is_off_the_work_items_chain_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``conversation`` is in force only with the call page: otherwise a form is made."""
    dispatcher = FakeDispatcher()
    checker = _checker(
        Network(conversation_tenant()), page=False, dispatcher=dispatcher, monkeypatch=monkeypatch
    )

    found = await checker.check_group(
        CONVERSATION_GROUP, [CONVERSATION_GROUP], organisation=ORGANISATION
    )

    codes = {f.code for f in found}
    assert not [c for c in codes if c.startswith("wxcc.conversation.")]
    assert "wxcc.channel.wrong_type" in codes  # the work item's chain, on a messaging channel
    assert [item.kind for item in dispatcher.items] == ["probe"]
