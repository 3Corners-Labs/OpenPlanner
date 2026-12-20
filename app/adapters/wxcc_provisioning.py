"""Webex Contact Center's side of provisioning (ADR 0132 steps 1-3): needs, holdings, making.

``wanted`` turns an organisation's contact-center groups and skill codes into the objects they
need in its tenant, named with the organisation's prefix as the test environment proved them on a
tenant (``docs/wxcc-tenant.md``):

    skill per code          {P}_{code}                 multimedia profile   {P}_openplanner
    site                    {P}                        team per group       {P}_{group}
    queue per group         {P}_openplanner_{group}    (work item, or custom messaging for a
                                                        conversation, ADR 0123 point 8)
    channel per task kind   the group's channel, else {P}-openplanner-video / {P}-openplanner-chat
    asset per channel and business address             {P}_openplanner, {P}_openplanner_chat
    OpenPlanner's flow per task kind                   {P}_openplanner_flow,
                                                       {P}_openplanner_chat_flow
    entry point per asset   {P}_openplanner_workitem, {P}_openplanner_chat

An asset is matched on its channel and business address, and an entry point on the asset it
serves, so a chain an administrator made by hand counts as there (ADR 0132 point 5). A group
without a business address needs no asset yet: the address is the group's to choose.

A group's flow (ADR 0132 point 6, step 3) is its own when its field ``flow`` names one: read and
compared by name, never made (``Wanted.foreign``). Otherwise, the default of a new group, it is
OpenPlanner's flow for its task kind: the layout of ``wxcc_sample_flow`` with a branch per group
of that kind to its queue, imported and published by *Apply*. Its description carries the layout's
version and a digest of its branches and channels (``FLOW_FAMILY``), so a flow of an earlier
release or for fewer groups is *out of date*, and one of that name OpenPlanner did not make is in
the way: *Apply* never imports over a flow. An entry point needs its asset, its channel and its
flow; groups that share an asset but name different flows are in its way.

``read_inventory`` lists the tenant's configuration (``cjp:config_read``) in the organisation's
region and keeps names, channel types, business addresses and ids only: no user, no secret, no
description, through the one reader of listings (``wxcc_config.read_either_version``: either API
version, paged to the end). A kind that cannot be read whole is ``unreadable``, never empty. A
refused token raises.

``WxccWriter`` makes one object at a time through ``AuthorizedClient``, which refreshes a token the
platform refuses once and repeats the call (step 2). The bodies are those the test tenant took on
2026-12-18 (``docs/wxcc-tenant.md``, *Not yet seen*); the values a description does not hold come
from the organisation's settings (``ProvisioningValues``). Each object names what it refers to in
``Wanted.needs`` and the rest it needs in ``Wanted.spec``, so the order of ``ObjectKind`` is the
order of making. A flow is imported into the organisation's project and then published (step 3).
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import httpx

from app.adapters.webex_auth import AuthorizedClient
from app.adapters.wxcc import CHANNEL, FLOW, REQUIRED_FIELDS, WORK_ITEM_FIELDS, wxcc_mapping
from app.adapters.wxcc_config import (
    WORK_ITEM,
    Get,
    export_flow,
    find_region,
    flows_address,
    organisation_id,
    read_either_version,
)
from app.adapters.wxcc_sample_flow import Route, sample_flow
from app.domain.call_chat import INBOUND_TEXT_CAP
from app.domain.contact_center import TaskKind
from app.domain.contact_center_provisioning import (
    Found,
    GroupNeeds,
    Inventory,
    ObjectKind,
    ProvisioningValues,
    Wanted,
)
from app.domain.ports import IntegrationError

CHANNEL_TYPES = {TaskKind.FORM: WORK_ITEM, TaskKind.CONVERSATION: "CUSTOM_MESSAGING"}
"""The platform's channel type of each task kind (ADR 0123 point 8)."""
CHANNEL_SUFFIX = {TaskKind.FORM: "video", TaskKind.CONVERSATION: "chat"}
"""The last part of the name of the channel a task kind gets when a group names none."""
ASSET_SUFFIX = {TaskKind.FORM: "", TaskKind.CONVERSATION: "_chat"}
ENTRY_POINT_SUFFIX = {TaskKind.FORM: "_workitem", TaskKind.CONVERSATION: ""}
FLOW_SUFFIX = {TaskKind.FORM: "_openplanner_flow", TaskKind.CONVERSATION: "_openplanner_chat_flow"}
"""The end of the name of OpenPlanner's flow of each task kind, after the prefix."""
FLOW_FAMILY = "OpenPlanner flow "
"""How the description of every flow OpenPlanner made starts; the layout's version and the digest
of its branches follow (``Wanted.family``)."""
FLOW_LAYOUT = "1"
"""The version of OpenPlanner's flow layout: a release that changes ``wxcc_sample_flow`` raises it,
so the flows made before are out of date (ADR 0132 point 6)."""
LISTINGS = {
    ObjectKind.SKILL: "/skill",
    ObjectKind.MULTIMEDIA_PROFILE: "/multimedia-profile",
    ObjectKind.SITE: "/site",
    ObjectKind.TEAM: "/team",
    ObjectKind.QUEUE: "/v2/contact-service-queue",
    ObjectKind.CHANNEL: "/v2/channel",
    ObjectKind.ASSET: "/v2/asset",
    ObjectKind.ENTRY_POINT: "/v2/entry-point",
}
"""The listing of each kind, as Cisco's reference names it."""
CREATE = {
    ObjectKind.SKILL: "/skill",
    ObjectKind.MULTIMEDIA_PROFILE: "/multimedia-profile",
    ObjectKind.SITE: "/site",
    ObjectKind.TEAM: "/team",
    ObjectKind.QUEUE: "/v2/contact-service-queue",
    ObjectKind.CHANNEL: "/channel",
    ObjectKind.ASSET: "/asset",
    ObjectKind.ENTRY_POINT: "/entry-point",
}
"""Where each configuration object *Apply* makes is created, as the reference and the test tenant
name it; a flow is imported into Flow Designer's project instead (``WxccWriter._import``)."""
SKILL_TYPE = "BOOLEAN"
"""A skill of the catalogue is held or not. Upper case: the reference lists ``Boolean``, the
test tenant refused it on 2026-12-18 and named its own words, which start with ``BO``."""
DISPLAY_NAMES = {
    "bookingReference": "Afspraak",
    "firstName": "Voornaam",
    "startTime": "Starttijd",
    "groupName": "Team",
    "meetingLink": "Videogesprek",
    "kind": "Soort",
}
"""What the agent reads next to each field of a work item: the schema table of the runbook. The
platform takes letters, digits, a space between words, ``_`` and ``-`` in a display name, and
refused brackets and slashes on 2026-12-18."""
MEDIA = ("telephony", "chat", "email", "social", "workItem", "customMessaging")
"""The channel types a multimedia profile counts. The platform also wants, per type, how many
contacts an agent may take by hand next to what is routed (``manuallyAssignable``): none, every
task comes through its queue. The test tenant refused a profile without it on 2026-12-18."""
DIGITAL_ORG_TYPE = "MIXED_MODE"
"""What a custom messaging queue says about the organisation's digital channels: the platform's
own next to those of its messaging service (the other value is ``IMI``: only the latter). The
reference names ``imiOrgType`` for an entry point only; the test tenant refused a custom
messaging queue without it on 2026-12-18 and made the queue with this value. A tenant whose
digital channels are all of the messaging service may want ``IMI``: not tried."""
CHANNEL_ICONS = {WORK_ITEM: "video-regular", "CUSTOM_MESSAGING": "chat-regular"}
"""The Momentum icon of a custom channel; the API asks for one."""
MAX_MESSAGE_CHARACTERS = INBOUND_TEXT_CAP
"""A messaging channel's longest message: the most the chat beside the call keeps of one
(ADR 0123), so a staff member's message is never cut on its way to the participant."""
ROUTING, SKILLS_BASED, LONGEST_AVAILABLE = "routing", "SKILLS_BASED", "LONGEST_AVAILABLE_AGENT"
ADDRESS, TASK, ROUTE, VIA = "address", "task_kind", "route", "channel"
"""The keys of ``Wanted.spec`` this adapter writes and reads: a queue's routing, an asset's
business address, the task kind of an asset, flow or entry point, a flow's branches (a routing
value and its queue, one per line) and the channels that start it."""
UNREADABLE = frozenset({403, 404})
"""Answers that leave one kind unread rather than stopping the plan."""
ACTIVE, INACTIVE = "active", "inactive"
"""An entry point's detail: one that is switched off takes no contacts, so it is in the way."""
MATCHED_THROUGH = {ObjectKind.ASSET: ObjectKind.CHANNEL, ObjectKind.ENTRY_POINT: ObjectKind.ASSET}
"""A kind whose key is read through another kind: unreadable when that one is (in this order)."""


