"""The chain of a conversation task in Webex Contact Center, link by link (ADR 0123 step 7d).

A service whose task is a conversation (``TaskKind.CONVERSATION`` in force, ADR 0123 point 8)
depends on more of the contact center than a work item does, and the product owner found these
integrations too easy to get almost right (point 17). The group check walks this chain for such
a service instead of the work item's, with the same head (``wxcc_config.chain_head``) under the
code prefix ``conversation.``:

    1 feature       the organisation has the messaging feature: a create of a conversation that
                    can never be valid (``{"channelType": "customMessaging"}``) is refused for its
                    body (400 or 422), not for the feature (403)
    2 chain         the service's channel is a custom messaging channel; an asset on it has the
                    business address; an active custom messaging entry point serves the asset
                    and starts a flow (``chain_head``)
    3 address       the asset delivers its messages to the organisation's message address
    5 flow          the entry point's flow (its published version, exported) reaches a custom
                    messaging queue without a message step on the way (``queues_reached``)
    6 team          that queue is served by a team the tenant holds
    7 staff         staff of that team hold capacity for custom messaging in their multimedia
                    profile (their own, else the team's), and their sessions of the last
                    ``contact_center_check_session_days`` were logged in to the channel

The rest of link 3 (the message address takes a delivery signed with its secret) and link 4
(the event subscription holds the message events) are the group check's webhooks area, which
lists the subscription and tests the addresses already (``group_check._scope_findings``).

Read only, and nothing a staff member sees is made: the feature probe names no entry point and
is refused by its body. No probe task is sent for a conversation (a work item's probe is ended
by its flow; a conversation's flow has no such branch and it would reach a staff member).

What is kept is names, ids, channel types, counts and the asset's webhook address; never the
asset's webhook secret, a staff member's name, address or identifier, or a session's agent. The
users listing is asked for teams and profiles only, and anything else it answers is dropped at
once. Every link that cannot be read is a warning that says so, never an OK.

Assumptions not yet seen on a tenant (``docs/wxcc-tenant.md``, *Not yet seen*): that the asset
listing shows ``webhookConfig.webhookUrl``; that a queue lists its teams under
``callDistributionGroups[].agentGroups[].teamId``; that a message step of a flow has "message" in
its activity's type (the lab tenant's greeting was ``SendCustomMessage``); that a conversation
counts against ``customMessaging`` of a multimedia profile; the Search API's ``agentSession``
query with its ``channelInfo.channelType``; and that the tasks API checks the messaging feature
(403) before it validates a body (400), so the feature probe tells the two apart. A field the
listing does not show (a queue's distribution groups, the users' teams, a profile's count) is
unread, a warning, never an empty value; so is a staff member whose profile is neither their
own nor their team's (it may be the site's, which is not read).
"""

import re
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.adapters.diagnostics import CheckResult
from app.adapters.wxcc import CONVERSATION_CHANNEL_TYPE
from app.adapters.wxcc_config import (
    FlowSummary,
    Get,
    GroupRouting,
    Queue,
    Result,
    WxccConfig,
    bearer,
    chain_head,
    fetch_config,
    line_builder,
    names_match,
    queues_reached,
    read_either_version,
    read_listing,
    strings_in,
)
from app.adapters.wxcc_provisioning import CHANNEL_TYPES, UNREADABLE
from app.domain.contact_center import TaskKind
from app.domain.ports import IntegrationError

MESSAGING = CHANNEL_TYPES[TaskKind.CONVERSATION]
"""The configuration API's channel type of a custom messaging channel, entry point and queue."""
START_ACTIVITY = "NewContact"
QUEUE_ACTIVITY = "queue-contact"
"""The activity names of a flow's start and of its Queue Contact (Flow Designer's export)."""
MESSAGE_STEP = "message"
"""What the type of a step that sends or awaits a message holds (``SendCustomMessage``)."""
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
PREFIX = "conversation."
"""Before every code of this chain; the group check adds the area (``wxcc.conversation.``)."""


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
class FlowPath:
    """What a flow does before its first queue.

    Attributes:
        readable: Whether the export had Flow Designer's layout (activities and links).
        message_first: Whether a path from the start meets a message step before a queue.
        queue_strings: Every string of the queue steps reached without a message step first.
    """

    readable: bool
    message_first: bool = False
    queue_strings: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ConversationConfig:
    """What the contact center holds for the conversation chain; ``None`` where unread.

    Attributes:
        wxcc: Channels, assets, the custom messaging entry points, queues and their flows.
        feature: The status of the feature probe, ``None`` when it could not be sent.
        teams: Every team.
        profiles: The custom messaging capacity of each multimedia profile, by id; ``None``
            for a profile that does not show it.
        staff: Every staff member, reduced to teams and profile.
        sessions: Per team id, how many of its sessions in the window were logged in to custom
            messaging; ``None`` for a team whose sessions could not be read.
    """

    wxcc: WxccConfig
    feature: int | None
    teams: tuple[Team, ...] | None
    profiles: Mapping[str, int | None] | None
    staff: tuple[Staff, ...] | None
    sessions: Mapping[str, int | None]


