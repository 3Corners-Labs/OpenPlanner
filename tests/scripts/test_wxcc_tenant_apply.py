"""``scripts/wxcc_tenant_apply.py``: a described tenant built and taken down through the API."""

import json
import re
from pathlib import Path

import pytest

from scripts import wxcc_tenant_apply
from tests.fakes.wxcc_config_api import ORG, FakeTenant

LAB = str(Path(__file__).resolve().parents[2] / "docs" / "wxcc-tenant" / "lab.json")
SECRET = "s" * 40
ENV = {
    "WXCC_TENANT_TOKEN": "test-token",
    "WXCC_TENANT_WEBHOOK_URL": "https://planner.voorbeeld.nl/webhooks/contact-center/x/demo",
    "WXCC_TENANT_WEBHOOK_SECRET": SECRET,
}
EXECUTE = ("--execute", "--org", ORG)
LINE = re.compile(r"^\d\d (\S+) (.+?): ([a-z ]+?)(?: \| .*)?$", re.MULTILINE)
FLOW = "LAB_openplanner_balie"


class Run:
    """Runs the executor against a fake tenant and keeps what it printed."""

    def __init__(self, tenant: FakeTenant, capsys: pytest.CaptureFixture[str]) -> None:
        self.tenant = tenant
        self.capsys = capsys
        self.out = ""
        self.env = dict(ENV)

    def __call__(self, *argv: str) -> int:
        code = wxcc_tenant_apply.main(list(argv), transport=self.tenant.transport(), env=self.env)
        self.out = self.capsys.readouterr().out
        return code

    def outcomes(self) -> dict[tuple[str, str], str]:
        return {(kind, name): outcome for kind, name, outcome in LINE.findall(self.out)}

    def of(self, kind: str) -> set[str]:
        return {outcome for (k, _), outcome in self.outcomes().items() if k == kind}


@pytest.fixture
def tenant() -> FakeTenant:
    """A tenant that holds what the description only uses, and things that are not its own."""
    fake = FakeTenant()
    fake.add("site", name="LAB")
    fake.add("desktop-layout", name="Global Layout")
    other = fake.add("team", name="LABEL_other")
    fake.add("contact-service-queue", name="Shared_queue", channelType="TELEPHONY")
    fake.add("user", email="Agent1@voorbeeld.nl", teamIds=[other["id"]])
    fake.add("user", email="agent2@voorbeeld.nl", teamIds=[])
    return fake


@pytest.fixture
def run(tenant: FakeTenant, capsys: pytest.CaptureFixture[str]) -> Run:
    return Run(tenant, capsys)


def flow_document(tenant: FakeTenant) -> dict[str, object]:
    """A flow as someone authored it in the tenant: it names a queue of the environment by id."""
    queue = tenant.named("contact-service-queue", "LAB_openplanner_balie")
    return {
        "name": FLOW,
        "nodes": [{"name": "Queue", "properties": {"destination": queue["id"]}}],
        "variables": [{"name": "openplannerGroup"}],
    }


def test_a_build_sends_nothing_until_it_is_told_to(run: Run, tenant: FakeTenant) -> None:
    assert run("build", LAB) == 0
    assert tenant.writes == []
    assert f"organisation {ORG}" in run.out
    assert "dry run" in run.out
    outcomes = run.outcomes()
    assert outcomes[("skills", "LAB_intake")] == "would create"
    assert outcomes[("desktop_layouts", "Global Layout")] == "exists"
    assert outcomes[("users", "user 1")] == "would assign"
    assert outcomes[("flows", FLOW)] == "by hand"
    assert outcomes[("entry_points", "LAB_openplanner_workitem")] == "blocked"
    assert '"skillType": "Boolean"' in run.out


