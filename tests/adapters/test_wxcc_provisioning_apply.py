"""Webex Contact Center's side of *Apply* and *Remove* (ADR 0132 steps 2-4): bodies and deletes.

The tenant is ``FakeTenant``, which takes and refuses bodies the way the test tenant did on
2026-12-18 (``docs/wxcc-tenant.md``). Each test makes what a plan finds missing, in plan order,
the way ``ContactCenterProvisioningService.apply`` does, and *Remove* deletes them again in the
order of ``removals``.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.organisation_dispatch import OrganisationWxcc
from app.adapters.webex_auth import AuthorizedClient
from app.adapters.wxcc import BUSINESS_ADDRESS, DESCRIPTOR
from app.adapters.wxcc_provisioning import DISPLAY_NAMES, WxccWriter, wanted
from app.domain.contact_center import ConnectionChange, ContactCenterRouting, TaskKind
from app.domain.contact_center_provisioning import (
    GroupNeeds,
    Inventory,
    ObjectKind,
    ObjectState,
    ProvisionedObject,
    ProvisioningPlan,
    ProvisioningValues,
    RemovalState,
    Wanted,
    compare,
    removals,
    to_create,
)
from app.domain.ports import IntegrationError
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeSecrets
from tests.fakes.wxcc_config_api import TOKEN, FakeTenant
from tests.support.domain import NOW

EU1 = "https://api.wxcc-eu1.cisco.com"
EU2 = "api.wxcc-eu2.cisco.com"
OAUTH = "https://webexapis.com/v1/access_token"
HOOKS = "https://planner.voorbeeld.nl"
VALUES = ProvisioningValues(45, 1800, 1, 2)
STALE = "stale-access-token-0123456789"


def group(
    slug: str, task_kind: TaskKind, address: str, *, skills_based: bool = False
) -> GroupNeeds:
    routing = ContactCenterRouting(DESCRIPTOR, None, {BUSINESS_ADDRESS: address}, task_kind)
    return GroupNeeds(slug, routing, skills_based)


GROUPS = [
    group("balie", TaskKind.FORM, "afspraken@voorbeeld.nl", skills_based=True),
    group("inloop", TaskKind.CONVERSATION, "chat@voorbeeld.nl"),
]


class Organisation:
    """One organisation with its own Service App on a tenant in eu2; ``tokens`` the OAuth order."""

    def __init__(self, tenant: FakeTenant, tokens: tuple[str, ...] = (TOKEN,)) -> None:
        self.tenant = tenant
        self.seen: list[httpx.Request] = []
        self.issued = list(tokens)
        self.secrets = FakeSecrets()
        self.connections = SealedConnections(self.secrets)
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))
        self.wxcc = OrganisationWxcc(
            self.connections,
            self.secrets,
            http,
            FixedClock(NOW),
            OAUTH.removesuffix("/access_token"),
            webhook_base=HOOKS,
        )

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if str(request.url) == OAUTH:
            token = self.issued.pop(0) if len(self.issued) > 1 else self.issued[0]
            return httpx.Response(200, json={"access_token": token, "expires_in": 3600})
        return self.tenant.transport().handle_request(request)

    async def connect(self, *, message_secret: bool = True) -> str | None:
        change = ConnectionChange(DESCRIPTOR.kind, EU1, "client", "secret", "refresh")
        await self.connections.save(1, change, NOW)
        return await self.connections.make_message_secret(1, NOW) if message_secret else None

    async def plan(self) -> tuple[ProvisioningPlan, tuple[Wanted, ...]]:
        objects = wanted("DEMO", GROUPS, ["intake"])
        inventory = await self.wxcc.inventory(1)
        assert isinstance(inventory, Inventory)
        return ProvisioningPlan("DEMO", compare(objects, inventory, "DEMO")), objects

    async def apply(self) -> dict[tuple[ObjectKind, str], str]:
        plan, objects = await self.plan()
        writer = await self.wxcc.writer(1, "demo")
        assert writer is not None
        by_key = {(item.kind, item.name): item for item in objects}
        ids = {(x.kind, x.name): x.found_id for x in plan.lines if x.found_id is not None}
        for line in to_create(plan):
            item = by_key[(line.kind, line.name)]
            ids[(item.kind, item.name)] = await writer.create(item, ids, VALUES)
        return ids


def tenant() -> FakeTenant:
    made = FakeTenant()
    made.host = EU2
    return made


def only(made: FakeTenant, resource: str, **match: Any) -> dict[str, Any]:
    found = [
        item
        for item in made.objects.get(resource, [])
        if all(item.get(key) == value for key, value in match.items())
    ]
    assert len(found) == 1, (resource, match, found)
    return found[0]


async def test_apply_makes_the_whole_chain_with_its_references() -> None:
    organisation = Organisation(tenant())
    secret = await organisation.connect()
    made = organisation.tenant

    ids = await organisation.apply()

    skill = only(made, "skill", name="DEMO_intake")
    assert skill["skillType"] == "BOOLEAN"
    profile = only(made, "multimedia-profile", name="DEMO_openplanner")
    assert (profile["workItem"], profile["customMessaging"], profile["telephony"]) == (1, 2, 0)
    assert profile["manuallyAssignable"] == dict.fromkeys(profile["manuallyAssignable"], 0)
    site = only(made, "site", name="DEMO")
    assert site["multimediaProfileId"] == profile["id"]
    team = only(made, "team", name="DEMO_balie")
    assert (team["siteId"], team["multiMediaProfileId"]) == (site["id"], profile["id"])
    balie = only(made, "contact-service-queue", name="DEMO_openplanner_balie")
    assert balie["routingType"] == "SKILLS_BASED"
    assert balie["skillBasedRoutingType"] == "LONGEST_AVAILABLE_AGENT"
    assert (balie["serviceLevelThreshold"], balie["maxTimeInQueue"]) == (45, 1800)
    assert balie["callDistributionGroups"][0]["agentGroups"] == [{"teamId": team["id"]}]
    assert "imiOrgType" not in balie
    inloop = only(made, "contact-service-queue", name="DEMO_openplanner_inloop")
    assert inloop["routingType"] == "LONGEST_AVAILABLE_AGENT"
    assert inloop["imiOrgType"] == "MIXED_MODE"
    video = only(made, "channel", name="DEMO-openplanner-video")
    chat = only(made, "channel", name="DEMO-openplanner-chat")
    assert "messagingPolicy" not in video
    assert chat["messagingPolicy"]["allowFileAttachments"] is False
    form = only(made, "asset", businessAddress="afspraken@voorbeeld.nl")
    assert form["channelId"] == video["id"]
    assert [field["displayName"] for field in form["dataSchema"]] == list(DISPLAY_NAMES.values())
    hidden = [field["fieldKey"] for field in form["dataSchema"] if not field["isViewable"]]
    assert hidden == ["meetingLink"]  # opened through the Screen Pop, never the desktop's link
    conversation = only(made, "asset", businessAddress="chat@voorbeeld.nl")
    assert conversation["channelId"] == chat["id"]
    assert conversation["webhookConfig"] == {
        "webhookUrl": f"{HOOKS}/webhooks/contact-center/webex_cc/demo/messages",
        "webhookSecret": secret,
    }
    flows = {doc["name"]: (ident, doc) for ident, doc in made.flows.items()}
    assert set(flows) == {"DEMO_openplanner_flow", "DEMO_openplanner_chat_flow"}
    assert sorted(made.published) == sorted(ident for ident, _ in flows.values())
    form_flow, form_doc = flows["DEMO_openplanner_flow"]
    chat_flow, chat_doc = flows["DEMO_openplanner_chat_flow"]
    assert form_doc["description"].startswith("OpenPlanner flow 2 ")
    assert form_doc["associatedChannels"] == [
        {"channelType": "workItem", "id": video["id"], "name": "DEMO-openplanner-video"}
    ]
    assert chat_doc["associatedChannels"][0]["channelType"] == "customMessaging"
    queued = [
        node["properties"]
        for node in form_doc["nodes"]
        if node["properties"].get("activityName") == "queue-contact"
    ]
    assert {q["destination"] for q in queued} == {balie["id"]}
    chat_activities = {node["name"] for node in chat_doc["nodes"]}
    assert "ScreenPopMeeting" not in chat_activities
    # The one conversation service is where a task without a routing value goes.
    assert [variable["value"] for variable in chat_doc["variables"]] == ["inloop"]
    workitem = only(made, "entry-point", name="DEMO_openplanner_workitem")
    assert (workitem["channelAssetId"], workitem["channelId"], workitem["flowId"]) == (
        form["id"],
        video["id"],
        form_flow,
    )
    assert (workitem["channelType"], workitem["serviceLevelThreshold"]) == ("WORK_ITEM", 45)
    assert workitem["flowTagId"] == "Latest"
    assert "imiOrgType" not in workitem
    chat_entry = only(made, "entry-point", name="DEMO_openplanner_chat")
    assert chat_entry["flowId"] == chat_flow
    # The tenant refused an entry point that says what the organisation's channels are.
    assert "imiOrgType" not in chat_entry
    assert ids[(ObjectKind.SITE, "DEMO")] == site["id"]
    posts = [r for r in organisation.seen if r.method == "POST" and str(r.url) != OAUTH]
    channel_posts = [r for r in posts if r.url.path.endswith("/channel")]
    assert all(r.headers["Content-Type"].startswith("multipart/") for r in channel_posts)
    assert len(channel_posts) == 2
    assert all(r.method in ("GET", "POST") for r in organisation.seen)


async def test_after_apply_everything_is_there_and_nothing_is_made_twice() -> None:
    organisation = Organisation(tenant())
    await organisation.connect()

    await organisation.apply()
    plan, _ = await organisation.plan()

    assert {x.state for x in plan.lines} == {ObjectState.EXISTS}
    assert to_create(plan) == []


async def test_a_conversation_asset_without_a_message_address_is_never_sent() -> None:
    organisation = Organisation(tenant())
    await organisation.connect(message_secret=False)

    with pytest.raises(IntegrationError) as refused:
        await organisation.apply()

    assert refused.value.code == "message_address_missing"
    assert "asset" not in organisation.tenant.objects or all(
        item["channelType"] == "WORK_ITEM" for item in organisation.tenant.objects["asset"]
    )


HOOK = f"{HOOKS}/webhooks/contact-center/webex_cc/demo/messages"


class Tokens:
    """A token source that always answers the fake tenant's token."""

    async def access_token(self, *, refresh: bool = False) -> str:
        """Return the token."""
        return TOKEN


