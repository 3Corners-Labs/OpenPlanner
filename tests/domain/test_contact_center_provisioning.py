"""Planning an organisation's contact center (ADR 0132 steps 1-4): the model, the prefix rules,
flows, what *Apply* takes from a plan and the order *Remove* takes the record in."""

from dataclasses import replace
from datetime import UTC, datetime

from app.domain.contact_center import (
    ContactCenterCapabilities,
    ContactCenterKind,
    ContactCenterRouting,
    ProviderDescriptor,
    TaskKind,
)
from app.domain.contact_center_provisioning import (
    ApplyStop,
    Found,
    Inventory,
    ObjectKind,
    ObjectState,
    PlanLine,
    PlanProblem,
    ProvisionedObject,
    ProvisioningPlan,
    RemovalState,
    Wanted,
    apply_stop,
    carries_prefix,
    compare,
    default_prefix,
    plan_digest,
    plan_kinds,
    prefixes_overlap,
    ready_to_apply,
    removals,
    to_create,
    valid_prefix,
)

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


def wanted(kind: ObjectKind, name: str, match: str | None = None, detail: str = "") -> Wanted:
    return Wanted(kind, name, match or name.casefold(), detail, ("demo",))


# The model ------------------------------------------------------------------------------------


def test_the_default_prefix_is_the_slug_in_upper_case_without_hyphens_within_bounds() -> None:
    assert default_prefix("demo") == "DEMO"
    assert default_prefix("acme-demo") == "ACMEDEMO"
    assert default_prefix("een-heel-lange-organisatienaam") == "EENHEELLANGEORGANISA"
    assert default_prefix("abcdefghijklmnopqrs-t") == "ABCDEFGHIJKLMNOPQRST"
    assert default_prefix("a") == "AA"
    assert default_prefix("-") == "OP"


def test_every_default_prefix_is_a_valid_one() -> None:
    for slug in ("demo", "acme-demo", "a", "-", "x-1", "een-heel-lange-organisatienaam"):
        assert valid_prefix(default_prefix(slug)), slug


def test_a_prefix_is_two_to_twenty_upper_case_letters_digits_and_underscores() -> None:
    assert valid_prefix("DEMO")
    assert valid_prefix("DEMO_2")
    assert valid_prefix("A1")
    assert valid_prefix("A" * 20)
    assert not valid_prefix("A")
    assert not valid_prefix("A" * 21)
    assert not valid_prefix("demo")
    assert not valid_prefix("ACME-DEMO")
    assert not valid_prefix("ACME DEMO")
    assert not valid_prefix("ÉÉN")
    assert not valid_prefix("")


def test_an_equal_prefix_overlaps() -> None:
    assert prefixes_overlap("DEMO", "DEMO")


def test_a_prefix_that_continues_another_with_an_underscore_overlaps_it() -> None:
    assert prefixes_overlap("DEMO_X", "DEMO")


def test_a_prefix_that_another_continues_with_an_underscore_overlaps_it() -> None:
    assert prefixes_overlap("DEMO", "DEMO_X")


def test_a_prefix_that_only_starts_with_another_does_not_overlap_it() -> None:
    assert not prefixes_overlap("DEMOS", "DEMO")
    assert not prefixes_overlap("DEMO", "DEMOS")
    assert not prefixes_overlap("ACME", "DEMO")


def test_a_name_carries_the_prefix_only_when_it_continues_it_with_a_separator() -> None:
    assert carries_prefix("DEMO", "DEMO")
    assert carries_prefix("DEMO_balie", "DEMO")
    assert carries_prefix("DEMO-openplanner-video", "DEMO")
    assert carries_prefix("DEMO balie", "DEMO")
    assert not carries_prefix("DEMOS_balie", "DEMO")
    assert not carries_prefix("demo_balie", "DEMO")
    assert not carries_prefix("ANDERE_balie", "DEMO")