def test_a_build_makes_every_object_in_order(run: Run, tenant: FakeTenant) -> None:
    assert run("build", LAB, *EXECUTE) == 1  # the entry points wait for their flows
    assert [path.rsplit("/", 1)[-1] for method, path, _ in tenant.writes if method == "POST"] == [
        *["skill"] * 2,
        *["skill-profile"] * 2,
        "multimedia-profile",
        "team",
        *["contact-service-queue"] * 3,
        *["channel"] * 2,
        *["asset"] * 2,
    ]
    assert run.of("skills") == {"created"}
    assert run.of("entry_points") == {"blocked"}
    intake = tenant.named("skill", "LAB_intake")
    assert tenant.named("skill-profile", "LAB_balie_intake")["activeSkills"] == [
        {"skillId": intake["id"], "booleanValue": True}
    ]
    team = tenant.named("team", "LAB_balie")
    assert team["siteId"] == tenant.named("site", "LAB")["id"]
    assert team["desktopLayoutId"] == tenant.named("desktop-layout", "Global Layout")["id"]
    assert (
        team["multiMediaProfileId"] == tenant.named("multimedia-profile", "LAB_openplanner")["id"]
    )
    queue = tenant.named("contact-service-queue", "LAB_openplanner_balie")
    assert (queue["channelType"], queue["routingType"]) == ("WORK_ITEM", "SKILLS_BASED")
    assert queue["callDistributionGroups"][0]["agentGroups"] == [{"teamId": team["id"]}]
    inloop = tenant.named("contact-service-queue", "LAB_openplanner_inloop")
    assert (inloop["channelType"], inloop["routingType"]) == (
        "CUSTOM_MESSAGING",
        "LONGEST_AVAILABLE_AGENT",
    )
    chat = tenant.named("channel", "LAB-openplanner-chat")
    assert chat["channelType"] == "CUSTOM_MESSAGING"
    assert chat["messagingPolicy"]["allowFileAttachments"] is False


