"""The chain of a conversation task in the contact center, link by link (ADR 0123 step 7d).

The tenant is ``FakeTenant``, which answers as Cisco's reference describes; the conversation's
objects are those *Apply* makes (``wxcc_provisioning``) and OpenPlanner's own messaging flow
(``wxcc_sample_flow``). Links 3 (the signed test message) and 4 (the subscription's message
events) are the group check's webhooks area: ``tests/adapters/test_group_check.py``.
"""

from datetime import UTC, datetime
from typing import Any

import httpx

from app.adapters.diagnostics import CheckResult
from app.adapters.webhooks import SELFTEST_PREFIX, WXCC_MESSAGES, is_self_test
from app.adapters.wxcc_config import GroupRouting
from app.adapters.wxcc_conversation_check import (
    Staff,
    conversation_lines,
    flow_path,
    read_conversation,
)
from app.adapters.wxcc_sample_flow import Route, as_api_document, sample_flow
from app.domain.contact_center import TaskKind
from tests.fakes.wxcc_config_api import ORG, TOKEN, FakeTenant

HOST = "https://api.wxcc-eu2.cisco.com"
CHANNEL = "acme-openplanner-chat"
ADDRESS = "chat@voorbeeld.nl"
QUEUE = "acme_openplanner_balie"
MESSAGE_URL = f"https://op.example.nl{WXCC_MESSAGES.messages_path('demo')}"
ROUTING = GroupRouting("balie", CHANNEL, ADDRESS, "balie")
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
OK, WARN, FAIL = "ok", "warn", "fail"


def conversation_tenant() -> FakeTenant:
    """A tenant with the whole chain of a conversation, as *Apply* makes it, in order."""
    tenant = FakeTenant()
    channel = tenant.add("channel", name=CHANNEL, channelType="CUSTOM_MESSAGING")
    asset = tenant.add(
        "asset",
        name="acme_openplanner_chat",
        channelId=channel["id"],
        businessAddress=ADDRESS,
        webhookConfig={"webhookUrl": MESSAGE_URL, "webhookSecret": "never-read"},
    )
    profile = tenant.add("multimedia-profile", name="acme_openplanner", customMessaging=2)
    team = tenant.add("team", name="acme_balie", multiMediaProfileId=profile["id"])
    queue = tenant.add(
        "contact-service-queue",
        name=QUEUE,
        channelType="CUSTOM_MESSAGING",
        callDistributionGroups=[{"agentGroups": [{"teamId": team["id"]}], "order": 1}],
    )
    tenant.flows["fl-chat"] = as_api_document(
        sample_flow(
            "acme_openplanner_chat_flow",
            [Route("balie", QUEUE)],
            None,
            {QUEUE: queue["id"]},
            [(channel["id"], CHANNEL)],
            TaskKind.CONVERSATION,
        )
    )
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
    tenant.sessions = {team["id"]: [{"channelInfo": [{"channelType": "customMessaging"}]}]}
    return tenant


def _state(line: CheckResult) -> str:
    """The finding's status the group check gives a line (``group_check._status``)."""
    return OK if line.ok else FAIL if line.required else WARN


async def lines(tenant: FakeTenant, message_url: str | None = MESSAGE_URL) -> dict[str, Any]:
    """Run the chain against ``tenant``; return each line by its code without the prefix."""
    async with httpx.AsyncClient(transport=tenant.transport()) as http:
        found = await conversation_lines(
            http,
            TOKEN,
            HOST,
            ORG,
            ROUTING,
            message_url=message_url,
            now=NOW,
            session_days=7,
        )
    assert all(line.code.startswith("conversation.") for line in found)
    return {line.code.removeprefix("conversation."): line for line in found}


def states(found: dict[str, CheckResult]) -> dict[str, str]:
    return {code: _state(line) for code, line in found.items()}


async def test_a_complete_chain_reports_every_link_ok_and_makes_nothing() -> None:
    tenant = conversation_tenant()

    found = await lines(tenant)

    assert states(found) == {
        "feature.unknown": WARN,
        "channel.ok": OK,
        "asset.ok": OK,
        "entry.ok": OK,
        "address.ok": OK,
        "queues.ok": OK,
        "team.ok": OK,
        "staff.ok": OK,
        "sessions.ok": OK,
    }
    assert dict(found["team.ok"].params) == {"queue": QUEUE, "teams": "acme_balie"}
    assert tenant.writes == []