def test_an_object_that_matches_exists_whatever_it_is_called() -> None:
    asset = wanted(ObjectKind.ASSET, "DEMO_openplanner", "video\nafspraken@voorbeeld.nl")
    held = Inventory((Found(ObjectKind.ASSET, "Their asset", "video\nafspraken@voorbeeld.nl"),))

    (line,) = compare([asset], held, "DEMO")

    assert line.state is ObjectState.EXISTS
    assert line.found_name == "Their asset"
    assert line.carries_prefix
    assert line.groups == ("demo",)


def test_a_match_with_another_detail_is_in_the_way() -> None:
    channel = wanted(ObjectKind.CHANNEL, "DEMO-openplanner-video", detail="WORK_ITEM")
    held = Inventory(
        (Found(ObjectKind.CHANNEL, "DEMO-openplanner-video", "demo-openplanner-video", "EMAIL"),)
    )

    (line,) = compare([channel], held, "DEMO")

    assert line.state is ObjectState.IN_THE_WAY


def test_a_match_of_an_earlier_version_is_out_of_date_and_another_detail_in_the_way() -> None:
    flow = Wanted(
        ObjectKind.FLOW, "DEMO_flow", "demo_flow", "OpenPlanner flow 2 abc", family="OpenPlanner "
    )

    def state(detail: str) -> ObjectState:
        found = Found(ObjectKind.FLOW, "DEMO_flow", "demo_flow", detail, "f-1")
        (only,) = compare([flow], Inventory((found,)), "DEMO")
        return only.state

    assert state("OpenPlanner flow 2 abc") is ObjectState.EXISTS
    assert state("OpenPlanner flow 1 abc") is ObjectState.OUTDATED
    assert state("") is ObjectState.IN_THE_WAY
    assert state("made by hand") is ObjectState.IN_THE_WAY


def test_every_value_of_a_key_is_read_in_order() -> None:
    flow = Wanted(
        ObjectKind.FLOW, "f", "f", spec=(("route", "a"), ("task_kind", "form"), ("route", "b"))
    )

    assert flow.spec_values("route") == ["a", "b"]
    assert flow.spec_value("route") == "a"
    assert flow.spec_value("nothing") == ""


def test_a_taken_name_without_a_match_is_in_the_way_and_case_is_ignored() -> None:
    asset = wanted(ObjectKind.ASSET, "DEMO_openplanner", "video\nafspraken@voorbeeld.nl")
    held = Inventory((Found(ObjectKind.ASSET, "demo_OPENPLANNER", "chat\nanders@voorbeeld.nl"),))

    (line,) = compare([asset], held, "DEMO")

    assert line.state is ObjectState.IN_THE_WAY
    assert line.found_name == "demo_OPENPLANNER"


def test_an_object_of_another_kind_neither_matches_nor_blocks() -> None:
    team = wanted(ObjectKind.TEAM, "DEMO_balie")
    held = Inventory((Found(ObjectKind.QUEUE, "DEMO_balie", "demo_balie"),))

    (line,) = compare([team], held, "DEMO")

    assert line.state is ObjectState.MISSING
    assert line.found_name is None


def test_an_unreadable_kind_is_unknown_never_missing() -> None:
    team = wanted(ObjectKind.TEAM, "DEMO_balie")

    (line,) = compare([team], Inventory(unreadable=frozenset({ObjectKind.TEAM})), "DEMO")

    assert line.state is ObjectState.UNKNOWN


def test_lines_come_in_the_order_objects_are_made() -> None:
    lines = compare(
        [
            wanted(ObjectKind.ENTRY_POINT, "DEMO_ep"),
            wanted(ObjectKind.FLOW, "DEMO_flow"),
            wanted(ObjectKind.SKILL, "DEMO_intake"),
            wanted(ObjectKind.TEAM, "DEMO_balie"),
            wanted(ObjectKind.SITE, "DEMO"),
        ],
        Inventory(),
        "DEMO",
    )

    assert [line.kind for line in lines] == [
        ObjectKind.SKILL,
        ObjectKind.SITE,
        ObjectKind.TEAM,
        ObjectKind.FLOW,
        ObjectKind.ENTRY_POINT,
    ]
    assert [kind for kind, _ in plan_kinds(lines)] == [line.kind for line in lines]