def wanted(
    prefix: str, groups: Sequence[GroupNeeds], skill_codes: Sequence[str]
) -> tuple[Wanted, ...]:
    """Return the objects ``groups`` and ``skill_codes`` need, named with ``prefix``.

    Groups are taken in the order of their slugs, so a second asset is ``_2`` whatever order
    they come in, and the branches of OpenPlanner's flow keep their order.
    """
    groups = sorted(groups, key=lambda group: group.slug)
    out = [_named(ObjectKind.SKILL, f"{prefix}_{code}") for code in skill_codes]
    profile, site = f"{prefix}_openplanner", prefix
    if groups:
        slugs = tuple(sorted(group.slug for group in groups))
        kinds = ",".join(sorted({group.task_kind.value for group in groups}))
        out += [
            _named(ObjectKind.MULTIMEDIA_PROFILE, profile, slugs, spec=((TASK, kinds),)),
            _named(ObjectKind.SITE, site, slugs, needs=((ObjectKind.MULTIMEDIA_PROFILE, profile),)),
        ]
    out += [
        _named(
            ObjectKind.TEAM,
            f"{prefix}_{group.slug}",
            (group.slug,),
            needs=((ObjectKind.SITE, site), (ObjectKind.MULTIMEDIA_PROFILE, profile)),
        )
        for group in groups
    ]
    out += [
        _named(
            ObjectKind.QUEUE,
            f"{prefix}_openplanner_{group.slug}",
            (group.slug,),
            CHANNEL_TYPES[group.task_kind],
            needs=((ObjectKind.TEAM, f"{prefix}_{group.slug}"),),
            spec=((ROUTING, SKILLS_BASED if group.skills_based else LONGEST_AVAILABLE),),
        )
        for group in groups
    ]
    order = list(ObjectKind)
    return tuple(sorted((*out, *_chains(prefix, groups)), key=lambda item: order.index(item.kind)))


