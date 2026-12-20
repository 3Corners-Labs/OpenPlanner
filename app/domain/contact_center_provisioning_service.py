"""Plans and builds an organisation's contact center from its own data (ADR 0132 steps 1-3).

The service behind the page *Inrichting* of the organisation's contact-center connection: it
authorises ``integrations.manage``, gathers the organisation's contact-center groups and skill
codes, asks the platform's adapter what they need and what the tenant holds, and compares the
two (``contact_center_provisioning``).

*Plan* only reads. *Apply* (steps 2 and 3) creates what the plan shows as missing and carries
the prefix, OpenPlanner's flow and the entry points included, only when the installation writes
into contact centers at all (``CONTACT_CENTER_PROVISIONING_WRITE``), only on the plan that was
shown, and never changes or deletes an object. Each object made is recorded and audited in one
locked transaction, and the groups' empty fields get the names it used (ADR 0132 points 2, 3, 5
and 9). The prefix is fixed by the first *Apply*; until then the administrator may choose
another on the card.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from app.domain.admin import AdminService
from app.domain.authorization import Permission, Principal, Scope
from app.domain.contact_center import ContactCenterKind
from app.domain.contact_center_provisioning import (
    ApplyLine,
    ApplyOutcome,
    ApplyResult,
    ApplyStop,
    GroupNeeds,
    Inventory,
    ObjectKind,
    ObjectState,
    PlanProblem,
    ProvisionedObject,
    ProvisioningPlan,
    ProvisioningValues,
    Wanted,
    apply_stop,
    compare,
    default_prefix,
    plan_digest,
    prefixes_overlap,
    to_create,
    valid_prefix,
)
from app.domain.ports import (
    Clock,
    ContactCenterConnections,
    ContactCenterProvisioning,
    IntegrationError,
    ProvisioningWriter,
    Transaction,
    UnitOfWork,
)
from app.domain.scheduling import DispatchKind
from app.domain.service_flows import DispatchKind as FlowDispatch
from app.domain.service_flows import FlowState

PERMISSION = Permission.INTEGRATIONS_MANAGE
"""The permission of the connection itself (ADR 0032 point 9); no permission is added."""
AUDIT_KEY = "contact_center.provisioning"
"""The start of every audit detail of this service: ``.create`` per object, ``.prefix``."""
DETAIL_NAME, DETAIL_ID = 80, 64
"""How much of a name and of the platform's id an audit detail keeps (its column holds 255)."""


class PrefixOutcome(StrEnum):
    """What choosing a prefix on the card came to."""

    SAVED = "saved"
    INVALID = "invalid"
    """Not 2 to 20 characters of ``A-Z``, ``0-9`` and ``_``."""
    TAKEN = "taken"
    """Another organisation's prefix overlaps it (``prefixes_overlap``)."""
    FIXED = "fixed"
    """*Apply* has made an object with the prefix, so it can no longer change."""


@dataclass(frozen=True)
class PrefixView:
    """The prefix as the card shows it.

    Attributes:
        prefix: The prefix in force: the stored one, or the default.
        fixed: Whether an object carries it, so it can no longer be changed.
    """

    prefix: str
    fixed: bool


@dataclass(frozen=True)
class _Planned:
    """A plan with what it was made from, for *Apply*."""

    plan: ProvisioningPlan
    wanted: tuple[Wanted, ...] = ()
    adapter: ContactCenterProvisioning | None = None
    organisation_id: int = 0


