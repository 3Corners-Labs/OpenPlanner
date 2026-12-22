"""``wxcc-config-check``: does WxCC's configuration route each group's work items? (read-only).

A work item reaches a queue through a chain configured in Control Hub (runbook, "Matching a
group to its queue"):

    group channel ─► Work Item channel        group business address ─► asset (on that channel)
    asset ─► entry point ─► flow ─► openplannerGroup ─► Case branch ─► Queue Contact ─► queue

This module reads that chain through the WxCC configuration APIs (``cjp:config_read``) and
compares it with every OpenPlanner group that has WxCC fields. It keeps only names, ids,
business addresses and schema keys: asset webhook secrets and queue agent lists are never
requested or kept. Flows are exported and reduced to their variable names, activity names and
string values, to find the routing variable, its branches and the queues used.

The queue naming rule is advice, not a requirement (``WARN``): the queue a group lands in
should contain the group's routing value as a name part, with ``-``, ``_``, spaces and case
treated alike (``balie`` matches ``ORG_videoafspraak_balie_01``).
"""

import re
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.adapters.diagnostics import CheckResult
from app.adapters.webex_auth import unreachable
from app.adapters.wxcc import (
    PROBE_KIND,
    REQUIRED_FIELDS,
    ROUTING_KEY,
    SCREEN_POP_NEW_TAB,
    WORK_ITEM_FIELDS,
)
from app.domain.ports import IntegrationError

PROJECT_ID = "5e5c9ad6d61f870d6d778c1b"
"""Flow Designer's project id: documented as the same for every organisation."""

REGIONS = ("eu1", "eu2", "us1", "ca1", "anz1", "jp1", "sg1")
WORK_ITEM = "WORK_ITEM"
PAGE_SIZE = 100
MAX_PAGES = 20
REGION_CHECK = "WxCC region"
"""The name of the region check's line in the Service App check."""

Result = Callable[..., CheckResult]
"""Builds one group's check line: ``result(name, ok, hint="ok", *, required=True)``."""


@dataclass(frozen=True)
class Channel:
    """A WxCC channel (only Work Item channels matter here)."""

    id: str
    name: str
    type: str


@dataclass(frozen=True)
class Asset:
    """An asset: its channel, business address and schema (key → required, viewable).

    ``webhook_url`` is where a messaging asset delivers its messages (ADR 0123 step 7d),
    ``None`` when the listing shows none; its secret is never read.
    """

    id: str
    name: str
    channel_id: str
    business_address: str
    fields: dict[str, tuple[bool, bool]]
    webhook_url: str | None = None


@dataclass(frozen=True)
class EntryPoint:
    """A Work Item entry point and the flow behind it."""

    id: str
    name: str
    asset_id: str | None
    flow_id: str | None
    active: bool


@dataclass(frozen=True)
class Queue:
    """A queue: name, channel type and the ids of the teams it hands contacts to (never agents).

    ``teams`` is read for a messaging chain only (ADR 0123 step 7d): ``None`` when the listing
    does not show the queue's distribution groups; empty for a work item's.
    """

    id: str
    name: str
    channel_type: str
    teams: tuple[str, ...] | None = ()


@dataclass(frozen=True)
class FlowSummary:
    """What a flow export reveals about routing: variables, activities and string values.

    ``document`` is the export itself, for a check that follows the flow's links (a
    conversation's, ADR 0123 step 7d); it is held in memory for the check only.
    ``screen_pop_targets`` holds where each Screen Pop opens (its ``target``; empty when the
    export names none).
    """

    variables: frozenset[str]
    activities: frozenset[str]
    strings: frozenset[str] = field(repr=False)
    document: Mapping[str, Any] | None = field(default=None, repr=False, compare=False)
    screen_pop_targets: frozenset[str] = frozenset()


@dataclass(frozen=True)
class WxccConfig:
    """The part of the organisation's WxCC configuration that routes work items."""

    channels: tuple[Channel, ...]
    assets: tuple[Asset, ...]
    entry_points: tuple[EntryPoint, ...]
    queues: tuple[Queue, ...]
    flows: dict[str, FlowSummary | None]


@dataclass(frozen=True)
class GroupRouting:
    """An OpenPlanner group's three WxCC values."""

    slug: str
    channel: str
    business_address: str
    routing_value: str