def _named(
    kind: ObjectKind,
    name: str,
    groups: tuple[str, ...] = (),
    detail: str = "",
    *,
    needs: tuple[tuple[ObjectKind, str], ...] = (),
    spec: tuple[tuple[str, str], ...] = (),
    fills: str = "",
) -> Wanted:
    """Return an object matched on its name."""
    return Wanted(kind, name, name.casefold(), detail, groups, needs, spec, fills)


def _channel_wanted(channel: str, kinds: Mapping[TaskKind, list[str]]) -> Wanted:
    """Return the one channel of that name; a conflict when groups of two task kinds share it.

    A channel has one type, so a form and a conversation can never share one: the plan shows
    the name in the way and *Apply* makes neither, nor the assets on it.
    """
    slugs = tuple(sorted(slug for members in kinds.values() for slug in members))
    if len(kinds) > 1:
        return replace(_named(ObjectKind.CHANNEL, channel, slugs), conflict=True)
    (kind,) = kinds
    # A group that names no channel gets the name of the one made for it (point 5).
    return _named(ObjectKind.CHANNEL, channel, slugs, CHANNEL_TYPES[kind], fills=CHANNEL)


def _channel_of(prefix: str, group: GroupNeeds) -> str:
    """Return the channel a group's tasks arrive on: its own, else the one made for its kind."""
    mapping = wxcc_mapping(group.routing)
    return (mapping.channel if mapping else None) or (
        f"{prefix}-openplanner-{CHANNEL_SUFFIX[group.task_kind]}"
    )


