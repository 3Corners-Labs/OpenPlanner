"""Webex Contact Center's side of provisioning (ADR 0132 steps 1-3): wanted objects and the tenant.

The tenant is ``FakeTenant``, the one model of what a test tenant answered on 2026-12-18
(``docs/wxcc-tenant.md``): its regional host, both API versions, paged and plain-list listings.
"""

import httpx
import pytest

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.organisation_dispatch import OrganisationWxcc
from app.adapters.webex_connections import SealedWebexConnections
from app.adapters.wxcc import BUSINESS_ADDRESS, CHANNEL, DESCRIPTOR, FLOW
from app.adapters.wxcc_config import MAX_PAGES, bearer
from app.adapters.wxcc_provisioning import FLOW_FAMILY, payload, read_inventory, wanted
from app.domain.contact_center import ConnectionChange, ContactCenterRouting, TaskKind
from app.domain.contact_center_provisioning import (
    GroupNeeds,
    Inventory,
    ObjectKind,
    ObjectState,
    ProvisioningValues,
    Wanted,
    compare,
)
from app.domain.ports import IntegrationError
from app.domain.webex_connection import WebexConnectionChange
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeReports, FakeSecrets
from tests.fakes.wxcc_config_api import TOKEN, FakeTenant
from tests.support.domain import NOW

EU1 = "https://api.wxcc-eu1.cisco.com"
EU2 = "api.wxcc-eu2.cisco.com"
OAUTH = "https://webexapis.com/v1/access_token"
ADDRESS = "afspraken@voorbeeld.nl"
VALUES = ProvisioningValues(60, 3600, 1, 2)


def group(
    slug: str,
    task_kind: TaskKind = TaskKind.FORM,
    channel: str | None = None,
    address: str | None = None,
    *,
    flow: str | None = None,
    value: str | None = None,
) -> GroupNeeds:
    attributes = {
        name: given
        for name, given in ((CHANNEL, channel), (BUSINESS_ADDRESS, address), (FLOW, flow))
        if given is not None
    }
    return GroupNeeds(slug, ContactCenterRouting(DESCRIPTOR, value, attributes, task_kind))


# What groups need ------------------------------------------------------------------------------


def test_groups_need_a_skill_per_code_a_team_and_queue_each_and_one_site_and_profile() -> None:
    objects = wanted("DEMO", [group("balie", address=ADDRESS)], ["advies", "intake"])

    names = [(item.kind, item.name, item.detail) for item in objects]
    marker = next(item.detail for item in objects if item.kind is ObjectKind.FLOW)
    assert marker.startswith(f"{FLOW_FAMILY}1 ")
    assert names == [
        (ObjectKind.SKILL, "DEMO_advies", ""),
        (ObjectKind.SKILL, "DEMO_intake", ""),
        (ObjectKind.MULTIMEDIA_PROFILE, "DEMO_openplanner", ""),
        (ObjectKind.SITE, "DEMO", ""),
        (ObjectKind.TEAM, "DEMO_balie", ""),
        (ObjectKind.QUEUE, "DEMO_openplanner_balie", "WORK_ITEM"),
        (ObjectKind.CHANNEL, "DEMO-openplanner-video", "WORK_ITEM"),
        (ObjectKind.ASSET, "DEMO_openplanner", ""),
        (ObjectKind.FLOW, "DEMO_openplanner_flow", marker),
        (ObjectKind.ENTRY_POINT, "DEMO_openplanner_workitem", "active"),
    ]


def test_without_groups_only_the_skills_are_wanted() -> None:
    assert [item.kind for item in wanted("DEMO", [], ["intake"])] == [ObjectKind.SKILL]


