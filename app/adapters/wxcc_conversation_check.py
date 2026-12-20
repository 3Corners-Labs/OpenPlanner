"""The chain of a conversation task in Webex Contact Center, link by link (ADR 0123 step 7d).

A service whose task is a conversation (``TaskKind.CONVERSATION`` in force, ADR 0123 point 8)
depends on more of the contact center than a work item does, and the product owner found these
integrations too easy to get almost right (point 17). The group check walks this chain for such
a service instead of the work item's (``wxcc_config``) and reports every link as a finding:

    1 feature       the organisation has the messaging feature: a create of a conversation that
                    can never be valid (``{"channelType": "customMessaging"}``) is refused for its
                    body (400 or 422), not for the feature (403)
    2 chain         the service's channel is a custom messaging channel; an asset on it has the
                    business address; an active custom messaging entry point serves the asset
                    and starts a flow
    3 address       the asset delivers its messages to the organisation's message address, and
                    that address takes a delivery signed with the message secret and refuses a
                    wrongly signed one (``webhook_selftest.message_self_test``)
    4 subscription  an active event subscription points at the organisation's address and holds
                    ``task-message:appended`` and ``task-message:append-failed``
    5 flow          the entry point's flow (its published version, exported) reaches a custom
                    messaging queue without a message step on the way
    6 team          that queue is served by a team the tenant holds
    7 staff         staff of that team hold capacity for custom messaging in their multimedia
                    profile (their own, else the team's), and their sessions of the last
                    ``contact_center_check_session_days`` were logged in to the channel

Read only, and nothing a staff member sees is made: the feature probe is refused by its body,
the test deliveries go to OpenPlanner's own address and name a task nobody has. No probe task
is sent for a conversation (a work item's probe is ended by its flow; a conversation's flow has
no such branch and the conversation would reach a staff member).

What is kept is names, ids, channel types, counts and the asset's webhook address; never the
asset's webhook secret, a staff member's name, address or identifier, or a session's agent. The
users listing is asked for teams and profiles only, and anything else it answers is dropped at
once. Every link that cannot be read is a warning that says so, never an OK.

Assumptions not yet seen on a tenant (``docs/wxcc-tenant.md``, *Not yet seen*): that the asset
listing shows ``webhookConfig.webhookUrl``; that a queue lists its teams under
``callDistributionGroups[].agentGroups[].teamId``; that a message step of a flow has "message" in
its activity's name (the lab tenant's greeting was ``SendCustomMessage``); that a conversation
counts against ``customMessaging`` of a multimedia profile; and the Search API's ``agentSession``
query with its ``channelInfo.channelType``.
"""

import re
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.adapters.registrations import INACTIVE
from app.adapters.webhook_selftest import Delivery, message_self_test
from app.adapters.wxcc import CONVERSATION_CHANNEL_TYPE
from app.adapters.wxcc_chat import CHAT_EVENTS
from app.adapters.wxcc_config import (
    Channel,
    EntryPoint,
    Get,
    bearer,
    export_flow,
    flows_address,
    parse_flow,
    read_either_version,
    read_listing,
)
from app.adapters.wxcc_provisioning import CHANNEL_TYPES, UNREADABLE
from app.domain.checks import CheckArea, CheckStatus, Finding
from app.domain.contact_center import TaskKind
from app.domain.ports import IntegrationError

MESSAGING = CHANNEL_TYPES[TaskKind.CONVERSATION]
"""The configuration API's channel type of a custom messaging channel, entry point and queue."""
MESSAGE_EVENTS = tuple(CHAT_EVENTS)
"""The message events the subscription must hold (ADR 0123 step 7b)."""
START_ACTIVITY = "NewContact"
QUEUE_ACTIVITY = "queue-contact"
"""The activity names of a flow's start and of its Queue Contact (Flow Designer's export)."""
MESSAGE_STEP = "message"
"""What the name of a step that sends or awaits a message holds (``SendCustomMessage``)."""
SESSION_DEFAULT_DAYS = 7
"""Default of ``contact_center_check_session_days``."""
USER_ATTRIBUTES = "id,teamIds,multimediaProfileId"
"""What the users listing is asked for: a staff member's teams and profile, nothing else."""
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
"""A team id from a listing, checked before it goes into a search query."""
SESSION_QUERY = (
    '{agentSession(WINDOW, filter: {teamId: {equals: "TEAM"}}) '
    "{agentSessions {channelInfo {channelType}}}}"
)
"""The Search API's query of one team's sessions: their channel types only, no agent."""
PREFIX = "wxcc.conversation."