def _flow_of(prefix: str, group: GroupNeeds) -> tuple[str, bool]:
    """Return the name of a group's flow and whether it is the group's own (ADR 0132 point 6).

    A field that names OpenPlanner's flow of either kind is not taken as an own flow, so one
    name never stands for two objects.
    """
    ours = f"{prefix}{FLOW_SUFFIX[group.task_kind]}"
    own = group.routing.attribute(FLOW)
    names = {f"{prefix}{suffix}".casefold() for suffix in FLOW_SUFFIX.values()}
    if own and own.casefold() not in names:
        return own, True
    return ours, False


def _chains(prefix: str, groups: Sequence[GroupNeeds]) -> list[Wanted]:
    """Return the channels, assets, flows and entry points: one per channel and business address."""
    channels: dict[str, dict[TaskKind, list[str]]] = {}
    assets: dict[tuple[str, str, TaskKind], list[str]] = {}
    for group in groups:
        channel = _channel_of(prefix, group)
        channels.setdefault(channel, {}).setdefault(group.task_kind, []).append(group.slug)
        mapping = wxcc_mapping(group.routing)
        address = mapping.business_address if mapping else None
        if address:
            assets.setdefault((channel, address, group.task_kind), []).append(group.slug)
    out = [_channel_wanted(channel, kinds) for channel, kinds in channels.items()]
    flows = {group.slug: _flow_of(prefix, group) for group in groups}
    used: set[str] = set()
    taken: dict[str, int] = {}
    for (channel, address, kind), slugs in assets.items():
        base = f"{prefix}_openplanner{ASSET_SUFFIX[kind]}"
        taken[base] = taken.get(base, 0) + 1
        name = base if taken[base] == 1 else f"{base}_{taken[base]}"
        key = _asset_key(channel, address)
        members = tuple(sorted(slugs))
        chosen = {flows[slug][0] for slug in members}
        used |= chosen
        out += [
            Wanted(
                ObjectKind.ASSET,
                name,
                key,
                "",
                members,
                ((ObjectKind.CHANNEL, channel),),
                ((ADDRESS, address), (TASK, kind.value)),
            ),
            Wanted(
                ObjectKind.ENTRY_POINT,
                f"{name}{ENTRY_POINT_SUFFIX[kind]}",
                key,
                ACTIVE,
                members,
                (
                    (ObjectKind.CHANNEL, channel),
                    (ObjectKind.ASSET, name),
                    *((ObjectKind.FLOW, flow) for flow in sorted(chosen)),
                ),
                ((TASK, kind.value),),
                # One entry point starts one flow: groups that share it must choose the same.
                conflict=len(chosen) > 1,
            ),
        ]
    return [*out, *_flows(prefix, groups, flows, used)]


def _flows(
    prefix: str,
    groups: Sequence[GroupNeeds],
    flows: Mapping[str, tuple[str, bool]],
    used: set[str],
) -> list[Wanted]:
    """Return the flows the entry points start: the groups' own, and OpenPlanner's per kind."""
    own: dict[str, list[str]] = {}
    for slug, (name, foreign) in flows.items():
        if foreign and name in used:
            own.setdefault(name, []).append(slug)
    out = [
        Wanted(ObjectKind.FLOW, name, name.casefold(), "", tuple(sorted(slugs)), foreign=True)
        for name, slugs in own.items()
    ]
    for kind in TaskKind:
        name = f"{prefix}{FLOW_SUFFIX[kind]}"
        members = [
            group
            for group in groups
            if group.task_kind is kind and flows[group.slug] == (name, False)
        ]
        if members and name in used:
            out.append(_openplanner_flow(prefix, name, kind, members))
    return out


