"""What an organisation's contact center needs, and what it holds (ADR 0132 steps 1-4).

The model, the comparison and the rules of *Apply* (steps 2 and 3) and *Remove* (step 4);
``contact_center_provisioning_service`` runs them:

    plan(org) ─► authorise integrations.manage ─► the organisation's own connection
              ─► its contact-center groups and its skills with a contact-center code
              ─► the platform's adapter: the objects those groups need   (``wanted``)
              ─► the platform's adapter: what the tenant holds, read only (``inventory``)
              ─► ``compare``: per object exists, missing, in the way or unknown

    apply(org, shown) ─► the switch ─► plan again ─► the plan shown (``plan_digest``)?
              ─► the prefix fixed (``prefixes_overlap`` with no other organisation's)
              ─► per missing object that carries the prefix (``to_create``): create, record,
                 audit, fill the groups' empty field (``Wanted.fills``); stop at a refusal

    remove(org, typed prefix) ─► the switch ─► the prefix typed ─► the record, read against
              the tenant (``removals``): per recorded object, last made first, export a flow,
              delete, drop the record, audit; leave one whose name lost the prefix; stop at a
              refusal

*Plan* writes nothing at the platform; *Apply* only creates, never changes or deletes; *Remove*
deletes only what OpenPlanner recorded, found by the platform's id. The
domain owns the model and the comparison; which objects a platform needs for a group, and how
they are named, is its adapter's (each platform its own objects, as each describes its own
routing attributes, ADR 0032 point 4).

An object is matched on what makes it work, not on its name alone (``Wanted.match``): an asset on
the group's channel with the group's business address is the group's asset, whoever made it and
whatever it is called (ADR 0132 point 5). A name that is taken by an object that does not match is
*in the way*. A kind whose listing could not be read is *unknown*, never *missing*.

A flow (step 3) is either the organisation's own, named on the group (``Wanted.foreign``: read and
compared, never made), or OpenPlanner's, whose detail is the version it was made in: one of an
earlier version is *out of date* (``Wanted.family``), not in the way.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from app.domain.contact_center import ContactCenterRouting, TaskKind

PREFIX_MIN, PREFIX_MAX = 2, 20
"""The shortest and the longest prefix (ADR 0132, *Settings*)."""
PREFIX_PATTERN = re.compile(r"[A-Z0-9_]+")
"""What a prefix is made of: upper-case letters, digits and ``_``, never ``-`` (the product owner,
2026-12-19), so that a ``-`` or a space after it always ends it."""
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
    FLOW = "flow"
    ENTRY_POINT = "entry_point"


class ObjectState(StrEnum):
    """Where one wanted object stands in the tenant."""

    EXISTS = "exists"
    """An object of its kind matches it (by ``match``) and has its ``detail``."""
    MISSING = "missing"
    """Nothing of its kind matches it and its name is free."""
    IN_THE_WAY = "in_the_way"
    """Its name is taken by an object that does not match, or the match has another detail, or
    its own groups ask two different objects under that name (``Wanted.conflict``)."""
    UNKNOWN = "unknown"
    """Its kind could not be read; nothing is said about it."""
    OUTDATED = "outdated"
    """It matches and OpenPlanner made it, in another version than the one wanted now (a flow
    of an earlier release, or for fewer groups): it stays as it is, *Apply* neither replaces it
    (ADR 0132 step 3b) nor makes a new object that refers to it."""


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
        skills_based: Whether a service of the group requires skills, so its queue routes on
            them; else to the agent longest available (ADR 0132 point 1).
    """

    slug: str
    routing: ContactCenterRouting
    skills_based: bool = False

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
        needs: The wanted objects (kind and wanted name) it refers to, so they are made first;
            *Apply* skips it while one of them is not there (ADR 0132 point 3).
        spec: What else its platform needs to make it, as the adapter's own words (a queue's
            routing, an asset's business address); the domain never reads it.
        fills: The routing attribute of its groups that names it, filled with its name when
            *Apply* makes it and the field is empty (ADR 0132 point 5); ``""``: none.
        conflict: Whether its groups ask two different things under this one name (a channel
            two kinds of task share): it is in the way of itself and never made.
        foreign: Whether only the organisation makes it, whatever its name: a flow a group names
            as its own (ADR 0132 point 6) is read and compared, never made.
        family: The start of ``detail`` in every version OpenPlanner makes of it: a match whose
            detail starts with it but differs is out of date, not in the way; ``""``: none.
    """

    kind: ObjectKind
    name: str
    match: str
    detail: str = ""
    groups: tuple[str, ...] = ()
    needs: tuple[tuple[ObjectKind, str], ...] = ()
    spec: tuple[tuple[str, str], ...] = ()
    fills: str = ""
    conflict: bool = False
    foreign: bool = False
    family: str = ""

    def spec_value(self, key: str) -> str:
        """Return the value of ``key`` in ``spec``; ``""`` when it has none."""
        return next(iter(self.spec_values(key)), "")

    def spec_values(self, key: str) -> list[str]:
        """Return every value of ``key`` in ``spec``, in order (a flow's routes)."""
        return [value for name, value in self.spec if name == key]


@dataclass(frozen=True)
class Found:
    """One object the tenant holds, reduced to what the comparison needs.

    Attributes:
        kind: Its kind.
        name: Its name at the platform.
        match: Its key, made by the adapter the way it makes ``Wanted.match``.
        detail: Its detail, such as a channel type.
        ident: The platform's id: what *Apply* refers to when another object needs it.
    """

    kind: ObjectKind
    name: str
    match: str
    detail: str = ""
    ident: str = ""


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
        found_id: The platform's id of the object that matches it; ``None`` when none.
        wanted: The wanted object itself, so the digest covers what *Apply* would make of it.
    """

    kind: ObjectKind
    name: str
    state: ObjectState
    found_name: str | None
    groups: tuple[str, ...]
    carries_prefix: bool
    found_id: str | None = None
    wanted: Wanted | None = field(default=None, compare=False)

    @property
    def organisation_makes(self) -> bool:
        """Whether only the organisation makes it, whatever its name (``Wanted.foreign``)."""
        return self.wanted is not None and self.wanted.foreign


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
        recorded: How many objects OpenPlanner made for the organisation and recorded: what
            *Remove* (step 4) goes through. The page offers it before the tenant is read, so
            this is not what it will delete: ``removals`` decides that on the tenant read when
            it runs, keeping an object renamed since and forgetting one gone, and the result
            says so per object.
    """

    prefix: str
    lines: tuple[PlanLine, ...] = ()
    problem: PlanProblem | None = None
    error: str = ""
    groups: tuple[str, ...] = ()
    compared: bool = True
    recorded: int = 0

    def count(self, state: ObjectState) -> int:
        """Return how many lines are in ``state``."""
        return sum(1 for line in self.lines if line.state is state)


def default_prefix(organisation: str) -> str:
    """Return the prefix of an organisation without one of its own: its slug in upper case.

    The slug's grammar (``a-z``, ``0-9``, ``-``) leaves a valid prefix once each ``-`` is left
    out (``acme-demo`` gives ``ACMEDEMO``, the product owner, 2026-12-19) and it is cut to
    ``PREFIX_MAX``; a one-letter slug is doubled to reach two.
    """
    prefix = organisation.upper().replace("-", "")[:PREFIX_MAX]
    return prefix if len(prefix) >= PREFIX_MIN else (prefix * 2 or "OP")


def valid_prefix(prefix: str) -> bool:
    """Whether ``prefix`` is 2 to 20 characters of ``A-Z``, ``0-9`` and ``_`` (ADR 0132)."""
    return PREFIX_MIN <= len(prefix) <= PREFIX_MAX and PREFIX_PATTERN.fullmatch(prefix) is not None


def prefixes_overlap(first: str, second: str) -> bool:
    """Whether one prefix carries the other's names: equal, or one continues the other with ``_``.

    ``_`` is both part of a prefix and a join (``PREFIX_JOINS``), so ``DEMO`` carries the names
    of ``DEMO_X``, whichever was chosen first (ADR 0132, *Consequences*). ``-`` and a space are
    never part of a prefix, so they cannot make two prefixes overlap.
    """
    return first == second or first.startswith(second + "_") or second.startswith(first + "_")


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
    """Return the plan line of one wanted object, carrying it (``PlanLine.wanted``)."""
    line = _state(item, inventory, prefix)
    return replace(line, wanted=item)


def _state(item: Wanted, inventory: Inventory, prefix: str) -> PlanLine:
    """Return where one wanted object stands, without the object itself."""
    own = carries_prefix(item.name, prefix)
    if item.conflict:
        return PlanLine(item.kind, item.name, ObjectState.IN_THE_WAY, None, item.groups, own)
    if item.kind in inventory.unreadable:
        return PlanLine(item.kind, item.name, ObjectState.UNKNOWN, None, item.groups, own)
    same_kind = [found for found in inventory.found if found.kind is item.kind]
    match = next((found for found in same_kind if found.match == item.match), None)
    if match is not None:
        state = _matched(item, match)
        return PlanLine(item.kind, item.name, state, match.name, item.groups, own, match.ident)
    name = item.name.casefold()
    taken = next((found for found in same_kind if found.name.casefold() == name), None)
    if taken is not None:
        return PlanLine(item.kind, item.name, ObjectState.IN_THE_WAY, taken.name, item.groups, own)
    return PlanLine(item.kind, item.name, ObjectState.MISSING, None, item.groups, own)


def _matched(item: Wanted, match: Found) -> ObjectState:
    """Return the state of a wanted object that ``match`` matches: its detail decides."""
    if not item.detail or match.detail == item.detail:
        return ObjectState.EXISTS
    if item.family and match.detail.startswith(item.family):
        return ObjectState.OUTDATED
    return ObjectState.IN_THE_WAY


def plan_kinds(lines: Sequence[PlanLine]) -> list[tuple[ObjectKind, list[PlanLine]]]:
    """Return the lines grouped by kind, in ``ObjectKind`` order; empty kinds left out."""
    return [
        (kind, [line for line in lines if line.kind is kind])
        for kind in ObjectKind
        if any(line.kind is kind for line in lines)
    ]


class ApplyOutcome(StrEnum):
    """What *Apply* did with one missing object."""

    CREATED = "created"
    """Made at the platform and recorded."""
    FAILED = "failed"
    """The platform refused it; nothing after it was tried."""
    BLOCKED = "blocked"
    """Not tried: an object it refers to is not there (in the way, or refused before)."""


class ApplyStop(StrEnum):
    """Why *Apply* made nothing, or stopped before the end."""

    DISABLED = "disabled"
    """The installation writes into no contact center (``CONTACT_CENTER_PROVISIONING_WRITE``)."""
    NOT_READY = "not_ready"
    """The tenant could not be read whole, or no writer can be had: nothing unread is made."""
    CHANGED = "changed"
    """The tenant or the groups changed since the plan that was shown; the page plans again."""
    PREFIX_TAKEN = "prefix_taken"
    """Another organisation's prefix overlaps this one (``prefixes_overlap``)."""
    NOTHING = "nothing"
    """No missing object carries the prefix."""
    FAILED = "failed"
    """A create was refused; the objects after it were not tried."""


@dataclass(frozen=True)
class ObjectLine[O: StrEnum]:
    """What *Apply* or *Remove* did with one object (``ApplyLine``, ``RemoveLine``).

    Attributes:
        kind: Its kind.
        name: Its name (at the platform, for *Remove*; as recorded when it is gone).
        outcome: What was done: an ``ApplyOutcome`` or a ``RemoveOutcome``.
        platform_id: The platform's id; ``""`` for an object *Apply* did not make.
        error: The platform's code when it refused (``rejected_400``); ``""`` otherwise.
        reason: The platform's own reason, with the asset's webhook values removed.
        ambiguous: Whether the refusal left unknown if the platform did it (a timeout after
            sending, a server error): the tenant read again decides.
    """

    kind: ObjectKind
    name: str
    outcome: O
    platform_id: str = ""
    error: str = ""
    reason: str = ""
    ambiguous: bool = False


ApplyLine = ObjectLine[ApplyOutcome]
"""What *Apply* did with one object."""


@dataclass(frozen=True)
class ProvisionedObject:
    """An object OpenPlanner made in an organisation's contact center (ADR 0132 point 2).

    Only a recorded object is ever removed (step 4), and only while its name carries the prefix.

    Attributes:
        kind: Its kind.
        name: The name it was made with.
        platform_id: The platform's id.
        created_at: When it was made (UTC).
    """

    kind: ObjectKind
    name: str
    platform_id: str
    created_at: datetime


class RemovalState(StrEnum):
    """Where one recorded object stands in the tenant, before *Remove* (step 4)."""

    PRESENT = "present"
    """The tenant holds it under a name that carries the prefix: *Remove* deletes it."""
    RENAMED = "renamed"
    """The tenant holds it, but its name no longer carries the prefix: it is left alone."""
    GONE = "gone"
    """The tenant no longer holds it: only its record is dropped."""
    UNKNOWN = "unknown"
    """Its kind could not be read: *Remove* deletes nothing."""


@dataclass(frozen=True)
class Removal:
    """One recorded object and where it stands.

    Attributes:
        item: The object as it was recorded.
        state: Where it stands in the tenant.
        found_name: Its name at the platform now; ``None`` when it is gone or unknown.
    """

    item: ProvisionedObject
    state: RemovalState
    found_name: str | None = None


class RemoveOutcome(StrEnum):
    """What *Remove* did with one recorded object."""

    REMOVED = "removed"
    """Deleted at the platform (a flow exported first), and its record dropped."""
    GONE = "gone"
    """The tenant no longer held it; its record dropped."""
    KEPT = "kept"
    """Its name no longer carries the prefix: left at the platform and still recorded."""
    FAILED = "failed"
    """The platform refused, or a flow could not be exported first; nothing after it was tried."""


class RemoveStop(StrEnum):
    """Why *Remove* deleted nothing, or stopped before the end."""

    DISABLED = "disabled"
    """The installation writes into no contact center (``CONTACT_CENTER_PROVISIONING_WRITE``)."""
    NOTHING = "nothing"
    """OpenPlanner recorded no object for the organisation."""
    NOT_CONFIRMED = "not_confirmed"
    """The prefix typed is not the organisation's."""
    NOT_READY = "not_ready"
    """The tenant could not be read whole, or no writer can be had: nothing unread is deleted."""
    FAILED = "failed"
    """A delete or an export was refused; the objects after it were not tried."""


RemoveLine = ObjectLine[RemoveOutcome]
"""What *Remove* did with one recorded object."""


@dataclass(frozen=True)
class FlowExport:
    """A flow's document, exported before *Remove* deleted it (ADR 0132 point 3).

    Attributes:
        name: The flow's name.
        document: Its document as the platform exported it, as JSON text.
    """

    name: str
    document: str


@dataclass(frozen=True)
class ProvisioningResult[S: StrEnum, O: StrEnum]:
    """What one press of *Apply* or *Remove* came to (``ApplyResult``, ``RemoveResult``).

    Attributes:
        plan: The plan after it: read again when something was made or deleted.
        lines: One line per object it took, in the order they were taken.
        stop: Why it did nothing or stopped early; ``None`` when it went to the end.
        exports: The flows *Remove* exported before deleting them, offered as downloads.
    """

    plan: ProvisioningPlan
    lines: tuple[ObjectLine[O], ...] = ()
    stop: S | None = None
    exports: tuple[FlowExport, ...] = ()


ApplyResult = ProvisioningResult[ApplyStop, ApplyOutcome]
"""What one press of *Apply* came to."""
RemoveResult = ProvisioningResult[RemoveStop, RemoveOutcome]
"""What one press of *Remove* came to."""


def remove_stop(plan: ProvisioningPlan, writes_allowed: bool) -> RemoveStop | None:
    """Return why *Remove* would delete nothing of ``plan``, before the prefix is typed.

    The one rule for the page (whether it offers the card's button) and the service: the
    installation must write, and OpenPlanner must have recorded something.
    """
    if not writes_allowed:
        return RemoveStop.DISABLED
    if not plan.recorded:
        return RemoveStop.NOTHING
    return None


def ready_to_remove(taken: Sequence[Removal]) -> bool:
    """Whether every recorded object was read: none of its kind unknown (nothing unread goes)."""
    return all(removal.state is not RemovalState.UNKNOWN for removal in taken)


def removals(made: Sequence[ProvisionedObject], inventory: Inventory, prefix: str) -> list[Removal]:
    """Return where each recorded object stands, in the order *Remove* takes them (point 3).

    The reverse of the order *Apply* makes them: by ``ObjectKind`` backwards, and within a kind
    the last made first, so an object goes before the objects it needs. A recorded object is
    found by its kind and the platform's id, never by its name; it is deleted only while its
    name there still carries the prefix (point 2).
    """
    order = list(ObjectKind)
    taken = sorted(
        enumerate(made), key=lambda pair: (order.index(pair[1].kind), pair[0]), reverse=True
    )
    held = {(found.kind, found.ident): found.name for found in inventory.found if found.ident}
    out = []
    for _, item in taken:
        name = held.get((item.kind, item.platform_id))
        if item.kind in inventory.unreadable:
            out.append(Removal(item, RemovalState.UNKNOWN))
        elif name is None:
            out.append(Removal(item, RemovalState.GONE))
        elif carries_prefix(name, prefix):
            out.append(Removal(item, RemovalState.PRESENT, name))
        else:
            out.append(Removal(item, RemovalState.RENAMED, name))
    return out


@dataclass(frozen=True)
class ProvisioningValues:
    """The organisation's settings that *Apply* gives the objects it makes (ADR 0132 *Settings*).

    Attributes:
        service_level_seconds: A queue's service level threshold.
        max_wait_seconds: A queue's maximum time in queue.
        capacity_form: How many work items an agent handles at once.
        capacity_conversation: How many conversations an agent handles at once.
    """

    service_level_seconds: int
    max_wait_seconds: int
    capacity_form: int
    capacity_conversation: int


def plan_digest(plan: ProvisioningPlan) -> str:
    """Return a digest of what ``plan`` showed, so *Apply* runs only on that plan (point 3).

    It covers the prefix and per line the kind, name, state and what was found, and what *Apply*
    would make of it (detail, groups, references, the adapter's spec, the field it fills): a
    tenant or a group that changed in between, a flow that changes a queue's routing among them,
    gives another digest.
    """
    shown = [plan.prefix, *[_shown(line) for line in plan.lines]]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()


def _shown(line: PlanLine) -> list[object]:
    """Return what the digest holds of one line."""
    item = line.wanted
    made = (
        [item.detail, item.groups, item.needs, item.spec, item.fills, item.foreign, item.family]
        if item
        else []
    )
    return [line.kind, line.name, line.state, line.found_name or "", *made]


def to_create(plan: ProvisioningPlan) -> list[PlanLine]:
    """Return the lines *Apply* makes, in order: missing and carrying the prefix.

    A name without the prefix (one a group chose) is the organisation's to make, and so is a
    flow a group names as its own (``Wanted.foreign``); an object in the way is never touched.
    """
    return [
        line
        for line in plan.lines
        if line.state is ObjectState.MISSING and line.carries_prefix and not line.organisation_makes
    ]


def ready_to_apply(plan: ProvisioningPlan) -> bool:
    """Whether ``plan`` was read whole: compared, without a problem and without unknown lines."""
    return plan.compared and plan.problem is None and plan.count(ObjectState.UNKNOWN) == 0


def apply_stop(plan: ProvisioningPlan, writes_allowed: bool) -> ApplyStop | None:
    """Return why *Apply* would make nothing of ``plan``; ``None`` when it would make something.

    The one rule for both the page (whether it offers the button, and else why not) and the
    service (whether it goes ahead): the installation must write, the plan must have been read
    whole, and something with the prefix must be missing.
    """
    if not writes_allowed:
        return ApplyStop.DISABLED
    if not ready_to_apply(plan):
        return ApplyStop.NOT_READY
    if not to_create(plan):
        return ApplyStop.NOTHING
    return None