class ContactCenterProvisioningService:
    """Plans and builds an organisation's contact center (ADR 0132 steps 1-2).

    Args:
        uow: Opens transactions (groups, skills, flows, the prefix and the record).
        admin: Decides permissions and audits.
        connections: The sealed connections; ``None`` without a settings key.
        provisioning: Returns the provisioning adapter (rebuilt when the settings change);
            ``None``: no organisation can be planned.
        clock: The time of each object made.
        writes_allowed: Whether this installation creates objects in contact centers at all
            (``CONTACT_CENTER_PROVISIONING_WRITE``, class B); off: *Apply* makes nothing.
        values: The organisation's settings for the objects made, by organisation id.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        admin: AdminService,
        connections: ContactCenterConnections | None,
        provisioning: Callable[[], ContactCenterProvisioning | None],
        clock: Clock,
        writes_allowed: Callable[[], bool],
        values: Callable[[int], ProvisioningValues],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._admin = admin
        self._connections = connections
        self._provisioning = provisioning
        self._clock = clock
        self._writes_allowed = writes_allowed
        self._values = values

    @property
    def writes_allowed(self) -> bool:
        """Whether *Apply* may create anything on this installation."""
        return self._writes_allowed()

    async def plan(
        self, principal: Principal, organisation: str, *, compare_tenant: bool = True
    ) -> ProvisioningPlan:
        """Return the plan of ``organisation``; only reads, at OpenPlanner and at the platform.

        Without ``compare_tenant`` the platform is not asked: the plan lists what the groups
        need, every object unknown. Asking may refresh the Service App's token, which stores
        and audits, so only an explicit request (a POST) asks (ASVS V3.5.3).

        Raises:
            DomainError: ``not_permitted`` (audited) or ``organisation_not_found``.
        """
        organisation_id = await self._admin.authorize_organisation(
            principal, PERMISSION, organisation
        )
        planned = await self._plan(organisation, organisation_id, compare_tenant=compare_tenant)
        return planned.plan

    async def prefix(self, principal: Principal, organisation: str) -> PrefixView:
        """Return the organisation's prefix and whether it is fixed.

        Raises:
            DomainError: ``not_permitted`` (audited) or ``organisation_not_found``.
        """
        organisation_id = await self._admin.authorize_organisation(
            principal, PERMISSION, organisation
        )
        async with self._uow.read() as tx:
            stored = await tx.provisioning_prefix(organisation_id)
            made = await tx.provisioned_objects(organisation_id)
        return PrefixView(stored or default_prefix(organisation), bool(made))

    async def set_prefix(
        self, principal: Principal, organisation: str, prefix: str
    ) -> PrefixOutcome:
        """Store the prefix the administrator chose on the card (ADR 0132 point 2).

        Refused when it is malformed, when another organisation's prefix overlaps it, and once
        *Apply* has made an object (the record carries the old one). Upper case is not
        assumed: ``demo`` is malformed, so that what is stored is what was typed.

        Raises:
            DomainError: ``not_permitted`` (audited) or ``organisation_not_found``.
        """
        organisation_id = await self._admin.authorize_organisation(
            principal, PERMISSION, organisation
        )
        prefix = prefix.strip()
        if not valid_prefix(prefix):
            return PrefixOutcome.INVALID
        async with self._uow.locked() as tx:
            if await tx.provisioned_objects(organisation_id):
                return PrefixOutcome.FIXED
            if await self._taken(tx, organisation_id, prefix):
                return PrefixOutcome.TAKEN
            now = self._clock.now()
            await tx.save_provisioning_prefix(organisation_id, prefix, now)
            await self._admin.record_change(
                tx, now, principal, PERMISSION, organisation, None, f"{AUDIT_KEY}.prefix:{prefix}"
            )
        return PrefixOutcome.SAVED

    async def apply(self, principal: Principal, organisation: str, shown: str) -> ApplyResult:
        """Create what the plan ``shown`` (its ``plan_digest``) showed as missing (step 2).

        Plans again first and makes nothing when the installation does not write, when the
        tenant could not be read whole, when the plan differs from the one shown, or when
        another organisation's prefix overlaps this one. The prefix is then stored, and so
        fixed. Each object is made in the order of ``ObjectKind``: one that refers to an object
        that is not there is skipped (blocked); a refusal stops the rest. Every object made or
        refused is audited, and each made one recorded, in a locked transaction of its own, so
        a later failure keeps what was made known.

        Raises:
            DomainError: ``not_permitted`` (audited) or ``organisation_not_found``.
        """
        organisation_id = await self._admin.authorize_organisation(
            principal, PERMISSION, organisation
        )
        if not self._writes_allowed():
            planned = await self._plan(organisation, organisation_id, compare_tenant=False)
            return ApplyResult(planned.plan, stop=ApplyStop.DISABLED)
        planned = await self._plan(organisation, organisation_id, compare_tenant=True)
        plan = planned.plan
        stop = apply_stop(plan, writes_allowed=True)
        if stop is ApplyStop.NOT_READY or planned.adapter is None:
            return ApplyResult(plan, stop=ApplyStop.NOT_READY)
        if plan_digest(plan) != shown:
            return ApplyResult(plan, stop=ApplyStop.CHANGED)
        if stop is not None:
            return ApplyResult(plan, stop=stop)
        if not await self._fix_prefix(principal, organisation, organisation_id, plan.prefix):
            return ApplyResult(plan, stop=ApplyStop.PREFIX_TAKEN)
        try:
            writer = await planned.adapter.writer(organisation_id, organisation)
        except IntegrationError:
            writer = None
        if writer is None:
            return ApplyResult(plan, stop=ApplyStop.NOT_READY)
        lines, stop = await self._create_all(principal, organisation, planned, writer)
        after = await self._plan(organisation, organisation_id, compare_tenant=True)
        lines = await self._adopt(principal, organisation, planned, lines, after.plan)
        return ApplyResult(after.plan, tuple(lines), stop)

    async def _adopt(
        self,
        principal: Principal,
        organisation: str,
        planned: _Planned,
        lines: list[ApplyLine],
        after: ProvisioningPlan,
    ) -> list[ApplyLine]:
        """Record an object whose create had an unknown outcome but that the tenant now holds.

        A timeout after sending, or a server error, may have made it after all; read again, it
        is there under its own name with the platform's id. Only a recorded object is ever
        removed (step 4), so it is recorded and audited as made.
        """
        found = {
            (line.kind, line.name): line.found_id
            for line in after.lines
            if line.state is ObjectState.EXISTS and line.found_id
        }
        by_key = {(item.kind, item.name): item for item in planned.wanted}
        out = []
        for line in lines:
            ident = found.get((line.kind, line.name))
            if line.outcome is ApplyOutcome.FAILED and line.ambiguous and ident:
                line = replace(line, outcome=ApplyOutcome.CREATED, platform_id=ident)
                item = by_key[(line.kind, line.name)]
                await self._record(principal, organisation, planned.organisation_id, item, line)
            out.append(line)
        return out

    async def _create_all(
        self,
        principal: Principal,
        organisation: str,
        planned: _Planned,
        writer: ProvisioningWriter,
    ) -> tuple[list[ApplyLine], ApplyStop | None]:
        """Make each missing object in order; return what happened and why it stopped."""
        # Only what is there and fits is referred to: an object in the way (a channel of the
        # wrong type, say) is never another object's channel, team or site, and an out-of-date
        # flow is no new entry point's flow: a group without its branch would reach another
        # group's queue.
        ids = {
            (line.kind, line.name): line.found_id
            for line in planned.plan.lines
            if line.state is ObjectState.EXISTS and line.found_id is not None
        }
        by_key = {(item.kind, item.name): item for item in planned.wanted}
        values = self._values(planned.organisation_id)
        lines: list[ApplyLine] = []
        for line in to_create(planned.plan):
            item = by_key[(line.kind, line.name)]
            if any(need not in ids for need in item.needs):
                lines.append(ApplyLine(item.kind, item.name, ApplyOutcome.BLOCKED))
                continue
            try:
                ident = await writer.create(item, ids, values)
            except IntegrationError as error:
                failed = ApplyLine(
                    item.kind,
                    item.name,
                    ApplyOutcome.FAILED,
                    error=error.code,
                    reason=error.reason,
                    ambiguous=error.ambiguous,
                )
                await self._record(principal, organisation, planned.organisation_id, item, failed)
                lines.append(failed)
                return lines, ApplyStop.FAILED
            ids[(item.kind, item.name)] = ident
            made = ApplyLine(item.kind, item.name, ApplyOutcome.CREATED, ident)
            await self._record(principal, organisation, planned.organisation_id, item, made)
            lines.append(made)
        return lines, None

    async def _record(
        self,
        principal: Principal,
        organisation: str,
        organisation_id: int,
        item: Wanted,
        line: ApplyLine,
    ) -> None:
        """Audit one object made or refused; record a made one and fill its groups' field."""
        now = self._clock.now()
        detail = ",".join(
            (
                f"{AUDIT_KEY}.create",
                f"kind:{item.kind.value}",
                f"name:{item.name[:DETAIL_NAME]}",
                f"id:{line.platform_id[:DETAIL_ID]}" if line.platform_id else f"error:{line.error}",
                f"outcome:{line.outcome.value}",
            )
        )
        async with self._uow.locked() as tx:
            if line.outcome is ApplyOutcome.CREATED:
                await tx.add_provisioned_object(
                    organisation_id,
                    ProvisionedObject(item.kind, item.name, line.platform_id, now),
                )
                await self._fill(tx, now, principal, organisation, item)
            await self._admin.record_change(
                tx, now, principal, PERMISSION, organisation, None, detail
            )

    async def _fill(
        self, tx: Transaction, now: datetime, principal: Principal, organisation: str, item: Wanted
    ) -> None:
        """Give the groups of ``item`` its name in their empty ``item.fills`` field (point 5).

        Each group filled is audited as a change of that group, naming the field, not its value.
        """
        if not item.fills:
            return
        for summary in await tx.list_groups(Scope(organisations=frozenset({organisation}))):
            group = summary.group
            if group.slug not in item.groups or group.contact_center is None:
                continue
            filled = group.contact_center.with_attribute(item.fills, item.name)
            if filled is None:
                continue
            await tx.save_group(replace(group, contact_center=filled))
            await self._admin.record_change(
                tx,
                now,
                principal,
                PERMISSION,
                organisation,
                group.slug,
                f"{AUDIT_KEY}.fill,field:{item.fills}",
            )

    async def _fix_prefix(
        self, principal: Principal, organisation: str, organisation_id: int, prefix: str
    ) -> bool:
        """Store the prefix *Apply* makes objects with; ``False`` when another one overlaps it.

        Storing it is audited as on the card, with its value: it decides what step 4 may remove.
        """
        async with self._uow.locked() as tx:
            if await tx.provisioning_prefix(organisation_id) == prefix:
                return True
            if await self._taken(tx, organisation_id, prefix):
                return False
            now = self._clock.now()
            await tx.save_provisioning_prefix(organisation_id, prefix, now)
            await self._admin.record_change(
                tx, now, principal, PERMISSION, organisation, None, f"{AUDIT_KEY}.prefix:{prefix}"
            )
        return True

    @staticmethod
    async def _taken(tx: Transaction, organisation_id: int, prefix: str) -> bool:
        """Whether another organisation's stored prefix overlaps ``prefix``, in either direction."""
        others = await tx.provisioning_prefixes()
        return any(
            prefixes_overlap(prefix, other)
            for owner, other in others.items()
            if owner != organisation_id
        )

    async def _plan(
        self, organisation: str, organisation_id: int, *, compare_tenant: bool
    ) -> _Planned:
        """Return the plan of an authorised organisation with what it was made from."""
        async with self._uow.read() as tx:
            prefix = await tx.provisioning_prefix(organisation_id) or default_prefix(organisation)
        connection = await self._connections.get(organisation_id) if self._connections else None
        if connection is None:
            return _Planned(ProvisioningPlan(prefix, problem=PlanProblem.NO_CONNECTION))
        adapter = self._provisioning()
        if adapter is None or not adapter.supports(connection.kind):
            return _Planned(ProvisioningPlan(prefix, problem=PlanProblem.UNSUPPORTED))
        groups, codes = await self._needs(organisation, organisation_id, connection.kind)
        wanted = adapter.wanted(prefix, groups, codes)
        slugs = tuple(group.slug for group in groups)
        unread = Inventory(unreadable=frozenset(ObjectKind))

        def planned(plan: ProvisioningPlan) -> _Planned:
            return _Planned(plan, wanted, adapter, organisation_id)

        if not compare_tenant:
            return planned(
                ProvisioningPlan(
                    prefix, compare(wanted, unread, prefix), groups=slugs, compared=False
                )
            )
        try:
            inventory = await adapter.inventory(organisation_id)
        except IntegrationError as error:
            return planned(
                ProvisioningPlan(
                    prefix,
                    compare(wanted, unread, prefix),
                    PlanProblem.UNREADABLE,
                    error.code,
                    slugs,
                )
            )
        if inventory is None:
            return planned(
                ProvisioningPlan(
                    prefix, compare(wanted, unread, prefix), PlanProblem.NOT_SIGNED_IN, groups=slugs
                )
            )
        return planned(ProvisioningPlan(prefix, compare(wanted, inventory, prefix), groups=slugs))

    async def _needs(
        self, organisation: str, organisation_id: int, kind: ContactCenterKind
    ) -> tuple[list[GroupNeeds], list[str]]:
        """Return the organisation's contact-center groups on ``kind`` and its skill codes.

        Only groups in use that dispatch to the contact center and route on the connection's
        platform count; only skills in use that carry a contact-center code (ADR 0121 step 4b).
        A group is skills based when a flow of it that is not archived dispatches to the
        contact center and requires a skill with a code, for itself or a subject.
        """
        scope = Scope(organisations=frozenset({organisation}))
        async with self._uow.read() as tx:
            listed = await tx.list_groups(scope)
            skills = await tx.list_skills(scope, organisation_id)
            coded = {
                skill.id
                for skill in skills
                if skill.contact_center_code and not skill.archived and skill.id is not None
            }
            groups = [
                GroupNeeds(
                    item.group.slug,
                    routing,
                    await _skills_based(tx, scope, item.group.id, coded),
                )
                for item in listed
                if item.organisation_slug == organisation
                and item.group.dispatch_kind is DispatchKind.CONTACT_CENTER
                and (routing := item.group.contact_center) is not None
                and routing.kind is kind
                and item.group.id is not None
            ]
        codes = sorted(
            {
                skill.contact_center_code
                for skill in skills
                if skill.contact_center_code and not skill.archived
            }
        )
        return sorted(groups, key=lambda group: group.slug), codes


async def _skills_based(
    tx: Transaction, scope: Scope, group_id: int | None, coded: set[int]
) -> bool:
    """Whether a live flow of the group dispatches to the contact center on a coded skill."""
    if group_id is None or not coded:
        return False
    for flow in await tx.list_service_flows(scope, group_id):
        current = flow.current
        if (
            flow.state is not FlowState.ARCHIVED
            and current is not None
            and current.dispatch is FlowDispatch.CONTACT_CENTER
            and current.all_skill_ids & coded
        ):
            return True
    return False