@dataclass(frozen=True)
class MessagingAsset:
    """An asset: its channel, business address and the address it delivers messages to.

    ``webhook_url`` is ``None`` when the listing does not show one; the secret is never read.
    """

    id: str
    name: str
    channel_id: str
    business_address: str
    webhook_url: str | None


@dataclass(frozen=True)
class ServedQueue:
    """A queue: its channel type and the ids of the teams it hands contacts to."""

    id: str
    name: str
    channel_type: str
    teams: tuple[str, ...]


@dataclass(frozen=True)
class Team:
    """A team and the multimedia profile its members sign in with when they have none."""

    id: str
    name: str
    profile_id: str | None


@dataclass(frozen=True)
class Staff:
    """A staff member as the check keeps them: their teams and own profile, never who they are."""

    teams: tuple[str, ...]
    profile_id: str | None


@dataclass(frozen=True)
class Subscription:
    """An event subscription: where it delivers, which events, and whether it is active."""

    target: str
    events: frozenset[str]
    active: bool


@dataclass(frozen=True)
class FlowPath:
    """What a flow does before its first queue.

    Attributes:
        readable: Whether the export had Flow Designer's layout (activities and links).
        message_first: Whether a path from the start meets a message step before a queue.
        queue_strings: Every string of the queue steps reached without a message step first.
        queue_steps: How many such queue steps there are.
    """

    readable: bool
    message_first: bool = False
    queue_strings: frozenset[str] = frozenset()
    queue_steps: int = 0


@dataclass(frozen=True)
class ConversationConfig:
    """What the contact center holds for the conversation chain; ``None`` where unread.

    Attributes:
        feature: The status of the feature probe, ``None`` when it could not be sent.
        channels: Every channel.
        assets: Every asset.
        entry_points: The custom messaging entry points.
        queues: Every queue.
        flows: Each entry point's flow, ``None`` for one that could not be exported.
        teams: Every team.
        profiles: The custom messaging capacity of each multimedia profile, by id.
        staff: Every staff member, reduced to teams and profile.
        subscriptions: The event subscriptions.
        sessions: Per team id, how many of its sessions in the window were logged in to custom
            messaging; ``None`` for a team whose sessions could not be read.
    """

    feature: int | None
    channels: tuple[Channel, ...]
    assets: tuple[MessagingAsset, ...]
    entry_points: tuple[EntryPoint, ...]
    queues: tuple[ServedQueue, ...]
    flows: Mapping[str, FlowPath | None]
    teams: tuple[Team, ...] | None
    profiles: Mapping[str, int] | None
    staff: tuple[Staff, ...] | None
    subscriptions: tuple[Subscription, ...] | None
    sessions: Mapping[str, int | None]


@dataclass(frozen=True)
class ConversationTargets:
    """Where the chain must lead back to OpenPlanner, for one service.

    Attributes:
        channel: The service's channel name.
        business_address: The service's business address.
        wxcc_base_url: The contact center's API base (tasks, subscriptions).
        webhook_base: ``WEBHOOK_BASE_URL`` without a trailing slash.
        subscription: Where the event subscription must point; ``None`` when no address of
            this scope is wired.
        message_path: The organisation's message address; ``None`` without its own connection.
        message_secret: That address's secret; ``None`` before one is made.
        secrets_read: Whether the organisation's own webhook secrets could be read here.
    """

    channel: str
    business_address: str
    wxcc_base_url: str
    webhook_base: str
    subscription: str | None
    message_path: str | None
    message_secret: str | None = None
    secrets_read: bool = True

    @property
    def message_url(self) -> str | None:
        """The address the asset must deliver to, ``None`` without one."""
        return f"{self.webhook_base}{self.message_path}" if self.message_path else None


def _finding(code: str, status: CheckStatus, /, **params: str) -> Finding:
    """Return one line of the conversation chain."""
    return Finding(CheckArea.WXCC, f"{PREFIX}{code}", status, tuple(params.items()))


