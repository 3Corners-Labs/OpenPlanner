"""``scripts/wxcc_tenant.py``: a contact-center tenant as a document, checked and planned."""

import copy
import json
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.adapters.wxcc_config import REGIONS
from scripts import wxcc_tenant
from scripts import wxcc_tenant_payloads as payloads
from scripts.wxcc_tenant import KINDS, Region, check, parse, plan, teardown

HOME = Path(__file__).resolve().parents[2] / "docs" / "wxcc-tenant"


def lab() -> dict[str, Any]:
    document: dict[str, Any] = json.loads((HOME / "example.json").read_text())
    return copy.deepcopy(document)


def codes(document: dict[str, Any], level: str = "error") -> set[str]:
    return {f.code for f in check(parse(document)) if f.level == level}


def test_the_lab_example_has_no_findings() -> None:
    assert check(parse(lab())) == []


def test_the_committed_schema_is_the_generated_one() -> None:
    assert (HOME / "v1.json").read_text() == wxcc_tenant.schema_text()


def test_the_regions_are_those_of_the_configuration_check() -> None:
    assert get_args(Region) == REGIONS


def test_a_variable_is_filled_in_wherever_it_is_named() -> None:
    document = lab()
    assert document["variables"] == {"prefix": "LAB"}
    assert document["queues"][0]["name"] == "{prefix}_openplanner_balie"
    tenant = parse(document)
    assert [q.name for q in tenant.queues] == [
        "LAB_openplanner_balie",
        "LAB_openplanner_overig",
        "LAB_openplanner_inloop",
    ]
    assert tenant.flows[0].routes[0].queue == "LAB_openplanner_balie"
    assert tenant.variables == {"prefix": "LAB"}

    document["variables"]["prefix"] = "ACC"
    renamed = parse(document)
    assert renamed.teams[0].name == "ACC_balie"
    assert check(renamed) == []


def test_a_variable_that_is_not_defined_is_refused() -> None:
    document = lab()
    document["teams"][0]["site"] = "{site}"
    with pytest.raises(ValueError, match=r"\{site\}"):
        parse(document)
    del document["variables"]
    with pytest.raises(ValueError, match=r"\{prefix\}"):
        parse(document)


def test_a_variable_name_has_one_spelling() -> None:
    document = lab()
    document["variables"]["Prefix 2"] = "X"
    with pytest.raises(ValidationError):
        parse(document)


def test_an_unknown_key_is_refused() -> None:
    document = lab()
    document["queues"][0]["agents"] = 3
    with pytest.raises(ValidationError):
        parse(document)


def test_a_name_used_twice_is_an_error() -> None:
    document = lab()
    document["queues"].append(document["queues"][0])
    assert "duplicate" in codes(document)


def test_a_reference_to_a_missing_object_is_an_error() -> None:
    document = lab()
    document["queues"][0]["teams"] = ["LAB_other"]
    assert "reference" in codes(document)


def test_a_value_of_the_wrong_type_for_its_skill_is_an_error() -> None:
    document = lab()
    document["skill_profiles"][0]["skills"][0]["value"] = 7
    assert "skill.value" in codes(document)


def test_a_service_whose_address_names_no_asset_is_an_error() -> None:
    document = lab()
    document["services"][0]["business_address"] = "other@voorbeeld.nl"
    assert codes(document) == {"service.asset"}


def test_a_service_on_a_channel_that_is_no_work_item_channel_is_an_error() -> None:
    document = lab()
    document["channels"][0]["type"] = "chat"
    assert "service.channel" in codes(document)


def test_a_service_without_an_active_entry_point_is_an_error() -> None:
    document = lab()
    document["entry_points"][0]["active"] = False
    assert codes(document) == {"service.entry_point"}


def test_a_flow_that_queues_to_another_channel_type_is_an_error() -> None:
    document = lab()
    document["queues"][1]["channel_type"] = "telephony"
    assert codes(document) == {"queue.type"}