def names_match(value: str, name: str) -> bool:
    """Return whether ``value`` appears in ``name`` as whole name parts (``-``/``_``/case alike)."""
    wanted, parts = _parts(value), _parts(name)
    return bool(wanted) and any(
        parts[i : i + len(wanted)] == wanted for i in range(len(parts) - len(wanted) + 1)
    )


def _parts(text: str) -> list[str]:
    """Split a name into lower-case parts on ``-``, ``_`` and spaces."""
    return [part for part in re.split(r"[-_\s]+", text.lower()) if part]


def parse_flow(doc: dict[str, Any]) -> FlowSummary:
    """Reduce a flow export to variable names, activity names and all string values.

    Activities are read wherever the export holds them: the main ``nodes`` and the event
    flows (``eventFlows``), where Flow Designer puts a Screen Pop on *AgentAccepted*.
    """
    variables = {
        str(v["name"]) for v in doc.get("variables") or [] if isinstance(v, dict) and "name" in v
    }
    return FlowSummary(
        frozenset(variables),
        frozenset(_activities(doc)),
        frozenset(strings_in(doc)),
        doc,
        frozenset(_screen_pop_targets(doc)),
    )


def _screen_pop_targets(value: object) -> Iterator[str]:
    """Yield the ``target`` of every Screen Pop inside ``value``; ``""`` when it has none."""
    for properties in _properties(value):
        if "screen" in str(properties.get("activityName", "")).lower():
            yield str(properties.get("target") or "")


def _activities(value: object) -> Iterator[str]:
    """Yield the ``properties.activityName`` of every node inside ``value``."""
    for properties in _properties(value):
        if isinstance(properties.get("activityName"), str):
            yield properties["activityName"]


def _properties(value: object) -> Iterator[Mapping[str, Any]]:
    """Yield the ``properties`` of every node inside ``value``, wherever the export holds it."""
    if isinstance(value, dict):
        properties = value.get("properties")
        if isinstance(properties, dict):
            yield properties
        for item in value.values():
            yield from _properties(item)
    elif isinstance(value, list):
        for item in value:
            yield from _properties(item)


def strings_in(value: object) -> Iterator[str]:
    """Yield every string inside ``value``."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


def check_groups(groups: Iterable[GroupRouting], config: WxccConfig) -> list[CheckResult]:
    """Return the checks for every group, in the order of the routing chain."""
    groups = list(groups)
    results: list[CheckResult] = []
    for group in groups:
        sharing = sorted(g.slug for g in groups if shares_asset(g, group))
        results.extend(check_group(group, config, sharing))
    return results


def shares_asset(one: GroupRouting, other: GroupRouting) -> bool:
    """Whether two groups route through the same asset: the same channel and business address."""
    return one.channel == other.channel and one.business_address == other.business_address


def check_group(group: GroupRouting, config: WxccConfig, sharing: list[str]) -> list[CheckResult]:
    """Walk one group's chain of work items; stop at the first link that is missing."""
    result = line_builder(group.slug)
    head = chain_head(group, config, WORK_ITEM, result)
    if head.flow is None:
        return head.lines
    return [*head.lines, *_flow_results(group, head.flow, config.queues, sharing, result)]


def line_builder(slug: str, prefix: str = "") -> Result:
    """Return the builder of one group's check lines; ``prefix`` goes before every code.

    The conversation's chain (ADR 0123 step 7d) walks the same links under ``conversation.``.
    """

    def result(
        name: str,
        ok: bool,
        hint: str = "ok",
        *,
        required: bool = True,
        code: str = "",
        **params: str,
    ) -> CheckResult:
        code = f"{prefix}{code}" if code else code
        return CheckResult(
            f"[{slug}] {name}", None, ok, hint, required, code, tuple(params.items())
        )

    return result


@dataclass(frozen=True)
class ChainHead:
    """The first links of a group's chain: channel, asset, entry point and flow.

    Attributes:
        lines: The check lines of these links.
        asset: The asset with the group's business address, ``None`` when there is none.
        entry: The asset's entry point, ``None`` when there is none.
        flow: The entry point's exported flow; ``None`` when the chain stops before it.
    """

    lines: list[CheckResult]
    asset: Asset | None = None
    entry: EntryPoint | None = None
    flow: FlowSummary | None = None


