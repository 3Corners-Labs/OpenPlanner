"""Planning, building and removing an organisation's contact center (ADR 0132 1-4): the service."""

from collections.abc import Callable

import pytest

from app.domain.admin import AdminService
from app.domain.authorization import Scope
from app.domain.contact_center import (
    AttributeSpec,
    ContactCenterCapabilities,
    ContactCenterKind,
    ContactCenterRouting,
    OrganisationConnection,
    ProviderDescriptor,
    TaskKind,
)
from app.domain.contact_center_provisioning import (
    ApplyOutcome,
    ApplyStop,
    FlowExport,
    Found,
    Inventory,
    ObjectKind,
    ObjectState,
    PlanProblem,
    ProvisionedObject,
    ProvisioningValues,
    RemoveOutcome,
    RemoveStop,
    Wanted,
    plan_digest,
)
from app.domain.contact_center_provisioning_service import (
    AUDIT_KEY,
    ContactCenterProvisioningService,
    PrefixOutcome,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import ContactCenterProvisioning, IntegrationError
from app.domain.scheduling import DispatchKind
from app.domain.service_flows import DispatchKind as FlowDispatch
from app.domain.service_flows import FlowState, ServiceFlow
from app.domain.skills import Skill
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeContactCenterConnections, FakeProvisioning
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import GROUP_ADMIN, ORG_ADMIN, OUTSIDER, SUPER, two_organisations
from tests.support.domain import NOW, make_group
from tests.support.service_flows import revision

WXCC = ContactCenterKind.WEBEX_CC
DESCRIPTOR = ProviderDescriptor(
    kind=WXCC,
    label_key="admin.contact_center.webex_cc",
    attributes=(AttributeSpec("channel", 40, False, "admin.field.channel"),),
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


VALUES = ProvisioningValues(60, 3600, 1, 2)


class Switch:
    """The installation's write switch, flipped by a test."""

    def __init__(self) -> None:
        self.on = True

    def __call__(self) -> bool:
        return self.on


@pytest.fixture
def switch() -> Switch:
    return Switch()


def build(
    uow: InMemoryUnitOfWork,
    connections: FakeContactCenterConnections | None,
    provisioning: Callable[[], ContactCenterProvisioning | None],
    switch: Callable[[], bool] = lambda: True,
) -> ContactCenterProvisioningService:
    clock = FixedClock(NOW)
    admin = AdminService(uow, clock)
    return ContactCenterProvisioningService(
        uow, admin, connections, provisioning, clock, switch, lambda _: VALUES
    )


@pytest.fixture
def service(
    uow: InMemoryUnitOfWork,
    connections: FakeContactCenterConnections,
    adapter: FakeProvisioning,
    switch: Switch,
) -> ContactCenterProvisioningService:
    return build(uow, connections, lambda: adapter, switch)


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
    for provisioning in (lambda: None, lambda: _Unsupporting()):
        plan = await build(uow, connections, provisioning).plan(SUPER, "demo")
        assert plan.problem is PlanProblem.UNSUPPORTED
    without_store = build(uow, None, FakeProvisioning)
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


# The prefix (ADR 0132 point 2) -----------------------------------------------------------------


async def test_without_a_stored_prefix_the_card_shows_the_default_unfixed(
    service: ContactCenterProvisioningService,
) -> None:
    view = await service.prefix(SUPER, "demo")

    assert (view.prefix, view.fixed) == ("DEMO", False)


async def test_a_valid_prefix_is_stored_audited_and_planned_with(
    service: ContactCenterProvisioningService, uow: InMemoryUnitOfWork, adapter: FakeProvisioning
) -> None:
    assert await service.set_prefix(SUPER, "demo", " ACME_1 ") is PrefixOutcome.SAVED

    assert uow.state.provisioning_prefixes == {1: "ACME_1"}
    assert uow.state.audit[-1].detail == f"{AUDIT_KEY}.prefix:ACME_1"
    plan = await service.plan(SUPER, "demo")
    assert plan.prefix == "ACME_1"
    assert adapter.asked[-1][0] == "ACME_1"


@pytest.mark.parametrize("typed", ["demo", "A", "ACME-DEMO", "X" * 21, ""])
async def test_a_malformed_prefix_is_refused(
    service: ContactCenterProvisioningService, uow: InMemoryUnitOfWork, typed: str
) -> None:
    assert await service.set_prefix(SUPER, "demo", typed) is PrefixOutcome.INVALID
    assert uow.state.provisioning_prefixes == {}


@pytest.mark.parametrize("typed", ["ANDERE", "ANDERE_X", "AND"])
async def test_a_prefix_overlapping_another_organisations_is_refused_both_ways(
    service: ContactCenterProvisioningService, uow: InMemoryUnitOfWork, typed: str
) -> None:
    uow.state.provisioning_prefixes[2] = "AND" if typed != "AND" else "AND_X"
    if typed == "AND":
        # The other organisation continues the typed one with ``_``.
        assert await service.set_prefix(SUPER, "demo", "AND") is PrefixOutcome.TAKEN
        return
    uow.state.provisioning_prefixes[2] = "ANDERE"
    assert await service.set_prefix(SUPER, "demo", typed) is PrefixOutcome.TAKEN
    assert 1 not in uow.state.provisioning_prefixes


async def test_a_prefix_that_only_starts_like_another_is_free(
    service: ContactCenterProvisioningService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.provisioning_prefixes[2] = "DEMO"

    assert await service.set_prefix(SUPER, "demo", "DEMOS") is PrefixOutcome.SAVED


async def test_the_organisation_may_keep_its_own_prefix_when_saving_again(
    service: ContactCenterProvisioningService,
) -> None:
    assert await service.set_prefix(SUPER, "demo", "ACME") is PrefixOutcome.SAVED
    assert await service.set_prefix(SUPER, "demo", "ACME") is PrefixOutcome.SAVED


async def test_only_the_superuser_may_choose_the_prefix(
    service: ContactCenterProvisioningService,
) -> None:
    for principal in (ORG_ADMIN, GROUP_ADMIN, OUTSIDER):
        with pytest.raises(DomainError) as refused:
            await service.set_prefix(principal, "demo", "ACME")
        assert refused.value.code is ErrorCode.NOT_PERMITTED


# Apply (ADR 0132 step 2) ------------------------------------------------------------------------


async def shown(service: ContactCenterProvisioningService) -> str:
    return plan_digest(await service.plan(SUPER, "demo"))


async def test_apply_creates_the_missing_objects_records_and_audits_each(
    service: ContactCenterProvisioningService, uow: InMemoryUnitOfWork, adapter: FakeProvisioning
) -> None:
    result = await service.apply(SUPER, "demo", await shown(service))

    assert result.stop is None
    assert [(line.name, line.outcome) for line in result.lines] == [
        ("DEMO_intake", ApplyOutcome.CREATED),
        ("DEMO_inloop", ApplyOutcome.CREATED),
    ]
    assert [name for _, name, _ in adapter.created] == ["DEMO_intake", "DEMO_inloop"]
    assert adapter.values == [VALUES, VALUES]
    made = uow.state.provisioned[1]
    assert [(item.kind, item.name, item.platform_id) for item in made] == [
        (ObjectKind.SKILL, "DEMO_intake", "id-DEMO_intake"),
        (ObjectKind.TEAM, "DEMO_inloop", "id-DEMO_inloop"),
    ]
    assert uow.state.provisioning_prefixes == {1: "DEMO"}
    details = [event.detail for event in uow.state.audit if AUDIT_KEY in event.detail]
    assert details == [
        f"{AUDIT_KEY}.prefix:DEMO",
        f"{AUDIT_KEY}.create,kind:skill,name:DEMO_intake,id:id-DEMO_intake,outcome:created",
        f"{AUDIT_KEY}.create,kind:team,name:DEMO_inloop,id:id-DEMO_inloop,outcome:created",
    ]
    assert (await service.prefix(SUPER, "demo")).fixed


async def test_after_apply_the_prefix_can_no_longer_change(
    service: ContactCenterProvisioningService, uow: InMemoryUnitOfWork
) -> None:
    await service.apply(SUPER, "demo", await shown(service))

    assert await service.set_prefix(SUPER, "demo", "ACME") is PrefixOutcome.FIXED
    assert [e.detail for e in uow.state.audit if ".prefix" in e.detail] == [
        f"{AUDIT_KEY}.prefix:DEMO"
    ]


async def test_with_the_switch_off_apply_makes_nothing_and_does_not_ask_the_tenant(
    service: ContactCenterProvisioningService,
    adapter: FakeProvisioning,
    switch: Switch,
    uow: InMemoryUnitOfWork,
) -> None:
    digest = await shown(service)
    adapter.read.clear()
    switch.on = False

    result = await service.apply(SUPER, "demo", digest)

    assert result.stop is ApplyStop.DISABLED
    assert adapter.read == []
    assert adapter.created == []
    assert uow.state.provisioning_prefixes == {}
    assert not service.writes_allowed


async def test_a_plan_that_changed_since_it_was_shown_makes_nothing(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    digest = await shown(service)
    adapter.held = Inventory(
        (
            Found(ObjectKind.TEAM, "DEMO_demo", "demo_demo"),
            Found(ObjectKind.SKILL, "DEMO_intake", "demo_intake"),
        )
    )

    result = await service.apply(SUPER, "demo", digest)

    assert result.stop is ApplyStop.CHANGED
    assert adapter.created == []
    assert result.plan.count(ObjectState.MISSING) == 1


async def test_a_tenant_not_read_whole_makes_nothing(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    digest = await shown(service)
    adapter.failure = IntegrationError("rejected_403", retryable=False)

    result = await service.apply(SUPER, "demo", digest)

    assert result.stop is ApplyStop.NOT_READY
    assert adapter.created == []


async def test_an_overlapping_prefix_of_another_organisation_makes_nothing(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning, uow: InMemoryUnitOfWork
) -> None:
    digest = await shown(service)
    uow.state.provisioning_prefixes[2] = "DEMO_X"

    result = await service.apply(SUPER, "demo", digest)

    assert result.stop is ApplyStop.PREFIX_TAKEN
    assert adapter.created == []
    assert 1 not in uow.state.provisioning_prefixes


async def test_with_nothing_missing_apply_says_so(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    adapter.held = Inventory(
        (
            Found(ObjectKind.TEAM, "DEMO_demo", "demo_demo"),
            Found(ObjectKind.TEAM, "DEMO_inloop", "demo_inloop"),
            Found(ObjectKind.SKILL, "DEMO_intake", "demo_intake"),
        )
    )

    result = await service.apply(SUPER, "demo", await shown(service))

    assert result.stop is ApplyStop.NOTHING


async def test_a_refusal_stops_the_rest_and_keeps_what_was_made(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning, uow: InMemoryUnitOfWork
) -> None:
    adapter.refuse = {"DEMO_intake"}

    result = await service.apply(SUPER, "demo", await shown(service))

    assert result.stop is ApplyStop.FAILED
    assert [(line.name, line.outcome, line.error) for line in result.lines] == [
        ("DEMO_intake", ApplyOutcome.FAILED, "rejected_400")
    ]
    assert result.lines[0].reason == "name taken"
    assert [name for _, name, _ in adapter.created] == ["DEMO_intake"]
    assert uow.state.provisioned.get(1, []) == []
    assert uow.state.audit[-1].detail == (
        f"{AUDIT_KEY}.create,kind:skill,name:DEMO_intake,error:rejected_400,outcome:failed"
    )


async def test_an_object_whose_reference_is_not_there_is_skipped(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    site = Wanted(ObjectKind.SITE, "DEMO", "demo", "", ("demo",))
    queue = Wanted(
        ObjectKind.QUEUE,
        "DEMO_q",
        "demo_q",
        "",
        ("demo",),
        needs=((ObjectKind.TEAM, "DEMO_ontbreekt"),),
    )
    team = Wanted(
        ObjectKind.TEAM, "DEMO_t", "demo_t", "", ("demo",), needs=((ObjectKind.SITE, "DEMO"),)
    )
    adapter = FakeProvisioning(
        Inventory((Found(ObjectKind.TEAM, "DEMO_demo", "demo_demo", ident="t-1"),)),
        extra=(site, team, queue),
    )
    service = build(uow, connections, lambda: adapter)

    result = await service.apply(SUPER, "demo", await shown(service))

    outcomes = {line.name: line.outcome for line in result.lines}
    assert outcomes["DEMO_q"] is ApplyOutcome.BLOCKED
    assert outcomes["DEMO_t"] is ApplyOutcome.CREATED
    team_call = next(ids for _, name, ids in adapter.created if name == "DEMO_t")
    assert team_call[(ObjectKind.SITE, "DEMO")] == "id-DEMO"
    assert team_call[(ObjectKind.TEAM, "DEMO_demo")] == "t-1"


async def test_a_made_channel_fills_the_empty_field_of_its_groups_only(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    channel = Wanted(
        ObjectKind.CHANNEL, "DEMO-openplanner-video", "x", "", ("demo",), fills="channel"
    )
    adapter = FakeProvisioning(extra=(channel,))
    service = build(uow, connections, lambda: adapter)

    await service.apply(SUPER, "demo", await shown(service))

    demo = uow.state.groups[1].contact_center
    inloop = uow.state.groups[3].contact_center
    assert demo is not None
    assert demo.attribute("channel") == "DEMO-openplanner-video"
    assert inloop is not None
    assert inloop.attribute("channel") is None


def contact_center_flow(skills: frozenset[int], state: FlowState = FlowState.ACTIVE) -> ServiceFlow:
    current = revision(
        flow_id=60,
        dispatch=FlowDispatch.CONTACT_CENTER,
        required_skill_ids=skills,
        published_at=NOW,
    )
    return ServiceFlow(60, 1, "cc", state, frozenset(), current)


async def test_a_group_whose_contact_center_flow_requires_a_coded_skill_is_skills_based(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning, uow: InMemoryUnitOfWork
) -> None:
    uow.state.flows[60] = contact_center_flow(frozenset({1}))

    await service.plan(SUPER, "demo")

    assert {need.slug: need.skills_based for need in adapter.needs} == {
        "demo": True,
        "inloop": False,
    }


@pytest.mark.parametrize(
    "flow",
    [
        contact_center_flow(frozenset({2})),
        contact_center_flow(frozenset({1}), FlowState.ARCHIVED),
        ServiceFlow(
            60, 1, "cc", FlowState.ACTIVE, frozenset(), revision(flow_id=60, published_at=NOW)
        ),
    ],
    ids=["uncoded-skill", "archived", "own-queue"],
)
async def test_a_group_without_such_a_flow_routes_to_the_longest_available(
    service: ContactCenterProvisioningService,
    adapter: FakeProvisioning,
    uow: InMemoryUnitOfWork,
    flow: ServiceFlow,
) -> None:
    uow.state.flows[60] = flow

    await service.plan(SUPER, "demo")

    assert [need.skills_based for need in adapter.needs] == [False, False]


async def test_only_the_superuser_may_apply(service: ContactCenterProvisioningService) -> None:
    for principal in (ORG_ADMIN, GROUP_ADMIN, OUTSIDER):
        with pytest.raises(DomainError) as refused:
            await service.apply(principal, "demo", "")
        assert refused.value.code is ErrorCode.NOT_PERMITTED


async def test_an_object_in_the_way_is_never_referred_to(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    team = Wanted(
        ObjectKind.TEAM, "DEMO_t", "demo_t", "", ("demo",), needs=((ObjectKind.SITE, "DEMO"),)
    )
    site = Wanted(ObjectKind.SITE, "DEMO", "demo", "SITE", ("demo",))
    held = Inventory((Found(ObjectKind.SITE, "DEMO", "demo", "OTHER", ident="s-9"),))
    adapter = FakeProvisioning(held, extra=(site, team))
    service = build(uow, connections, lambda: adapter)

    result = await service.apply(SUPER, "demo", await shown(service))

    assert {line.name: line.outcome for line in result.lines}["DEMO_t"] is ApplyOutcome.BLOCKED
    assert all(name != "DEMO_t" for _, name, _ in adapter.created)


async def test_an_object_made_despite_an_unknown_outcome_is_recorded_after_all(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    adapter = FakeProvisioning(Inventory((Found(ObjectKind.TEAM, "DEMO_demo", "demo_demo"),)))
    adapter.lost.add("DEMO_intake")
    service = build(uow, connections, lambda: adapter)

    result = await service.apply(SUPER, "demo", await shown(service))

    assert result.stop is None
    assert [(line.name, line.outcome, line.platform_id) for line in result.lines] == [
        ("DEMO_intake", ApplyOutcome.CREATED, "late-DEMO_intake")
    ]
    assert [item.platform_id for item in uow.state.provisioned[1]] == ["late-DEMO_intake"]


async def test_filling_a_group_is_audited_as_a_change_of_that_group(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    channel = Wanted(
        ObjectKind.CHANNEL, "DEMO-openplanner-video", "x", "", ("demo",), fills="channel"
    )
    adapter = FakeProvisioning(extra=(channel,))
    service = build(uow, connections, lambda: adapter)

    await service.apply(SUPER, "demo", await shown(service))

    filled = [event for event in uow.state.audit if event.detail.endswith(".fill,field:channel")]
    assert len(filled) == 1


async def test_no_entry_point_is_made_onto_an_out_of_date_flow(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    # A group without its branch in the old flow would reach another group's queue.
    flow = Wanted(
        ObjectKind.FLOW, "DEMO_flow", "demo_flow", "OpenPlanner 2", ("demo",), family="OpenPlanner "
    )
    entry = Wanted(
        ObjectKind.ENTRY_POINT,
        "DEMO_ep",
        "demo_ep",
        "",
        ("demo",),
        ((ObjectKind.FLOW, "DEMO_flow"),),
    )
    held = Inventory(
        (
            Found(ObjectKind.TEAM, "DEMO_demo", "demo_demo"),
            Found(ObjectKind.FLOW, "DEMO_flow", "demo_flow", "OpenPlanner 1", ident="f-1"),
        )
    )
    adapter = FakeProvisioning(held, extra=(flow, entry))
    service = build(uow, connections, lambda: adapter)

    plan = await service.plan(SUPER, "demo")
    result = await service.apply(SUPER, "demo", plan_digest(plan))

    states = {line.name: line.state for line in plan.lines}
    assert states["DEMO_flow"] is ObjectState.OUTDATED
    outcomes = {line.name: line.outcome for line in result.lines}
    assert outcomes["DEMO_ep"] is ApplyOutcome.BLOCKED
    assert "DEMO_flow" not in outcomes
    assert all(name not in ("DEMO_ep", "DEMO_flow") for _, name, _ in adapter.created)


# *Remove* (step 4): what OpenPlanner recorded, found by the platform's id, the last made first.
MADE = (
    ProvisionedObject(ObjectKind.SKILL, "DEMO_intake", "s-1", NOW),
    ProvisionedObject(ObjectKind.TEAM, "DEMO_demo", "t-1", NOW),
    ProvisionedObject(ObjectKind.FLOW, "DEMO_flow", "f-1", NOW),
    ProvisionedObject(ObjectKind.ENTRY_POINT, "DEMO_ep", "e-1", NOW),
)


def held(*made: ProvisionedObject, unreadable: frozenset[ObjectKind] = frozenset()) -> Inventory:
    return Inventory(
        tuple(
            Found(item.kind, item.name, item.name.casefold(), ident=item.platform_id)
            for item in made
        ),
        unreadable,
    )


def recorded(uow: InMemoryUnitOfWork, *made: ProvisionedObject) -> None:
    uow.state.provisioning_prefixes[1] = "DEMO"
    uow.state.provisioned[1] = list(made)


def removing(
    uow: InMemoryUnitOfWork,
    connections: FakeContactCenterConnections,
    inventory: Inventory,
    switch: Callable[[], bool] = lambda: True,
) -> tuple[ContactCenterProvisioningService, FakeProvisioning]:
    adapter = FakeProvisioning(inventory)
    return build(uow, connections, lambda: adapter, switch), adapter


def deletes(uow: InMemoryUnitOfWork) -> list[str]:
    return [event.detail for event in uow.state.audit if f"{AUDIT_KEY}.delete" in event.detail]


async def test_remove_deletes_what_was_recorded_last_made_first_and_exports_the_flow(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    recorded(uow, *MADE)
    service, adapter = removing(uow, connections, held(*MADE))

    result = await service.remove(SUPER, "demo", " DEMO ")

    assert result.stop is None
    assert [(line.name, line.outcome) for line in result.lines] == [
        ("DEMO_ep", RemoveOutcome.REMOVED),
        ("DEMO_flow", RemoveOutcome.REMOVED),
        ("DEMO_demo", RemoveOutcome.REMOVED),
        ("DEMO_intake", RemoveOutcome.REMOVED),
    ]
    assert adapter.deleted == [
        (ObjectKind.ENTRY_POINT, "e-1"),
        (ObjectKind.FLOW, "f-1"),
        (ObjectKind.TEAM, "t-1"),
        (ObjectKind.SKILL, "s-1"),
    ]
    assert adapter.exported == ["f-1"]
    assert result.exports == (FlowExport("DEMO_flow", '{"name": "DEMO_flow"}'),)
    assert uow.state.provisioned[1] == []
    assert deletes(uow)[0] == (
        f"{AUDIT_KEY}.delete,kind:entry_point,name:DEMO_ep,id:e-1,outcome:removed"
    )
    assert len(deletes(uow)) == 4
    assert result.plan.recorded == 0
    assert not (await service.prefix(SUPER, "demo")).fixed


async def test_a_prefix_typed_wrong_removes_nothing_and_reads_nothing(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    recorded(uow, *MADE)
    service, adapter = removing(uow, connections, held(*MADE))

    result = await service.remove(SUPER, "demo", "demo")

    assert result.stop is RemoveStop.NOT_CONFIRMED
    assert (adapter.read, adapter.deleted, deletes(uow)) == ([], [], [])
    assert len(uow.state.provisioned[1]) == 4
    assert result.plan.recorded == 4


async def test_with_the_switch_off_remove_deletes_nothing(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    recorded(uow, *MADE)
    service, adapter = removing(uow, connections, held(*MADE), lambda: False)

    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is RemoveStop.DISABLED
    assert (adapter.read, adapter.deleted) == ([], [])


async def test_without_a_record_remove_has_nothing_to_do(
    service: ContactCenterProvisioningService, adapter: FakeProvisioning
) -> None:
    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is RemoveStop.NOTHING
    assert adapter.deleted == []


async def test_an_object_renamed_without_the_prefix_is_left_and_stays_recorded(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    team = MADE[1]
    recorded(uow, team)
    renamed = Inventory((Found(ObjectKind.TEAM, "Hand team", "hand team", ident="t-1"),))
    service, adapter = removing(uow, connections, renamed)

    result = await service.remove(SUPER, "demo", "DEMO")

    assert [(line.name, line.outcome) for line in result.lines] == [
        ("Hand team", RemoveOutcome.KEPT)
    ]
    assert adapter.deleted == []
    assert uow.state.provisioned[1] == [team]


async def test_an_object_is_found_by_its_id_so_one_gone_is_only_forgotten(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    skill = MADE[0]
    recorded(uow, skill)
    namesake = Inventory((Found(ObjectKind.SKILL, "DEMO_intake", "demo_intake", ident="s-2"),))
    service, adapter = removing(uow, connections, namesake)

    result = await service.remove(SUPER, "demo", "DEMO")

    assert [(line.name, line.outcome) for line in result.lines] == [
        ("DEMO_intake", RemoveOutcome.GONE)
    ]
    assert adapter.deleted == []
    assert uow.state.provisioned[1] == []
    assert deletes(uow) == [f"{AUDIT_KEY}.delete,kind:skill,name:DEMO_intake,id:s-1,outcome:gone"]


async def test_a_refused_delete_stops_the_rest_and_keeps_their_record(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    recorded(uow, *MADE)
    service, adapter = removing(uow, connections, held(*MADE))
    adapter.refuse_delete.add("t-1")

    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is RemoveStop.FAILED
    assert [(line.name, line.outcome, line.error) for line in result.lines] == [
        ("DEMO_ep", RemoveOutcome.REMOVED, ""),
        ("DEMO_flow", RemoveOutcome.REMOVED, ""),
        ("DEMO_demo", RemoveOutcome.FAILED, "rejected_409"),
    ]
    assert [item.platform_id for item in uow.state.provisioned[1]] == ["s-1", "t-1"]
    assert deletes(uow)[-1] == (
        f"{AUDIT_KEY}.delete,kind:team,name:DEMO_demo,error:rejected_409,outcome:failed"
    )


async def test_a_flow_that_cannot_be_exported_is_not_deleted(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    flow = MADE[2]
    recorded(uow, flow)
    service, adapter = removing(uow, connections, held(flow))
    adapter.unexportable.add("f-1")

    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is RemoveStop.FAILED
    assert [(line.outcome, line.error) for line in result.lines] == [
        (RemoveOutcome.FAILED, "export_refused")
    ]
    assert (adapter.deleted, result.exports) == ([], ())
    assert uow.state.provisioned[1] == [flow]


async def test_a_tenant_not_read_whole_removes_nothing(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    recorded(uow, *MADE)
    unread = held(*MADE, unreadable=frozenset({ObjectKind.TEAM}))
    service, adapter = removing(uow, connections, unread)

    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is RemoveStop.NOT_READY
    assert adapter.deleted == []


async def test_a_delete_with_an_unknown_outcome_counts_when_the_object_is_gone(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    skill = MADE[0]
    recorded(uow, skill)
    service, adapter = removing(uow, connections, held(skill))
    adapter.lost_delete.add("s-1")

    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is None
    assert [line.outcome for line in result.lines] == [RemoveOutcome.REMOVED]
    assert uow.state.provisioned[1] == []
    assert deletes(uow)[-1].endswith("outcome:removed")


async def test_a_delete_the_platform_answers_404_but_still_holds_stays_recorded(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    skill = MADE[0]
    recorded(uow, skill)
    service, adapter = removing(uow, connections, held(skill))
    adapter.unknown_delete.add("s-1")

    result = await service.remove(SUPER, "demo", "DEMO")

    assert result.stop is RemoveStop.FAILED
    assert [line.outcome for line in result.lines] == [RemoveOutcome.FAILED]
    assert [item.platform_id for item in uow.state.provisioned[1]] == ["s-1"]
    assert deletes(uow)[-1].endswith("outcome:failed")


async def test_only_the_superuser_may_remove(
    uow: InMemoryUnitOfWork, connections: FakeContactCenterConnections
) -> None:
    recorded(uow, *MADE)
    service, adapter = removing(uow, connections, held(*MADE))

    for principal in (ORG_ADMIN, GROUP_ADMIN, OUTSIDER):
        with pytest.raises(DomainError) as refused:
            await service.remove(principal, "demo", "DEMO")
        assert refused.value.code is ErrorCode.NOT_PERMITTED
    assert adapter.deleted == []