def _ok(code: str, /, **params: str) -> Finding:
    """Return a line of a link that holds."""
    return _finding(code, CheckStatus.OK, **params)


def _warn(code: str, /, **params: str) -> Finding:
    """Return a line of a link that is unknown or advice."""
    return _finding(code, CheckStatus.WARN, **params)


def _fail(code: str, /, **params: str) -> Finding:
    """Return a line of a link that is broken."""
    return _finding(code, CheckStatus.FAIL, **params)


def _same_address(one: str, other: str) -> bool:
    """Whether two webhook addresses are the same, a trailing slash and case aside."""
    return one.rstrip("/").casefold() == other.rstrip("/").casefold()


def _is_messaging(channel_type: str) -> bool:
    """Whether a channel type names custom messaging, in whichever spelling the API answers."""
    return channel_type.replace("_", "").casefold() == MESSAGING.replace("_", "").casefold()


def check_conversation(
    config: ConversationConfig,
    targets: ConversationTargets,
    deliveries: list[Delivery] | None,
    session_days: int,
) -> list[Finding]:
    """Return the findings of the seven links, in the order of the chain.

    Args:
        config: What the contact center holds.
        targets: The service's names and OpenPlanner's addresses.
        deliveries: The test deliveries to the message address; ``None`` when none were sent.
        session_days: The window of the sessions looked at (``contact_center_check_session_days``).
    """
    findings = [_feature(config.feature)]
    asset_findings, asset, entry = _chain(config, targets)
    findings += asset_findings
    findings += _address(asset, targets, deliveries)
    findings.append(_subscription(config.subscriptions, targets.subscription))
    if entry is None or not entry.flow_id:
        return findings
    flow_findings, queues = _flow(config, entry)
    findings += flow_findings
    if not queues:
        return findings
    team_findings, teams = _teams(config, queues)
    findings += team_findings
    if teams:
        findings += _staff(config, teams, session_days)
    return findings


def _feature(status: int | None) -> Finding:
    """Link 1: a conversation that can never be valid is refused for its body, not the feature."""
    if status in (400, 422):
        return _ok("feature.ok")
    if status == 403:
        return _fail("feature.off")
    return _warn("feature.unknown", status=str(status) if status is not None else "-")


def _chain(
    config: ConversationConfig, targets: ConversationTargets
) -> tuple[list[Finding], MessagingAsset | None, EntryPoint | None]:
    """Link 2: the channel, the asset on it and an active entry point that starts a flow."""
    out: list[Finding] = []
    channel = next((c for c in config.channels if c.name == targets.channel), None)
    if channel is None:
        names = ", ".join(c.name for c in config.channels if _is_messaging(c.type)) or "-"
        out.append(_fail("channel.missing", channel=targets.channel, available=names))
    elif not _is_messaging(channel.type):
        out.append(_fail("channel.wrong_type", channel=channel.name, type=channel.type))
    else:
        out.append(_ok("channel.ok", channel=channel.name))
    address = targets.business_address.casefold()
    candidates = [a for a in config.assets if a.business_address.casefold() == address]
    # Without the channel its line fails already; the chain goes on with the address's asset.
    asset = next((a for a in candidates if channel is None or a.channel_id == channel.id), None)
    if asset is None:
        if candidates and channel is not None:  # the address exists, on another channel
            names = ", ".join(a.name for a in candidates)
            out.append(_fail("asset.wrong_channel", asset=names, channel=channel.name))
        else:
            out.append(_fail("asset.missing", address=targets.business_address))
        return out, None, None
    out.append(_ok("asset.ok", asset=asset.name))
    entries = [e for e in config.entry_points if e.asset_id == asset.id]
    entry = next((e for e in entries if e.active and e.flow_id), None) or next(iter(entries), None)
    if entry is None:
        out.append(_fail("entry.missing", asset=asset.name))
    elif not entry.flow_id:
        out.append(_fail("entry.no_flow", entry=entry.name))
    elif not entry.active:
        out.append(_fail("entry.inactive", entry=entry.name))
    else:
        out.append(_ok("entry.ok", entry=entry.name))
    return out, asset, entry