def chain_head(
    group: GroupRouting, config: WxccConfig, channel_type: str, result: Result
) -> ChainHead:
    """Walk channel, asset (with a work item's schema), entry point and flow export.

    One rule for every kind of task: ``channel_type`` is the configuration API's type of the
    group's channel, entry point and queues (``WORK_ITEM``, or ``CUSTOM_MESSAGING`` for a
    conversation); ``config`` holds the entry points of that type only (``fetch_config``).
    """
    kind = "Work Item" if channel_type == WORK_ITEM else channel_type
    channel = next((c for c in config.channels if c.name == group.channel), None)
    of_type = [c.name for c in config.channels if c.type == channel_type]
    if channel is None:
        out = [
            result(
                "channel",
                False,
                f"no channel named '{group.channel}'; {kind} "
                f"channels: {', '.join(of_type) or 'none'}",
                code="channel.missing",
                channel=str(group.channel),
                available=", ".join(of_type) or "-",
            )
        ]
    elif channel.type != channel_type:
        out = [
            result(
                "channel",
                False,
                f"'{channel.name}' is a {channel.type} channel",
                code="channel.wrong_type",
                channel=channel.name,
                type=channel.type,
            )
        ]
    else:
        out = [result("channel", True, code="channel.ok", channel=channel.name)]

    # An address may have an asset on more than one channel: the one on the group's channel is
    # the group's; another is named only when the group's channel has none.
    with_address = [a for a in config.assets if a.business_address == group.business_address]
    asset = next(
        (a for a in with_address if channel is not None and a.channel_id == channel.id),
        with_address[0] if with_address else None,
    )
    if asset is None:
        addresses = ", ".join(a.business_address for a in config.assets) or "none"
        out.append(
            result(
                "asset",
                False,
                f"no asset with business address '{group.business_address}'; existing: {addresses}",
                code="asset.missing",
                address=str(group.business_address),
                available=addresses,
            )
        )
        return ChainHead(out)
    if channel is not None and asset.channel_id != channel.id:
        actual = next((c.name for c in config.channels if c.id == asset.channel_id), "unknown")
        out.append(
            result(
                "asset",
                False,
                f"asset '{asset.name}' is on channel {actual}, not {group.channel}",
                code="asset.wrong_channel",
                asset=asset.name,
                actual=actual,
                channel=str(group.channel),
            )
        )
    else:
        out.append(result("asset", True, f"ok ({asset.name})", code="asset.ok", asset=asset.name))
    if channel_type == WORK_ITEM:
        out.append(_schema_result(asset, result))

    # An asset may have several entry points: an active one with a flow is the asset's; one that
    # is inactive or has no flow is reported only when the asset has nothing better.
    entries = [e for e in config.entry_points if e.asset_id == asset.id]
    entry = min(entries, key=lambda e: (not (e.active and e.flow_id), not e.flow_id), default=None)
    if entry is None or not entry.flow_id:
        if entry is None:
            missing = result(
                "entry point",
                False,
                f"no {kind} entry point for asset '{asset.name}'",
                code="entry.missing",
                asset=asset.name,
            )
        else:
            missing = result(
                "entry point",
                False,
                f"entry point '{entry.name}' has no flow for asset '{asset.name}'",
                code="entry.no_flow",
                entry=entry.name,
            )
        return ChainHead([*out, missing], asset, entry)
    if not entry.active:
        out.append(
            result(
                "entry point",
                False,
                f"entry point '{entry.name}' is not active",
                code="entry.inactive",
                entry=entry.name,
            )
        )
    else:
        out.append(
            result("entry point", True, f"ok ({entry.name})", code="entry.ok", entry=entry.name)
        )

    flow = config.flows.get(entry.flow_id)
    if flow is None:
        hint = f"the flow of '{entry.name}' could not be exported"
        out.append(result("flow", False, hint, code="flow.not_exported", entry=entry.name))
    return ChainHead(out, asset, entry, flow)