def check_conversation(
    group: GroupRouting,
    config: ConversationConfig,
    message_url: str | None,
    session_days: int,
) -> list[CheckResult]:
    """Return the lines of the links, in the order of the chain.

    Args:
        group: The service's channel and business address.
        config: What the contact center holds.
        message_url: The organisation's message address; ``None`` without its own connection.
        session_days: The window of the sessions looked at (``contact_center_check_session_days``).
    """
    result = line_builder(group.slug, PREFIX)
    lines = [_feature(config.feature, result)]
    head = chain_head(group, config.wxcc, MESSAGING, result)
    lines += head.lines
    if message_url is None:
        lines.append(
            result(
                "message address",
                False,
                "only an organisation's own connection has a message address",
                code="address.no_connection",
            )
        )
    elif head.asset is not None:
        lines.append(_address(head.asset.name, head.asset.webhook_url, message_url, result))
    if head.flow is None or head.entry is None:
        return lines
    flow_lines, queues = _flow(head.flow, head.entry.name, config.wxcc.queues, result)
    lines += flow_lines
    if not queues:
        return lines
    # A flow shared by several services reaches each one's queue; the service's own is the one
    # named after its routing value (the naming rule of the work item's chain).
    queues = [q for q in queues if names_match(group.routing_value, q.name)] or queues
    team_lines, teams = _teams(config, queues, result)
    lines += team_lines
    if teams:
        lines += _staff(config, teams, session_days, result)
    return lines


def _feature(status: int | None, result: Result) -> CheckResult:
    """Link 1: a conversation that can never be valid is refused for its body, not the feature."""
    if status in (400, 422):
        return result("messaging feature", True, code="feature.ok")
    if status == 403:
        return result("messaging feature", False, "refused (403)", code="feature.off")
    shown = str(status) if status is not None else "-"
    return result(
        "messaging feature",
        False,
        f"answer {shown}",
        required=False,
        code="feature.unknown",
        status=shown,
    )


def _address(asset: str, webhook_url: str | None, ours: str, result: Result) -> CheckResult:
    """Link 3: the asset delivers its messages to the organisation's message address."""
    if webhook_url is None:
        return result(
            "message address",
            False,
            f"the asset shows no webhook address; it must be {ours}",
            required=False,
            code="address.unknown",
            asset=asset,
            address=ours,
        )
    if webhook_url.rstrip("/") == ours.rstrip("/"):
        return result("message address", True, code="address.ok", asset=asset)
    return result(
        "message address",
        False,
        f"the asset delivers elsewhere; it must be {ours}",
        code="address.other",
        asset=asset,
        address=ours,
    )


def _flow(
    flow: FlowSummary, entry: str, queues: tuple[Queue, ...], result: Result
) -> tuple[list[CheckResult], list[Queue]]:
    """Link 5: the flow reaches a custom messaging queue without a message step first."""
    path = flow_path(flow.document or {})
    if not path.readable:
        line = result(
            "flow",
            False,
            "not Flow Designer's layout",
            required=False,
            code="flow.unknown",
            entry=entry,
        )
        return [line], []
    if path.message_first:
        line = result(
            "flow",
            False,
            "a message step comes before the queue",
            code="flow.messages_first",
            entry=entry,
        )
        return [line], []
    line, used = queues_reached(path.queue_strings, queues, MESSAGING, result)
    return [line], used if line.ok else []


def _teams(
    config: ConversationConfig, queues: list[Queue], result: Result
) -> tuple[list[CheckResult], tuple[Team, ...]]:
    """Link 6: every queue the flow reaches is served by a team the tenant holds."""
    if config.teams is None:
        names = ", ".join(q.name for q in queues)
        line = result("team", False, "unread", required=False, code="team.unknown", queue=names)
        return [line], ()
    by_id = {team.id: team for team in config.teams}
    out: list[CheckResult] = []
    serving: dict[str, Team] = {}
    for queue in queues:
        if queue.teams is None:
            out.append(
                result(
                    "team", False, "unread", required=False, code="team.unknown", queue=queue.name
                )
            )
            continue
        teams = [by_id[i] for i in queue.teams if i in by_id]
        if not teams:
            out.append(result("team", False, "no team", code="team.missing", queue=queue.name))
            continue
        serving.update((team.id, team) for team in teams)
        names = ", ".join(t.name for t in teams)
        out.append(result("team", True, code="team.ok", queue=queue.name, teams=names))
    return out, tuple(serving.values())


