"""The release scenarios on the test cluster (ADR 0147 step 1): Mailpit, the volume, the Job.

The files in ``deploy/kubernetes/transip-test/`` are applied by hand; these tests keep the
promises of ADR 0147 point 2 and docs/release-scenarios.md: Mailpit has no address outside the
cluster and talks only to the OpenPlanner pods and the scenario runs, every image is pinned by
digest and readable for Renovate, nothing runs as root or writes outside its volumes, and a run
ends by itself and fetches the suite at the commit the installation runs.
"""

import json
import re
from typing import Any

from tests.deploy.helm_render import ROOT, load_documents

EXAMPLE = ROOT / "deploy" / "kubernetes" / "transip-test"
MANIFESTS = EXAMPLE / "manifests"
TEMPLATE = MANIFESTS / "release-scenarios" / "job.yaml"
SCRIPT = EXAMPLE / "release-scenarios.sh"
PINNED = re.compile(r"^[\w./-]+:(?P<tag>v?[\w.-]+)@sha256:[0-9a-f]{64}$")
PLACEHOLDERS = {"__RUN_ID__", "__COMMIT__", "__VERSION__", "__BASE_URL__"}


def _documents() -> list[dict[str, Any]]:
    return load_documents(MANIFESTS / "mailpit.yaml") + load_documents(
        MANIFESTS / "release-scenarios.yaml"
    )


def _one(kind: str, name: str) -> dict[str, Any]:
    (found,) = [d for d in _documents() if d["kind"] == kind and d["metadata"]["name"] == name]
    return found


def _job() -> dict[str, Any]:
    (job,) = load_documents(TEMPLATE)
    return job


def _pod_specs() -> list[dict[str, Any]]:
    return [
        _one("Deployment", "mailpit")["spec"]["template"]["spec"],
        _job()["spec"]["template"]["spec"],
    ]


def test_mailpit_has_no_address_outside_the_cluster() -> None:
    assert _one("Service", "mailpit")["spec"]["type"] == "ClusterIP"
    kinds = {d["kind"] for d in _documents() + [_job()]}
    assert not kinds & {"Ingress", "IngressRoute", "Route"}


def test_mailpit_keeps_a_bounded_mailbox() -> None:
    (container,) = _one("Deployment", "mailpit")["spec"]["template"]["spec"]["containers"]
    env = {e["name"]: e["value"] for e in container["env"]}
    assert 0 < int(env["MP_MAX_MESSAGES"]) <= 1000
    assert env["MP_DISABLE_VERSION_CHECK"] == "true"


def test_only_the_app_sends_mail_and_only_a_run_reads_it() -> None:
    policy = _one("NetworkPolicy", "mailpit")["spec"]
    assert set(policy["policyTypes"]) == {"Ingress", "Egress"}
    assert policy["egress"] == []
    rules = {
        rule["ports"][0]["port"]: [p["podSelector"]["matchLabels"] for p in rule["from"]]
        for rule in policy["ingress"]
    }
    assert rules == {
        1025: [{"app.kubernetes.io/name": "openplanner"}],
        8025: [{"app.kubernetes.io/name": "release-scenarios"}],
    }
    labels = _job()["spec"]["template"]["metadata"]["labels"]
    assert labels["app.kubernetes.io/name"] == "release-scenarios"


def test_every_image_is_pinned_by_digest_with_its_version_beside_it() -> None:
    files = [MANIFESTS / "mailpit.yaml", TEMPLATE]
    for path in files:
        for line in path.read_text().splitlines():
            if line.strip().startswith("image:"):
                image, _, comment = line.split("image:", 1)[1].partition("#")
                match = PINNED.match(image.strip())
                assert match, line
                assert comment.strip() == match["tag"], line


def test_renovate_reads_the_manifests() -> None:
    patterns = json.loads((ROOT / "renovate.json").read_text())["kubernetes"]["managerFilePatterns"]
    for path in (MANIFESTS / "mailpit.yaml", TEMPLATE):
        relative = str(path.relative_to(ROOT))
        assert any(re.search(p.strip("/"), relative) for p in patterns), relative


def test_the_job_image_is_the_suites_playwright() -> None:
    package = json.loads((ROOT / "e2e" / "package.json").read_text())
    (container,) = _job()["spec"]["template"]["spec"]["containers"]
    tag = PINNED.match(container["image"])
    assert tag
    assert tag["tag"] == f"v{package['devDependencies']['@playwright/test']}-noble"


def test_the_mailpit_version_is_the_development_ones() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    (container,) = _one("Deployment", "mailpit")["spec"]["template"]["spec"]["containers"]
    assert container["image"].split("@")[0] in compose


def test_nothing_runs_as_root_or_writes_outside_its_volumes() -> None:
    for spec in _pod_specs():
        assert spec["automountServiceAccountToken"] is False
        assert spec["securityContext"]["runAsNonRoot"] is True
        assert spec["securityContext"]["runAsUser"] > 0
        assert spec["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
        for container in spec["containers"]:
            context = container["securityContext"]
            assert context["readOnlyRootFilesystem"] is True
            assert context["allowPrivilegeEscalation"] is False
            assert context["capabilities"] == {"drop": ["ALL"]}
            assert container["resources"]["limits"]["memory"]


def test_a_run_ends_by_itself_and_is_cleaned_up() -> None:
    spec = _job()["spec"]
    assert spec["backoffLimit"] == 0
    assert 0 < spec["activeDeadlineSeconds"] <= 3600
    assert spec["ttlSecondsAfterFinished"] > 0
    assert spec["template"]["spec"]["restartPolicy"] == "Never"


def test_a_run_fetches_the_suite_at_the_installations_commit_and_holds_no_secret() -> None:
    (container,) = _job()["spec"]["template"]["spec"]["containers"]
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert env["RELEASE_COMMIT"] == "__COMMIT__"
    assert env["RELEASE_MAIL_URL"] == "http://mailpit.openplanner.svc:8025"
    assert container["envFrom"] == [{"secretRef": {"name": "release-scenarios"}}]
    assert not {k for k in env if re.search(r"PASSWORD|TOTP|TOKEN", k)}
    script = container["args"][0]
    assert (
        'git fetch -q --depth 1 https://github.com/3Corners-Labs/OpenPlanner "$RELEASE_COMMIT"'
        in script
    )
    assert "exit $status" in script
    # The placeholders are filled in by the script, never inside the shell code of the run.
    assert not any(p in script for p in PLACEHOLDERS)
    text = TEMPLATE.read_text()
    assert PLACEHOLDERS <= set(re.findall(r"__[A-Z_]+__", text)) | {"__VALUES__"}


def test_the_script_checks_what_it_fills_in() -> None:
    script = SCRIPT.read_text()
    assert SCRIPT.stat().st_mode & 0o111
    for placeholder in PLACEHOLDERS:
        assert f"s|{placeholder}|" in script
    assert "^[0-9a-f]{40}$" in script
    assert "python -m app.cli version" in script
    for command in ("run)", "report)", "logs)"):
        assert command in script