def _address(
    asset: MessagingAsset | None, targets: ConversationTargets, deliveries: list[Delivery] | None
) -> list[Finding]:
    """Link 3: the asset delivers to our message address, which takes a signed delivery."""
    ours = targets.message_url
    if ours is None:
        return [_fail("address.no_connection")]
    if not targets.secrets_read:
        return [_warn("address.unchecked")]
    out: list[Finding] = []
    if asset is not None:
        if asset.webhook_url is None:
            out.append(_warn("address.unknown", asset=asset.name, address=ours))
        elif _same_address(asset.webhook_url, ours):
            out.append(_ok("address.ok", asset=asset.name))
        else:
            out.append(_fail("address.other", asset=asset.name, address=ours))
    if targets.message_secret is None or deliveries is None:
        return [*out, _fail("delivery.no_secret", address=ours)]
    failed = next((d for d in deliveries if not d.ok), None)
    if failed is not None:
        return [*out, _fail("delivery.failed", address=ours, outcome=failed.outcome.value)]
    return [*out, _ok("delivery.ok", address=ours)]


def _subscription(found: tuple[Subscription, ...] | None, target: str | None) -> Finding:
    """Link 4: an active subscription at our address that holds the message events."""
    if found is None:
        return _warn("subscription.unknown")
    mine = [s for s in found if target is not None and _same_address(s.target, target)]
    active = [s for s in mine if s.active]
    if not active:
        return _fail("subscription.missing", address=target or "-")
    if any(set(MESSAGE_EVENTS) <= s.events for s in active):
        return _ok("subscription.ok")
    held = set().union(*(s.events for s in active))
    missing = ", ".join(e for e in MESSAGE_EVENTS if e not in held)
    return _warn("subscription.no_messages", events=missing)


def _flow(
    config: ConversationConfig, entry: EntryPoint
) -> tuple[list[Finding], tuple[ServedQueue, ...]]:
    """Link 5: the flow reaches a custom messaging queue without a message step first."""
    flow = config.flows.get(entry.flow_id or "")
    if flow is None:
        return [_fail("flow.not_exported", entry=entry.name)], ()
    if not flow.readable:
        return [_warn("flow.unknown", entry=entry.name)], ()
    if flow.message_first:
        return [_fail("flow.messages_first", entry=entry.name)], ()
    reached = tuple(
        q for q in config.queues if q.id in flow.queue_strings or q.name in flow.queue_strings
    )
    if not reached:
        return [_fail("flow.no_queue", entry=entry.name)], ()
    wrong = [q for q in reached if not _is_messaging(q.channel_type)]
    if wrong:
        listed = ", ".join(f"{q.name} ({q.channel_type})" for q in wrong)
        return [_fail("flow.wrong_queue", queues=listed)], ()
    return [_ok("flow.ok", queues=", ".join(q.name for q in reached))], reached


def _teams(
    config: ConversationConfig, queues: tuple[ServedQueue, ...]
) -> tuple[list[Finding], tuple[Team, ...]]:
    """Link 6: every queue the flow reaches is served by a team the tenant holds."""
    if config.teams is None:
        return [_warn("team.unknown")], ()
    by_id = {team.id: team for team in config.teams}
    out: list[Finding] = []
    serving: dict[str, Team] = {}
    for queue in queues:
        teams = [by_id[i] for i in queue.teams if i in by_id]
        if not teams:
            out.append(_fail("team.missing", queue=queue.name))
            continue
        serving.update((team.id, team) for team in teams)
        out.append(_ok("team.ok", queue=queue.name, teams=", ".join(t.name for t in teams)))
    return out, tuple(serving.values())