def queues_reached(
    strings: frozenset[str], queues: tuple[Queue, ...], channel_type: str, result: Result
) -> tuple[CheckResult, list[Queue]]:
    """Return the line of the queues a flow reaches, and those queues (of any type).

    The line holds when every queue reached is of ``channel_type``.

    A flow made in Flow Designer names its queue by id; one imported from FlowV2 (the sample
    flow, ``wxcc_sample_flow``) may keep the queue's name.
    """
    kind = "Work Item" if channel_type == WORK_ITEM else channel_type
    used = [q for q in queues if q.id in strings or q.name in strings]
    wrong = [q for q in used if q.channel_type != channel_type]
    if not used:
        line = result("flow queues", False, "the flow queues to no known queue", code="queues.none")
    elif wrong:
        listed = ", ".join(f"{q.name} ({q.channel_type})" for q in wrong)
        line = result(
            "flow queues",
            False,
            f"not {kind} queues: {listed}",
            code="queues.wrong_type",
            queues=listed,
        )
    else:
        names = ", ".join(q.name for q in used)
        line = result("flow queues", True, f"ok ({names})", code="queues.ok", queues=names)
    return line, used


def _schema_result(asset: Asset, result: Result) -> CheckResult:
    """Compare the asset's schema with the keys OpenPlanner sends."""
    missing = [key for key in WORK_ITEM_FIELDS if key not in asset.fields]
    required = sorted(k for k, (req, _) in asset.fields.items() if req and k not in REQUIRED_FIELDS)
    hidden = [k for k in WORK_ITEM_FIELDS if k in asset.fields and not asset.fields[k][1]]
    problems = []
    if missing:
        problems.append(f"missing {', '.join(missing)}")
    if required:
        problems.append(f"requires {', '.join(required)} (only bookingReference may be required)")
    if problems:
        return result(
            "asset schema",
            False,
            "; ".join(problems) + ": Create Task is refused",
            code="schema.refused",
            missing=", ".join(missing) or "-",
            extra=", ".join(required) or "-",
        )
    if hidden:
        return result(
            "asset schema",
            False,
            f"not viewable: {', '.join(hidden)}",
            required=False,
            code="schema.hidden",
            fields=", ".join(hidden),
        )
    return result("asset schema", True, code="schema.ok")


def _flow_results(
    group: GroupRouting,
    flow: FlowSummary,
    queues: tuple[Queue, ...],
    sharing: list[str],
    result: Result,
) -> list[CheckResult]:
    """Check routing variable, branch, queues, naming rule and Screen Pop of the flow."""
    out: list[CheckResult] = []
    if ROUTING_KEY in flow.variables:
        out.append(result("flow routing", True, code="routing.ok"))
        if group.routing_value in flow.strings:
            out.append(result("flow branch", True, code="branch.ok", value=group.routing_value))
        else:
            out.append(
                result(
                    "flow branch",
                    False,
                    f"no branch for '{group.routing_value}': work items go to the default branch",
                    required=False,
                    code="branch.missing",
                    value=group.routing_value,
                )
            )
    elif len(sharing) > 1:
        out.append(
            result(
                "flow routing",
                False,
                f"the flow does not read {ROUTING_KEY}, so "
                f"groups {', '.join(sharing)} all land in the same queue",
                code="routing.shared",
                groups=", ".join(sharing),
            )
        )
    else:
        out.append(
            result(
                "flow routing",
                False,
                f"the flow does not read {ROUTING_KEY}: every "
                "work item of this entry point goes to the same queue",
                required=False,
                code="routing.not_read",
            )
        )

    line, used = queues_reached(flow.strings, queues, WORK_ITEM, result)
    out.append(line)

    named = [q.name for q in used if names_match(group.routing_value, q.name)]
    if named:
        out.append(
            result(
                "queue naming",
                True,
                f"ok ({', '.join(named)})",
                code="naming.ok",
                queues=", ".join(named),
            )
        )
    elif used:
        out.append(
            result(
                "queue naming",
                False,
                f"no queue named after '{group.routing_value}' "
                "(rule: the queue name contains the routing value as a name part; "
                "'-', '_' and case alike)",
                required=False,
                code="naming.no_match",
                value=group.routing_value,
            )
        )

    # ADR 0082 point 2: a Case branch on kind == probe ends the group check's probe work item
    # before an agent sees it; without it OpenPlanner ends the probe itself (a warning).
    if PROBE_KIND in flow.strings:
        out.append(result("probe branch", True, code="probe.branch"))
    else:
        out.append(
            result(
                "probe branch",
                False,
                f"no branch for kind '{PROBE_KIND}': the group check ends its probe work item "
                "itself (End Task, cjp:user), or an agent sees it",
                required=False,
                code="probe.missing",
            )
        )

    if any("screen" in activity.lower() for activity in flow.activities):
        out.append(result("screen pop", True, code="screenpop.ok"))
        out.append(_screen_pop_tab(flow, result))
    else:
        out.append(
            result(
                "screen pop",
                False,
                "no Screen Pop: add one with meetingLink",
                required=False,
                code="screenpop.missing",
            )
        )
    return out