def test_a_conversation_gets_a_custom_messaging_queue_channel_and_chain() -> None:
    objects = wanted("DEMO", [group("inloop", TaskKind.CONVERSATION, address=ADDRESS)], [])

    by_kind = {item.kind: item for item in objects}
    assert by_kind[ObjectKind.QUEUE].detail == "CUSTOM_MESSAGING"
    assert by_kind[ObjectKind.CHANNEL].name == "DEMO-openplanner-chat"
    assert by_kind[ObjectKind.CHANNEL].detail == "CUSTOM_MESSAGING"
    assert by_kind[ObjectKind.ASSET].name == "DEMO_openplanner_chat"
    assert by_kind[ObjectKind.ENTRY_POINT].name == "DEMO_openplanner_chat"
    assert by_kind[ObjectKind.FLOW].name == "DEMO_openplanner_chat_flow"
    assert by_kind[ObjectKind.FLOW].spec_value("task_kind") == "conversation"


def test_a_channel_a_form_and_a_conversation_share_is_in_the_way_and_never_made() -> None:
    objects = wanted(
        "DEMO",
        [
            group("balie", channel="Eigen kanaal", address=ADDRESS),
            group("inloop", TaskKind.CONVERSATION, channel="Eigen kanaal", address=ADDRESS),
        ],
        [],
    )

    channels = [item for item in objects if item.kind is ObjectKind.CHANNEL]
    assert [(item.name, item.groups, item.conflict) for item in channels] == [
        ("Eigen kanaal", ("balie", "inloop"), True)
    ]
    lines = compare(objects, Inventory(()), "DEMO")
    channel = next(line for line in lines if line.kind is ObjectKind.CHANNEL)
    assert channel.state is ObjectState.IN_THE_WAY


def test_groups_share_a_channel_and_asset_by_channel_and_address() -> None:
    objects = wanted(
        "DEMO",
        [
            group("balie", channel="Eigen kanaal", address=ADDRESS),
            group("loket", channel="Eigen kanaal", address=ADDRESS),
            group("post", channel="Eigen kanaal", address="post@voorbeeld.nl"),
            group("nieuw"),
        ],
        [],
    )

    channels = [(i.name, i.groups) for i in objects if i.kind is ObjectKind.CHANNEL]
    assets = [(i.name, i.groups) for i in objects if i.kind is ObjectKind.ASSET]
    assert channels == [
        ("Eigen kanaal", ("balie", "loket", "post")),
        ("DEMO-openplanner-video", ("nieuw",)),
    ]
    assert assets == [("DEMO_openplanner", ("balie", "loket")), ("DEMO_openplanner_2", ("post",))]


# What the tenant holds -------------------------------------------------------------------------


def lab() -> FakeTenant:
    """A tenant in eu2 with a chain made by hand and a channel in the way; teams refused."""
    tenant = FakeTenant()
    tenant.host = EU2
    tenant.add("skill", name="DEMO_intake", skillType="BOOLEAN")
    tenant.add("multimedia-profile", name="DEMO_openplanner")
    tenant.add("site", name="DEMO")
    tenant.add("contact-service-queue", name="DEMO_openplanner_balie", channelType="WORK_ITEM")
    channel = tenant.add("channel", name="Handwerk", channelType="WORK_ITEM")
    tenant.add("channel", name="DEMO-openplanner-video", channelType="EMAIL")
    asset = tenant.add("asset", name="Hand", channelId=channel["id"], businessAddress=ADDRESS)
    tenant.add("entry-point", name="Ingang", channelAssetId=asset["id"])
    tenant.forbidden.add("team")
    return tenant


def client(tenant: FakeTenant) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=tenant.transport())


