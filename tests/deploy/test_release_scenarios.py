"""The release scenarios on the test cluster (ADR 0147 step 1): Mailpit, the volume, the Job.

The files in ``deploy/kubernetes/transip-test/`` are applied by hand; these tests keep the
promises of ADR 0147 point 2 and docs/release-scenarios.md: Mailpit has no address outside the
cluster and talks only to the OpenPlanner pods and the scenario runs, every image is pinned by
digest and readable for Renovate, nothing runs as root or writes outside its volumes, and a run
ends by itself and fetches the suite at the commit the installation runs.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.deploy.helm_render import ROOT, load_documents
from tests.support.skill_scripts import BASH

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


IMAGE_LINE = re.compile(r"^\s*image:\s*(?P<ref>\S+)\s+#\s*(?P<comment>\S+)\s*$")


def _pin_problem(line: str) -> str | None:
    """Return what is wrong with an ``image:`` line, or None for ``<name>:<tag>@sha256:… # <tag>``.

    The digest must be in the reference itself (a digest in the comment pins nothing), and the
    comment names the tag exactly as the reference does, ``v`` and all: Renovate reads both.
    """
    parts = IMAGE_LINE.match(line)
    if not parts:
        return "not `image: <reference> # <tag>`"
    pinned = PINNED.match(parts["ref"])
    if not pinned:
        return "the reference has no tag and digest"
    if parts["comment"] != pinned["tag"]:
        return f"the comment is not the tag {pinned['tag']}"
    return None


def test_every_image_is_pinned_by_digest_with_its_version_beside_it() -> None:
    for path in (MANIFESTS / "mailpit.yaml", TEMPLATE):
        images = [
            line for line in path.read_text().splitlines() if line.strip().startswith("image:")
        ]
        assert images, path
        for line in images:
            assert _pin_problem(line) is None, line


DIGEST = "sha256:" + "0" * 64


@pytest.mark.parametrize(
    "line",
    [
        f"image: axllent/mailpit:v1.32.0 # v1.32.0 @{DIGEST}",
        f"image: axllent/mailpit:v1.32.0 # {DIGEST}",
        f"image: axllent/mailpit:v1.32.0@{DIGEST} # 1.32.0",
        f"image: axllent/mailpit:v1.32.0@{DIGEST}",
        f"image: axllent/mailpit@{DIGEST} # v1.32.0",
    ],
)
def test_the_pin_check_refuses_a_loose_image(line: str) -> None:
    assert _pin_problem(line) is not None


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
    # The template holds exactly these, beside the header's mention of "__VALUES__".
    assert set(re.findall(r"__[A-Z_]+__", TEMPLATE.read_text())) - {"__VALUES__"} == PLACEHOLDERS


def test_the_script_checks_what_it_fills_in() -> None:
    script = SCRIPT.read_text()
    assert SCRIPT.stat().st_mode & 0o111
    for placeholder in PLACEHOLDERS:
        assert f"s|{placeholder}|" in script
    assert "^[0-9a-f]{40}$" in script
    assert "python -m app.cli version" in script
    for command in ("run)", "report)", "logs)"):
        assert command in script


FAKE_KUBECTL = r"""#!/usr/bin/env bash
# A stand-in for kubectl: logs every call and answers as a cluster would. $FAKE_STATE holds the
# lock ConfigMap (a file) and $FAKE_STATE/job-answers the answers to reading the Job, one per call:
# passed, failed, transient (a dropped connection) or gone (NotFound, also once they run out).
echo "$*" >> "$KUBECTL_LOG"
args=" $* "
case "$args" in
  *" get secret release-scenarios "*) exit 0 ;;
  *" create configmap release-scenarios-lock "*)
    if [ -e "$FAKE_STATE/lock" ]; then
      echo 'Error from server (AlreadyExists): configmaps "release-scenarios-lock"' >&2
      exit 1
    fi
    touch "$FAKE_STATE/lock" ;;
  *" delete configmap release-scenarios-lock "*) rm -f "$FAKE_STATE/lock" ;;
  *"status.active"*) printf '%s' "${ACTIVE:-}" ;;
  *" exec "*"app.cli version"*)
    printf 'version 0.7.0-rc.1\ncommit %s\n' "$(printf 'a%.0s' {1..40})" ;;
  *" exec "*"printenv PUBLIC_BASE_URL"*) echo https://planner.example.nl ;;
  *" create -f - "*) cat > /dev/null; echo job.batch/release-scenarios-test ;;
  *" get job.batch/"*)
    answer="$(head -n 1 "$FAKE_STATE/job-answers" 2>/dev/null)"
    sed -i.old 1d "$FAKE_STATE/job-answers" 2>/dev/null || true
    case "$answer" in
      passed) printf '1/' ;;
      failed) printf '/1' ;;
      transient) echo 'Unable to connect to the server: TLS handshake timeout' >&2; exit 1 ;;
      *) echo 'Error from server (NotFound): jobs.batch "release-scenarios-test"' >&2; exit 1 ;;
    esac ;;
  *" cp "*) mkdir -p "${@: -1}" ;;
  *) exit 0 ;;