def _staff(config: ConversationConfig, teams: tuple[Team, ...], session_days: int) -> list[Finding]:
    """Link 7: staff of those teams hold capacity for the channel and were logged in to it."""
    names = ", ".join(team.name for team in teams)
    if config.staff is None or config.profiles is None:
        return [_warn("staff.unknown", teams=names)]
    team_profile = {team.id: team.profile_id for team in teams}
    members = [s for s in config.staff if team_profile.keys() & set(s.teams)]
    if not members:
        return [_fail("staff.none", teams=names)]
    capable = sum(1 for s in members if config.profiles.get(_profile_of(s, team_profile), 0) > 0)
    if not capable:
        return [_fail("staff.no_capacity", teams=names)]
    out = [_ok("staff.ok", teams=names, count=str(capable))]
    counts = [config.sessions.get(team.id) for team in teams]
    days = str(session_days)
    if all(count is None for count in counts):
        return [*out, _warn("sessions.unknown", days=days)]
    total = sum(count for count in counts if count is not None)
    if not total:
        return [*out, _warn("sessions.none", teams=names, days=days)]
    return [*out, _ok("sessions.ok", count=str(total), days=days)]


def _profile_of(staff: Staff, team_profile: Mapping[str, str | None]) -> str:
    """Return a staff member's profile: their own, else the first of their teams' that has one."""
    if staff.profile_id:
        return staff.profile_id
    return next((p for t in staff.teams if (p := team_profile.get(t))), "")


def flow_path(doc: Mapping[str, Any]) -> FlowPath:
    """Return what a flow export does before its first queue.

    Walks Flow Designer's layout (``process.activities`` by id, ``process.links`` from a source
    to a target activity) from the start, and stops on each path at its first queue step or its
    first step whose name holds "message". A document in another shape is not readable.
    """
    process = doc.get("process")
    activities = process.get("activities") if isinstance(process, dict) else None
    links = process.get("links") if isinstance(process, dict) else None
    if not isinstance(activities, dict) or not isinstance(links, list):
        return FlowPath(readable=False)
    start = next((i for i, a in activities.items() if _activity(a) == START_ACTIVITY), None)
    if start is None:
        return FlowPath(readable=False)
    after: dict[str, list[str]] = {}
    for link in links:
        if isinstance(link, dict):
            source, target = link.get("sourceActivityId"), link.get("targetActivityId")
            after.setdefault(str(source), []).append(str(target))
    seen, todo = {start}, deque([start])
    strings: set[str] = set()
    steps, message_first = 0, False
    while todo:
        current = todo.popleft()
        activity = activities.get(current)
        if current != start and _is_message_step(activity):
            message_first = True
            continue
        if _activity(activity) == QUEUE_ACTIVITY:
            steps += 1
            strings |= parse_flow({"step": activity}).strings
            continue
        for following in after.get(current, []):
            if following not in seen:
                seen.add(following)
                todo.append(following)
    return FlowPath(True, message_first, frozenset(strings), steps)


def _activity(activity: object) -> str:
    """Return an activity's ``properties.activityName``, or ``""``."""
    properties = activity.get("properties") if isinstance(activity, dict) else None
    name = properties.get("activityName") if isinstance(properties, dict) else None
    return name if isinstance(name, str) else ""


def _is_message_step(activity: object) -> bool:
    """Whether an activity sends or awaits a message, by its type's or its own name."""
    own = activity.get("name") if isinstance(activity, dict) else None
    names = (_activity(activity), own if isinstance(own, str) else "")
    return any(MESSAGE_STEP in name.casefold() for name in names)