async def test_the_tenant_is_read_in_its_region_and_reduced_to_names_and_keys() -> None:
    tenant = lab()

    inventory = await read_inventory(bearer(client(tenant), TOKEN), EU1)

    held = {(found.kind, found.name): found for found in inventory.found}
    assert set(held) == {
        (ObjectKind.SKILL, "DEMO_intake"),
        (ObjectKind.MULTIMEDIA_PROFILE, "DEMO_openplanner"),
        (ObjectKind.SITE, "DEMO"),
        (ObjectKind.QUEUE, "DEMO_openplanner_balie"),
        (ObjectKind.CHANNEL, "Handwerk"),
        (ObjectKind.CHANNEL, "DEMO-openplanner-video"),
        (ObjectKind.ASSET, "Hand"),
        (ObjectKind.ENTRY_POINT, "Ingang"),
    }
    assert inventory.unreadable == frozenset({ObjectKind.TEAM})
    assert held[(ObjectKind.ASSET, "Hand")].match == f"handwerk\n{ADDRESS}"
    assert held[(ObjectKind.ENTRY_POINT, "Ingang")].match == f"handwerk\n{ADDRESS}"
    assert held[(ObjectKind.QUEUE, "DEMO_openplanner_balie")].detail == "WORK_ITEM"
    assert tenant.writes == []


async def test_the_plan_of_a_hand_made_chain_finds_it_and_names_what_is_in_the_way() -> None:
    needs = [group("balie", channel="Handwerk", address=ADDRESS), group("loket")]
    inventory = await read_inventory(bearer(client(lab()), TOKEN), EU1)

    lines = compare(wanted("DEMO", needs, ["intake", "advies"]), inventory, "DEMO")

    states = {(line.kind, line.name): line.state for line in lines}
    assert states == {
        (ObjectKind.SKILL, "DEMO_intake"): ObjectState.EXISTS,
        (ObjectKind.SKILL, "DEMO_advies"): ObjectState.MISSING,
        (ObjectKind.MULTIMEDIA_PROFILE, "DEMO_openplanner"): ObjectState.EXISTS,
        (ObjectKind.SITE, "DEMO"): ObjectState.EXISTS,
        (ObjectKind.TEAM, "DEMO_balie"): ObjectState.UNKNOWN,
        (ObjectKind.TEAM, "DEMO_loket"): ObjectState.UNKNOWN,
        (ObjectKind.QUEUE, "DEMO_openplanner_balie"): ObjectState.EXISTS,
        (ObjectKind.QUEUE, "DEMO_openplanner_loket"): ObjectState.MISSING,
        (ObjectKind.CHANNEL, "Handwerk"): ObjectState.EXISTS,
        (ObjectKind.CHANNEL, "DEMO-openplanner-video"): ObjectState.IN_THE_WAY,
        (ObjectKind.ASSET, "DEMO_openplanner"): ObjectState.EXISTS,
        (ObjectKind.FLOW, "DEMO_openplanner_flow"): ObjectState.MISSING,
        (ObjectKind.ENTRY_POINT, "DEMO_openplanner_workitem"): ObjectState.EXISTS,
    }
    found = {line.name: line.found_name for line in lines}
    assert found["DEMO_openplanner"] == "Hand"
    assert found["DEMO_openplanner_workitem"] == "Ingang"


async def test_a_plain_list_is_read_past_a_capped_page() -> None:
    tenant = lab()
    tenant.page_size = 2
    for number in range(5):
        tenant.add("skill", name=f"DEMO_extra_{number}", skillType="BOOLEAN")

    inventory = await read_inventory(bearer(client(tenant), TOKEN), EU1)

    skills = [f.name for f in inventory.found if f.kind is ObjectKind.SKILL]
    assert len(skills) == 6


async def test_a_listing_longer_than_the_reader_reads_is_unknown() -> None:
    tenant = lab()
    tenant.page_size = 1
    for number in range(MAX_PAGES):
        tenant.add("site", name=f"Site {number}")

    inventory = await read_inventory(bearer(client(tenant), TOKEN), EU1)

    assert ObjectKind.SITE in inventory.unreadable
    assert not any(f.kind is ObjectKind.SITE for f in inventory.found)