def test_a_name_a_group_chose_without_the_prefix_is_marked() -> None:
    (line,) = compare([wanted(ObjectKind.CHANNEL, "Video kanaal")], Inventory(), "DEMO")

    assert line.state is ObjectState.MISSING
    assert not line.carries_prefix


# What Apply takes from a plan -------------------------------------------------------------------


def line(
    kind: ObjectKind, name: str, state: ObjectState, *, own: bool = True, found: str | None = None
) -> PlanLine:
    return PlanLine(kind, name, state, found, ("demo",), own)


def test_apply_makes_the_missing_objects_with_the_prefix_flows_and_entry_points_included() -> None:
    plan = ProvisioningPlan(
        "DEMO",
        (
            line(ObjectKind.SKILL, "DEMO_nl", ObjectState.MISSING),
            line(ObjectKind.TEAM, "DEMO_demo", ObjectState.EXISTS, found="DEMO_demo"),
            line(ObjectKind.QUEUE, "DEMO_q", ObjectState.IN_THE_WAY, found="DEMO_q"),
            line(ObjectKind.CHANNEL, "eigen-kanaal", ObjectState.MISSING, own=False),
            line(ObjectKind.ASSET, "DEMO_openplanner", ObjectState.MISSING),
            line(ObjectKind.FLOW, "DEMO_openplanner_flow", ObjectState.MISSING),
            line(ObjectKind.FLOW, "DEMO_old_flow", ObjectState.OUTDATED, found="DEMO_old_flow"),
            line(ObjectKind.ENTRY_POINT, "DEMO_openplanner_workitem", ObjectState.MISSING),
        ),
    )
    assert [made.name for made in to_create(plan)] == [
        "DEMO_nl",
        "DEMO_openplanner",
        "DEMO_openplanner_flow",
        "DEMO_openplanner_workitem",
    ]


def test_a_flow_a_group_names_as_its_own_is_never_made_even_with_the_prefix() -> None:
    own = Wanted(ObjectKind.FLOW, "DEMO_eigen", "demo_eigen", groups=("balie",), foreign=True)

    plan = ProvisioningPlan("DEMO", compare([own], Inventory(()), "DEMO"))

    (planned,) = plan.lines
    assert planned.state is ObjectState.MISSING
    assert planned.carries_prefix
    assert to_create(plan) == []
    assert apply_stop(plan, writes_allowed=True) is ApplyStop.NOTHING


def test_apply_needs_a_plan_read_whole() -> None:
    whole = ProvisioningPlan("DEMO", (line(ObjectKind.SKILL, "DEMO_nl", ObjectState.MISSING),))
    assert ready_to_apply(whole)
    assert not ready_to_apply(ProvisioningPlan("DEMO", whole.lines, compared=False))
    assert not ready_to_apply(ProvisioningPlan("DEMO", problem=PlanProblem.UNREADABLE))
    unknown = (*whole.lines, line(ObjectKind.SITE, "DEMO", ObjectState.UNKNOWN))
    assert not ready_to_apply(ProvisioningPlan("DEMO", unknown))


def test_the_digest_changes_with_what_the_plan_showed() -> None:
    shown = ProvisioningPlan("DEMO", (line(ObjectKind.SKILL, "DEMO_nl", ObjectState.MISSING),))
    assert plan_digest(shown) == plan_digest(ProvisioningPlan("DEMO", shown.lines))
    made = ProvisioningPlan(
        "DEMO", (line(ObjectKind.SKILL, "DEMO_nl", ObjectState.EXISTS, found="DEMO_nl"),)
    )
    assert plan_digest(made) != plan_digest(shown)
    assert plan_digest(ProvisioningPlan("ACME", shown.lines)) != plan_digest(shown)
    more = (*shown.lines, line(ObjectKind.SKILL, "DEMO_en", ObjectState.MISSING))
    assert plan_digest(ProvisioningPlan("DEMO", more)) != plan_digest(shown)