def _openplanner_flow(
    prefix: str, name: str, kind: TaskKind, members: Sequence[GroupNeeds]
) -> Wanted:
    """Return OpenPlanner's flow of ``kind``: a branch per group to its queue, by routing value.

    Every group of the kind on OpenPlanner's flow has its branch, with an asset or not yet, so
    a group that gets its address later finds the flow unchanged. Two groups with one routing
    value cannot both have a branch: the flow is in its own way.
    """
    routes = [
        (group.routing.value_for(group.slug), f"{prefix}_openplanner_{group.slug}")
        for group in members
    ]
    channels = sorted({_channel_of(prefix, group) for group in members})
    digest = hashlib.sha256(json.dumps([kind.value, routes, channels]).encode()).hexdigest()
    return Wanted(
        ObjectKind.FLOW,
        name,
        name.casefold(),
        f"{FLOW_FAMILY}{FLOW_LAYOUT} {digest[:12]}",
        tuple(group.slug for group in members),
        (
            *((ObjectKind.QUEUE, queue) for _, queue in routes),
            *((ObjectKind.CHANNEL, channel) for channel in channels),
        ),
        (
            (TASK, kind.value),
            *((ROUTE, f"{value}\n{queue}") for value, queue in routes),
            *((VIA, channel) for channel in channels),
        ),
        conflict=len({value for value, _ in routes}) < len(routes),
        family=FLOW_FAMILY,
    )


def _asset_key(channel: str, address: str) -> str:
    """Return what makes an asset the one a group needs: its channel and business address."""
    return f"{channel.casefold()}\n{address.casefold()}"


READ_OK = (200, 403, 404)
"""The statuses a reader judges itself: a listing that is absent or refused, a region that does
not know the organisation. Anything else is ``AuthorizedClient``'s to refresh or to raise."""


def reading(client: AuthorizedClient) -> Get:
    """Return the ``Get`` of the configuration readers over ``client`` (ADR 0132 step 2).

    The reads then share the writes' one token refresh and their request log.
    """

    async def get(url: str, params: dict[str, str]) -> httpx.Response:
        return await client.request("GET", url, params=params, ok=READ_OK)

    return get


async def configuration_base(get: Get, base_url: str) -> str:
    """Return the address of the token's organisation in its region's configuration API.

    Raises:
        IntegrationError: ``organisation_unknown`` when the subscriptions listing names no
            organisation, ``region_unknown`` when no region knows it, and what ``get`` raises
            (``unauthorized``, ``unreachable``).
    """
    org = await organisation_id(get, base_url)
    if org is None:
        raise IntegrationError("organisation_unknown", retryable=False)
    host = await find_region(get, base_url, org)
    if host is None:
        raise IntegrationError("region_unknown", retryable=False)
    return f"{host.rstrip('/')}/organization/{org}"


def flows_base(base: str) -> str:
    """Return where the organisation's flows live, from its configuration address."""
    host, org = base.rsplit("/organization/", 1)
    return flows_address(host, org)


async def read_inventory(get: Get, base_url: str) -> Inventory:
    """Return what the tenant behind ``token`` holds, of the kinds provisioning knows.

    A kind is unreadable when its listing is refused or longer than the reader reads, and so is
    a kind matched through it: assets when the channels are unreadable (an asset's key names its
    channel), entry points when the assets are. Unknown is never called missing. Flows are
    listed in the organisation's project; of a flow named like OpenPlanner's the latest version
    is exported for its description (``FLOW_FAMILY``), and one that cannot be leaves the flows
    unread.

    Raises:
        IntegrationError: those of ``configuration_base``, ``rejected_<status>`` for a refused
            listing, ``unexpected_response``.
    """
    base = await configuration_base(get, base_url)
    listed: dict[ObjectKind, list[dict[str, Any]]] = {}
    unreadable: set[ObjectKind] = set()
    for kind, path in LISTINGS.items():
        items, complete = await read_either_version(get, base, path, UNREADABLE)
        if items is None or not complete:
            unreadable.add(kind)
        else:
            listed[kind] = items
    for kind, through in MATCHED_THROUGH.items():
        if through in unreadable:
            unreadable.add(kind)
            listed.pop(kind, None)
    flows = await _read_flows(get, flows_base(base))
    if flows is None:
        unreadable.add(ObjectKind.FLOW)
    return Inventory((*_found(listed), *(flows or ())), frozenset(unreadable))


async def _read_flows(get: Get, flows: str) -> list[Found] | None:
    """Return the organisation's flows, OpenPlanner's with their version; ``None`` when unread."""
    items, complete = await read_either_version(get, flows, "/flows", UNREADABLE)
    if items is None or not complete:
        return None
    out = []
    for item in items:
        name, ident = _text(item, "name"), str(item.get("id") or "")
        detail = ""
        if name.casefold().endswith(tuple(suffix.casefold() for suffix in FLOW_SUFFIX.values())):
            doc = await export_flow(get, flows, ident)
            if doc is None:
                return None
            description = _text(doc, "description")
            detail = description if description.startswith(FLOW_FAMILY) else ""
        out.append(Found(ObjectKind.FLOW, name, name.casefold(), detail, ident))
    return out