@pytest.mark.parametrize(
    ("refused", "unknown"),
    [
        ("channel", {ObjectKind.CHANNEL, ObjectKind.ASSET, ObjectKind.ENTRY_POINT}),
        ("asset", {ObjectKind.ASSET, ObjectKind.ENTRY_POINT}),
    ],
)
async def test_what_is_matched_through_an_unread_kind_is_unknown_too(
    refused: str, unknown: set[ObjectKind]
) -> None:
    tenant = lab()
    tenant.forbidden = {refused}

    inventory = await read_inventory(bearer(client(tenant), TOKEN), EU1)
    lines = compare(
        wanted("DEMO", [group("balie", channel="Handwerk", address=ADDRESS)], []), inventory, "DEMO"
    )

    assert inventory.unreadable == frozenset(unknown)
    assert {line.state for line in lines if line.kind in unknown} == {ObjectState.UNKNOWN}


async def test_a_refused_token_a_garbled_answer_and_an_unknown_region_raise_with_a_code() -> None:
    nowhere = lab()
    nowhere.host = "api.wxcc-xx1.cisco.com"
    garbled = lab()
    garbled.garbled = {"site"}

    cases = [
        (
            read_inventory(bearer(client(lab()), "another-token-0123456789"), EU1),
            "organisation_unknown",
        ),
        (read_inventory(bearer(client(nowhere), TOKEN), EU1), "region_unknown"),
        (read_inventory(bearer(client(garbled), TOKEN), EU1), "unexpected_response"),
    ]
    for call, code in cases:
        with pytest.raises(IntegrationError) as refused:
            await call
        assert refused.value.code == code


async def test_an_unreachable_platform_is_retryable() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    http = httpx.AsyncClient(transport=httpx.MockTransport(down))

    with pytest.raises(IntegrationError) as refused:
        await read_inventory(bearer(http, TOKEN), EU1)

    assert refused.value.code == "unreachable"
    assert refused.value.retryable


# The organisation's own connection ---------------------------------------------------------------


async def test_the_organisation_reads_its_tenant_with_its_own_service_app() -> None:
    tenant, seen = lab(), []  # type: FakeTenant, list[httpx.Request]

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url) == OAUTH:
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3600})
        return tenant.transport().handle_request(request)

    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    webex_api = OAUTH.removesuffix("/access_token")  # the token address is derived from it
    webex = SealedWebexConnections(secrets, FakeReports())
    organisations = OrganisationWxcc(
        connections, secrets, http, FixedClock(NOW), webex_api, webex=webex
    )

    assert await organisations.inventory(1) is None
    await connections.save(1, ConnectionChange(DESCRIPTOR.kind, EU1, "client"), NOW)
    assert await organisations.inventory(1) is None  # no Webex connection: no token can be had
    assert seen == []

    await webex.save(1, WebexConnectionChange("client", None, "s", "r"), NOW)
    inventory = await organisations.inventory(1)

    assert isinstance(inventory, Inventory)
    assert inventory.unreadable == frozenset({ObjectKind.TEAM})
    assert str(seen[0].url) == OAUTH
    assert all(request.method == "GET" for request in seen[1:])
    assert not any("/user" in request.url.path for request in seen)
    assert organisations.supports(DESCRIPTOR.kind)
    assert [i.name for i in organisations.wanted("DEMO", [], ["intake"])] == ["DEMO_intake"]


def test_asset_names_do_not_depend_on_the_order_of_the_groups() -> None:
    needs = [group("zuid", address="zuid@voorbeeld.nl"), group("noord", address=ADDRESS)]

    forward = wanted("DEMO", needs, [])
    backward = wanted("DEMO", list(reversed(needs)), [])

    assert forward == backward
    assets = {w.name: w.groups for w in forward if w.kind is ObjectKind.ASSET}
    assert assets == {"DEMO_openplanner": ("noord",), "DEMO_openplanner_2": ("zuid",)}