def _screen_pop_tab(flow: FlowSummary, result: Result) -> CheckResult:
    """Check that every Screen Pop opens the meeting link in a new browser tab.

    Anywhere else the link takes the agent out of the agent desktop, which asks "Leave site?".
    A warning, as the flow may show the link in another way the organisation chose.
    """
    if flow.screen_pop_targets and all(t == SCREEN_POP_NEW_TAB for t in flow.screen_pop_targets):
        return result("screen pop tab", True, code="screenpop.new_tab")
    return result(
        "screen pop tab",
        False,
        "Screen Pop: set Display Settings to New browser tab",
        required=False,
        code="screenpop.same_tab",
    )


Get = Callable[[str, dict[str, str]], Awaitable[httpx.Response]]
"""How a reader asks the configuration API: a GET of an address with its query, answering the
response. ``bearer`` asks with a token as it is; the portal's provisioning asks through
``AuthorizedClient``, which refreshes a refused token once (ADR 0132 step 2)."""


def bearer(http: httpx.AsyncClient, token: str) -> Get:
    """Return a ``Get`` that asks with ``token`` as it is; network failures are ``unreachable``."""

    async def get(url: str, params: dict[str, str]) -> httpx.Response:
        try:
            return await http.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as error:
            raise unreachable(error) from error

    return get


async def find_region(get: Get, base_url: str, org_id: str) -> str | None:
    """Return the WxCC API host whose configuration service knows ``org_id``, if any.

    The configured host is tried first; the others only when it answers 404 (the
    organisation lives in another region).
    """
    configured = base_url.rstrip("/")
    others = [f"https://api.wxcc-{r}.cisco.com" for r in REGIONS]
    for host in [configured, *[h for h in others if h != configured]]:
        response = await get(f"{host}/organization/{org_id}/v2/entry-point", {"pageSize": "1"})
        if response.status_code == 200:
            return host
        if host == configured and response.status_code != 404:
            return None
    return None


async def fetch_config(
    http: httpx.AsyncClient, token: str, base_url: str, org_id: str, channel_type: str = WORK_ITEM
) -> WxccConfig:
    """Read channels, assets, the entry points of ``channel_type``, queues and their flows.

    A messaging chain (ADR 0123 step 7d) also needs each queue's teams; an attribute selection
    could leave them out, so its queue listing is read whole and reduced at once.

    Raises:
        IntegrationError: ``rejected_<status>`` when a listing is refused.
    """
    get = bearer(http, token)
    base = f"{base_url.rstrip('/')}/organization/{org_id}"
    channels = [
        Channel(str(c["id"]), str(c.get("name", "")), str(c.get("channelType", "")))
        for c in await _list(get, f"{base}/v2/channel", "id,name,channelType")
    ]
    assets = [
        Asset(
            str(a["id"]),
            str(a.get("name", "")),
            str(a.get("channelId", "")),
            str(a.get("businessAddress", "")),
            {
                str(f.get("fieldKey")): (bool(f.get("isRequired")), bool(f.get("isViewable")))
                for f in a.get("dataSchema") or []
            },
            _webhook_url(a),
        )
        # The asset listing refuses attribute selection; only the fields above are kept.
        for a in await _list(get, f"{base}/v2/asset", None)
    ]
    entry_points = [
        EntryPoint(
            str(e["id"]),
            str(e.get("name", "")),
            e.get("channelAssetId"),
            e.get("flowId"),
            bool(e.get("active")),
        )
        for e in await _list(
            get,
            f"{base}/v2/entry-point",
            "id,name,channelType,channelAssetId,flowId,active",
        )
        if e.get("channelType") == channel_type
    ]
    attributes = "id,name,channelType" if channel_type == WORK_ITEM else None
    queues = [
        Queue(
            str(q["id"]),
            str(q.get("name", "")),
            str(q.get("channelType", "")),
            _team_ids(q),
        )
        for q in await _list(get, f"{base}/v2/contact-service-queue", attributes)
    ]
    # Several entry points may start the same flow: each is exported once.
    flow_ids = dict.fromkeys(e.flow_id for e in entry_points if e.flow_id)
    flows = {flow_id: await _flow(get, base_url, org_id, flow_id) for flow_id in flow_ids}
    return WxccConfig(tuple(channels), tuple(assets), tuple(entry_points), tuple(queues), flows)


