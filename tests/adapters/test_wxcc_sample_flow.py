"""``wxcc-sample-flow``: the importable flow passes OpenPlanner's own flow check."""

from typing import Any

import pytest

from app.adapters.diagnostics import CheckResult
from app.adapters.wxcc_config import (
    Asset,
    Channel,
    EntryPoint,
    GroupRouting,
    Queue,
    WxccConfig,
    check_groups,
    parse_flow,
)
from app.adapters.wxcc_sample_flow import Route, as_api_document, sample_flow
from app.domain.contact_center import TaskKind

ADDRESS = "videoafspraak@example.video"
CHANNEL = "videoafspraak-prototype"
SCHEMA = {
    key: (key == "bookingReference", True)
    for key in ("bookingReference", "firstName", "startTime", "groupName", "meetingLink", "kind")
}
ROUTES = [Route("balie", "ORG_videoafspraak_balie_01"), Route("helpdesk", "helpdesk")]


def _config(flow: dict[str, Any]) -> WxccConfig:
    return WxccConfig(
        channels=(Channel("ch-1", CHANNEL, "WORK_ITEM"),),
        assets=(Asset("as-1", CHANNEL, "ch-1", ADDRESS, SCHEMA),),
        entry_points=(EntryPoint("ep-1", "videoafspraak_prototype", "as-1", "fl-1", True),),
        queues=(
            Queue("q-1", "ORG_videoafspraak_balie_01", "WORK_ITEM"),
            Queue("q-2", "helpdesk", "WORK_ITEM"),
            Queue("q-3", "telefonie", "TELEPHONY"),
            Queue("q-4", "ORG_fallback", "WORK_ITEM"),
        ),
        flows={"fl-1": parse_flow(flow)},
    )


def _checks(flow: dict[str, Any]) -> list[CheckResult]:
    groups = [GroupRouting(r.value, CHANNEL, ADDRESS, r.value) for r in ROUTES]
    return check_groups(groups, _config(flow))


def test_the_sample_flow_passes_the_flow_check_without_warnings() -> None:
    flow = sample_flow("openplanner_balie", ROUTES, "ORG_fallback")

    results = _checks(flow)

    assert [r.name for r in results if not r.ok] == []
    names = {r.name.split("] ", 1)[1] for r in results}
    assert {
        "flow routing",
        "flow branch",
        "probe branch",
        "screen pop",
        "screen pop tab",
        "queue naming",
    } <= names


def test_a_flow_with_only_one_branch_leaves_the_other_group_on_the_default_branch() -> None:
    flow = sample_flow("openplanner_balie", ROUTES[:1], "ORG_fallback")

    warnings = [r for r in _checks(flow) if not r.ok]

    assert [(r.name, r.required) for r in warnings] == [
        ("[helpdesk] flow branch", False),
        ("[helpdesk] queue naming", False),
    ]


def _graph(flow: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[tuple[str, str], str]]:
    """Return the activities by name and the link targets by (source name, port)."""
    by_id = flow["process"]["activities"]
    nodes = {a["name"]: a["properties"] for a in by_id.values()}
    edges = {
        (by_id[link["sourceActivityId"]]["name"], link["conditionExpr"]): by_id[
            link["targetActivityId"]
        ]["name"]
        for link in flow["process"]["links"]
    }
    return nodes, edges


def test_probe_ends_before_any_queue_and_every_branch_reaches_a_queue() -> None:
    flow = sample_flow("openplanner_balie", ROUTES, "ORG_fallback", {"helpdesk": "id-2"})
    nodes, edges = _graph(flow)

    assert nodes["CaseKind"]["menuLinks_input"] == ["probe"]
    assert nodes[edges[("CaseKind", "0")]]["activityName"] == "end"
    assert nodes[edges[("CaseKind", "default")]]["activityName"] == "screen-pop"
    for i, route in enumerate(ROUTES):
        queue = nodes[edges[("CaseGroup", str(i))]]
        assert (queue["destination:name"], queue["channelType"]) == (route.queue, "WORK_ITEM")
    assert nodes["Queue_1"]["destination"] == "id-2"
    assert nodes["Queue_0"]["destination"] is None
    assert nodes[edges[("CaseGroup", "default")]]["destination:name"] == "ORG_fallback"


def test_every_activity_and_link_is_on_the_canvas() -> None:
    # A file without its diagram imports as an empty canvas (seen 2026-11-02).
    flow = sample_flow("openplanner_balie", ROUTES, "ORG_fallback")
    widgets = flow["diagram"]["widgets"]
    activities = flow["process"]["activities"]

    assert set(widgets) == set(activities) | {link["id"] for link in flow["process"]["links"]}
    wired = {p["linkId"] for w in widgets.values() for p in w.get("ports", []) if p["linkId"]}
    assert wired == {w["id"] for w in widgets.values() if w["widgetType"] == "link"}


