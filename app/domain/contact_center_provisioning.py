"""What an organisation's contact center needs, and what it holds (ADR 0132, step 1: *Plan*).

The model and the comparison; ``contact_center_provisioning_service`` runs them:

    plan(org) ─► authorise integrations.manage ─► the organisation's own connection
              ─► its contact-center groups and its skills with a contact-center code
              ─► the platform's adapter: the objects those groups need   (``wanted``)
              ─► the platform's adapter: what the tenant holds, read only (``inventory``)
              ─► ``compare``: per object exists, missing, in the way or unknown

Nothing is written at the platform. The domain owns the model and the comparison; which objects
a platform needs for a group, and how they are named, is its adapter's (each platform its own
objects, as each describes its own routing attributes, ADR 0032 point 4).

An object is matched on what makes it work, not on its name alone (``Wanted.match``): an asset on
the group's channel with the group's business address is the group's asset, whoever made it and
whatever it is called (ADR 0132 point 5). A name that is taken by an object that does not match is
*in the way*. A kind whose listing could not be read is *unknown*, never *missing*.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.domain.contact_center import ContactCenterRouting, TaskKind

PREFIX_MAX = 20
"""The longest prefix (ADR 0132, *Settings*)."""
PREFIX_JOINS = ("_", "-", " ")
"""What may follow the prefix in a name that carries it (a safety rule, ADR 0132 *Settings*)."""


class ObjectKind(StrEnum):
    """The kinds of object a contact center is provisioned with, in the order they are made.

    A closed list: a platform's adapter maps its own objects onto it.
    """

    SKILL = "skill"
    MULTIMEDIA_PROFILE = "multimedia_profile"
    SITE = "site"
    TEAM = "team"
    QUEUE = "queue"
    CHANNEL = "channel"
    ASSET = "asset"
    ENTRY_POINT = "entry_point"


class ObjectState(StrEnum):
    """Where one wanted object stands in the tenant."""

    EXISTS = "exists"
    """An object of its kind matches it (by ``match``) and has its ``detail``."""
    MISSING = "missing"
    """Nothing of its kind matches it and its name is free."""
    IN_THE_WAY = "in_the_way"
    """Its name is taken by an object that does not match, or the match has another detail."""
    UNKNOWN = "unknown"
    """Its kind could not be read; nothing is said about it."""


class PlanProblem(StrEnum):
    """Why a plan has no lines, or lines that are all unknown."""

    NO_CONNECTION = "no_connection"
    """The organisation has no contact-center connection of its own (ADR 0032 point 9)."""
    UNSUPPORTED = "unsupported"
    """The connection's platform has no provisioning adapter, or connections cannot be kept."""
    NOT_SIGNED_IN = "not_signed_in"
    """The connection lacks a client secret or refresh token, so no token can be had."""
    UNREADABLE = "unreadable"
    """The tenant refused or could not be reached; ``ProvisioningPlan.error`` has the code."""


@dataclass(frozen=True)
class GroupNeeds:
    """What one contact-center group asks of the platform.

    Attributes:
        slug: The group's slug: part of the names of its own objects.
        routing: The group's routing at the platform (ADR 0032): its task kind and attributes.
    """

    slug: str
    routing: ContactCenterRouting

    @property
    def task_kind(self) -> TaskKind:
        """The kind of task the group's requests become (ADR 0123 point 8)."""
        return self.routing.task_kind


@dataclass(frozen=True)
class Wanted:
    """One object the organisation's groups need.

    Attributes:
        kind: Its kind.
        name: The name it has, or gets when it is made: the prefix and more, unless a group's
            own field names it (ADR 0132 point 5).
        match: What an object of the tenant must have to be this one (the adapter's key, in
            lower case: a name, or a channel and an address).
        detail: What it must also have, such as a channel type; ``""`` asks nothing.
        groups: The slugs of the groups that need it, sorted.
    """

    kind: ObjectKind
    name: str
    match: str
    detail: str = ""
    groups: tuple[str, ...] = ()


@dataclass(frozen=True)
class Found:
    """One object the tenant holds, reduced to what the comparison needs.

    Attributes:
        kind: Its kind.
        name: Its name at the platform.
        match: Its key, made by the adapter the way it makes ``Wanted.match``.
        detail: Its detail, such as a channel type.
    """

    kind: ObjectKind
    name: str
    match: str
    detail: str = ""