async def read_conversation(
    http: httpx.AsyncClient,
    token: str,
    host: str,
    org: str,
    *,
    wxcc_base_url: str,
    now: datetime,
    session_days: int,
) -> ConversationConfig:
    """Read what the conversation chain needs from the organisation's tenant.

    The channels, assets, entry points and queues are needed (a refusal raises, as for the work
    item's chain); teams, profiles, staff, subscriptions and sessions are optional, and one that
    cannot be read is ``None``.

    Raises:
        IntegrationError: ``rejected_<status>``, ``unexpected_response`` or ``unreachable`` for a
            needed listing.
    """
    get = bearer(http, token)
    base = f"{host.rstrip('/')}/organization/{org}"
    channels = tuple(
        Channel(str(c["id"]), _text(c, "name"), _text(c, "channelType"))
        for c in await _items(get, f"{base}/v2/channel", "id,name,channelType")
    )
    assets = tuple(_asset(a) for a in await _items(get, f"{base}/v2/asset", None))
    entry_points = tuple(
        EntryPoint(
            str(e["id"]),
            _text(e, "name"),
            e.get("channelAssetId"),
            e.get("flowId"),
            bool(e.get("active")),
        )
        for e in await _items(
            get, f"{base}/v2/entry-point", "id,name,channelType,channelAssetId,flowId,active"
        )
        if _is_messaging(_text(e, "channelType"))
    )
    queues = tuple(_queue(q) for q in await _items(get, f"{base}/v2/contact-service-queue", None))
    flows = {
        e.flow_id: await _flow_of(get, host, org, e.flow_id) for e in entry_points if e.flow_id
    }
    teams = await _optional(get, base, "/team")
    profiles = await _optional(get, base, "/multimedia-profile")
    known = {str(t.get("id")) for t in teams or []}
    serving = {t for q in queues if _is_messaging(q.channel_type) for t in q.teams if t in known}
    start = now - timedelta(days=session_days)
    return ConversationConfig(
        feature=await _feature_probe(http, token, wxcc_base_url),
        channels=channels,
        assets=assets,
        entry_points=entry_points,
        queues=queues,
        flows=flows,
        teams=None if teams is None else tuple(_team(t) for t in teams),
        profiles=None
        if profiles is None
        else {str(p.get("id")): _count(p.get("customMessaging")) for p in profiles},
        staff=await _staff_of(get, base),
        subscriptions=await _subscriptions(get, wxcc_base_url),
        sessions={
            team: await _sessions(http, token, host, team, start, now) for team in sorted(serving)
        },
    )


async def _items(get: Get, url: str, attributes: str | None) -> list[dict[str, Any]]:
    """Return a needed listing's items; a refusal raises."""
    items, _ = await read_listing(get, url, attributes)
    return items or []


async def _optional(get: Get, base: str, path: str) -> list[dict[str, Any]] | None:
    """Return an optional listing's items under either API version; ``None`` when unread."""
    try:
        items, complete = await read_either_version(get, base, path, UNREADABLE)
    except IntegrationError:
        return None
    return items if items is not None and complete else None


async def _staff_of(get: Get, base: str) -> tuple[Staff, ...] | None:
    """Return the staff's teams and profiles; ``None`` when the listing cannot be read.

    Asked for those two fields only; a listing that refuses the selection is read whole and
    reduced at once, so no name or address is kept.
    """
    url = f"{base}/v2/user"
    try:
        try:
            items, complete = await read_listing(get, url, USER_ATTRIBUTES, absent=UNREADABLE)
        except IntegrationError as error:
            if error.code != "rejected_400":
                raise
            items, complete = await read_listing(get, url, None, absent=UNREADABLE)
    except IntegrationError:
        return None
    if items is None or not complete:
        return None
    return tuple(
        Staff(
            tuple(str(t) for t in u.get("teamIds") or [] if isinstance(t, str)),
            _text(u, "multimediaProfileId") or None,
        )
        for u in items
    )


async def _subscriptions(get: Get, wxcc_base_url: str) -> tuple[Subscription, ...] | None:
    """Return the event subscriptions; ``None`` when they cannot be listed."""
    try:
        response = await get(f"{wxcc_base_url.rstrip('/')}/v2/subscriptions", {})
        body = response.json() if response.status_code == 200 else None
    except (IntegrationError, ValueError):
        return None
    items = body.get("data") if isinstance(body, dict) else body
    if not isinstance(items, list):
        return None
    return tuple(
        Subscription(
            _text(s, "destinationUrl"),
            frozenset(str(t) for t in s.get("eventTypes") or [] if isinstance(t, str)),
            _text(s, "status").casefold() not in INACTIVE,
        )
        for s in items
        if isinstance(s, dict)
    )