async def test_an_entry_point_that_is_switched_off_is_in_the_way() -> None:
    tenant = lab()
    tenant.objects["entry-point"][0]["active"] = False
    needs = [group("balie", channel="Handwerk", address=ADDRESS)]

    inventory = await read_inventory(bearer(client(tenant), TOKEN), EU1)
    lines = compare(wanted("DEMO", needs, []), inventory, "DEMO")

    entry = next(line for line in lines if line.kind is ObjectKind.ENTRY_POINT)
    assert entry.state is ObjectState.IN_THE_WAY
    assert entry.found_name == "Ingang"


# Flows (step 3) -----------------------------------------------------------------------------------


def flows_of(objects: tuple[Wanted, ...]) -> dict[str, Wanted]:
    return {item.name: item for item in objects if item.kind is ObjectKind.FLOW}


def entry_of(objects: tuple[Wanted, ...]) -> Wanted:
    (entry,) = [item for item in objects if item.kind is ObjectKind.ENTRY_POINT]
    return entry


def test_openplanners_flow_has_a_branch_per_group_of_its_kind_to_its_queue() -> None:
    objects = wanted(
        "DEMO",
        [
            group("loket", address=ADDRESS, value="loket-1"),
            group("balie"),
            group("inloop", TaskKind.CONVERSATION),
        ],
        [],
    )

    (flow,) = flows_of(objects).values()
    assert flow.name == "DEMO_openplanner_flow"
    # A group without an address yet keeps its branch, so its address later changes nothing.
    document = payload(flow, {need: f"id-{need[1]}" for need in flow.needs}, VALUES)
    activities = {a["name"]: a["properties"] for a in document["process"]["activities"].values()}
    assert activities["CaseGroup"]["menuLinks_input"] == ["balie", "loket-1"]
    assert [activities[f"Queue_{i}"]["destination"] for i in range(2)] == [
        "id-DEMO_openplanner_balie",
        "id-DEMO_openplanner_loket",
    ]
    # A value without a branch (a group added since) ends the flow, in no other group's queue.
    assert "QueueDefault" not in activities
    names = {key: a["name"] for key, a in document["process"]["activities"].items()}
    (default,) = [
        link
        for link in document["process"]["links"]
        if names[link["sourceActivityId"]] == "CaseGroup" and link.get("conditionExpr") == "default"
    ]
    assert names[default["targetActivityId"]] == "EndFlow"
    assert flow.groups == ("balie", "loket")
    assert (ObjectKind.QUEUE, "DEMO_openplanner_balie") in flow.needs
    assert (ObjectKind.CHANNEL, "DEMO-openplanner-video") in flow.needs
    assert not flow.foreign
    assert flow.family == FLOW_FAMILY
    assert entry_of(objects).needs == (
        (ObjectKind.CHANNEL, "DEMO-openplanner-video"),
        (ObjectKind.ASSET, "DEMO_openplanner"),
        (ObjectKind.FLOW, "DEMO_openplanner_flow"),
    )


def test_no_flow_is_wanted_while_no_entry_point_needs_it() -> None:
    objects = wanted("DEMO", [group("balie"), group("inloop", TaskKind.CONVERSATION)], [])

    assert flows_of(objects) == {}


def test_the_flows_version_changes_with_its_groups_but_not_with_their_order() -> None:
    one = wanted("DEMO", [group("balie", address=ADDRESS)], [])
    two = wanted("DEMO", [group("balie", address=ADDRESS), group("loket")], [])
    turned = wanted("DEMO", [group("loket"), group("balie", address=ADDRESS)], [])

    detail = {objects: flows_of(objects)["DEMO_openplanner_flow"].detail for objects in (one, two)}
    assert detail[one] != detail[two]
    assert flows_of(turned) == flows_of(two)


def test_two_groups_with_one_routing_value_put_the_flow_in_its_own_way() -> None:
    objects = wanted(
        "DEMO",
        [group("balie", address=ADDRESS, value="zelfde"), group("loket", value="zelfde")],
        [],
    )

    assert flows_of(objects)["DEMO_openplanner_flow"].conflict


