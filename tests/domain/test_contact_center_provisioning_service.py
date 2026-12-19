"""Planning an organisation's contact center (ADR 0131 step 1): the service."""

import pytest

from app.domain.admin import AdminService
from app.domain.authorization import Scope
from app.domain.contact_center import (
    ContactCenterCapabilities,
    ContactCenterKind,
    ContactCenterRouting,
    OrganisationConnection,
    ProviderDescriptor,
    TaskKind,
)
from app.domain.contact_center_provisioning import (
    Found,
    Inventory,
    ObjectKind,
    ObjectState,
    PlanProblem,
)
from app.domain.contact_center_provisioning_service import ContactCenterProvisioningService
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import IntegrationError
from app.domain.scheduling import DispatchKind
from app.domain.skills import Skill
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeContactCenterConnections, FakeProvisioning
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import GROUP_ADMIN, ORG_ADMIN, OUTSIDER, SUPER, two_organisations
from tests.support.domain import NOW, make_group

WXCC = ContactCenterKind.WEBEX_CC
DESCRIPTOR = ProviderDescriptor(
    kind=WXCC,
    label_key="admin.contact_center.webex_cc",
    attributes=(),
    routing_value_max_length=100,
    routing_value_label_key="admin.field.routing_value",
    capabilities=ContactCenterCapabilities(
        task_kinds=frozenset({TaskKind.FORM, TaskKind.CONVERSATION})
    ),
)


def routing(task_kind: TaskKind = TaskKind.FORM) -> ContactCenterRouting:
    return ContactCenterRouting(DESCRIPTOR, task_kind=task_kind)


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = two_organisations()
    state.groups[1] = make_group(id=1, organisation_id=1, slug="demo", contact_center=routing())
    state.groups[3] = make_group(
        id=3, organisation_id=1, slug="inloop", contact_center=routing(TaskKind.CONVERSATION)
    )
    state.groups[4] = make_group(
        id=4,
        organisation_id=1,
        slug="eigen-wachtrij",
        contact_center=routing(),
        dispatch_kind=DispatchKind.OPENPLANNER_QUEUE,
    )
    state.groups[5] = make_group(id=5, organisation_id=1, slug="zonder")
    state.groups[2] = make_group(
        id=2, organisation_id=2, slug="andere-team", contact_center=routing()
    )
    state.skills = {
        1: Skill(1, 1, "intake", {"nl": "Intake", "en": "Intake"}, contact_center_code="intake"),
        2: Skill(2, 1, "advies", {"nl": "Advies", "en": "Advice"}),
        3: Skill(
            3,
            1,
            "oud",
            {"nl": "Oud", "en": "Old"},
            archived_at=NOW,
            contact_center_code="oud",
        ),
        4: Skill(4, 2, "extern", {"nl": "X", "en": "X"}, contact_center_code="extern"),
    }
    return InMemoryUnitOfWork(state)


@pytest.fixture
def connections() -> FakeContactCenterConnections:
    fake = FakeContactCenterConnections()
    fake.connections[1] = OrganisationConnection(
        WXCC, "https://api.wxcc-eu2.cisco.com", "client", True, True, NOW
    )
    return fake


@pytest.fixture
def adapter() -> FakeProvisioning:
    return FakeProvisioning(Inventory((Found(ObjectKind.TEAM, "DEMO_demo", "demo_demo"),)))


@pytest.fixture
def service(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections, adapter: FakeProvisioning
) -> ContactCenterProvisioningService:
    return ContactCenterProvisioningService(
        uow, AdminService(uow, FixedClock(NOW)), connections, lambda: adapter
    )


async def test_the_plan_asks_for_the_contact_center_groups_and_mapped_skills_only(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    plan = await service.plan(SUPER, "demo")

    assert adapter.asked == [("DEMO", ("demo", "inloop"), ("intake",))]
    assert adapter.read == [1]
    assert plan.problem is None
    assert plan.prefix == "DEMO"
    assert plan.groups == ("demo", "inloop")
    states = {line.name: line.state for line in plan.lines}
    assert states == {
        "DEMO_intake": ObjectState.MISSING,
        "DEMO_demo": ObjectState.EXISTS,
        "DEMO_inloop": ObjectState.MISSING,
    }
    assert plan.count(ObjectState.MISSING) == 2
    assert plan.count(ObjectState.EXISTS) == 1


async def test_without_the_comparison_the_platform_is_not_asked(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    plan = await service.plan(SUPER, "demo", compare_tenant=False)

    assert adapter.read == []
    assert not plan.compared
    assert plan.problem is None
    assert plan.groups == ("demo", "inloop")
    assert {line.state for line in plan.lines} == {ObjectState.UNKNOWN}
    assert plan.count(ObjectState.UNKNOWN) == 3


async def test_only_the_superuser_may_plan_as_integrations_manage_is_theirs(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    assert (await service.plan(SUPER, "demo")).problem is None
    for principal in (ORG_ADMIN, GROUP_ADMIN, OUTSIDER):
        with pytest.raises(DomainError) as refused:
            await service.plan(principal, "demo")
        assert refused.value.code is ErrorCode.NOT_PERMITTED
    assert adapter.read == [1]


async def test_without_a_connection_of_its_own_nothing_is_read(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    plan = await service.plan(SUPER, "andere")

    assert plan.problem is PlanProblem.NO_CONNECTION
    assert plan.lines == ()
    assert adapter.read == []


async def test_a_platform_without_provisioning_is_said(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    admin = AdminService(uow, FixedClock(NOW))
    for build in (lambda: None, lambda: _Unsupporting()):
        plan = await ContactCenterProvisioningService(uow, admin, connections, build).plan(
            SUPER, "demo"
        )
        assert plan.problem is PlanProblem.UNSUPPORTED
    without_store = ContactCenterProvisioningService(uow, admin, None, FakeProvisioning)
    assert (await without_store.plan(SUPER, "demo")).problem is PlanProblem.NO_CONNECTION


async def test_a_refusal_keeps_the_wanted_objects_as_unknown(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    adapter.failure = IntegrationError("rejected_403", retryable=False)

    plan = await service.plan(SUPER, "demo")

    assert plan.problem is PlanProblem.UNREADABLE
    assert plan.error == "rejected_403"
    assert {line.state for line in plan.lines} == {ObjectState.UNKNOWN}
    assert len(plan.lines) == 3


async def test_a_connection_without_a_token_is_not_signed_in(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    adapter.signed_in = False

    plan = await service.plan(SUPER, "demo")

    assert plan.problem is PlanProblem.NOT_SIGNED_IN
    assert {line.state for line in plan.lines} == {ObjectState.UNKNOWN}


async def test_the_plan_reads_inside_the_organisation_only(
    uow: InMemoryUnitOfWork, service: ContactCenterProvisioningService
) -> None:
    async with uow.read() as tx:
        everything = await tx.list_groups(Scope(everything=True))
    assert any(item.organisation_slug == "andere" for item in everything)

    plan = await service.plan(SUPER, "demo")

    assert "andere-team" not in plan.groups


class _Unsupporting(FakeProvisioning):
    """An adapter for another platform."""

    def supports(self, kind: ContactCenterKind) -> bool:
        return False