def test_the_sample_flow_reads_routing_and_meeting_link_and_carries_no_participant_data() -> None:
    flow = sample_flow("openplanner_balie", ROUTES, "ORG_fallback")
    nodes, _ = _graph(flow)
    data = "NewContact.MediaPayload.message.workItemData"  # resolved on a tenant, 2026-12-21

    assert [(v["name"], v["isExternalized"]) for v in flow["variables"]] == [
        ("openplannerGroup", True)
    ]
    assert nodes["CaseKind"]["expression"] == f"{{{{{data}.kind}}}}"
    assert nodes["CaseGroup"]["expression"] == f"{{{{{data}.openplannerGroup}}}}"
    assert nodes["ScreenPopMeeting"]["screenPopUrl"] == f"{{{{{data}.meetingLink}}}}"
    assert "firstName" not in str(flow)


@pytest.mark.parametrize("fallback", ["ORG_fallback", None])
def test_an_expression_that_does_not_resolve_goes_the_default_way(fallback: str | None) -> None:
    _, edges = _graph(sample_flow("openplanner_balie", ROUTES, fallback))

    for case in ("CaseKind", "CaseGroup"):
        assert edges[(case, "error")] == edges[(case, "default")]


def test_a_routing_value_twice_is_refused() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        sample_flow("x", [Route("a", "q"), Route("a", "r")], "q")


def test_the_flow_names_its_channel_and_a_valid_flow_name() -> None:
    # Flow Designer refused the queues without the channel, and a name with a hyphen (2026-11-02).
    flow = sample_flow("openplanner_acme-groep1", ROUTES, "q", channels=[("ch-9", "videoafspraak")])

    assert flow["associatedChannels"] == [
        {"channelType": "workItem", "id": "ch-9", "name": "videoafspraak"}
    ]
    assert flow["name"] == "openplanner_acme_groep1"


def test_a_conversation_flow_queues_at_once_on_custom_messaging_queues() -> None:
    flow = sample_flow(
        "DEMO_openplanner_chat_flow",
        ROUTES,
        "ORG_fallback",
        channels=[("ch-2", "chat")],
        kind=TaskKind.CONVERSATION,
        description="OpenPlanner flow 1 abc",
    )

    names = {activity["name"] for activity in flow["process"]["activities"].values()}
    assert "ScreenPopMeeting" not in names
    assert "CaseKind" not in names
    # A conversation has no work item data: its flow reads the variable.
    (route,) = [
        a["properties"]["expression"]
        for a in flow["process"]["activities"].values()
        if a["name"] == "CaseGroup"
    ]
    assert route == "{{openplannerGroup}}"
    queues = [
        a["properties"]
        for a in flow["process"]["activities"].values()
        if a["properties"].get("activityName") == "queue-contact"
    ]
    assert {q["channelType"] for q in queues} == {"CUSTOM_MESSAGING"}
    starts = [
        link
        for link in flow["process"]["links"]
        if flow["process"]["activities"][link["sourceActivityId"]]["name"] == "NewContact"
    ]
    (start,) = starts
    assert flow["process"]["activities"][start["targetActivityId"]]["name"] == "CaseGroup"
    assert flow["associatedChannels"] == [
        {"channelType": "customMessaging", "id": "ch-2", "name": "chat"}
    ]
    assert flow["description"] == "OpenPlanner flow 1 abc"


def test_the_api_document_holds_the_same_graph_in_the_flow_api_s_format() -> None:
    designer = sample_flow("openplanner_balie", ROUTES, None, {"helpdesk": "id-2"})
    activities, links = _graph(designer)

    document = as_api_document(designer)

    assert "process" not in document
    assert "diagram" not in document
    assert {node["name"]: node["properties"] for node in document["nodes"]} == activities
    assert {(e["from"], e["condition"]): e["to"] for e in document["edges"]} == links
    kinds = {node["name"]: node["activityType"] for node in document["nodes"]}
    assert [name for name, kind in kinds.items() if kind == "start"] == ["NewContact"]
    assert (kinds["CaseGroup"], kinds["Queue_0"], kinds["EndFlow"]) == ("action", "action", "end")
    assert [variable["name"] for variable in document["variables"]] == ["openplannerGroup"]
    handlers = document["eventFlows"]["nodes"]
    assert "GlobalErrorHandling" in {node["name"] for node in handlers}
    assert {node["activityType"] for node in handlers} == {"event"}
    assert all(r.ok for r in _checks(document))


def test_a_conversation_flow_of_one_service_starts_with_that_services_routing_value() -> None:
    # A variable that stays empty would end the conversation before anybody sees it.
    flow = sample_flow("x", ROUTES[:1], None, kind=TaskKind.CONVERSATION)
    _, edges = _graph(flow)

    assert flow["variables"][0]["value"] == ROUTES[0].value
    # Another service's value finds no branch, and so never this service's staff.
    assert {edges[("CaseGroup", way)] for way in ("default", "error")} == {"EndFlow"}


@pytest.mark.parametrize(
    ("routes", "kind"), [(ROUTES, TaskKind.CONVERSATION), (ROUTES[:1], TaskKind.FORM)]
)
def test_no_other_flow_guesses_a_routing_value(routes: list[Route], kind: TaskKind) -> None:
    assert sample_flow("x", routes, None, kind=kind)["variables"][0]["value"] == ""