esac
"""
# The script's pauses between polls, skipped.
FAKE_SLEEP = "#!/usr/bin/env bash\nexit 0\n"


def _script(
    tmp_path: Path, command: str, *answers: str, **env: str
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run release-scenarios.sh ``command`` against the fake kubectl; the result and its calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    kubectl = bin_dir / "kubectl"
    kubectl.write_text(FAKE_KUBECTL)
    kubectl.chmod(0o755)
    sleep = bin_dir / "sleep"
    sleep.write_text(FAKE_SLEEP)
    sleep.chmod(0o755)
    state = tmp_path / "cluster"
    state.mkdir(exist_ok=True)
    (state / "job-answers").write_text("".join(f"{answer}\n" for answer in answers))
    log = tmp_path / "kubectl.log"
    log.touch()
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [BASH, str(SCRIPT), command],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "KUBECTL_LOG": str(log),
            "FAKE_STATE": str(state),
            "TMPDIR": str(tmp_path),
            **env,
        },
    )
    return done, log.read_text()


def test_a_second_run_is_refused_while_one_is_active(tmp_path: Path) -> None:
    done, calls = _script(tmp_path, "run", ACTIVE="release-scenarios-20261220-120000")
    assert done.returncode == 2
    assert "a run is still going" in done.stderr
    assert " create -f " not in calls
    assert not (tmp_path / "cluster" / "lock").exists()


def test_a_second_run_is_refused_while_another_holds_the_lock(tmp_path: Path) -> None:
    (tmp_path / "cluster").mkdir()
    (tmp_path / "cluster" / "lock").touch()
    done, calls = _script(tmp_path, "run")
    assert done.returncode == 2
    assert "another run holds the lock" in done.stderr
    assert " create -f " not in calls
    # Not its lock: the refused invocation leaves it alone.
    assert "delete configmap" not in calls
    assert (tmp_path / "cluster" / "lock").exists()


def test_a_run_takes_the_lock_and_gives_it_back(tmp_path: Path) -> None:
    done, calls = _script(tmp_path, "run", "passed")
    assert done.returncode == 0, done.stderr
    assert "passed: job.batch/release-scenarios-test" in done.stdout
    assert calls.index("create configmap release-scenarios-lock") < calls.index("create -f -")
    assert "delete configmap release-scenarios-lock" in calls
    assert not (tmp_path / "cluster" / "lock").exists()


def test_a_run_reads_through_a_dropped_connection(tmp_path: Path) -> None:
    done, _ = _script(tmp_path, "run", "transient", "transient", "failed")
    assert done.returncode == 1
    assert done.stderr.count("trying again") == 2
    assert "failed: job.batch/release-scenarios-test" in done.stderr
    assert "is gone" not in done.stderr
    assert not list(tmp_path.glob("release-scenarios.*")), "the error file is left behind"


def test_a_run_whose_job_is_gone_ends(tmp_path: Path) -> None:
    done, calls = _script(tmp_path, "run")
    assert done.returncode == 2
    assert "is gone" in done.stderr
    assert "create -f - -o name" in calls


def test_the_report_pod_is_deleted_afterwards(tmp_path: Path) -> None:
    done, calls = _script(tmp_path, "report")
    assert done.returncode == 0, done.stderr
    (started,) = re.findall(r"run (release-scenarios-report-\d{14}) ", calls)
    assert f"delete pod {started} --wait=false" in calls
