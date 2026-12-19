"""Webex Contact Center's side of provisioning (ADR 0132 step 1): what groups need, what is there.

``wanted`` turns an organisation's contact-center groups and skill codes into the objects they
need in its tenant, named with the organisation's prefix as the test environment proved them on a
tenant (``docs/wxcc-tenant.md``):

    skill per code          {P}_{code}                 multimedia profile   {P}_openplanner
    site                    {P}                        team per group       {P}_{group}
    queue per group         {P}_openplanner_{group}    (work item, or custom messaging for a
                                                        conversation, ADR 0123 point 8)
    channel per task kind   the group's channel, else {P}-openplanner-video / {P}-openplanner-chat
    asset per channel and business address             {P}_openplanner, {P}_openplanner_chat
    entry point per asset   {P}_openplanner_workitem, {P}_openplanner_chat

An asset is matched on its channel and business address, and an entry point on the asset it
serves, so a chain an administrator made by hand counts as there (ADR 0132 point 5). A group
without a business address needs no asset yet: the address is the group's to choose.

``read_inventory`` lists the tenant's configuration (``cjp:config_read``) in the organisation's
region and keeps names, channel types, business addresses and ids only: no user, no secret, no
description, through the one reader of listings (``wxcc_config.read_either_version``: either API
version, paged to the end). A kind that cannot be read whole is ``unreadable``, never empty. A
refused token raises.
"""

from collections.abc import Sequence
from typing import Any

import httpx

from app.adapters.wxcc import wxcc_mapping
from app.adapters.wxcc_config import WORK_ITEM, find_region, organisation_id, read_either_version
from app.domain.contact_center import TaskKind
from app.domain.contact_center_provisioning import (
    Found,
    GroupNeeds,
    Inventory,
    ObjectKind,
    Wanted,
)
from app.domain.ports import IntegrationError

CHANNEL_TYPES = {TaskKind.FORM: WORK_ITEM, TaskKind.CONVERSATION: "CUSTOM_MESSAGING"}
"""The platform's channel type of each task kind (ADR 0123 point 8)."""
CHANNEL_SUFFIX = {TaskKind.FORM: "video", TaskKind.CONVERSATION: "chat"}
"""The last part of the name of the channel a task kind gets when a group names none."""
ASSET_SUFFIX = {TaskKind.FORM: "", TaskKind.CONVERSATION: "_chat"}
ENTRY_POINT_SUFFIX = {TaskKind.FORM: "_workitem", TaskKind.CONVERSATION: ""}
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
    they come in.
    """
    groups = sorted(groups, key=lambda group: group.slug)
    out = [_named(ObjectKind.SKILL, f"{prefix}_{code}") for code in skill_codes]
    if groups:
        slugs = tuple(sorted(group.slug for group in groups))
        out += [
            _named(ObjectKind.MULTIMEDIA_PROFILE, f"{prefix}_openplanner", slugs),
            _named(ObjectKind.SITE, prefix, slugs),
        ]
    out += [_named(ObjectKind.TEAM, f"{prefix}_{group.slug}", (group.slug,)) for group in groups]
    out += [
        _named(
            ObjectKind.QUEUE,
            f"{prefix}_openplanner_{group.slug}",
            (group.slug,),
            CHANNEL_TYPES[group.task_kind],
        )
        for group in groups
    ]
    return (*out, *_chains(prefix, groups))


def _named(kind: ObjectKind, name: str, groups: tuple[str, ...] = (), detail: str = "") -> Wanted:
    """Return an object matched on its name."""
    return Wanted(kind, name, name.casefold(), detail, groups)


def _chains(prefix: str, groups: Sequence[GroupNeeds]) -> list[Wanted]:
    """Return the channels, assets and entry points: one per channel and business address."""
    channels: dict[tuple[str, TaskKind], list[str]] = {}
    assets: dict[tuple[str, str, TaskKind], list[str]] = {}
    for group in groups:
        mapping = wxcc_mapping(group.routing)
        channel = (mapping.channel if mapping else None) or (
            f"{prefix}-openplanner-{CHANNEL_SUFFIX[group.task_kind]}"
        )
        channels.setdefault((channel, group.task_kind), []).append(group.slug)
        address = mapping.business_address if mapping else None
        if address:
            assets.setdefault((channel, address, group.task_kind), []).append(group.slug)
    out = [
        _named(ObjectKind.CHANNEL, channel, tuple(sorted(slugs)), CHANNEL_TYPES[kind])
        for (channel, kind), slugs in channels.items()
    ]
    taken: dict[str, int] = {}
    for (channel, address, kind), slugs in assets.items():
        base = f"{prefix}_openplanner{ASSET_SUFFIX[kind]}"
        taken[base] = taken.get(base, 0) + 1
        name = base if taken[base] == 1 else f"{base}_{taken[base]}"
        key = _asset_key(channel, address)
        members = tuple(sorted(slugs))
        out += [
            Wanted(ObjectKind.ASSET, name, key, "", members),
            Wanted(
                ObjectKind.ENTRY_POINT, f"{name}{ENTRY_POINT_SUFFIX[kind]}", key, ACTIVE, members
            ),
        ]
    return out


def _asset_key(channel: str, address: str) -> str:
    """Return what makes an asset the one a group needs: its channel and business address."""
    return f"{channel.casefold()}\n{address.casefold()}"


async def read_inventory(http: httpx.AsyncClient, token: str, base_url: str) -> Inventory:
    """Return what the tenant behind ``token`` holds, of the kinds provisioning knows.

    A kind is unreadable when its listing is refused or longer than the reader reads, and so is
    a kind matched through it: assets when the channels are unreadable (an asset's key names its
    channel), entry points when the assets are. Unknown is never called missing.

    Raises:
        IntegrationError: ``organisation_unknown`` when the subscriptions listing names no
            organisation, ``region_unknown`` when no region knows it, ``rejected_<status>`` for
            a refused token, ``unexpected_response``, ``unreachable``.
    """
    org = await organisation_id(http, token, base_url)
    if org is None:
        raise IntegrationError("organisation_unknown", retryable=False)
    host = await find_region(http, token, base_url, org)
    if host is None:
        raise IntegrationError("region_unknown", retryable=False)
    base = f"{host.rstrip('/')}/organization/{org}"
    listed: dict[ObjectKind, list[dict[str, Any]]] = {}
    unreadable: set[ObjectKind] = set()
    for kind, path in LISTINGS.items():
        items, complete = await read_either_version(http, token, base, path, UNREADABLE)
        if items is None or not complete:
            unreadable.add(kind)
        else:
            listed[kind] = items
    for kind, through in MATCHED_THROUGH.items():
        if through in unreadable:
            unreadable.add(kind)
            listed.pop(kind, None)
    return Inventory(tuple(_found(listed)), frozenset(unreadable))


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
            out.append(Found(kind, name, match, _detail(kind, item)))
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
