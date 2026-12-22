"""Describe a Webex Contact Center tenant as a document, check it and plan how to apply it.

A small environment for building a test tenant from text and taking it down again
(``docs/wxcc-tenant.md``). The description is JSON in a syntax of our own: skills, skill
profiles, multimedia profiles, desktop layouts, teams, users, queues, channels, assets, flows
and entry points, next to the OpenPlanner services that send work to them. It names what should
exist, never a platform payload.

Three commands, none of which calls the platform:

- ``check FILE``: the syntax, every reference, and the contract of OpenPlanner's tasks (the
  chain the runbook calls "Matching a group to its queue", plus the skills a service requires).
- ``plan FILE``: the objects in the order of their dependencies, each with the ways to make it
  (the configuration API, an MCP tool, or by hand) from ``docs/wxcc-tenant/capabilities.json``.
  ``plan FILE --teardown`` is the way back: the objects the prefix marks, in reverse order.
- ``schema``: the JSON Schema of the syntax, kept in ``docs/wxcc-tenant/v1.json``.

The live tenant is checked by ``python -m app.cli wxcc-config-check`` as before.
"""

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.adapters.wxcc import ROUTING_KEY, SKILLS_KEY
from app.adapters.wxcc_config import names_match
from app.domain.contact_center_provisioning import carries_prefix

HOME = Path(__file__).resolve().parent.parent / "docs" / "wxcc-tenant"
"""Where the schema, the example and the capabilities live."""

KINDS = (
    "skills",
    "skill_profiles",
    "multimedia_profiles",
    "sites",
    "desktop_layouts",
    "teams",
    "users",
    "queues",
    "channels",
    "assets",
    "flows",
    "entry_points",
)
"""The kinds of object of a tenant, in the order they are applied: each kind only refers to
kinds before it."""

RESERVED_VARIABLES = frozenset({ROUTING_KEY, SKILLS_KEY, "openplannerInteraction"})
"""The flow variables OpenPlanner writes itself; a route may test them without declaring them."""

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
"""A variable named in a value, as ``{prefix}``."""
PREFIX = "prefix"
"""The variable that marks the objects of one environment: what a teardown may remove."""

Name = Annotated[str, Field(min_length=1, max_length=80)]
VariableName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=40)]
Region = Literal["eu1", "eu2", "us1", "ca1", "anz1", "jp1", "sg1"]
ChannelType = Literal["work_item", "custom_messaging", "telephony", "chat", "email", "social"]
TASK_CHANNEL: Mapping[str, ChannelType] = {"form": "work_item", "conversation": "custom_messaging"}
"""The channel type of each kind of task OpenPlanner sends (``group_contact_center.task_kind``):
a work item, or a conversation the staff member and the participant write in (ADR 0123)."""
SkillType = Literal["boolean", "proficiency", "text", "enum"]
Value = bool | int | str