def _webhook_url(asset: Mapping[str, Any]) -> str | None:
    """Return where a messaging asset delivers its messages; never its secret."""
    hook = asset.get("webhookConfig")
    url = hook.get("webhookUrl") if isinstance(hook, dict) else None
    return url if isinstance(url, str) and url else None


def _team_ids(queue: Mapping[str, Any]) -> tuple[str, ...] | None:
    """Return the team ids of a queue's call distribution groups; ``None`` when not shown."""
    groups = queue.get("callDistributionGroups")
    if not isinstance(groups, list):
        return None
    teams = []
    for group in groups:
        agents = group.get("agentGroups") if isinstance(group, dict) else None
        for agent_group in agents if isinstance(agents, list) else []:
            team = agent_group.get("teamId") if isinstance(agent_group, dict) else None
            if isinstance(team, str) and team:
                teams.append(team)
    return tuple(teams)


def flows_address(base_url: str, org_id: str) -> str:
    """Return where an organisation's flows live: its project in Flow Designer's API.

    The one place that builds it, for the check's export and provisioning's import (ADR 0132).
    """
    return f"{base_url.rstrip('/')}/{org_id}/project/{PROJECT_ID}"


async def export_flow(get: Get, flows: str, flow_id: str) -> dict[str, Any] | None:
    """Return the latest version of a flow's document; ``None`` when it cannot be read."""
    response = await get(f"{flows}/v2/flows/{flow_id}:export", {"version": "latest"})
    if response.status_code != 200:
        return None
    try:
        doc = response.json()
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


async def _flow(get: Get, base_url: str, org_id: str, flow_id: str) -> FlowSummary | None:
    """Export the latest version of a flow; ``None`` when it cannot be read."""
    doc = await export_flow(get, flows_address(base_url, org_id), flow_id)
    return parse_flow(doc) if doc is not None else None


async def _list(get: Get, url: str, attributes: str | None) -> list[dict[str, Any]]:
    """Return every item of a paged configuration listing (at most ``MAX_PAGES`` pages).

    Raises:
        IntegrationError: ``rejected_<status>`` when the listing is refused.
    """
    items, _ = await read_listing(get, url, attributes)
    return items or []


async def read_listing(
    get: Get,
    url: str,
    attributes: str | None = None,
    *,
    absent: frozenset[int] = frozenset(),
) -> tuple[list[dict[str, Any]] | None, bool]:
    """Return a configuration listing's items and whether they are all of them.

    The one reader of the configuration API's listings. A listing answers in the ``/v2`` shape
    (``{"meta": {"totalPages": n}, "data": [...]}``: no ``data`` is empty, no ``meta`` one page)
    or as a plain list; a plain list says nothing about its size and the API may cap a page
    below what was asked, so an empty page ends it. So does a page without a new item: that
    listing ignores ``page`` (a tenant's ``/site`` did, 2026-12-21) and has said all it has, which
    is the whole listing only when it is shorter than the page asked for. ``MAX_PAGES`` pages at
    most: more leaves ``complete`` false.

    Returns:
        The items, ``None`` when the listing answers a status in ``absent``; and whether they
        are the whole listing.

    Raises:
        IntegrationError: ``rejected_<status>`` for any other status than 200,
            ``unexpected_response`` for an answer that is not a listing, ``unreachable``.
    """
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(MAX_PAGES):
        params = {"page": str(page), "pageSize": str(PAGE_SIZE)}
        if attributes:
            params["attributes"] = attributes
        response = await get(url, params)
        if response.status_code in absent:
            return None, False
        if response.status_code != 200:
            raise IntegrationError(f"rejected_{response.status_code}", retryable=False)
        data, pages = _page(response)
        keys = {str(item.get("id") or item) for item in data}
        if pages is None and keys and keys <= seen:
            return items, len(data) < PAGE_SIZE
        seen |= keys
        items.extend(data)
        if not data or (pages is not None and page + 1 >= pages):
            return items, True
    return items, False