def _staff(
    config: ConversationConfig, teams: tuple[Team, ...], session_days: int, result: Result
) -> list[CheckResult]:
    """Link 7: staff of those teams hold capacity for the channel and were logged in to it."""
    names = ", ".join(team.name for team in teams)
    if config.staff is None or config.profiles is None:
        return [result("staff", False, "unread", required=False, code="staff.unknown", teams=names)]
    team_profile = {team.id: team.profile_id for team in teams}
    members = [s for s in config.staff if team_profile.keys() & set(s.teams)]
    if not members:
        return [result("staff", False, "no staff", code="staff.none", teams=names)]
    capacities = [config.profiles.get(_profile_of(s, team_profile)) for s in members]
    capable = sum(1 for count in capacities if count)
    if not capable:
        if None in capacities:  # a profile not read: the site's, or one without a count
            return [
                result("staff", False, "unread", required=False, code="staff.unknown", teams=names)
            ]
        return [result("staff", False, "no capacity", code="staff.no_capacity", teams=names)]
    out = [result("staff", True, code="staff.ok", teams=names, count=str(capable))]
    counts = [config.sessions.get(team.id) for team in teams]
    days = str(session_days)
    if all(count is None for count in counts):
        line = result(
            "sessions", False, "unread", required=False, code="sessions.unknown", days=days
        )
        return [*out, line]
    total = sum(count for count in counts if count is not None)
    if not total and None in counts:  # some teams' sessions were not read
        line = result(
            "sessions", False, "unread", required=False, code="sessions.unknown", days=days
        )
        return [*out, line]
    if not total:
        line = result(
            "sessions", False, "none", required=False, code="sessions.none", teams=names, days=days
        )
        return [*out, line]
    return [*out, result("sessions", True, code="sessions.ok", count=str(total), days=days)]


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
    message_first = False
    while todo:
        current = todo.popleft()
        activity = activities.get(current)
        if _activity(activity) == QUEUE_ACTIVITY:
            strings.update(strings_in(activity))
            continue
        if current != start and MESSAGE_STEP in _activity(activity).casefold():
            message_first = True
            continue
        for following in after.get(current, []):
            if following not in seen:
                seen.add(following)
                todo.append(following)
    return FlowPath(True, message_first, frozenset(strings))


def _activity(activity: object) -> str:
    """Return an activity's ``properties.activityName``, or ``""``."""
    properties = activity.get("properties") if isinstance(activity, dict) else None
    name = properties.get("activityName") if isinstance(properties, dict) else None
    return name if isinstance(name, str) else ""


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

    The channels, assets, entry points and queues are needed (``fetch_config``; a refusal
    raises, as for the work item's chain); teams, profiles, staff and sessions are optional,
    and one that cannot be read is ``None``.

    Raises:
        IntegrationError: ``rejected_<status>``, ``unexpected_response`` or ``unreachable`` for a
            needed listing.
    """
    wxcc = await fetch_config(http, token, host, org, MESSAGING)
    get = bearer(http, token)
    base = f"{host.rstrip('/')}/organization/{org}"
    teams = await _optional(get, base, "/team")
    profiles = await _optional(get, base, "/multimedia-profile")
    known = {str(t.get("id")) for t in teams or []}
    serving = {
        t for q in wxcc.queues if q.channel_type == MESSAGING for t in q.teams or () if t in known
    }
    start = now - timedelta(days=session_days)
    return ConversationConfig(
        wxcc=wxcc,
        feature=await _feature_probe(http, token, wxcc_base_url),
        teams=None if teams is None else tuple(_team(t) for t in teams),
        profiles=None
        if profiles is None
        else {str(p.get("id")): _count(p.get("customMessaging")) for p in profiles},
        staff=await _staff_of(get, base),
        sessions={
            team: await _sessions(http, token, host, team, start, now) for team in sorted(serving)
        },
    )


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
    if items is None or not complete or (items and not any("teamIds" in u for u in items)):
        return None
    return tuple(
        Staff(
            tuple(str(t) for t in u.get("teamIds") or [] if isinstance(t, str)),
            _text(u, "multimediaProfileId") or None,
        )
        for u in items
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
    """Whether a session's channels include custom messaging (the Search API's spelling)."""
    channels = session.get("channelInfo") if isinstance(session, dict) else None
    listed = channels if isinstance(channels, list) else [channels]
    return any(
        isinstance(c, dict) and _text(c, "channelType") == CONVERSATION_CHANNEL_TYPE for c in listed
    )


def _team(item: Mapping[str, Any]) -> Team:
    """Reduce a team to its name and multimedia profile."""
    profile = _text(item, "multiMediaProfileId") or _text(item, "multimediaProfileId")
    return Team(str(item.get("id")), _text(item, "name"), profile or None)


def _count(value: object) -> int | None:
    """Return a profile's capacity count; ``None`` when it shows none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(item: Mapping[str, Any], key: str) -> str:
    """Return a field as text; ``""`` when it is missing."""
    value = item.get(key)
    return value if isinstance(value, str) else ""


async def conversation_lines(
    http: httpx.AsyncClient,
    token: str,
    host: str,
    org: str,
    group: GroupRouting,
    *,
    wxcc_base_url: str,
    message_url: str | None,
    now: datetime,
    session_days: int,
) -> list[CheckResult]:
    """Read the chain from the tenant and judge every link.

    Raises:
        IntegrationError: When a needed listing is refused (``read_conversation``).
    """
    config = await read_conversation(
        http, token, host, org, wxcc_base_url=wxcc_base_url, now=now, session_days=session_days
    )
    return check_conversation(group, config, message_url, session_days)