def test_a_group_that_names_its_own_flow_is_read_never_made_and_left_out_of_ours() -> None:
    objects = wanted(
        "DEMO",
        [group("balie", address=ADDRESS, flow="Eigen flow"), group("loket")],
        [],
    )

    assert list(flows_of(objects)) == ["Eigen flow"]
    own = flows_of(objects)["Eigen flow"]
    assert (own.foreign, own.groups, own.detail, own.needs) == (True, ("balie",), "", ())
    assert (ObjectKind.FLOW, "Eigen flow") in entry_of(objects).needs


def test_a_field_that_names_openplanners_flow_is_openplanners_flow() -> None:
    objects = wanted("DEMO", [group("balie", address=ADDRESS, flow="demo_openplanner_flow")], [])

    (flow,) = flows_of(objects).values()
    assert (flow.name, flow.foreign) == ("DEMO_openplanner_flow", False)


def test_naming_the_other_kinds_flow_of_openplanner_puts_the_entry_point_in_the_way() -> None:
    # That flow has no branch for a group of another kind: its tasks would go nowhere.
    objects = wanted(
        "DEMO", [group("balie", address=ADDRESS, flow="DEMO_openplanner_chat_flow")], []
    )

    assert entry_of(objects).conflict
    assert flows_of(objects) == {}


def test_groups_that_share_an_entry_point_but_not_a_flow_are_in_its_way() -> None:
    objects = wanted(
        "DEMO",
        [group("balie", address=ADDRESS), group("loket", address=ADDRESS, flow="Eigen flow")],
        [],
    )

    entry = entry_of(objects)
    assert entry.conflict
    assert set(flows_of(objects)) == {"Eigen flow", "DEMO_openplanner_flow"}
    (line,) = [x for x in compare(objects, Inventory(()), "DEMO") if x.kind is entry.kind]
    assert line.state is ObjectState.IN_THE_WAY


async def test_a_flow_of_ours_is_read_with_its_version_and_a_namesake_is_in_the_way() -> None:
    needs = [group("balie", channel="Handwerk", address=ADDRESS), group("loket")]
    objects = wanted("DEMO", needs, [])
    current = flows_of(objects)["DEMO_openplanner_flow"].detail

    async def state(description: str) -> ObjectState:
        tenant = lab()
        tenant.flows["f-1"] = {"name": "DEMO_openplanner_flow", "description": description}
        tenant.flows["f-2"] = {"name": "Andermans flow", "description": "niet de onze"}
        inventory = await read_inventory(bearer(client(tenant), TOKEN), EU1)
        flows = [found for found in inventory.found if found.kind is ObjectKind.FLOW]
        assert {(found.name, found.ident) for found in flows} == {
            ("DEMO_openplanner_flow", "f-1"),
            ("Andermans flow", "f-2"),
        }
        assert tenant.writes == []
        (line,) = [x for x in compare(objects, inventory, "DEMO") if x.kind is ObjectKind.FLOW]
        return line.state

    assert await state(current) is ObjectState.EXISTS
    assert await state(f"{FLOW_FAMILY}0 0123456789ab") is ObjectState.OUTDATED
    assert await state("OpenPlanner work items: probe, Screen Pop, queue per group") is (
        ObjectState.IN_THE_WAY
    )


async def test_a_flow_of_ours_that_cannot_be_exported_leaves_the_flows_unknown() -> None:
    tenant = lab()
    tenant.flows["f-1"] = {"name": "DEMO_openplanner_flow", "description": "x"}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":export"):
            return httpx.Response(500)
        return tenant.transport().handle_request(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    inventory = await read_inventory(bearer(http, TOKEN), EU1)

    assert ObjectKind.FLOW in inventory.unreadable
    assert not any(found.kind is ObjectKind.FLOW for found in inventory.found)