def _found(listed: dict[ObjectKind, list[dict[str, Any]]]) -> list[Found]:
    """Reduce the listings to names, channel types and the keys of assets and entry points."""
    channels = {str(c.get("id")): _text(c, "name") for c in listed.get(ObjectKind.CHANNEL, [])}
    asset_keys = {
        str(a.get("id")): _asset_key(
            channels.get(str(a.get("channelId")), ""), _text(a, "businessAddress")
        )
        for a in listed.get(ObjectKind.ASSET, [])
    }
    out: list[Found] = []
    for kind, items in listed.items():
        for item in items:
            name = _text(item, "name")
            if kind is ObjectKind.ASSET:
                match = asset_keys[str(item.get("id"))]
            elif kind is ObjectKind.ENTRY_POINT:
                match = asset_keys.get(str(item.get("channelAssetId")), f"#{name.casefold()}")
            else:
                match = name.casefold()
            ident = item.get("id")
            out.append(Found(kind, name, match, _detail(kind, item), str(ident or "")))
    return out


def _text(item: dict[str, Any], key: str) -> str:
    """Return a field as text; ``""`` when it is missing."""
    value = item.get(key)
    return value if isinstance(value, str) else ""


def _detail(kind: ObjectKind, item: dict[str, Any]) -> str:
    """Return what a found object must also be to work: a channel type, an entry point on."""
    if kind in (ObjectKind.QUEUE, ObjectKind.CHANNEL):
        return _text(item, "channelType")
    if kind is ObjectKind.ENTRY_POINT:
        return INACTIVE if item.get("active") is False else ACTIVE
    return ""