async def test_the_check_sends_nothing_but_reads_to_the_tenant() -> None:
    """No POST, PUT, PATCH or DELETE; the Search API's GraphQL read is the one POST."""
    tenant = conversation_tenant()

    await lines(tenant)

    others = [(m, p) for m, p, _ in tenant.requests if m != "GET"]
    assert others == [("POST", "/search")]
    searches = [body for m, _, body in tenant.requests if m == "POST"]
    assert all(str(body["query"]).startswith("{agentSession(") for body in searches)
    assert not any("mutation" in str(body) for body in searches)


async def test_link_1_the_messaging_feature_is_never_read_and_points_to_control_hub() -> None:
    """No read API shows the feature, and the check never writes: always a warning."""
    found = await lines(conversation_tenant())

    assert _state(found["feature.unknown"]) == WARN
    assert "Control Hub" in found["feature.unknown"].hint


async def test_link_2_a_work_item_channel_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["channel"][0]["channelType"] = "WORK_ITEM"

    found = await lines(tenant)

    assert _state(found["channel.wrong_type"]) == FAIL
    assert dict(found["channel.wrong_type"].params) == {"channel": CHANNEL, "type": "WORK_ITEM"}


async def test_link_2_without_an_asset_for_the_address_the_chain_stops_there() -> None:
    tenant = conversation_tenant()
    tenant.objects["asset"][0]["businessAddress"] = "other@voorbeeld.nl"

    found = await lines(tenant)

    assert _state(found["asset.missing"]) == FAIL
    assert not {"entry.ok", "queues.ok", "team.ok", "staff.ok"} & found.keys()


async def test_link_2_a_work_item_entry_point_does_not_count() -> None:
    tenant = conversation_tenant()
    tenant.objects["entry-point"][0]["channelType"] = "WORK_ITEM"

    assert states(await lines(tenant))["entry.missing"] == FAIL


async def test_link_2_an_entry_point_that_is_switched_off_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["entry-point"][0]["active"] = False

    assert states(await lines(tenant))["entry.inactive"] == FAIL


async def test_link_3_an_asset_that_delivers_elsewhere_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["asset"][0]["webhookConfig"]["webhookUrl"] = "https://www.voorbeeld.nl/hook"

    found = await lines(tenant)

    assert _state(found["address.other"]) == FAIL
    assert dict(found["address.other"].params)["address"] == MESSAGE_URL


async def test_link_3_an_asset_that_shows_no_address_is_a_warning() -> None:
    tenant = conversation_tenant()
    del tenant.objects["asset"][0]["webhookConfig"]

    assert states(await lines(tenant))["address.unknown"] == WARN


async def test_link_3_on_the_installations_connection_there_is_no_message_address() -> None:
    found = await lines(conversation_tenant(), message_url=None)

    assert _state(found["address.no_connection"]) == FAIL


def test_the_test_message_is_recognised_as_a_test_at_the_message_address() -> None:
    payload = {
        "type": "task-message:append-failed",
        "comciscotimestamp": 1,
        "data": {"taskId": f"{SELFTEST_PREFIX}abc"},
    }

    assert is_self_test(WXCC_MESSAGES, payload)
    assert not is_self_test(WXCC_MESSAGES, {**payload, "data": {"taskId": "task-1"}})


def _greeting_first(queue_id: str) -> dict[str, Any]:
    """A flow that greets and waits for a first message before it queues (Cisco's sample)."""
    nodes = [
        {"name": "NewContact", "properties": {"activityName": "NewContact"}},
        {"name": "Greeting", "properties": {"activityName": "SendCustomMessage"}},
        {"name": "Queue", "properties": {"activityName": "queue-contact", "q": queue_id}},
    ]
    edges = [{"from": "NewContact", "to": "Greeting"}, {"from": "Greeting", "to": "Queue"}]
    return {"nodes": nodes, "edges": edges}


async def test_link_5_a_flow_that_sends_a_message_before_the_queue_fails() -> None:
    tenant = conversation_tenant()
    tenant.flows["fl-chat"] = _greeting_first(tenant.objects["contact-service-queue"][0]["id"])

    found = await lines(tenant)

    assert _state(found["flow.messages_first"]) == FAIL
    assert "team.ok" not in found