def test_required_skills_without_their_own_route_are_an_error() -> None:
    document = lab()
    del document["flows"][0]["routes"][0]  # advies,intake now takes the route without skills
    assert codes(document) == {"skills.unrouted"}


def test_requirements_on_a_queue_that_is_not_skills_based_are_an_error() -> None:
    document = lab()
    document["queues"][0]["routing"] = "longest_available_agent"
    assert codes(document) == {"route.not_skills_based"}


def test_a_route_condition_on_an_undeclared_variable_is_an_error() -> None:
    document = lab()
    document["flows"][0]["routes"][2]["when"]["topic"] = "advies"
    assert codes(document) == {"route.variable"}
    document["flows"][0]["variables"] = ["topic"]
    assert codes(document) == set()


def test_a_route_nobody_can_take_is_a_warning() -> None:
    document = lab()
    del document["users"][1]  # the only one who holds both skills
    assert codes(document) == set()
    assert codes(document, "warning") == {"route.unstaffed"}


def test_a_team_skill_profile_counts_for_a_user_without_one() -> None:
    document = lab()
    del document["users"][1]["skill_profile"]
    document["teams"][0]["skill_profile"] = "{prefix}_balie_alles"
    assert codes(document) == set()
    assert codes(document, "warning") == set()


def test_advice_is_a_warning_not_an_error() -> None:
    document = lab()
    flow = document["flows"][0]
    flow["probe"] = flow["screen_pop"] = False
    document["multimedia_profiles"][0]["work_item"] = 0
    document["services"][0]["requirements"] = []
    flow["routes"] = []
    assert codes(document) == set()
    assert codes(document, "warning") == {
        "flow.probe",
        "flow.screen_pop",
        "service.branch",
        "queue.naming",
        "multimedia.capacity",
    }


def test_two_assets_share_an_address_on_different_channels_only() -> None:
    document = lab()  # the work item asset and the messaging asset have one business address
    assert [a["business_address"] for a in document["assets"]] == ["afspraken@voorbeeld.nl"] * 2
    assert codes(document) == set()
    document["assets"][1]["channel"] = "{prefix}-openplanner-video"
    assert "duplicate" in codes(document)


def test_a_form_service_needs_the_data_schema_on_its_asset() -> None:
    document = lab()
    document["assets"][0]["data_schema"] = None
    assert codes(document) == {"service.schema"}


def test_a_conversation_service_walks_the_messaging_chain() -> None:
    document = lab()
    assert document["services"][1]["task_kind"] == "conversation"
    document["channels"][1]["type"] = "work_item"
    assert codes(document) == {"service.channel"}

    document = lab()
    del document["assets"][1]["message_webhook"]
    assert codes(document) == {"service.message_webhook"}

    document = lab()
    document["entry_points"][1]["channel_type"] = "work_item"
    assert codes(document) == {"service.entry_point"}

    document = lab()
    document["queues"][2]["channel_type"] = "work_item"
    assert codes(document) == {"queue.type"}


def test_a_conversation_flow_queues_at_once_and_needs_no_probe_or_screen_pop() -> None:
    document = lab()
    flow = document["flows"][1]
    flow["probe"] = flow["screen_pop"] = False
    assert codes(document, "warning") == set()
    flow["messages_before_queue"] = True
    assert codes(document) == set()
    assert codes(document, "warning") == {"flow.messages"}


def test_a_skill_code_links_what_openplanner_sends_to_the_skill() -> None:
    document = lab()
    assert document["skills"][0] == {"name": "{prefix}_intake", "code": "intake", "type": "boolean"}
    document["skills"][0]["code"] = "other"
    assert codes(document) == {"skills.unrouted"}
    document["skills"][0]["code"] = "advies"
    assert "duplicate" in codes(document)


def test_a_team_of_a_conversation_queue_needs_capacity_for_it() -> None:
    document = lab()
    document["multimedia_profiles"][0]["custom_messaging"] = 0
    assert codes(document) == set()
    assert codes(document, "warning") == {"multimedia.capacity"}


