"""Plans an organisation's contact center from its own data (ADR 0132 step 1: *Plan*).

The service behind the page *Inrichting* of the organisation's contact-center connection: it
authorises ``integrations.manage``, gathers the organisation's contact-center groups and skill
codes, asks the platform's adapter what they need and what the tenant holds, and compares the
two (``contact_center_provisioning``). It only reads, here and at the platform.
"""

from collections.abc import Callable

from app.domain.admin import AdminService
from app.domain.authorization import Permission, Principal, Scope
from app.domain.contact_center import ContactCenterKind
from app.domain.contact_center_provisioning import (
    GroupNeeds,
    Inventory,
    ObjectKind,
    PlanProblem,
    ProvisioningPlan,
    compare,
    default_prefix,
)
from app.domain.ports import (
    ContactCenterConnections,
    ContactCenterProvisioning,
    IntegrationError,
    UnitOfWork,
)
from app.domain.scheduling import DispatchKind

PERMISSION = Permission.INTEGRATIONS_MANAGE
"""The permission of the connection itself (ADR 0032 point 9); no permission is added."""


class ContactCenterProvisioningService:
    """Plans an organisation's contact center (ADR 0132 step 1); it never writes there.

    Args:
        uow: Opens read transactions (groups and skills).
        admin: Decides permissions.
        connections: The sealed connections; ``None`` without a settings key.
        provisioning: Returns the provisioning adapter (rebuilt when the settings change);
            ``None``: no organisation can be planned.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        admin: AdminService,
        connections: ContactCenterConnections | None,
        provisioning: Callable[[], ContactCenterProvisioning | None],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._admin = admin
        self._connections = connections
        self._provisioning = provisioning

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
        prefix = default_prefix(organisation)
        connection = await self._connections.get(organisation_id) if self._connections else None
        if connection is None:
            return ProvisioningPlan(prefix, problem=PlanProblem.NO_CONNECTION)
        adapter = self._provisioning()
        if adapter is None or not adapter.supports(connection.kind):
            return ProvisioningPlan(prefix, problem=PlanProblem.UNSUPPORTED)
        groups, codes = await self._needs(organisation, organisation_id, connection.kind)
        wanted = adapter.wanted(prefix, groups, codes)
        slugs = tuple(group.slug for group in groups)
        unread = Inventory(unreadable=frozenset(ObjectKind))
        if not compare_tenant:
            return ProvisioningPlan(
                prefix, compare(wanted, unread, prefix), groups=slugs, compared=False
            )
        try:
            inventory = await adapter.inventory(organisation_id)
        except IntegrationError as error:
            return ProvisioningPlan(
                prefix, compare(wanted, unread, prefix), PlanProblem.UNREADABLE, error.code, slugs
            )
        if inventory is None:
            return ProvisioningPlan(
                prefix, compare(wanted, unread, prefix), PlanProblem.NOT_SIGNED_IN, groups=slugs
            )
        return ProvisioningPlan(prefix, compare(wanted, inventory, prefix), groups=slugs)

    async def _needs(
        self, organisation: str, organisation_id: int, kind: ContactCenterKind
    ) -> tuple[list[GroupNeeds], list[str]]:
        """Return the organisation's contact-center groups on ``kind`` and its skill codes.

        Only groups in use that dispatch to the contact center and route on the connection's
        platform count; only skills in use that carry a contact-center code (ADR 0121 step 4b).
        """
        scope = Scope(organisations=frozenset({organisation}))
        async with self._uow.read() as tx:
            listed = await tx.list_groups(scope)
            skills = await tx.list_skills(scope, organisation_id)
        groups = [
            GroupNeeds(item.group.slug, routing)
            for item in listed
            if item.organisation_slug == organisation
            and item.group.dispatch_kind is DispatchKind.CONTACT_CENTER
            and (routing := item.group.contact_center) is not None
            and routing.kind is kind
        ]
        codes = sorted(
            {
                skill.contact_center_code
                for skill in skills
                if skill.contact_center_code and not skill.archived
            }
        )
        return sorted(groups, key=lambda group: group.slug), codes
