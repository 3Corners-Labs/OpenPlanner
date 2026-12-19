"""The cluster updater of ADR 0114 point 12 (``deploy/helm/openplanner/files/updater.py``).

The same promises as the host updater's (tests/scripts/test_updater.py), on a fake cluster: only
a verified digest runs, a backup comes before the switch, an unhealthy version is rolled back to
the backup, and nothing that comes from the cluster or the container is ever executed.
"""

import base64
import json
import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.fakes.cluster_updater import (
    DEPLOYMENT,
    NAMESPACE,
    REPOSITORY,
    RUNNING,
    FakeKube,
    FakeRegistry,
    digest_of,
    job_commands,
    job_images,
    load_updater,
    reference_of,
    updater_for,
)

IDENTITY = r"^https://github\.com/acme/openplanner/\.github/workflows/main\.yml@refs/tags/v[0-9]+$"


updater = load_updater()


@pytest.fixture
def kube() -> FakeKube:
    return FakeKube()


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
def run(kube: FakeKube, registry: FakeRegistry) -> Iterator[Any]:
    """Run the updater once on the fake cluster; return its exit code."""
    with updater_for(updater, kube, registry, identity=IDENTITY, health_timeout=60) as found:
        yield found.once


def test_no_request_changes_nothing(kube: FakeKube, run: Any) -> None:
    assert run() == 0
    assert kube.app_calls() == [["backup-db", "--prune"], ["update-claim"]]
    assert kube.patches() == []