def _page(response: httpx.Response) -> tuple[list[dict[str, Any]], int | None]:
    """Return one page's items and the number of pages (``None``: a plain list, which never says).

    Raises:
        IntegrationError: ``unexpected_response`` when the answer is not a listing.
    """
    try:
        body = response.json()
    except ValueError as error:
        raise IntegrationError("unexpected_response", retryable=False) from error
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)], None
    if not isinstance(body, dict):
        raise IntegrationError("unexpected_response", retryable=False)
    data = body.get("data") or []
    if not isinstance(data, list):
        raise IntegrationError("unexpected_response", retryable=False)
    # The /v2 shape: no data is an empty listing, no meta one page (as the API has answered).
    meta = body.get("meta")
    pages = meta.get("totalPages") if isinstance(meta, dict) else 1
    return [item for item in data if isinstance(item, dict)], (
        pages if isinstance(pages, int) and not isinstance(pages, bool) and pages > 0 else 1
    )


async def read_either_version(
    get: Get, base: str, path: str, absent: frozenset[int]
) -> tuple[list[dict[str, Any]] | None, bool]:
    """Read listing ``path`` under ``base``, trying the API's other version after an absence.

    Cisco's reference names some listings under ``/v2`` and some without; which one a tenant
    answers is only known by asking (``docs/wxcc-tenant.md``).
    """
    other = path.removeprefix("/v2") if path.startswith("/v2/") else f"/v2{path}"
    for candidate in (path, other):
        items, complete = await read_listing(get, f"{base}{candidate}", absent=absent)
        if items is not None:
            return items, complete
    return None, False


async def organisation_id(get: Get, base_url: str) -> str | None:
    """Return the WxCC organisation id the token belongs to (from the subscriptions listing)."""
    response = await get(f"{base_url.rstrip('/')}/v2/subscriptions", {})
    if response.status_code != 200:
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    meta = body.get("meta") if isinstance(body, dict) else None
    org = meta.get("orgId") if isinstance(meta, dict) else None
    return org if isinstance(org, str) else None


def region_unreachable(error: IntegrationError) -> CheckResult:
    """Return the region check's failed line for a WxCC host that could not be reached.

    Only the error's code is used: the line names no host, setting or response.
    """
    hint = f"WxCC host {error.code}: check the contact center's API host and the network"
    return CheckResult(REGION_CHECK, None, False, hint)


async def region_check(
    http: httpx.AsyncClient, token: str, base_url: str
) -> tuple[CheckResult, str | None, str | None]:
    """Check that ``WXCC_API_BASE_URL`` is the organisation's region.

    Returns the result line, the host that knows the organisation (to continue with) and the
    organisation id.
    """
    get = bearer(http, token)
    org = await organisation_id(get, base_url)
    if org is None:
        return (
            CheckResult(
                REGION_CHECK,
                None,
                False,
                "organisation id unknown: GET /v2/subscriptions failed (cjp:config_read)",
                code="region.no_org",
            ),
            None,
            None,
        )
    found = await find_region(get, base_url, org)
    configured = base_url.rstrip("/")
    if found == configured:
        ok = CheckResult(
            REGION_CHECK,
            200,
            True,
            f"ok ({configured})",
            code="region.ok",
            params=(("host", configured),),
        )
        return ok, found, org
    if found:
        hint = f"the organisation's configuration lives at {found}: set WXCC_API_BASE_URL={found}"
        wrong = CheckResult(
            REGION_CHECK, 404, False, hint, code="region.wrong", params=(("host", found),)
        )
        return wrong, found, org
    return (
        CheckResult(
            REGION_CHECK,
            None,
            False,
            "no region's configuration service knows "
            "this organisation (cjp:config_read, Contact Center admin role)",
            code="region.unknown",
        ),
        None,
        org,
    )