def test_the_assets_carry_openplanners_schema_and_webhook(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    form = tenant.named("asset", "LAB_openplanner")
    assert form["channelId"] == tenant.named("channel", "LAB-openplanner-video")["id"]
    assert form["businessAddress"] == "afspraken@voorbeeld.nl"
    assert [f["fieldKey"] for f in form["dataSchema"]] == [
        "bookingReference",
        "firstName",
        "startTime",
        "groupName",
        "meetingLink",
        "kind",
    ]
    assert [f["fieldKey"] for f in form["dataSchema"] if f["isRequired"]] == ["bookingReference"]
    assert all(f["isViewable"] for f in form["dataSchema"])
    assert "webhookConfig" not in form
    chat = tenant.named("asset", "LAB_openplanner_chat")
    assert chat["webhookConfig"] == {
        "webhookUrl": ENV["WXCC_TENANT_WEBHOOK_URL"],
        "webhookSecret": SECRET,
    }
    assert SECRET not in run.out
    assert run("build", LAB) == 0
    assert SECRET not in run.out


def test_a_messaging_asset_waits_for_the_webhook_of_the_environment(
    run: Run, tenant: FakeTenant
) -> None:
    del run.env["WXCC_TENANT_WEBHOOK_SECRET"]
    assert run("build", LAB, *EXECUTE) == 1
    assert run.outcomes()[("assets", "LAB_openplanner_chat")] == "blocked"
    assert "WXCC_TENANT_WEBHOOK_SECRET" in run.out
    assert tenant.names("asset") == ["LAB_openplanner"]


def test_a_user_keeps_their_other_teams_and_is_never_named(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    other = tenant.named("team", "LABEL_other")["id"]
    ours = tenant.named("team", "LAB_balie")["id"]
    first, second = tenant.objects["user"]
    assert first["teamIds"] == [other, ours]
    assert first["skillProfileId"] == tenant.named("skill-profile", "LAB_balie_intake")["id"]
    assert second["teamIds"] == [ours]
    assert run.of("users") == {"assigned"}
    assert "voorbeeld.nl" not in run.out.replace(ENV["WXCC_TENANT_WEBHOOK_URL"], "")
    assert "agent1" not in run.out.lower()


def test_a_user_the_tenant_does_not_know_blocks_only_that_step(
    run: Run, tenant: FakeTenant
) -> None:
    del tenant.objects["user"][1]
    run("build", LAB, *EXECUTE)
    assert run.outcomes()[("users", "user 1")] == "assigned"
    assert run.outcomes()[("users", "user 2")] == "blocked"
    assert run.of("queues") == {"created"}


def test_a_second_build_changes_nothing(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    tenant.writes.clear()
    assert run("build", LAB, *EXECUTE) == 1
    assert tenant.writes == []
    assert run.of("queues") == run.of("skills") == run.of("users") == {"exists"}


def test_an_entry_point_follows_once_its_flow_exists(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    tenant.flows["f1"] = flow_document(tenant)
    tenant.flows["f2"] = {"name": "LAB_openplanner_inloop"}
    assert run("build", LAB, *EXECUTE) == 0
    entry = tenant.named("entry-point", "LAB_openplanner_workitem")
    assert entry["flowId"] == "f1"
    assert entry["channelType"] == "WORK_ITEM"
    assert entry["channelAssetId"] == tenant.named("asset", "LAB_openplanner")["id"]
    assert entry["channelId"] == tenant.named("channel", "LAB-openplanner-video")["id"]
    assert run.of("flows") == {"exists"}


def test_a_refused_write_stops_the_run(run: Run, tenant: FakeTenant) -> None:
    tenant.refuse.add(("POST", "team"))
    assert run("build", LAB, *EXECUTE) == 1
    assert run.outcomes()[("teams", "LAB_balie")] == "failed"
    assert "400" in run.out
    assert "queues" not in {kind for kind, _ in run.outcomes()}
    assert tenant.names("contact-service-queue") == ["Shared_queue"]


def test_a_refusal_that_repeats_the_request_does_not_show_the_webhook(
    run: Run, tenant: FakeTenant
) -> None:
    tenant.refuse.add(("POST", "asset"))
    assert run("build", LAB, *EXECUTE, "--kinds", "channels,assets") == 1
    assert run.of("assets") == {"failed"}
    assert "afspraken@voorbeeld.nl" in run.out  # the answer is shown, to find the fault
    tenant.refuse.clear()
    tenant.objects["asset"] = [tenant.add("asset", name="LAB_openplanner")]
    tenant.refuse.add(("POST", "asset"))
    run("build", LAB, *EXECUTE, "--kinds", "channels,assets")
    assert run.outcomes()[("assets", "LAB_openplanner_chat")] == "failed"
    assert SECRET not in run.out
    assert ENV["WXCC_TENANT_WEBHOOK_URL"] not in run.out


def test_a_listing_is_read_to_its_last_page(run: Run, tenant: FakeTenant) -> None:
    tenant.page_size = 1
    for name in ("LAB_intake", "LAB_advies", "LAB_left_over"):
        tenant.add("skill", name=name)
        tenant.add("channel", name=name.replace("_", "-"))
    assert run("snapshot", LAB) == 0
    assert "skills LAB_advies: exists" in run.out
    assert "skills LAB_left_over: extra" in run.out
    assert "channels LAB-left-over: extra" in run.out
    assert "users user 2: exists" in run.out


def test_changing_a_tenant_needs_the_organisation_and_the_token(
    run: Run, tenant: FakeTenant
) -> None:
    assert run("build", LAB, "--execute") == 2
    assert "--org" in run.out
    assert run("build", LAB, "--execute", "--org", "another-organisation") == 2
    assert "another-organisation" in run.out
    del run.env["WXCC_TENANT_TOKEN"]
    assert run("build", LAB) == 2
    assert "WXCC_TENANT_TOKEN" in run.out
    assert tenant.writes == []


def test_only_the_kinds_that_are_asked_for_are_sent(run: Run, tenant: FakeTenant) -> None:
    assert run("build", LAB, *EXECUTE, "--kinds", "skills,skill_profiles") == 0
    assert {kind for kind, _ in run.outcomes()} == {"skills", "skill_profiles"}
    assert tenant.names("team") == ["LABEL_other"]
    assert run("build", LAB, "--kinds", "nothing") == 2


def test_a_snapshot_reads_and_says_what_is_there(run: Run, tenant: FakeTenant) -> None:
    tenant.add("skill", name="LAB_intake")
    tenant.add("skill", name="LAB_left_over")
    assert run("snapshot", LAB) == 0
    assert tenant.writes == []
    assert "skills LAB_intake: exists" in run.out
    assert "skills LAB_advies: missing" in run.out
    assert "skills LAB_left_over: extra" in run.out
    assert "users user 1: exists" in run.out
    assert "LABEL_other" not in run.out
    assert "agent1" not in run.out.lower()


def test_a_teardown_sends_nothing_until_it_is_told_to(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    tenant.writes.clear()
    assert run("teardown", LAB) == 0
    assert tenant.writes == []
    outcomes = run.outcomes()
    assert outcomes[("queues", "LAB_openplanner_balie")] == "would delete"
    assert outcomes[("users", "user 1")] == "would detach"
    assert outcomes[("entry_points", "LAB_openplanner_chat")] == "gone"
    assert "kept desktop_layouts Global Layout" in run.out


def test_a_teardown_removes_only_what_the_prefix_marks(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    other = tenant.named("team", "LABEL_other")["id"]
    tenant.writes.clear()
    assert run("teardown", LAB, *EXECUTE, "--prefix", "LAB") == 0
    deleted = [path.split("/")[-2] for method, path, _ in tenant.writes if method == "DELETE"]
    assert deleted == [
        *["asset"] * 2,
        *["channel"] * 2,
        *["contact-service-queue"] * 3,
        "team",
        "multimedia-profile",
        *["skill-profile"] * 2,
        *["skill"] * 2,
    ]
    assert tenant.names("team") == ["LABEL_other"]
    assert tenant.names("contact-service-queue") == ["Shared_queue"]
    assert tenant.names("desktop-layout") == ["Global Layout"]
    assert tenant.names("site") == ["LAB"]
    first, second = tenant.objects["user"]
    assert (first["teamIds"], first["skillProfileId"]) == ([other], None)
    assert second["teamIds"] == []
    assert len(tenant.objects["user"]) == 2
    assert run.of("users") == {"detached"}
    assert run("teardown", LAB, *EXECUTE, "--prefix", "LAB") == 0
    assert run.of("queues") == {"gone"}


def test_a_teardown_needs_the_prefix_typed_out(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    tenant.writes.clear()
    assert run("teardown", LAB, *EXECUTE) == 2
    assert run("teardown", LAB, *EXECUTE, "--prefix", "LA") == 2
    assert "LAB" in run.out
    assert tenant.writes == []


def test_a_flow_is_saved_before_it_is_deleted_and_comes_back(
    run: Run, tenant: FakeTenant, tmp_path: Path
) -> None:
    run("build", LAB, *EXECUTE)
    tenant.flows["f1"] = flow_document(tenant)
    old_queue = tenant.named("contact-service-queue", "LAB_openplanner_balie")["id"]
    assert run("teardown", LAB, *EXECUTE, "--prefix", "LAB") == 2  # a flow is not thrown away
    assert "--flows" in run.out
    assert "f1" in tenant.flows
    flows = str(tmp_path / "flows")
    assert run("teardown", LAB, *EXECUTE, "--prefix", "LAB", "--flows", flows) == 0
    assert tenant.flows == {}
    saved = json.loads((tmp_path / "flows" / f"{FLOW}.json").read_text())
    assert saved["flow"]["name"] == FLOW
    assert saved["ids"][old_queue] == ["queues", "LAB_openplanner_balie"]

    assert run("build", LAB, "--flows", flows) == 0
    assert run.outcomes()[("flows", FLOW)] == "would create"
    assert run.outcomes()[("entry_points", "LAB_openplanner_workitem")] == "would create"
    run("build", LAB, *EXECUTE, "--flows", flows)
    (new_id, document), *_ = tenant.flows.items()
    new_queue = tenant.named("contact-service-queue", "LAB_openplanner_balie")["id"]
    assert new_queue != old_queue
    assert document["nodes"][0]["properties"]["destination"] == new_queue
    assert tenant.published == [new_id]
    assert tenant.named("entry-point", "LAB_openplanner_workitem")["flowId"] == new_id
    assert run.outcomes()[("flows", FLOW)] == "created"


def test_a_flow_can_be_discarded_on_purpose(run: Run, tenant: FakeTenant) -> None:
    run("build", LAB, *EXECUTE)
    tenant.flows["f1"] = flow_document(tenant)
    assert run("teardown", LAB, *EXECUTE, "--prefix", "LAB", "--discard-flows") == 0
    assert tenant.flows == {}


def test_flows_are_saved_on_their_own(run: Run, tenant: FakeTenant, tmp_path: Path) -> None:
    run("build", LAB, *EXECUTE)
    tenant.flows["f1"] = flow_document(tenant)
    tenant.writes.clear()
    assert run("save-flows", LAB, "--flows", str(tmp_path)) == 0
    assert tenant.writes == []
    assert (tmp_path / f"{FLOW}.json").exists()
    assert f"flows {FLOW}: saved" in run.out
    assert "flows LAB_openplanner_inloop: missing" in run.out


def test_a_description_with_errors_is_not_applied(
    run: Run, tenant: FakeTenant, tmp_path: Path
) -> None:
    document = json.loads(Path(LAB).read_text())
    document["queues"][0]["teams"] = ["nowhere"]
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(document))
    assert run("build", str(broken), *EXECUTE) == 1
    assert "reference" in run.out
    assert tenant.writes == []
    (tmp_path / "bad.json").write_text("{")
    assert run("build", str(tmp_path / "bad.json")) == 2