def test_an_update_runs_the_verified_digest_after_a_backup(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    assert run() == 0
    target = reference_of("1.4.0")
    assert kube.image == target
    verify = next(argv for argv, _ in kube.calls if argv[0] == "cosign")
    assert verify[:3] == ["cosign", "verify", target]
    assert verify[verify.index("--certificate-identity-regexp") + 1] == IDENTITY
    assert kube.reports() == [["7", "succeeded"]]
    calls = kube.app_calls()
    backup = calls.index(["backup-db", "request-7"])
    on = calls.index(["maintenance", "on", "--reason", "update", "--by", "host-updater"])
    assert on < backup
    assert calls[-1] == ["maintenance", "off", "--reason", "update", "--by", "host-updater"]
    switched = next(i for i, (argv, image) in enumerate(kube.calls) if image == target)
    assert kube.calls.index((["kubectl", "-n", NAMESPACE, "exec", f"deploy/{DEPLOYMENT}", "-c",
                              "web", "--", "python", "-m", "app.cli", "backup-db", "request-7"],
                             RUNNING)) < switched  # fmt: skip


def test_the_switch_names_the_digest_never_a_tag(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    run()
    images = [
        c["image"]
        for body in kube.patches()
        for c in body.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    ]
    assert images == [reference_of("1.4.0")] * 2


def test_the_state_for_a_restore_and_the_running_version_are_kept(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    run()
    assert kube.annotations == {
        "openplanner.nl/previous-image": RUNNING,
        "openplanner.nl/previous-revision": "0122_tasks",
        "openplanner.nl/previous-version": "1.3.0",
        "openplanner.nl/newer-image": reference_of("1.4.0"),
        "openplanner.nl/running-image": reference_of("1.4.0"),
        "openplanner.nl/running-version": "1.4.0",
    }


def test_the_steps_are_reported_before_they_are_taken(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    run()
    assert kube.steps() == ["pulling", "verifying", "backing_up", "starting"]


def test_an_unsigned_image_changes_nothing(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unsigned.add(reference_of("1.4.0"))
    run()
    assert kube.reports() == [["7", "failed", "signature_invalid"]]
    assert kube.image == RUNNING
    assert kube.patches() == []
    assert not any(c[0] in ("maintenance", "backup-db") and c[1:] != ["--prune"]
                   for c in kube.app_calls())  # fmt: skip


def test_a_version_that_does_not_exist_is_image_not_found(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.5.0 1.3.0\n"
    run()
    assert kube.reports() == [["7", "failed", "image_not_found"]]
    assert not any(argv[0] == "cosign" for argv, _ in kube.calls)
    assert kube.patches() == []


def test_a_release_candidate_is_a_valid_target(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0-rc.2 1.3.0\n"
    run()
    assert kube.image == reference_of("1.4.0-rc.2")
    assert kube.annotations["openplanner.nl/running-version"] == "1.4.0-rc.2"


def test_an_unhealthy_version_is_rolled_back_to_the_backup(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    run()
    assert kube.image == RUNNING
    assert kube.replicas == 1
    assert kube.reports() == [["7", "rolled_back", "health_check_failed"]]
    assert kube.steps()[-1] == "rolling_back"
    (job,) = kube.jobs
    assert job["metadata"]["name"] == f"{DEPLOYMENT}-update-7-restore"
    assert job_images(job) == {RUNNING}
    assert job_commands(job) == [
        ["python", "-m", "app.cli", "restore-db", "request-7"],
        ["python", "-m", "app.cli", "sessions", "end-all", "--reason", "restore"],
    ]
    assert kube.app_calls()[-1][:2] == ["maintenance", "off"]
    assert kube.annotations == {
        "openplanner.nl/running-image": RUNNING,
        "openplanner.nl/running-version": "1.3.0",
    }


def test_the_restore_job_runs_only_while_no_pod_holds_the_volume(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    run()
    created = next(i for i, (argv, _) in enumerate(kube.calls) if argv[3:5] == ["create", "-f"])
    scaled = [
        i for i, body in enumerate(kube.patches()) if body.get("spec", {}).get("replicas") == 0
    ]
    assert scaled, "the Deployment is scaled to 0 first"
    empty = [i for i, (argv, _) in enumerate(kube.calls) if argv[3:5] == ["get", "pods"]]
    assert empty
    assert empty[-1] < created


def test_the_restore_job_is_the_web_container_without_a_door(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    run()
    pod = kube.jobs[0]["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["automountServiceAccountToken"] is False
    for container in [*pod["initContainers"], *pod["containers"]]:
        assert {"ports", "readinessProbe"}.isdisjoint(container)
        assert container["volumeMounts"] == [{"name": "data", "mountPath": "/srv/data"}]
        assert container["securityContext"] == {"readOnlyRootFilesystem": True}
    labels = kube.jobs[0]["spec"]["template"]["metadata"]["labels"]
    assert labels["app.kubernetes.io/name"] != "openplanner", "the Service must not select it"


def test_a_restore_that_fails_too_leaves_maintenance_on(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    kube.fail.add("restore-job")
    run()
    assert kube.reports() == [["7", "failed", "restore_failed"]]
    assert ["maintenance", "off", "--reason", "update", "--by", "host-updater"] not in (
        kube.app_calls()
    )


def test_with_no_pod_left_the_outcome_is_recorded_by_a_job(kube: FakeKube, run: Any) -> None:
    # The Deployment stays at 0 after a failed restore: no container to exec into, so the
    # portal would see a stall two hours later instead of restore_failed.
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    kube.fail.add("restore-job")
    run()
    assert kube.replicas == 0
    report = kube.jobs[-1]
    assert report["metadata"]["name"] == f"{DEPLOYMENT}-update-7-report"
    assert job_commands(report) == [
        ["python", "-m", "app.cli", "update-report", "7", "failed", "restore_failed"]
    ]


def test_no_report_job_runs_while_a_pod_still_holds_the_volume(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    kube.lingering = True
    run()
    assert kube.replicas == 0
    assert kube.jobs == [], "one writer on the volume: the outcome waits for the stall timer"


def test_a_report_job_that_fails_too_leaves_the_stall_timer_to_end_the_request(
    kube: FakeKube, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(reference_of("1.4.0"))
    kube.fail |= {"restore-job", "report-job"}
    assert run() == 0
    assert [job["metadata"]["name"] for job in kube.jobs][-1].endswith("-report")


def test_a_fault_of_the_updater_itself_is_reported_and_fails_the_run(
    kube: FakeKube, run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise KeyError("a bug")

    monkeypatch.setattr(updater.Updater, "update", broken)
    kube.claim = "7 update 1.4.0 1.3.0\n"
    with pytest.raises(KeyError):
        run()
    assert kube.reports() == [["7", "failed", "updater_error"]]


def test_a_failed_backup_changes_nothing_and_ends_maintenance(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.fail.add("backup-db")
    run()
    assert kube.reports() == [["7", "failed", "backup_failed"]]
    assert kube.image == RUNNING
    assert kube.app_calls()[-1][:2] == ["maintenance", "off"]


def test_a_version_without_steps_or_maintenance_does_not_stop_the_update(
    kube: FakeKube, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.fail |= {"update-progress", "maintenance"}
    run()
    assert kube.image == reference_of("1.4.0")
    assert kube.reports() == [["7", "succeeded"]]


@pytest.mark.parametrize(
    "claim",
    [
        "7 update 1.4.0;id 1.3.0\n",
        "7 update $(id) 1.3.0\n",
        "7 update 1.4.0 1.3.0 extra\n",
        "x7 update 1.4.0 1.3.0\n",
        "7 reboot 1.4.0 1.3.0\n",
    ],
)
def test_a_claim_is_never_executed(kube: FakeKube, run: Any, claim: str) -> None:
    kube.claim = claim
    run()
    assert kube.patches() == []
    assert not any(argv[0] == "cosign" for argv, _ in kube.calls)
    assert all(r[0] == "7" and r[1:] == ["failed", "updater_error"] for r in kube.reports())


def test_a_revision_that_is_no_revision_is_never_used(kube: FakeKube, run: Any) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.revision = "0122;rm -rf / (head)"
    run()
    assert kube.reports() == [["7", "failed", "backup_failed"]]
    assert kube.patches() == []


def test_a_database_older_than_the_stop_is_refused_before_anything_changes(
    kube: FakeKube, registry: FakeRegistry, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    registry.stop = "1.2.0"
    kube.fail.add("upgrade-path-check")
    run()
    assert ["upgrade-path-check", "--image-version", "1.4.0", "--stop", "1.2.0"] in (
        kube.app_calls()
    )
    assert kube.reports() == [["7", "failed", "upgrade_path_required"]]
    assert kube.patches() == []


@pytest.mark.parametrize("stop", ["1.4.0", "1.5.0"])
def test_a_stop_at_or_above_the_target_is_never_asked_about(
    kube: FakeKube, registry: FakeRegistry, run: Any, stop: str
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    registry.stop = stop
    run()
    assert not any(c[0] == "upgrade-path-check" for c in kube.app_calls())
    assert kube.reports() == [["7", "succeeded"]]


def test_a_registry_whose_content_does_not_match_its_digest_is_refused(
    kube: FakeKube, registry: FakeRegistry, run: Any
) -> None:
    # The stop of ADR 0116 is read from the image's configuration: a registry or CDN that
    # serves other bytes than the digest names could hide it.
    kube.claim = "7 update 1.4.0 1.3.0\n"
    registry.lying = True
    run()
    assert kube.reports() == [["7", "failed", "upgrade_path_required"]]
    assert kube.patches() == []


def test_a_running_image_of_another_repository_is_never_recorded_to_return_to(
    kube: FakeKube, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.image = "registry.example.nl/other/openplanner:1.3.0"
    run()
    assert kube.reports() == [["7", "failed", "backup_failed"]]
    assert kube.patches() == []


def test_a_stop_that_is_no_version_is_refused(
    kube: FakeKube, registry: FakeRegistry, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    registry.stop = "1.2.0;id"
    run()
    assert kube.reports() == [["7", "failed", "upgrade_path_required"]]


def _updated(kube: FakeKube) -> None:
    kube.image = reference_of("1.4.0")
    kube.annotations = {
        "openplanner.nl/previous-image": RUNNING,
        "openplanner.nl/previous-revision": "0120_calls",
        "openplanner.nl/previous-version": "1.3.0",
        "openplanner.nl/newer-image": reference_of("1.4.0"),
        "openplanner.nl/running-image": reference_of("1.4.0"),
        "openplanner.nl/running-version": "1.4.0",
    }


def test_a_restore_takes_the_schema_down_then_runs_the_previous_image(
    kube: FakeKube, run: Any
) -> None:
    _updated(kube)
    kube.claim = "8 restore 1.3.0 1.4.0\n"
    run()
    (job,) = kube.jobs
    assert job_images(job) == {reference_of("1.4.0")}, "the newer image knows its migrations"
    assert job_commands(job) == [["alembic", "downgrade", "0120_calls"]]
    assert kube.image == RUNNING
    assert kube.reports() == [["8", "succeeded"]]
    assert kube.steps() == ["backing_up", "migrating", "starting"]
    assert kube.annotations == {
        "openplanner.nl/running-image": RUNNING,
        "openplanner.nl/running-version": "1.3.0",
    }


def test_a_failed_downgrade_returns_to_the_newer_version(kube: FakeKube, run: Any) -> None:
    _updated(kube)
    kube.claim = "8 restore 1.3.0 1.4.0\n"
    kube.fail.add("downgrade-job")
    run()
    assert kube.image == reference_of("1.4.0")
    assert kube.replicas == 1
    assert kube.reports() == [["8", "failed", "migration_failed"]]
    # The downgrade is one transaction: the newer version serves its own schema again.
    assert kube.app_calls()[-1] == [
        "maintenance",
        "off",
        "--reason",
        "restore",
        "--by",
        "host-updater",
    ]
    assert "openplanner.nl/previous-image" in kube.annotations, "a restore may be tried again"
    rolled_out = [i for i, (argv, _) in enumerate(kube.calls) if argv[3:5] == ["rollout", "status"]]
    reported = next(i for i, (argv, _) in enumerate(kube.calls) if "update-report" in argv)
    assert rolled_out
    assert rolled_out[-1] < reported, "reported from the newer version's running pod"


def test_an_unhealthy_restore_returns_to_the_newer_version_and_its_backup(
    kube: FakeKube, run: Any
) -> None:
    _updated(kube)
    kube.claim = "8 restore 1.3.0 1.4.0\n"
    kube.unhealthy.add(RUNNING)
    run()
    assert kube.image == reference_of("1.4.0")
    assert kube.reports() == [["8", "rolled_back", "health_check_failed"]]
    restore = kube.jobs[-1]
    assert job_commands(restore)[0] == [
        "python",
        "-m",
        "app.cli",
        "restore-db",
        "request-8-restore",
    ]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("openplanner.nl/previous-image", "evil;id"),
        ("openplanner.nl/previous-image", "registry.example.nl/other/openplanner:1.3.0"),
        ("openplanner.nl/newer-image", f"{REPOSITORY}:1.4.0"),
        ("openplanner.nl/previous-revision", "0120 && id"),
        ("openplanner.nl/previous-version", "1.2.0"),
        ("openplanner.nl/newer-image", ""),
    ],
)
def test_a_tampered_restore_state_is_never_used(
    kube: FakeKube, run: Any, key: str, value: str
) -> None:
    _updated(kube)
    kube.annotations[key] = value
    kube.claim = "8 restore 1.3.0 1.4.0\n"
    run()
    assert kube.reports() == [["8", "failed", "updater_error"]]
    assert kube.patches() == []
    assert kube.jobs == []


def test_an_error_of_the_cluster_ends_the_request_instead_of_leaving_it_running(
    kube: FakeKube, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.fail.add("patch")
    assert run() == 1
    assert kube.reports()[-1] == ["7", "failed", "updater_error"]
    # The previous version still serves: visitors are not left in maintenance.
    assert kube.app_calls()[-1] == [
        "maintenance",
        "off",
        "--reason",
        "update",
        "--by",
        "host-updater",
    ]


def test_after_an_error_with_no_version_serving_maintenance_stays_on(
    kube: FakeKube, run: Any
) -> None:
    kube.claim = "7 update 1.4.0 1.3.0\n"
    kube.unhealthy.add(RUNNING)
    kube.fail.add("patch")
    run()
    assert ["maintenance", "off", "--reason", "update", "--by", "host-updater"] not in (
        kube.app_calls()
    )


def test_a_private_registry_is_read_with_the_pull_secret(
    kube: FakeKube, registry: FakeRegistry, tmp_path: Path
) -> None:
    registry.private = True
    secret = base64.b64encode(b"reader:pat").decode()
    (tmp_path / "config.json").write_text(json.dumps({"auths": {"ghcr.io": {"auth": secret}}}))
    config = updater.Config(
        namespace=NAMESPACE,
        deployment=DEPLOYMENT,
        image=REPOSITORY,
        identity=IDENTITY,
        docker_config=str(tmp_path),
    )
    with httpx.Client(transport=registry.transport()) as client:
        found = updater.Registry(config, client).digest("1.4.0")
    assert found == digest_of("1.4.0")
    assert registry.token_requests == ["Basic " + secret]


def test_the_pull_secret_never_goes_to_a_token_service_on_another_host(
    registry: FakeRegistry, tmp_path: Path
) -> None:
    registry.private = True
    registry.realm = "https://tokens.example.nl/token"
    secret = base64.b64encode(b"reader:pat").decode()
    (tmp_path / "config.json").write_text(json.dumps({"auths": {"ghcr.io": {"auth": secret}}}))
    config = updater.Config(
        NAMESPACE, DEPLOYMENT, REPOSITORY, IDENTITY, docker_config=str(tmp_path)
    )
    with httpx.Client(transport=registry.transport()) as client:
        updater.Registry(config, client).digest("1.4.0")
    assert registry.token_requests == [""]


def test_a_token_realm_that_is_not_https_is_refused(kube: FakeKube) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        challenge = 'Bearer realm="http://attacker.example.nl/token"'
        return httpx.Response(401, headers={"www-authenticate": challenge})

    config = updater.Config(NAMESPACE, DEPLOYMENT, REPOSITORY, IDENTITY)
    with (
        httpx.Client(transport=httpx.MockTransport(handle)) as client,
        pytest.raises(updater.RegistryError, match="not https"),
    ):
        updater.Registry(config, client).digest("1.4.0")


def test_a_tool_on_a_noexec_volume_is_copied_and_run_from_the_scratch_volume(
    tmp_path: Path,
) -> None:
    tool = tmp_path / "volume" / "kubectl"
    tool.parent.mkdir()
    tool.write_bytes(b"#!/bin/sh\n")
    tool.chmod(0o444)
    found = updater.runnable(str(tool), str(tmp_path / "bin"))
    assert found == str(tmp_path / "bin" / "kubectl")
    assert os.stat(found).st_mode & stat.S_IXUSR
    tool.chmod(0o755)
    assert updater.runnable(str(tool), str(tmp_path / "other")) == str(tool)


def test_a_tool_named_without_a_path_is_found_on_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = tmp_path / "kubectl"
    tool.write_bytes(b"#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert updater.runnable("kubectl", str(tmp_path / "bin")) == str(tool)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"UPDATE_IMAGE": "ghcr.io/acme/openplanner:1.4.0"}, "invalid"),
        ({"CERT_IDENTITY_REGEXP": ".*"}, "invalid"),
        ({"UPDATER_DEPLOYMENT": None}, "incomplete"),
        ({"HEALTH_TIMEOUT": "soon"}, "incomplete"),
        ({"JOB_TIMEOUT": None}, "incomplete"),
    ],
)
def test_the_configuration_refuses_to_guess(change: dict[str, str | None], message: str) -> None:
    env = {
        "UPDATER_NAMESPACE": NAMESPACE,
        "UPDATER_DEPLOYMENT": DEPLOYMENT,
        "UPDATE_IMAGE": REPOSITORY,
        "CERT_IDENTITY_REGEXP": IDENTITY,
        "HEALTH_TIMEOUT": "300",
        "JOB_TIMEOUT": "600",
    }
    env.update({k: v for k, v in change.items() if v is not None})
    for key in [k for k, v in change.items() if v is None]:
        env.pop(key)
    with pytest.raises(SystemExit, match=message):
        updater.Config.from_env(env)