@dataclass(frozen=True)
class Inventory:
    """What the tenant holds, of the kinds that could be read.

    Attributes:
        found: The objects read.
        unreadable: The kinds whose listing was refused; their wanted objects are unknown.
    """

    found: tuple[Found, ...] = ()
    unreadable: frozenset[ObjectKind] = frozenset()


@dataclass(frozen=True)
class PlanLine:
    """One wanted object and where it stands.

    Attributes:
        kind: Its kind.
        name: Its wanted name.
        state: Where it stands.
        found_name: The name of the object that matches it or is in its way; ``None`` when none.
        groups: The groups that need it.
        carries_prefix: Whether its wanted name carries the organisation's prefix, so that
            OpenPlanner may make it under that name (ADR 0132 point 2).
    """

    kind: ObjectKind
    name: str
    state: ObjectState
    found_name: str | None
    groups: tuple[str, ...]
    carries_prefix: bool


@dataclass(frozen=True)
class ProvisioningPlan:
    """The plan of one organisation: what its contact center needs and what it holds.

    Attributes:
        prefix: The prefix its objects carry.
        lines: One line per wanted object, in the order they would be made.
        problem: Why there are no lines or only unknown ones; ``None`` when the tenant was read.
        error: The platform's code when the tenant could not be read (``rejected_403``).
        groups: The slugs of the contact-center groups the plan is for.
        compared: Whether the tenant was asked; ``False``: the wanted objects only, all unknown.
    """

    prefix: str
    lines: tuple[PlanLine, ...] = ()
    problem: PlanProblem | None = None
    error: str = ""
    groups: tuple[str, ...] = ()
    compared: bool = True

    def count(self, state: ObjectState) -> int:
        """Return how many lines are in ``state``."""
        return sum(1 for line in self.lines if line.state is state)


def default_prefix(organisation: str) -> str:
    """Return the prefix of an organisation without one of its own: its slug in upper case.

    The slug's grammar (``a-z``, ``0-9``, ``-``) leaves a valid prefix once it is cut to
    ``PREFIX_MAX`` and stripped of a trailing ``-``; a one-letter slug is doubled to reach two.
    """
    prefix = organisation.upper()[:PREFIX_MAX].rstrip("-")
    return prefix if len(prefix) > 1 else (prefix * 2 or "OP")


def carries_prefix(name: str, prefix: str) -> bool:
    """Whether ``name`` equals ``prefix`` or continues it with ``_``, ``-`` or a space."""
    return name == prefix or any(name.startswith(prefix + join) for join in PREFIX_JOINS)


def compare(wanted: Iterable[Wanted], inventory: Inventory, prefix: str) -> tuple[PlanLine, ...]:
    """Return where each wanted object stands in ``inventory``, in the order of ``ObjectKind``.

    A matching object of the same kind decides: it exists when its detail is the wanted one (or
    none is wanted), else it is in the way. Without a match, an object of the same kind with the
    wanted name (case ignored) is in the way; otherwise it is missing.
    """
    order = list(ObjectKind)
    lines = [_line(item, inventory, prefix) for item in wanted]
    return tuple(sorted(lines, key=lambda line: order.index(line.kind)))


def _line(item: Wanted, inventory: Inventory, prefix: str) -> PlanLine:
    """Return the plan line of one wanted object."""
    own = carries_prefix(item.name, prefix)
    if item.kind in inventory.unreadable:
        return PlanLine(item.kind, item.name, ObjectState.UNKNOWN, None, item.groups, own)
    same_kind = [found for found in inventory.found if found.kind is item.kind]
    match = next((found for found in same_kind if found.match == item.match), None)
    if match is not None:
        state = (
            ObjectState.EXISTS
            if not item.detail or match.detail == item.detail
            else ObjectState.IN_THE_WAY
        )
        return PlanLine(item.kind, item.name, state, match.name, item.groups, own)
    name = item.name.casefold()
    taken = next((found for found in same_kind if found.name.casefold() == name), None)
    if taken is not None:
        return PlanLine(item.kind, item.name, ObjectState.IN_THE_WAY, taken.name, item.groups, own)
    return PlanLine(item.kind, item.name, ObjectState.MISSING, None, item.groups, own)


def plan_kinds(lines: Sequence[PlanLine]) -> list[tuple[ObjectKind, list[PlanLine]]]:
    """Return the lines grouped by kind, in ``ObjectKind`` order; empty kinds left out."""
    return [
        (kind, [line for line in lines if line.kind is kind])
        for kind in ObjectKind
        if any(line.kind is kind for line in lines)
    ]