async def test_link_5_a_flow_that_queues_to_a_work_item_queue_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["contact-service-queue"][0]["channelType"] = "WORK_ITEM"

    found = await lines(tenant)

    assert _state(found["queues.wrong_type"]) == FAIL
    assert "team.ok" not in found


async def test_link_5_a_flow_in_another_shape_is_a_warning_not_an_ok() -> None:
    tenant = conversation_tenant()
    tenant.flows["fl-chat"] = {"nodes": [{"properties": {"activityName": "queue-contact"}}]}

    assert states(await lines(tenant))["flow.unknown"] == WARN


async def test_link_6_a_queue_without_a_team_fails() -> None:
    tenant = conversation_tenant()
    tenant.objects["contact-service-queue"][0]["callDistributionGroups"] = []

    found = await lines(tenant)

    assert _state(found["team.missing"]) == FAIL
    assert dict(found["team.missing"].params) == {"queue": QUEUE}
    assert "staff.ok" not in found


async def test_link_7_staff_whose_profile_takes_no_conversation_fail() -> None:
    tenant = conversation_tenant()
    tenant.objects["multimedia-profile"][0]["customMessaging"] = 0

    assert states(await lines(tenant))["staff.no_capacity"] == FAIL


async def test_link_7_an_own_profile_counts_before_the_teams() -> None:
    tenant = conversation_tenant()
    tenant.objects["multimedia-profile"][0]["customMessaging"] = 0
    own = tenant.add("multimedia-profile", name="own", customMessaging=1)
    tenant.objects["user"][0]["multimediaProfileId"] = own["id"]

    found = await lines(tenant)

    assert dict(found["staff.ok"].params)["count"] == "1"


async def test_link_7_no_session_logged_in_to_the_channel_is_a_warning() -> None:
    tenant = conversation_tenant()
    team = tenant.objects["team"][0]["id"]
    tenant.sessions = {team: [{"channelInfo": [{"channelType": "telephony"}]}]}

    found = await lines(tenant)

    assert _state(found["sessions.none"]) == WARN
    assert dict(found["sessions.none"].params)["days"] == "7"


async def test_link_7_a_refused_search_is_a_warning_not_an_ok() -> None:
    tenant = conversation_tenant()
    tenant.search_status = 403

    assert states(await lines(tenant))["sessions.unknown"] == WARN


async def test_link_7_an_unreadable_staff_listing_is_a_warning() -> None:
    tenant = conversation_tenant()
    tenant.forbidden.add("user")

    assert states(await lines(tenant))["staff.unknown"] == WARN


async def test_staff_are_kept_by_their_teams_and_profile_only() -> None:
    tenant = conversation_tenant()
    async with httpx.AsyncClient(transport=tenant.transport()) as http:
        config = await read_conversation(http, TOKEN, HOST, ORG, now=NOW, session_days=7)

    assert config.staff == (Staff((tenant.objects["team"][0]["id"],), None),)
    assert "never-read" not in repr(config)
    assert "jan@voorbeeld.nl" not in repr(config)


def test_openplanners_own_messaging_flow_queues_at_once() -> None:
    doc = as_api_document(
        sample_flow("f", [Route("balie", QUEUE)], None, kind=TaskKind.CONVERSATION)
    )

    path = flow_path(doc)

    assert path.readable
    assert not path.message_first
    assert QUEUE in path.queue_strings


def test_a_message_step_after_the_queue_is_no_message_first() -> None:
    doc = _greeting_first("q-1")
    doc["edges"] = [{"from": "NewContact", "to": "Queue"}, {"from": "Queue", "to": "Greeting"}]

    assert not flow_path(doc).message_first


async def test_a_flow_shared_by_several_services_is_judged_on_the_services_own_queue() -> None:
    """The queue named after the routing value is the service's; another's team is not judged."""
    tenant = conversation_tenant()
    other = tenant.add(
        "contact-service-queue",
        name="acme_openplanner_loket",
        channelType="CUSTOM_MESSAGING",
        callDistributionGroups=[],
    )
    channel = tenant.objects["channel"][0]
    own = tenant.objects["contact-service-queue"][0]
    tenant.flows["fl-chat"] = as_api_document(
        sample_flow(
            "acme_openplanner_chat_flow",
            [Route("balie", QUEUE), Route("loket", other["name"])],
            None,
            {QUEUE: own["id"], other["name"]: other["id"]},
            [(channel["id"], CHANNEL)],
            TaskKind.CONVERSATION,
        )
    )

    found = await lines(tenant)

    assert _state(found["team.ok"]) == OK
    assert "team.missing" not in found