def capabilities() -> wxcc_tenant.Capabilities:
    return wxcc_tenant.load_capabilities(HOME / "capabilities.json")


def test_the_teardown_removes_what_the_prefix_marks_in_reverse_order() -> None:
    steps, kept = teardown(parse(lab()), capabilities())
    kinds = [s.kind for s in steps]
    assert kinds == sorted(kinds, key=lambda kind: -KINDS.index(kind))
    assert (kinds[0], kinds[-1]) == ("entry_points", "skills")
    assert [s.number for s in steps] == list(range(1, len(steps) + 1))
    assert all(s.name.startswith("LAB") for s in steps if s.kind != "users")
    assert {s.action for s in steps if s.kind != "users"} == {"delete"}
    assert [(s.name, s.action) for s in steps if s.kind == "users"] == [
        ("user 1", "detach"),
        ("user 2", "detach"),
    ]
    assert kept == ["desktop_layouts Global Layout"]
    queue = next(s for s in steps if s.kind == "queues")
    assert (queue.how, queue.api) == (
        "api",
        "DELETE /organization/{orgid}/contact-service-queue/{id}",
    )
    assert next(s for s in steps if s.kind == "entry_points").mcp == "wxcc-admin-config entry-point"
    assert next(s for s in steps if s.kind == "flows").mcp == ""  # no MCP tool deletes a flow


def test_the_prefix_marks_whole_name_parts_and_other_objects_are_left_alone() -> None:
    document = lab()
    document["teams"] += [{"name": "LABEL_other"}, {"name": "Shared"}]
    document["users"].append({"email": "agent3@voorbeeld.nl", "teams": ["Shared"]})
    steps, kept = teardown(parse(document), capabilities())
    assert [s.name for s in steps if s.kind == "teams"] == ["LAB_balie"]
    assert [s.name for s in steps if s.kind == "users"] == ["user 1", "user 2"]
    assert kept == ["teams LABEL_other", "teams Shared", "desktop_layouts Global Layout"]


def test_there_is_no_teardown_without_a_prefix() -> None:
    document = lab()
    document["variables"]["prefix"] = ""
    document["sites"] = []  # its name is the prefix itself
    with pytest.raises(ValueError, match="prefix"):
        teardown(parse(document), capabilities())


def test_the_capabilities_name_every_kind() -> None:
    assert tuple(wxcc_tenant.load_capabilities(HOME / "capabilities.json").kinds) == KINDS


def test_the_plan_follows_the_dependencies_and_names_the_way_per_object() -> None:
    steps = plan(parse(lab()), wxcc_tenant.load_capabilities(HOME / "capabilities.json"))
    assert [s.number for s in steps] == list(range(1, len(steps) + 1))
    first = {kind: next(s.number for s in steps if s.kind == kind) for kind in KINDS}
    assert first["skills"] < first["skill_profiles"] < first["teams"] < first["queues"]
    assert first["assets"] < first["flows"] < first["entry_points"]
    by_kind = {s.kind: s for s in steps}
    assert by_kind["flows"].how == "api"
    assert "flows:import" in by_kind["flows"].api
    assert "wxcc-create-flow" in by_kind["flows"].mcp
    assert "publish" in (by_kind["flows"].after or "")
    assert by_kind["entry_points"].mcp == "wxcc-admin-config entry-point"
    assert by_kind["queues"].how == "api"
    assert by_kind["queues"].api == "POST /organization/{orgid}/v2/contact-service-queue"
    assert by_kind["queues"].mcp == ""
    assert by_kind["queues"].read == "wxcc-view-config contact-service-queue"
    assert {s.action for s in steps if s.kind != "users"} == {"create"}
    assert {s.action for s in steps if s.kind == "users"} == {"assign"}
    assert [s.name for s in steps if s.kind == "users"] == ["user 1", "user 2"]  # no address