class _Model(BaseModel):
    """A part of the description: unknown keys are refused, so a typing error is never ignored."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Service(_Model):
    """An OpenPlanner service (group) that sends its work items to this tenant.

    Attributes:
        slug: The service's web address in OpenPlanner.
        routing_value: What it sends as ``openplannerGroup``; empty is the slug.
        task_kind: What its bookings become at the contact center: ``form`` (a work item, the
            default) or ``conversation`` (a ``customMessaging`` task, ADR 0123).
        channel: Its *WxCC work item-kanaal*.
        business_address: Its *WxCC business address*.
        requirements: Each set of contact-center skill codes one of its bookings can require
            (its flow's skills plus those of a subject); sent sorted in ``openplannerSkills``.
            By convention a code is the name of the skill at the contact center.
    """

    slug: Name
    routing_value: str = ""
    task_kind: Literal["form", "conversation"] = "form"
    channel: Name
    business_address: Name
    requirements: tuple[tuple[Name, ...], ...] = ()

    @property
    def route_value(self) -> str:
        """The value the flow receives in ``openplannerGroup``."""
        return self.routing_value or self.slug


class Skill(_Model):
    """A skill definition.

    Attributes:
        name: The skill's name at the contact center.
        code: The contact-center code OpenPlanner sends for it (*Skills and capacity*); empty
            is the name. It lets the name carry the environment's prefix while the code stays.
        type: The kind of value a profile holds of it.
        values: The choices of an ``enum`` skill.
    """

    name: Name
    code: Name | None = None
    type: SkillType = "boolean"
    values: tuple[str, ...] = ()


class SkillValue(_Model):
    """What a skill profile holds of one skill."""

    skill: Name
    value: Value = True


class SkillProfile(_Model):
    """A set of skill values, given to a user or to a team."""

    name: Name
    skills: tuple[SkillValue, ...] = ()


class MultimediaProfile(_Model):
    """How many contacts of each channel type an agent handles at once."""

    name: Name
    work_item: int = Field(default=1, ge=0)
    custom_messaging: int = Field(default=0, ge=0)
    telephony: int = Field(default=0, ge=0)
    chat: int = Field(default=0, ge=0)
    email: int = Field(default=0, ge=0)
    social: int = Field(default=0, ge=0)


class Site(_Model):
    """A site of the tenant, for an environment that brings its own.

    The platform asks every site for a multimedia profile; a team or a user with a profile of
    their own overrides it.
    """

    name: Name
    multimedia_profile: Name


class DesktopLayout(_Model):
    """A layout of the agent desktop, named and described; its content is not part of v1."""

    name: Name
    description: str = ""


class Team(_Model):
    """A team of agents; its profiles hold for a member without profiles of their own."""

    name: Name
    site: str = ""
    """The name of its site: one of ``sites``, or one the tenant already has."""
    skill_profile: Name | None = None
    multimedia_profile: Name | None = None
    desktop_layout: Name | None = None


class User(_Model):
    """An agent: the teams they sign in to and the profiles of their own."""

    email: Name
    teams: tuple[Name, ...] = ()
    skill_profile: Name | None = None
    multimedia_profile: Name | None = None


class Queue(_Model):
    """A queue: its channel type, how it chooses an agent and the teams that serve it."""

    name: Name
    channel_type: ChannelType = "work_item"
    routing: Literal["longest_available_agent", "skills_based"] = "skills_based"
    teams: tuple[Name, ...] = ()


class Channel(_Model):
    """A custom channel of the digital side; OpenPlanner needs one of type ``work_item``."""

    name: Name
    type: ChannelType = "work_item"


class Asset(_Model):
    """A channel asset with its business address.

    ``data_schema`` ``openplanner`` is the schema of the runbook, for a work item asset: the keys
    of ``app.adapters.wxcc.WORK_ITEM_FIELDS``, all viewable but ``meetingLink`` (the agent opens
    it through the Screen Pop), only ``bookingReference`` required.
    ``message_webhook`` ``openplanner`` is for a messaging asset: its webhook address and secret
    are the ones the portal shows under *Chat messages* (runbook), so the staff member's messages
    reach the participant. The secret itself is never part of a description.
    """

    name: Name
    channel: Name
    business_address: Name
    data_schema: Literal["openplanner"] | None = None
    message_webhook: Literal["openplanner"] | None = None


class Requirement(_Model):
    """A skill a contact requires of the agent: equal to ``value``, or at least it."""

    skill: Name
    value: Value = True
    op: Literal["is", "at_least"] = "is"


class Route(_Model):
    """One branch of a flow: when every variable in ``when`` has its value, queue the contact.

    The first route that matches wins, so the most specific comes first. ``require`` is the
    skill requirement the flow sets on the contact for a skills-based queue.
    """

    when: dict[Name, str] = Field(default_factory=dict)
    require: tuple[Requirement, ...] = ()
    queue: Name


class Flow(_Model):
    """A flow by what it does, not by its activities.

    Attributes:
        name: The flow's name.
        variables: Flow variables of the organisation's own that routes test (the routing
            variables of ADR 0081); OpenPlanner's own three need no declaration.
        probe: Whether a work item of kind ``probe`` ends before any queue (ADR 0082).
        screen_pop: Whether the agent gets a Screen Pop of ``meetingLink``.
        messages_before_queue: Whether the flow sends or awaits a message before it queues (a
            greeting, a wait for the first message, a repeating queue text). A conversation of
            an appointment queues at once; the sample messaging flow does not.
        routes: The branches, the most specific first.
        fallback_queue: Where a contact goes that no route matches.
    """

    name: Name
    variables: tuple[Name, ...] = ()
    probe: bool = True
    screen_pop: bool = True
    messages_before_queue: bool = False
    routes: tuple[Route, ...] = ()
    fallback_queue: Name


class EntryPoint(_Model):
    """An entry point: the asset whose contacts it takes and the flow it starts."""

    name: Name
    channel_type: ChannelType = "work_item"
    asset: Name | None = None
    flow: Name
    active: bool = True


class Tenant(_Model):
    """A tenant as it should be: version 1 of the syntax.

    ``variables`` holds values that a description names more than once, by convention ``prefix``
    for the start of the names of this tenant's objects. ``{name}`` in any value below is
    replaced by the variable's value before the description is read (``parse``).
    """

    version: Literal[1]
    name: Name
    region: Region
    variables: dict[VariableName, str] = Field(default_factory=dict)
    services: tuple[Service, ...] = ()
    skills: tuple[Skill, ...] = ()
    skill_profiles: tuple[SkillProfile, ...] = ()
    multimedia_profiles: tuple[MultimediaProfile, ...] = ()
    sites: tuple[Site, ...] = ()
    desktop_layouts: tuple[DesktopLayout, ...] = ()
    teams: tuple[Team, ...] = ()
    users: tuple[User, ...] = ()
    queues: tuple[Queue, ...] = ()
    channels: tuple[Channel, ...] = ()
    assets: tuple[Asset, ...] = ()
    flows: tuple[Flow, ...] = ()
    entry_points: tuple[EntryPoint, ...] = ()


class Capability(_Model):
    """The ways one kind of object is made and removed.

    Attributes:
        api: The call of the configuration API that makes it (method and path).
        api_remove: The call that removes it.
        read: The MCP tool that reads it back, if any.
        write: The MCP tools that make or change it, if any.
        remove: The MCP tool that removes it, if any.
        by_hand: Where a person makes it.
        after: What the MCP tools leave to do after they have written it.
    """

    api: str | None = None
    api_remove: str | None = None
    read: str | None = None
    write: str | None = None
    remove: str | None = None
    by_hand: str
    after: str | None = None


class Capabilities(_Model):
    """What Cisco's API reference and MCP server offered on ``as_of``, per kind.

    A file, so it changes without a change of code.
    """

    as_of: str
    source: str
    kinds: dict[str, Capability]


@dataclass(frozen=True)
class Finding:
    """One result of the check: an ``error`` blocks, a ``warning`` is advice."""

    level: Literal["error", "warning"]
    code: str
    path: str
    message: str


@dataclass(frozen=True)
class Step:
    """One object to make or remove.

    ``how`` is the first way there is: the configuration API (``api``), an MCP tool (``mcp``)
    or a person (``by_hand``). A user is never made or deleted: ``assign`` gives them the teams
    and profiles of the description, ``detach`` takes those of this environment away.
    """

    number: int
    kind: str
    name: str
    action: Literal["create", "assign", "delete", "detach"]
    how: Literal["api", "mcp", "by_hand"]
    api: str
    mcp: str
    by_hand: str
    after: str | None
    read: str | None


def _error(code: str, path: str, message: str) -> Finding:
    """Return a blocking finding."""
    return Finding("error", code, path, message)


def _warning(code: str, path: str, message: str) -> Finding:
    """Return an advisory finding."""
    return Finding("warning", code, path, message)


def names_of(tenant: Tenant, kind: str) -> list[str]:
    """Return the names of the objects of ``kind`` (a user's is the address)."""
    return [str(getattr(item, "email", None) or item.name) for item in getattr(tenant, kind)]


def _duplicates(tenant: Tenant) -> Iterator[Finding]:
    """Yield an error for every name used twice within a kind.

    A business address is unique among the assets of one channel: a work item asset and a
    messaging asset may share one, and the channel's name then selects the asset.
    """
    listed = {kind: names_of(tenant, kind) for kind in KINDS}
    listed["assets (business address)"] = [
        f"{a.business_address} on {a.channel}" for a in tenant.assets
    ]
    listed["services"] = [s.slug for s in tenant.services]
    listed["skills (code)"] = [s.code or s.name for s in tenant.skills]
    for kind, names in listed.items():
        for name in sorted({n for n in names if names.count(n) > 1}):
            label = name if kind != "users" else "a user"
            yield _error("duplicate", kind, f"{label} is described more than once")


def _references(tenant: Tenant) -> Iterator[Finding]:
    """Yield an error for every name that refers to an object the description does not hold."""
    uses: list[tuple[str, str, Iterable[str | None]]] = []
    for profile in tenant.skill_profiles:
        uses.append(
            (f"skill_profiles[{profile.name}]", "skills", (v.skill for v in profile.skills))
        )
    for site in tenant.sites:
        uses.append((f"sites[{site.name}]", "multimedia_profiles", [site.multimedia_profile]))
    for team in tenant.teams:
        at = f"teams[{team.name}]"
        uses += [
            (at, "skill_profiles", [team.skill_profile]),
            (at, "multimedia_profiles", [team.multimedia_profile]),
            (at, "desktop_layouts", [team.desktop_layout]),
        ]
    for number, user in enumerate(tenant.users, 1):
        at = f"users[{number}]"
        uses += [
            (at, "teams", user.teams),
            (at, "skill_profiles", [user.skill_profile]),
            (at, "multimedia_profiles", [user.multimedia_profile]),
        ]
    for queue in tenant.queues:
        uses.append((f"queues[{queue.name}]", "teams", queue.teams))
    for asset in tenant.assets:
        uses.append((f"assets[{asset.name}]", "channels", [asset.channel]))
    for flow in tenant.flows:
        at = f"flows[{flow.name}]"
        uses.append((at, "queues", [flow.fallback_queue, *(r.queue for r in flow.routes)]))
        uses.append((at, "skills", (q.skill for r in flow.routes for q in r.require)))
    for point in tenant.entry_points:
        at = f"entry_points[{point.name}]"
        uses += [(at, "assets", [point.asset]), (at, "flows", [point.flow])]
    known = {kind: set(names_of(tenant, kind)) for kind in KINDS}
    for at, kind, names in uses:
        for name in sorted({n for n in names if n is not None and n not in known[kind]}):
            yield _error("reference", at, f"{name} is not among the {kind.replace('_', ' ')}")


def _fits(skill: Skill, value: Value) -> bool:
    """Return whether ``value`` is a value a skill of this type can have."""
    if skill.type == "boolean":
        return isinstance(value, bool)
    if skill.type == "proficiency":
        return type(value) is int and 0 <= value <= 10
    return isinstance(value, str) and (skill.type == "text" or value in skill.values)


def _skill_values(tenant: Tenant) -> Iterator[Finding]:
    """Yield an error for every profile value and requirement of the wrong type for its skill."""
    skills = {s.name: s for s in tenant.skills}
    held = [
        (f"skill_profiles[{p.name}]", v.skill, v.value)
        for p in tenant.skill_profiles
        for v in p.skills
    ]
    asked = [
        (f"flows[{f.name}]", q.skill, q.value)
        for f in tenant.flows
        for r in f.routes
        for q in r.require
    ]
    for at, name, value in [*held, *asked]:
        skill = skills.get(name)
        if skill is not None and not _fits(skill, value):
            yield _error(
                "skill.value", at, f"{value!r} is no value of the {skill.type} skill {name}"
            )


def _met(requirement: Requirement, held: Mapping[str, Value]) -> bool:
    """Return whether a profile's values meet one requirement."""
    value, asked = held.get(requirement.skill), requirement.value
    if requirement.op == "at_least":
        return type(value) is int and type(asked) is int and value >= asked
    return value is not None and value == asked


def _staffed(tenant: Tenant, queue: Queue, route: Route) -> bool:
    """Return whether an agent of the queue's teams meets every requirement of ``route``.

    An agent's profile is their own, else the one of the team they sign in to.
    """
    profiles = {p.name: {v.skill: v.value for v in p.skills} for p in tenant.skill_profiles}
    teams = {t.name: t for t in tenant.teams if t.name in queue.teams}
    for user in tenant.users:
        for team in (teams[name] for name in user.teams if name in teams):
            held = profiles.get(user.skill_profile or team.skill_profile or "", {})
            if all(_met(requirement, held) for requirement in route.require):
                return True
    return False


def _routes(tenant: Tenant) -> Iterator[Finding]:
    """Check every route: declared variables, a skills-based queue for requirements, an agent."""
    queues = {q.name: q for q in tenant.queues}
    for flow in tenant.flows:
        at = f"flows[{flow.name}]"
        for name in sorted({k for r in flow.routes for k in r.when} - RESERVED_VARIABLES):
            if name not in flow.variables:
                yield _error("route.variable", at, f"a route tests {name}, which is not declared")
        for route in flow.routes:
            queue = queues.get(route.queue)
            if queue is None or not route.require:
                continue
            asked = ", ".join(q.skill for q in route.require)
            if queue.routing != "skills_based":
                yield _error(
                    "route.not_skills_based",
                    at,
                    f"{asked} required on {queue.name}, which is not skills based",
                )
            elif not _staffed(tenant, queue, route):
                yield _warning(
                    "route.unstaffed", at, f"no agent of {queue.name} holds {asked} together"
                )


def _multimedia(tenant: Tenant) -> Iterator[Finding]:
    """Warn for a team whose multimedia profile takes none of the tasks of a queue it serves."""
    profiles = {p.name: p for p in tenant.multimedia_profiles}
    teams = {t.name: t for t in tenant.teams}
    for kind in sorted(set(TASK_CHANNEL.values())):
        serving = {n for q in tenant.queues if q.channel_type == kind for n in q.teams}
        for team in (teams[name] for name in sorted(serving) if name in teams):
            profile = profiles.get(team.multimedia_profile or "")
            if profile is not None and getattr(profile, kind) == 0:
                yield _warning(
                    "multimedia.capacity",
                    f"teams[{team.name}]",
                    f"{profile.name} takes no {kind.replace('_', ' ')}, so the team gets none",
                )


def _route_for(flow: Flow, values: Mapping[str, str]) -> Route | None:
    """Return the first route that certainly matches ``values`` (OpenPlanner's variables only)."""
    for route in flow.routes:
        if all(values.get(name) == value for name, value in route.when.items()):
            return route
    return None


def _service(tenant: Tenant, service: Service) -> Iterator[Finding]:
    """Walk a service's chain: channel, asset, entry point, flow, queues and its skills.

    The channel type follows the service's kind of task; each link stops the walk when it is
    missing, as the links behind it cannot be judged.
    """
    at, wanted = f"services[{service.slug}]", TASK_CHANNEL[service.task_kind]
    label = wanted.replace("_", " ")
    channel = next((c for c in tenant.channels if c.name == service.channel), None)
    if channel is None or channel.type != wanted:
        yield _error("service.channel", at, f"{service.channel} is no {label} channel")
        return
    asset = next(
        (
            a
            for a in tenant.assets
            if a.business_address == service.business_address and a.channel == channel.name
        ),
        None,
    )
    if asset is None:
        there = [a.name for a in tenant.assets if a.channel == channel.name]
        hint = f"give {' or '.join(there)} the same address" if there else "it has no asset"
        yield _error(
            "service.asset", at, f"no asset on {channel.name} has its business address: {hint}"
        )
        return
    if service.task_kind == "form" and asset.data_schema is None:
        yield _error("service.schema", at, f"{asset.name} lacks the work item data schema")
    if service.task_kind == "conversation" and asset.message_webhook is None:
        yield _error(
            "service.message_webhook",
            at,
            f"{asset.name} delivers no messages to OpenPlanner: a reply reaches nobody, and a "
            "flow step that sends a message ends the task",
        )
    point = next(
        (
            p
            for p in tenant.entry_points
            if p.active and p.asset == asset.name and p.channel_type == wanted
        ),
        None,
    )
    if point is None:
        yield _error("service.entry_point", at, f"no active {label} entry point for {asset.name}")
        return
    flow = next((f for f in tenant.flows if f.name == point.flow), None)
    if flow is not None:
        yield from _flow_advice(service, flow)
        yield from _service_flow(tenant, service, flow)


def _flow_advice(service: Service, flow: Flow) -> Iterator[Finding]:
    """Warn for what the flow of this kind of task should do and does not.

    A work item flow ends the probe and pops the meeting link. A conversation carries its link
    in the first message and has no probe; its flow should send or await nothing before the
    queue (lab runs of 2026-11-12, ``docs/research/call-page-on-the-meetings-sdk.md`` 9.4).
    """
    at = f"services[{service.slug}]"
    if service.task_kind == "conversation":
        if flow.messages_before_queue:
            yield _warning(
                "flow.messages", at, f"{flow.name} sends or awaits a message before the queue"
            )
        return
    if not flow.probe:
        yield _warning("flow.probe", at, f"{flow.name} does not end a probe; an agent may see it")
    if not flow.screen_pop:
        yield _warning("flow.screen_pop", at, f"{flow.name} has no Screen Pop of the meeting link")


def _service_flow(tenant: Tenant, service: Service, flow: Flow) -> Iterator[Finding]:
    """Check the flow a service's work reaches: its branch, its queues and the skills."""
    at, value = f"services[{service.slug}]", service.route_value
    wanted = TASK_CHANNEL[service.task_kind]
    mine = [r for r in flow.routes if r.when.get(ROUTING_KEY) == value]
    if not mine:
        yield _warning(
            "service.branch", at, f"{flow.name} has no route for {value}: the fallback queue"
        )
    queues = {q.name: q for q in tenant.queues}
    for name in sorted({flow.fallback_queue, *(r.queue for r in flow.routes)}):
        queue = queues.get(name)
        if queue is not None and queue.channel_type != wanted:
            yield _error("queue.type", at, f"{flow.name} queues to {name}, not a {wanted} queue")
    reached = {r.queue for r in mine} or {flow.fallback_queue}
    if not any(names_match(value, name) for name in reached):
        yield _warning("queue.naming", at, f"no queue it reaches is named after {value}")
    code_of = {s.name: s.code or s.name for s in tenant.skills}
    for codes in service.requirements:
        joined = ",".join(sorted(codes))
        route = _route_for(flow, {ROUTING_KEY: value, SKILLS_KEY: joined})
        if route is None or not set(codes) <= {code_of.get(q.skill) for q in route.require}:
            where = route.queue if route else flow.fallback_queue
            yield _error(
                "skills.unrouted", at, f"work that requires {joined} reaches {where} without it"
            )


def check(tenant: Tenant) -> list[Finding]:
    """Return every finding of a description, errors and warnings, in a stable order."""
    return [
        *_duplicates(tenant),
        *_references(tenant),
        *_skill_values(tenant),
        *_routes(tenant),
        *_multimedia(tenant),
        *(finding for service in tenant.services for finding in _service(tenant, service)),
    ]


def _step(
    number: int, kind: str, name: str, way: Capability, action: Literal["create", "delete"]
) -> Step:
    """Return the step for one object: the ways to make it, or the ways to remove it."""
    making = action == "create"
    api = (way.api if making else way.api_remove) or ""
    mcp = (way.write if making else way.remove) or ""
    for_user = {"create": "assign", "delete": "detach"}[action]
    return Step(
        number=number,
        kind=kind,
        name=name,
        action=for_user if kind == "users" else action,  # type: ignore[arg-type]
        how="api" if api else "mcp" if mcp else "by_hand",
        api=api,
        mcp=mcp,
        by_hand=way.by_hand,
        after=way.after if making and mcp else None,
        read=way.read,
    )


def plan(tenant: Tenant, capabilities: Capabilities) -> list[Step]:
    """Return one step per object, in the order of ``KINDS``; a user is numbered, never named."""
    steps: list[Step] = []
    for kind in KINDS:
        for position, name in enumerate(names_of(tenant, kind), 1):
            shown = f"user {position}" if kind == "users" else name
            steps.append(_step(len(steps) + 1, kind, shown, capabilities.kinds[kind], "create"))
    return steps


def teardown(tenant: Tenant, capabilities: Capabilities) -> tuple[list[Step], list[str]]:
    """Return the steps that take an environment down, and the objects that are kept.

    Only an object whose name carries the description's ``prefix`` is removed, in the reverse
    order of ``KINDS`` so nothing is removed while something still refers to it. A user is never
    deleted: one who is in a marked team or holds a marked profile is detached from them first.
    Everything else the description names is kept and listed, because it was not made here.

    Raises:
        ValueError: When the description has no ``prefix``: nothing then says what is its own.
    """
    prefix = tenant.variables.get(PREFIX, "")
    if not prefix:
        raise ValueError(f"a teardown needs the variable {PREFIX}: it marks what may be removed")
    steps: list[Step] = []
    kept: list[str] = []
    for kind in reversed(KINDS):
        way = capabilities.kinds[kind]
        if kind == "users":
            for position, user in enumerate(tenant.users, 1):
                theirs = [*user.teams, user.skill_profile or "", user.multimedia_profile or ""]
                if any(carries_prefix(name, prefix) for name in theirs):
                    steps.append(_step(len(steps) + 1, kind, f"user {position}", way, "delete"))
            continue
        for name in names_of(tenant, kind):
            if carries_prefix(name, prefix):
                steps.append(_step(len(steps) + 1, kind, name, way, "delete"))
            else:
                kept.append(f"{kind} {name}")
    return steps, kept


def expand(value: object, variables: Mapping[str, str]) -> object:
    """Return ``value`` with every ``{name}`` in its strings replaced; keys are left as they are.

    Raises:
        ValueError: When a value names a variable that is not defined.
    """

    def fill(match: re.Match[str]) -> str:
        if match.group(1) not in variables:
            raise ValueError(f"{match.group(0)} is not among the variables")
        return variables[match.group(1)]

    if isinstance(value, str):
        return PLACEHOLDER.sub(fill, value)
    if isinstance(value, list):
        return [expand(item, variables) for item in value]
    if isinstance(value, dict):
        return {key: expand(item, variables) for key, item in value.items()}
    return value


def parse(document: object) -> Tenant:
    """Read a description: fill in its variables, then hold it to the syntax.

    The values of ``variables`` themselves are taken as written, so a variable never names
    another one.

    Raises:
        ValueError: For an undefined variable, and (as pydantic's ``ValidationError``) for
            anything the syntax refuses.
    """
    if isinstance(document, dict):
        variables = document.get("variables", {})
        if isinstance(variables, dict) and all(isinstance(v, str) for v in variables.values()):
            document = {
                key: item if key == "variables" else expand(item, variables)
                for key, item in document.items()
            }
    return Tenant.model_validate(document)


def schema_text() -> str:
    """Return the JSON Schema of the syntax as the text of ``docs/wxcc-tenant/v1.json``."""
    return json.dumps(Tenant.model_json_schema(), indent=2, sort_keys=True) + "\n"


def load_capabilities(path: Path) -> Capabilities:
    """Read the capabilities file; it must name exactly the kinds of ``KINDS``.

    Raises:
        ValueError: When the file is not valid or misses a kind.
    """
    capabilities = Capabilities.model_validate_json(path.read_text())
    if tuple(capabilities.kinds) != KINDS:
        raise ValueError(f"{path.name} must name these kinds, in this order: {', '.join(KINDS)}")
    return capabilities


def load(path: Path, out: Callable[[str], object]) -> Tenant | None:
    """Read the description in ``path``; say through ``out`` why it cannot be read.

    Returns:
        The description, or ``None`` when the file is not there, is not JSON, names a variable
        that is not defined or does not follow the syntax.
    """
    try:
        return parse(json.loads(path.read_text()))
    except OSError as error:
        out(f"syntax: {path} cannot be read: {error.strerror}\n")
    except ValidationError as error:
        for problem in error.errors(include_input=False, include_url=False):
            out(f"syntax {'.'.join(str(p) for p in problem['loc'])}: {problem['msg']}\n")
    except ValueError as error:  # not JSON, or a variable that is not defined
        out(f"syntax: {error}\n")
    return None


def _step_line(step: Step) -> str:
    """Return a step as one line of the plan: every way there is, the first one first."""
    parts = [
        f"{step.number:02d} {step.action} {step.kind} {step.name}",
        f"api: {step.api}" if step.api else "",
        f"mcp: {step.mcp}" if step.mcp else "",
        f"note: {step.after}" if step.after else "",
        f"by hand: {step.by_hand}",
        f"read back: {step.read}" if step.read else "",
    ]
    return " | ".join(part for part in parts if part)


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``check``, ``plan`` or ``schema``; 1 for errors or a refusal, 2 for bad syntax."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "plan"):
        command = commands.add_parser(name)
        command.add_argument("file", type=Path)
    commands.choices["plan"].add_argument(
        "--capabilities", type=Path, default=HOME / "capabilities.json"
    )
    commands.choices["plan"].add_argument(
        "--teardown", action="store_true", help="the way back: remove what the prefix marks"
    )
    commands.add_parser("schema")
    args = parser.parse_args(argv)
    out = sys.stdout.write
    if args.command == "schema":
        out(schema_text())
        return 0
    tenant = load(args.file, out)
    if tenant is None:
        return 2
    findings = check(tenant)
    for finding in findings:
        out(f"{finding.level} {finding.code} {finding.path}: {finding.message}\n")
    failed = any(f.level == "error" for f in findings)
    if args.command == "check":
        out("" if findings else "no findings\n")
        return int(failed)
    if failed:
        return 1
    try:
        capabilities = load_capabilities(args.capabilities)
    except (OSError, ValueError) as error:  # a pydantic ValidationError is a ValueError
        out(f"syntax: {args.capabilities.name}: {error}\n")
        return 2
    kept: list[str] = []
    if not args.teardown:
        steps = plan(tenant, capabilities)
    else:
        try:
            steps, kept = teardown(tenant, capabilities)
        except ValueError as error:
            out(f"refused: {error}\n")
            return 1
    for step in steps:
        out(_step_line(step) + "\n")
    for name in kept:
        out(f"kept {name}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