def writing(
    answer: Callable[[httpx.Request], httpx.Response], webhook: tuple[str, str] | None = None
) -> WxccWriter:
    """Return a writer for organisation ``o`` whose tenant answers with ``answer``."""
    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return WxccWriter(AuthorizedClient(http, Tokens()), "https://x/organization/o", webhook)


def echoing(secret: str) -> Callable[[httpx.Request], httpx.Response]:
    """A tenant that refuses every create, naming what it was sent, address and secret included."""

    def answer(request: httpx.Request) -> httpx.Response:
        reason = f"webhookSecret {secret} for {HOOK} is not valid"
        return httpx.Response(400, json={"error": {"reason": reason}})

    return answer


async def test_a_refusal_keeps_the_platforms_reason_but_never_the_webhook_values() -> None:
    secret = "geheim-0123456789abcdef"  # gitleaks:allow

    writer = writing(echoing(secret), (HOOK, secret))
    asset = next(
        item
        for item in wanted("DEMO", GROUPS, [])
        if item.kind is ObjectKind.ASSET and item.spec_value("task_kind") == "conversation"
    )

    with capture_logs() as logs, pytest.raises(IntegrationError) as refused:
        await writer.create(asset, {(ObjectKind.CHANNEL, asset.needs[0][1]): "c-1"}, VALUES)

    assert refused.value.code == "rejected_400"
    assert refused.value.reason == "webhookSecret (set) for (set) is not valid"
    assert all(secret not in str(entry) and HOOK not in str(entry) for entry in logs)