def test_the_command_checks_plans_and_prints_the_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert wxcc_tenant.main(["check", str(HOME / "example.json")]) == 0
    assert "no findings" in capsys.readouterr().out
    assert wxcc_tenant.main(["plan", str(HOME / "example.json")]) == 0
    out = capsys.readouterr().out
    assert "wxcc-admin-config entry-point" in out
    assert "LAB_openplanner_workitem" in out
    assert "{prefix}" not in out
    assert "voorbeeld.nl" not in out.replace("afspraken@voorbeeld.nl", "")
    assert wxcc_tenant.main(["plan", str(HOME / "example.json"), "--teardown"]) == 0
    out = capsys.readouterr().out
    assert "delete queues LAB_openplanner_balie | api: DELETE" in out
    assert "detach users user 1" in out
    assert "kept desktop_layouts Global Layout" in out
    assert "agent1" not in out
    assert wxcc_tenant.main(["schema"]) == 0
    assert capsys.readouterr().out == wxcc_tenant.schema_text()

    broken = lab()
    broken["queues"][0]["teams"] = ["LAB_other"]
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(broken))
    assert wxcc_tenant.main(["check", str(path)]) == 1
    assert "reference" in capsys.readouterr().out
    assert wxcc_tenant.main(["plan", str(path)]) == 1  # no plan for a description with errors

    path.write_text('{"version": 1, "name": "lab", "region": "eu1", "queue": []}')
    assert wxcc_tenant.main(["check", str(path)]) == 2
    assert "queue" in capsys.readouterr().out

    path.write_text('{"version": 1, "name": "{tenant}", "region": "eu1"}')
    assert wxcc_tenant.main(["check", str(path)]) == 2
    assert "{tenant}" in capsys.readouterr().out
    path.write_text("{")
    assert wxcc_tenant.main(["plan", str(path)]) == 2


def test_an_address_changed_on_the_service_only_names_the_asset_to_change() -> None:
    document = lab()
    document["services"][0]["business_address"] = "video@voorbeeld.nl"
    (finding,) = check(parse(document))
    assert finding.code == "service.asset"
    assert "give LAB_openplanner the same address" in finding.message


def test_a_description_that_is_not_there_is_said_plainly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert wxcc_tenant.main(["check", str(tmp_path / "nowhere.json")]) == 2
    assert "nowhere.json cannot be read" in capsys.readouterr().out
    assert wxcc_tenant.main(["plan", str(tmp_path)]) == 2  # a directory is no description


def test_a_site_needs_a_multimedia_profile_the_description_holds() -> None:
    document = lab()
    document["sites"][0]["multimedia_profile"] = "LAB_nowhere"
    assert [(f.code, f.path) for f in check(parse(document))] == [("reference", "sites[LAB]")]


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("skill_profiles", None, None),
        ("assets", "channel", "{prefix}-elders"),
        ("entry_points", "asset", "{prefix}_elders"),
    ],
)
def test_a_payload_that_names_an_undescribed_object_waits(
    kind: str, field: str | None, value: str | None
) -> None:
    document = lab()
    item = document[kind][0]
    if field is None:
        item["skills"][0]["skill"] = "{prefix}_elders"
    else:
        item[field] = value
    tenant = parse(document)
    context = payloads.Context(tenant, lambda kind, name: "id", {})

    with pytest.raises(payloads.Blocked, match="is not in the description"):
        payloads.payload(kind, getattr(tenant, kind)[0], context)


@pytest.mark.parametrize("content", [None, "not json", '{"kinds": ["skills"]}'])
def test_a_missing_or_broken_capabilities_file_is_a_syntax_error(
    tmp_path: Path, content: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "capabilities.json"
    if content is not None:
        path.write_text(content)

    argv = ["plan", str(HOME / "example.json"), "--capabilities", str(path)]

    assert wxcc_tenant.main(argv) == 2
    assert "syntax: capabilities.json" in capsys.readouterr().out