async def _feature_probe(http: httpx.AsyncClient, token: str, wxcc_base_url: str) -> int | None:
    """Send a conversation create that can never be valid; return its status (link 1).

    It names no entry point, no address and no participant, so the platform cannot make a task
    of it: it refuses the body (400, 422) when the feature is on, the feature (403) when not.
    """
    try:
        response = await http.post(
            f"{wxcc_base_url.rstrip('/')}/v2/tasks",
            json={"channelType": CONVERSATION_CHANNEL_TYPE},
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.HTTPError:
        return None
    return response.status_code


async def _sessions(
    http: httpx.AsyncClient, token: str, host: str, team: str, start: datetime, end: datetime
) -> int | None:
    """Return how many of ``team``'s sessions in the window were logged in to custom messaging.

    One query of the Search API, for the channel types of the sessions only (no agent, no name).
    ``None`` when the API refuses, cannot be reached or answers in another shape.
    """
    if not SAFE_ID.fullmatch(team):
        return None
    window = f"from: {int(start.timestamp() * 1000)}, to: {int(end.timestamp() * 1000)}"
    query = SESSION_QUERY.replace("WINDOW", window).replace("TEAM", team)
    try:
        response = await http.post(
            f"{host.rstrip('/')}/search",
            json={"query": query},
            headers={"Authorization": f"Bearer {token}"},
        )
        body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    data = body.get("data") if isinstance(body, dict) else None
    found = data.get("agentSession") if isinstance(data, dict) else None
    sessions = found.get("agentSessions") if isinstance(found, dict) else None
    if not isinstance(sessions, list):
        return None
    return sum(1 for session in sessions if _on_messaging(session))


def _on_messaging(session: object) -> bool:
    """Whether a session's channels include custom messaging."""
    channels = session.get("channelInfo") if isinstance(session, dict) else None
    listed = channels if isinstance(channels, list) else [channels]
    return any(isinstance(c, dict) and _is_messaging(_text(c, "channelType")) for c in listed)


async def _flow_of(get: Get, host: str, org: str, flow_id: str) -> FlowPath | None:
    """Export a flow's latest version and walk it; ``None`` when it cannot be exported."""
    doc = await export_flow(get, flows_address(host, org), flow_id)
    return flow_path(doc) if doc is not None else None


def _asset(item: Mapping[str, Any]) -> MessagingAsset:
    """Reduce an asset to its names and the address it delivers to (never its secret)."""
    hook = item.get("webhookConfig")
    url = hook.get("webhookUrl") if isinstance(hook, dict) else None
    return MessagingAsset(
        str(item.get("id")),
        _text(item, "name"),
        _text(item, "channelId"),
        _text(item, "businessAddress"),
        url if isinstance(url, str) and url else None,
    )


def _queue(item: Mapping[str, Any]) -> ServedQueue:
    """Reduce a queue to its names, type and the teams of its distribution groups."""
    return ServedQueue(
        str(item.get("id")),
        _text(item, "name"),
        _text(item, "channelType"),
        tuple(_team_ids(item.get("callDistributionGroups"))),
    )


def _team_ids(groups: object) -> Iterable[str]:
    """Yield the team ids of a queue's call distribution groups."""
    for group in groups if isinstance(groups, list) else []:
        agents = group.get("agentGroups") if isinstance(group, dict) else None
        for agent_group in agents if isinstance(agents, list) else []:
            team = agent_group.get("teamId") if isinstance(agent_group, dict) else None
            if isinstance(team, str) and team:
                yield team


def _team(item: Mapping[str, Any]) -> Team:
    """Reduce a team to its name and multimedia profile."""
    profile = _text(item, "multiMediaProfileId") or _text(item, "multimediaProfileId")
    return Team(str(item.get("id")), _text(item, "name"), profile or None)


def _count(value: object) -> int:
    """Return a profile's capacity count; anything that is not a number is none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _text(item: Mapping[str, Any], key: str) -> str:
    """Return a field as text; ``""`` when it is missing."""
    value = item.get(key)
    return value if isinstance(value, str) else ""


async def conversation_findings(
    http: httpx.AsyncClient,
    token: str,
    host: str,
    org: str,
    targets: ConversationTargets,
    *,
    now: datetime,
    session_days: int,
) -> list[Finding]:
    """Read the chain, send the test deliveries to the message address and judge every link.

    Raises:
        IntegrationError: When a needed listing is refused (``read_conversation``).
    """
    config = await read_conversation(
        http,
        token,
        host,
        org,
        wxcc_base_url=targets.wxcc_base_url,
        now=now,
        session_days=session_days,
    )
    deliveries = None
    if targets.message_path and targets.message_secret:
        deliveries = await message_self_test(
            http, targets.webhook_base, targets.message_path, targets.message_secret, now=now
        )
    return check_conversation(config, targets, deliveries, session_days)