async def test_a_create_without_an_id_in_the_answer_is_unexpected() -> None:
    def located(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/skill"):
            return httpx.Response(201, headers={"Location": "/organization/o/skill/s-9"})
        return httpx.Response(201, json={"name": "no id"})

    writer = writing(located)
    skill, profile = wanted("DEMO", GROUPS, ["intake"])[:2]

    assert await writer.create(skill, {}, VALUES) == "s-9"
    with pytest.raises(IntegrationError) as refused:
        await writer.create(profile, {}, VALUES)
    assert refused.value.code == "unexpected_response"


async def test_a_flow_the_organisation_owns_is_never_sent() -> None:
    own = Wanted(ObjectKind.FLOW, "Eigen flow", "eigen flow", groups=("balie",), foreign=True)
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(201, json={"id": "f-1"})

    writer = writing(answer)

    with pytest.raises(IntegrationError) as created:
        await writer.create(own, {}, VALUES)

    assert created.value.code == "unsupported_kind"
    assert sent == []


async def test_a_flow_imported_but_not_published_is_an_ambiguous_refusal() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":import"):
            assert request.url.params["flowType"] == "FLOW"
            return httpx.Response(201, json={"flow": {"id": "f-7"}})
        return httpx.Response(400, json={"error": {"reason": "not valid"}})

    writer = writing(answer)
    flow = next(item for item in wanted("DEMO", GROUPS, []) if item.kind is ObjectKind.FLOW)
    ids = {need: f"id-{number}" for number, need in enumerate(flow.needs)}

    with pytest.raises(IntegrationError) as refused:
        await writer.create(flow, ids, VALUES)

    assert (refused.value.code, refused.value.ambiguous) == ("rejected_400", True)
    assert refused.value.reason == "not valid"