def payload(
    item: Wanted,
    ids: Mapping[tuple[ObjectKind, str], str],
    values: ProvisioningValues,
    webhook: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Return the body of the call that makes ``item``; ``ids`` holds each of its ``needs``.

    ``webhook`` is the address and secret of the organisation's message address, for the asset
    of a conversation (ADR 0123 step 7b); without it such an asset cannot be made.

    Raises:
        IntegrationError: ``message_address_missing`` for a conversation's asset without a
            message address, ``unsupported_kind`` for a flow the organisation owns.
    """
    need = {kind: ids[(kind, name)] for kind, name in item.needs}
    match item.kind:
        case ObjectKind.SKILL:
            return {
                "name": item.name,
                "serviceLevelThreshold": 0,
                "active": True,
                "skillType": SKILL_TYPE,
            }
        case ObjectKind.MULTIMEDIA_PROFILE:
            kinds = set(item.spec_value(TASK).split(","))
            return {
                "name": item.name,
                "active": True,
                "blendingModeEnabled": True,
                "blendingMode": "BLENDED",
                **dict.fromkeys(("telephony", "chat", "email", "social"), 0),
                "workItem": values.capacity_form if TaskKind.FORM.value in kinds else 0,
                "customMessaging": (
                    values.capacity_conversation if TaskKind.CONVERSATION.value in kinds else 0
                ),
                "manuallyAssignable": dict.fromkeys(MEDIA, 0),
            }
        case ObjectKind.SITE:
            return {
                "name": item.name,
                "active": True,
                "multimediaProfileId": need[ObjectKind.MULTIMEDIA_PROFILE],
            }
        case ObjectKind.TEAM:
            return {
                "name": item.name,
                "teamType": "AGENT",
                "teamStatus": "IN_SERVICE",
                "active": True,
                "siteId": need[ObjectKind.SITE],
                "multiMediaProfileId": need[ObjectKind.MULTIMEDIA_PROFILE],
                "rankQueuesForTeam": False,
            }
        case ObjectKind.QUEUE:
            return _queue(item, need[ObjectKind.TEAM], values)
        case ObjectKind.CHANNEL:
            return _channel(item)
        case ObjectKind.ASSET:
            return _asset(item, need[ObjectKind.CHANNEL], webhook)
        case ObjectKind.FLOW if not item.foreign:
            return _flow(item, ids)
        case ObjectKind.ENTRY_POINT:
            return _entry_point(item, need, values)
    raise IntegrationError("unsupported_kind", retryable=False)


def _flow(item: Wanted, ids: Mapping[tuple[ObjectKind, str], str]) -> dict[str, Any]:
    """Return OpenPlanner's flow document: the sample flow's layout over the groups' queues.

    The default branch goes to the first group's queue: a routing value without a branch is one
    OpenPlanner never sends, so it is a safe place, not a route.
    """
    routes = [Route(*route.split("\n", 1)) for route in item.spec_values(ROUTE)]
    queues = {name: ids[(kind, name)] for kind, name in item.needs if kind is ObjectKind.QUEUE}
    channels = [(ids[(ObjectKind.CHANNEL, name)], name) for name in item.spec_values(VIA)]
    return sample_flow(
        item.name,
        routes,
        routes[0].queue,
        queues,
        channels,
        conversation=item.spec_value(TASK) == TaskKind.CONVERSATION.value,
        description=item.detail,
    )


def _entry_point(
    item: Wanted, need: Mapping[ObjectKind, str], values: ProvisioningValues
) -> dict[str, Any]:
    """Return an entry point's body: inbound, on its asset and channel, starting its flow."""
    conversation = item.spec_value(TASK) == TaskKind.CONVERSATION.value
    kind = CHANNEL_TYPES[TaskKind.CONVERSATION if conversation else TaskKind.FORM]
    body: dict[str, Any] = {
        "name": item.name,
        "entryPointType": "INBOUND",
        "channelType": kind,
        "active": True,
        "serviceLevelThreshold": values.service_level_seconds,
        "channelId": need[ObjectKind.CHANNEL],
        "channelAssetId": need[ObjectKind.ASSET],
        "flowId": need[ObjectKind.FLOW],
    }
    if conversation:
        body["imiOrgType"] = DIGITAL_ORG_TYPE
    return body


def _queue(item: Wanted, team: str, values: ProvisioningValues) -> dict[str, Any]:
    """Return a queue's body: inbound, to its group's team, routed as ``spec`` says."""
    routing = item.spec_value(ROUTING) or LONGEST_AVAILABLE
    body: dict[str, Any] = {
        "name": item.name,
        "queueType": "INBOUND",
        "channelType": item.detail,
        "active": True,
        "serviceLevelThreshold": values.service_level_seconds,
        "maxTimeInQueue": values.max_wait_seconds,
        "routingType": routing,
        "queueRoutingType": "TEAM_BASED",
        "callDistributionGroups": [{"agentGroups": [{"teamId": team}], "order": 1, "duration": 0}],
    }
    if routing == SKILLS_BASED:
        body["skillBasedRoutingType"] = LONGEST_AVAILABLE
    if item.detail == CHANNEL_TYPES[TaskKind.CONVERSATION]:
        body["imiOrgType"] = DIGITAL_ORG_TYPE
    return body


def _channel(item: Wanted) -> dict[str, Any]:
    """Return a custom channel's body; a messaging channel carries its policy."""
    body: dict[str, Any] = {
        "name": item.name,
        "channelType": item.detail,
        "logoType": "MOMENTUM",
        "logoIconName": CHANNEL_ICONS.get(item.detail, "chat-regular"),
    }
    if item.detail == CHANNEL_TYPES[TaskKind.CONVERSATION]:
        body["messagingPolicy"] = {
            "maxMessageCharacters": MAX_MESSAGE_CHARACTERS,
            "allowFileAttachments": False,
        }
    return body


def _asset(item: Wanted, channel: str, webhook: tuple[str, str] | None) -> dict[str, Any]:
    """Return an asset's body: the work item schema of ADR 0018, or a conversation's webhook."""
    conversation = item.spec_value(TASK) == TaskKind.CONVERSATION.value
    body: dict[str, Any] = {
        "name": item.name,
        "channelType": CHANNEL_TYPES[TaskKind.CONVERSATION if conversation else TaskKind.FORM],
        "channelId": channel,
        "businessAddress": item.spec_value(ADDRESS),
    }
    if not conversation:
        body["dataSchema"] = [
            {
                "fieldKey": key,
                "displayName": DISPLAY_NAMES[key],
                "isViewable": True,
                "isRequired": key in REQUIRED_FIELDS,
            }
            for key in WORK_ITEM_FIELDS
        ]
        return body
    if webhook is None:
        raise IntegrationError("message_address_missing", retryable=False)
    body["webhookConfig"] = {"webhookUrl": webhook[0], "webhookSecret": webhook[1]}
    return body


class WxccWriter:
    """``ProvisioningWriter`` for one organisation's WxCC tenant (ADR 0132 step 2).

    Args:
        client: Calls the API with the organisation's Service App; refreshes a refused token.
        base: The organisation's address in its region's configuration API.
        webhook: The address and secret of the organisation's message address, if it has one.
    """

    def __init__(
        self, client: AuthorizedClient, base: str, webhook: tuple[str, str] | None = None
    ) -> None:
        """Store the client and where it writes."""
        self._client = client
        self._base = base
        self._flows = flows_base(base)
        self._webhook = webhook

    async def create(
        self,
        item: Wanted,
        ids: Mapping[tuple[ObjectKind, str], str],
        values: ProvisioningValues,
    ) -> str:
        """Create ``item`` and return the platform's id (``ProvisioningWriter``).

        A channel goes as a form with one JSON part, the rest as JSON. The platform's reason for
        a refusal is kept, and logged, without the webhook's address and secret.

        Raises:
            IntegrationError: The platform's refusal, or ``unexpected_response`` when its answer
                names no id.
        """
        if item.kind is ObjectKind.FLOW:
            return await self._import(item, ids)
        path = CREATE.get(item.kind)
        if path is None:
            raise IntegrationError("unsupported_kind", retryable=False)
        body = payload(item, ids, values, self._webhook)
        form = (
            {"logoFileInfo": (None, json.dumps(body), "application/json")}
            if item.kind is ObjectKind.CHANNEL
            else None
        )
        response = await self._client.request(
            "POST",
            f"{self._base}{path}",
            json=None if form else body,
            files=form,
            explain=True,
            scrub=self._webhook or (),
        )
        return _made_id(response)

    async def _import(self, item: Wanted, ids: Mapping[tuple[ObjectKind, str], str]) -> str:
        """Import OpenPlanner's flow into the organisation's project and publish it.

        A refused publish leaves an imported flow behind: the refusal is ambiguous, so *Apply*
        reads the tenant again and records the flow it finds (ADR 0132 point 2).

        Raises:
            IntegrationError: The platform's refusal; ``ambiguous`` when only the publish was.
        """
        if item.foreign:
            raise IntegrationError("unsupported_kind", retryable=False)
        kind = {"flowType": "FLOW"}
        response = await self._client.request(
            "POST",
            f"{self._flows}/v2/flows:import",
            params=kind,
            json=_flow(item, ids),
            explain=True,
        )
        ident = _made_id(response)
        try:
            await self._client.request(
                "POST",
                f"{self._flows}/flows/{ident}:publish",
                params=kind,
                json={"comment": item.detail},
                explain=True,
            )
        except IntegrationError as error:
            raise IntegrationError(
                error.code, retryable=error.retryable, reason=error.reason, ambiguous=True
            ) from error
        return ident


def _made_id(response: httpx.Response) -> str:
    """Return the id of what a create answered: its body's ``id`` or the last part of ``Location``.

    Raises:
        IntegrationError: ``unexpected_response`` when neither names one.
    """
    try:
        body = response.json() if response.content else None
    except ValueError:
        body = None
    # A flow's import answers with the flow inside (``{"flow": {"id": ...}}``).
    made = (
        body.get("flow") if isinstance(body, dict) and isinstance(body.get("flow"), dict) else body
    )
    ident: object = made.get("id") if isinstance(made, dict) else None
    if isinstance(ident, str | int) and str(ident):
        return str(ident)
    location = str(response.headers.get("location", "")).rstrip("/")
    if location:
        return location.rsplit("/", 1)[-1]
    raise IntegrationError("unexpected_response", retryable=False)