def test_the_digest_changes_with_what_apply_would_make_of_a_line() -> None:
    queue = Wanted(ObjectKind.QUEUE, "DEMO_q", "demo_q", spec=(("routing", "LONGEST"),))
    skills = replace(queue, spec=(("routing", "SKILLS_BASED"),))

    before = ProvisioningPlan("DEMO", compare([queue], Inventory(()), "DEMO"))
    after = ProvisioningPlan("DEMO", compare([skills], Inventory(()), "DEMO"))

    assert before.lines == after.lines
    assert plan_digest(before) != plan_digest(after)
    own = replace(queue, foreign=True)
    assert plan_digest(ProvisioningPlan("DEMO", compare([own], Inventory(()), "DEMO"))) != (
        plan_digest(before)
    )


def test_one_rule_says_why_apply_would_make_nothing() -> None:
    missing = ProvisioningPlan("DEMO", (line(ObjectKind.SKILL, "DEMO_nl", ObjectState.MISSING),))
    made = ProvisioningPlan(
        "DEMO", (line(ObjectKind.SKILL, "DEMO_nl", ObjectState.EXISTS, found="DEMO_nl"),)
    )
    unknown = ProvisioningPlan("DEMO", (line(ObjectKind.SKILL, "DEMO_nl", ObjectState.UNKNOWN),))

    assert apply_stop(missing, writes_allowed=True) is None
    assert apply_stop(missing, writes_allowed=False) is ApplyStop.DISABLED
    assert apply_stop(unknown, writes_allowed=True) is ApplyStop.NOT_READY
    assert apply_stop(made, writes_allowed=True) is ApplyStop.NOTHING


def made(kind: ObjectKind, name: str, ident: str) -> ProvisionedObject:
    return ProvisionedObject(kind, name, ident, datetime(2026, 12, 20, tzinfo=UTC))


def test_removal_takes_the_record_backwards_by_kind_and_last_made_first() -> None:
    record = [
        made(ObjectKind.SKILL, "DEMO_a", "s-1"),
        made(ObjectKind.QUEUE, "DEMO_q", "q-1"),
        made(ObjectKind.SKILL, "DEMO_b", "s-2"),
        made(ObjectKind.ENTRY_POINT, "DEMO_e", "e-1"),
    ]
    tenant = Inventory(tuple(Found(i.kind, i.name, i.name, ident=i.platform_id) for i in record))

    taken = removals(record, tenant, "DEMO")

    assert [r.item.platform_id for r in taken] == ["e-1", "q-1", "s-2", "s-1"]
    assert {r.state for r in taken} == {RemovalState.PRESENT}


def test_removal_finds_by_id_and_deletes_only_a_name_that_still_carries_the_prefix() -> None:
    record = [
        made(ObjectKind.TEAM, "DEMO_t", "t-1"),
        made(ObjectKind.TEAM, "DEMO_u", "t-2"),
        made(ObjectKind.SITE, "DEMO", "x-1"),
        made(ObjectKind.SKILL, "DEMO_s", "s-1"),
    ]
    tenant = Inventory(
        (
            Found(ObjectKind.TEAM, "DEMOS_t", "demos_t", ident="t-1"),
            Found(ObjectKind.TEAM, "DEMO_u", "demo_u", ident="t-2"),
            Found(ObjectKind.SITE, "DEMO", "demo", ident="other"),
        ),
        frozenset({ObjectKind.SKILL}),
    )

    states = {r.item.platform_id: (r.state, r.found_name) for r in removals(record, tenant, "DEMO")}

    assert states == {
        "t-1": (RemovalState.RENAMED, "DEMOS_t"),
        "t-2": (RemovalState.PRESENT, "DEMO_u"),
        "x-1": (RemovalState.GONE, None),
        "s-1": (RemovalState.UNKNOWN, None),
    }