async def test_link_6_a_queue_listing_without_distribution_groups_is_unread_not_missing() -> None:
    tenant = conversation_tenant()
    del tenant.objects["contact-service-queue"][0]["callDistributionGroups"]

    found = await lines(tenant)

    assert _state(found["team.unknown"]) == WARN
    assert "team.missing" not in found


async def test_link_7_staff_without_an_own_or_team_profile_are_unread_not_incapable() -> None:
    """Their profile may be the site's, which the check does not read."""
    tenant = conversation_tenant()
    tenant.objects["team"][0]["multiMediaProfileId"] = None

    assert states(await lines(tenant))["staff.unknown"] == WARN


async def test_link_7_a_users_listing_without_teams_is_unread() -> None:
    tenant = conversation_tenant()
    del tenant.objects["user"][0]["teamIds"]

    assert states(await lines(tenant))["staff.unknown"] == WARN


async def test_link_7_sessions_partly_unread_and_otherwise_none_are_unread() -> None:
    """Two capable teams: one's sessions are read (none), the other's cannot be asked."""
    tenant = conversation_tenant()
    profile = tenant.objects["team"][0]["multiMediaProfileId"]
    second = tenant.add("team", name="acme_balie_2", multiMediaProfileId=profile)
    second["id"] = "not a safe id"  # never goes into a search query, so its sessions are unread
    tenant.objects["contact-service-queue"][0]["callDistributionGroups"][0]["agentGroups"].append(
        {"teamId": second["id"]}
    )
    tenant.add("user", teamIds=[second["id"]], multimediaProfileId=None)
    tenant.sessions = {}

    found = await lines(tenant)

    assert _state(found["sessions.unknown"]) == WARN
    assert "sessions.none" not in found


def test_a_queue_step_with_message_in_its_name_is_a_queue() -> None:
    doc = _greeting_first("q-1")
    doc["nodes"][1]["properties"]["activityName"] = "set-variable"
    doc["nodes"][2]["name"] = "QueueMessage"
    doc["edges"] = [
        {"from": "NewContact", "to": "Greeting"},
        {"from": "Greeting", "to": "QueueMessage"},
    ]

    path = flow_path(doc)

    assert not path.message_first
    assert "q-1" in path.queue_strings


async def test_link_7_an_empty_users_listing_is_no_staff_not_unread() -> None:
    tenant = conversation_tenant()
    tenant.objects["user"] = []

    assert states(await lines(tenant))["staff.none"] == FAIL


async def test_link_7_a_session_counts_only_in_a_team_whose_staff_can_take_a_conversation() -> None:
    """Team A can take conversations but nobody logged in; team B logged in but has no capacity."""
    tenant = conversation_tenant()
    own = tenant.objects["team"][0]
    none = tenant.add("multimedia-profile", name="acme_voice_only", customMessaging=0)
    other = tenant.add("team", name="acme_balie_2", multiMediaProfileId=none["id"])
    tenant.objects["contact-service-queue"][0]["callDistributionGroups"][0]["agentGroups"].append(
        {"teamId": other["id"]}
    )
    tenant.add("user", teamIds=[other["id"]], multimediaProfileId=None)
    session = {"channelInfo": [{"channelType": "customMessaging"}]}
    tenant.sessions = {own["id"]: [], other["id"]: [session]}

    found = await lines(tenant)

    assert _state(found["staff.ok"]) == OK
    assert "sessions.ok" not in found
    assert dict(found["sessions.none"].params)["teams"] == "acme_balie"


async def test_a_flow_started_by_two_entry_points_is_exported_once() -> None:
    tenant = conversation_tenant()
    first = tenant.objects["entry-point"][0]
    tenant.add("entry-point", **{**first, "name": "acme_openplanner_chat_2"} | {"id": "ep-2"})

    await lines(tenant)

    exports = [p for m, p, _ in tenant.requests if m == "GET" and p.endswith(":export")]
    assert len(exports) == 1