async def test_a_refused_token_is_refreshed_once_for_the_reads_and_the_writes() -> None:
    organisation = Organisation(tenant(), tokens=(STALE, TOKEN))
    await organisation.connect()

    await organisation.apply()

    oauth = [r for r in organisation.seen if str(r.url) == OAUTH]
    assert len(oauth) == 2
    assert "skill" in organisation.tenant.objects


async def test_a_token_refused_after_a_refresh_too_raises_unauthorized() -> None:
    organisation = Organisation(tenant(), tokens=(STALE,))
    await organisation.connect()

    with pytest.raises(IntegrationError) as refused:
        await organisation.wxcc.inventory(1)

    assert refused.value.code == "unauthorized"
    assert len([r for r in organisation.seen if str(r.url) == OAUTH]) == 2


async def test_remove_after_apply_exports_the_flows_and_deletes_everything() -> None:
    organisation = Organisation(tenant())
    await organisation.connect()
    made = organisation.tenant
    ids = await organisation.apply()
    record = [ProvisionedObject(kind, name, ident, NOW) for (kind, name), ident in ids.items()]
    inventory = await organisation.wxcc.inventory(1)
    assert isinstance(inventory, Inventory)
    writer = await organisation.wxcc.writer(1, "demo")
    assert writer is not None
    taken = removals(record, inventory, "DEMO")
    assert {removal.state for removal in taken} == {RemovalState.PRESENT}

    exported = []
    for removal in taken:
        if removal.item.kind is ObjectKind.FLOW:
            exported.append(json.loads(await writer.export_flow(removal.item.platform_id)))
        await writer.delete(removal.item.kind, removal.item.platform_id)

    assert {doc["name"] for doc in exported} == {
        "DEMO_openplanner_flow",
        "DEMO_openplanner_chat_flow",
    }
    assert made.flows == {}
    assert {resource: items for resource, items in made.objects.items() if items} == {}
    deletes = [r for r in organisation.seen if r.method == "DELETE"]
    assert len(deletes) == len(record)
    queues = [r.url.path for r in deletes if "contact-service-queue" in r.url.path]
    assert queues
    assert all("/v2/" not in path for path in queues)
    flows = [r for r in deletes if "/flows/" in r.url.path]
    assert {r.url.params["flowType"] for r in flows} == {"FLOW"}


async def test_a_delete_answered_404_is_ambiguous_for_the_tenant_to_settle() -> None:
    writer = writing(lambda _: httpx.Response(404))

    with pytest.raises(IntegrationError) as unknown:
        await writer.delete(ObjectKind.TEAM, "t-1")

    assert (unknown.value.code, unknown.value.ambiguous) == ("rejected_404", True)


async def test_a_refused_delete_keeps_the_platforms_reason() -> None:
    writer = writing(lambda _: httpx.Response(409, json={"error": {"reason": "in use"}}))

    with pytest.raises(IntegrationError) as refused:
        await writer.delete(ObjectKind.TEAM, "t-1")

    assert (refused.value.code, refused.value.reason) == ("rejected_409", "in use")


async def test_an_id_stays_one_segment_of_the_address() -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(204)

    await writing(answer).delete(ObjectKind.SKILL, "../team/t-1")

    assert sent[0].url.raw_path.endswith(b"/skill/..%2Fteam%2Ft-1")


async def test_a_flow_without_a_document_is_refused() -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(404)

    writer = writing(answer)

    with pytest.raises(IntegrationError) as flow:
        await writer.export_flow("f-1")
    assert flow.value.code == "export_refused"
    assert sent[0].url.path.endswith("/v2/flows/f-1:export")
