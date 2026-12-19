"""Planning an organisation's contact center (ADR 0132 step 1): the model and the service."""

from app.domain.contact_center import (
    ContactCenterCapabilities,
    ContactCenterKind,
    ContactCenterRouting,
    ProviderDescriptor,
    TaskKind,
)
from app.domain.contact_center_provisioning import (
    Found,
    Inventory,
    ObjectKind,
    ObjectState,
    Wanted,
    carries_prefix,
    compare,
    default_prefix,
    plan_kinds,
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


def test_the_default_prefix_is_the_slug_in_upper_case_within_bounds() -> None:
    assert default_prefix("demo") == "DEMO"
    assert default_prefix("een-heel-lange-organisatienaam") == "EEN-HEEL-LANGE-ORGAN"
    assert default_prefix("abcdefghijklmnopqrs-t") == "ABCDEFGHIJKLMNOPQRS"
    assert default_prefix("a") == "AA"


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
        ObjectKind.ENTRY_POINT,
    ]
    assert [kind for kind, _ in plan_kinds(lines)] == [line.kind for line in lines]


def test_a_name_a_group_chose_without_the_prefix_is_marked() -> None:
    (line,) = compare([wanted(ObjectKind.CHANNEL, "Video kanaal")], Inventory(), "DEMO")

    assert line.state is ObjectState.MISSING
    assert not line.carries_prefix
