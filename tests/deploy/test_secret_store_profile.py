"""The test store of ADR 0134 step 2b: compose profile, policies, seed script, cluster manifest.

OpenBao runs only under the profile ``secret-store`` and on the test cluster, never in the
production shape. These tests keep the pieces equal where they must be (the image, the address,
the directory of the login files), keep the policies as narrow as ADR 0133 point 5 and ADR 0134
point 14 say, and keep the identities apart. ``scripts/secret-store-test.sh`` proves it against a
real store; it runs here only when ``OPENPLANNER_SECRET_STORE_SMOKE=1`` and Docker answers.
"""

import ipaddress
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.secret_store_tls import STORE_ADDRESS
from tests.deploy.helm_render import load_documents
from tests.support.compose import REPO, compose_file, fixed_address

STORE = REPO / "deploy" / "secret-store"
POLICIES = STORE / "policies"
SEED = REPO / "scripts" / "secret-store-seed.sh"
SMOKE = REPO / "scripts" / "secret-store-test.sh"
CLUSTER = REPO / "deploy" / "kubernetes" / "transip-test" / "secret-store" / "openbao.yaml"
PROFILE = "secret-store"
SERVICES = ("secret-store-tls", "secret-store", "secret-store-seed")
IMAGE = re.compile(r"^ghcr\.io/openbao/openbao:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$")
FILES_DIR = "/run/secret-store"
"""SECRET_STORE_FILES_DIR's default (ADR 0134 point 4, settings table)."""
KEY_DIR = "/run/key-service"
ADR_0134 = (
    REPO / "docs/adr/0134-integration-secrets-in-an-external-secret-store-with-attribute-mapping.md"
)
COMPOSE: dict[str, Any] = compose_file()
APP: dict[str, Any] = compose_file("deploy/secret-store/compose.app.yml")


def _capabilities(policy: str) -> dict[str, set[str]]:
    """Return a policy file's paths with their capabilities."""
    found = re.findall(r'path\s+"([^"]+)"\s*\{\s*capabilities\s*=\s*\[([^\]]*)\]', policy)
    return {path: set(re.findall(r'"(\w+)"', caps)) for path, caps in found}


def _policy(name: str) -> dict[str, set[str]]:
    return _capabilities((POLICIES / f"{name}.hcl").read_text())


def _manifests(kind: str) -> list[dict[str, Any]]:
    return [d for d in load_documents(CLUSTER) if d["kind"] == kind]


def test_the_store_runs_only_under_its_own_profile() -> None:
    for name in SERVICES:
        assert COMPOSE["services"][name]["profiles"] == [PROFILE]
    # Nothing of the production shape depends on it, and web and worker are not changed by it.
    for name, service in COMPOSE["services"].items():
        assert not set(service.get("depends_on") or {}) & set(SERVICES) or name in SERVICES
        if name in ("web", "worker"):
            assert "secret-store" not in (service.get("networks") or {})


def test_the_image_is_pinned_by_tag_and_digest_and_is_the_clusters_too() -> None:
    images = {COMPOSE["services"][n]["image"] for n in ("secret-store", "secret-store-seed")}
    cluster = _manifests("StatefulSet")[0]["spec"]["template"]["spec"]["containers"][0]["image"]

    assert len(images) == 1
    assert IMAGE.match(images.pop())
    assert cluster == COMPOSE["services"]["secret-store"]["image"]


def test_the_store_address_is_the_one_the_tls_script_and_the_seed_step_use() -> None:
    """The address itself is checked with every other fixed hop (tests/test_docker_compose.py)."""
    subnet = ipaddress.ip_network(
        COMPOSE["networks"]["secret-store"]["ipam"]["config"][0]["subnet"]
    )
    others = [
        ipaddress.ip_network(c["subnet"])
        for name, n in COMPOSE["networks"].items()
        if name != "secret-store"
        for c in n.get("ipam", {}).get("config", [])
        if ":" not in c["subnet"]
    ]

    assert fixed_address("secret-store", "secret-store") == ipaddress.ip_address(STORE_ADDRESS)
    assert not any(subnet.overlaps(other) for other in others)
    assert COMPOSE["services"]["secret-store-seed"]["environment"]["BAO_ADDR"] == (
        f"https://{STORE_ADDRESS}:8200"
    )


DOCKER = shutil.which("docker")


@pytest.mark.skipif(DOCKER is None, reason="docker is not installed")
def test_the_override_keeps_the_networks_web_and_worker_already_have() -> None:
    """Base `web` lists its networks as a mapping, `worker` as a list: both must merge."""
    version = subprocess.run(  # noqa: S603
        [str(DOCKER), "compose", "version"], capture_output=True, check=False, timeout=60
    )
    if version.returncode != 0:
        pytest.skip("the docker compose plugin is not installed")
    result = subprocess.run(  # noqa: S603
        [
            str(DOCKER),
            "compose",
            "-f",
            "docker-compose.yml",
            "-f",
            "deploy/secret-store/compose.app.yml",
            "config",
            "--format",
            "json",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr  # a typo in the override must fail, not skip
    merged = json.loads(result.stdout)["services"]

    for name in ("web", "worker"):
        assert set(merged[name]["networks"]) == {"default", "edge", "secret-store"}


def test_the_published_port_is_on_the_loopback_only() -> None:
    ports = COMPOSE["services"]["secret-store"]["ports"]

    assert ports
    assert all(p.startswith("127.0.0.1:") for p in ports)


def test_the_application_gets_the_two_token_directories_and_never_the_admin_one() -> None:
    for name in ("web", "worker"):
        service = APP["services"][name]
        targets = {v.split(":")[1]: v for v in service["volumes"]}

        assert set(targets) == {FILES_DIR, KEY_DIR}
        assert all(v.endswith(":ro") for v in targets.values())
        assert "secret-store-admin" not in " ".join(service["volumes"])
        assert service["networks"] == {"secret-store": None}
    assert not Path(KEY_DIR).is_relative_to(FILES_DIR)  # the key's token is not nameable
    assert FILES_DIR in ADR_0134.read_text()  # the default of SECRET_STORE_FILES_DIR


def test_the_seed_step_writes_each_identity_where_its_reader_looks() -> None:
    volumes = COMPOSE["services"]["secret-store-seed"]["volumes"]
    script = SEED.read_text()

    assert f"secret-store-files:{FILES_DIR}" in volumes
    assert f"secret-store-key-files:{KEY_DIR}" in volumes
    assert "secret-store-admin:/admin" in volumes
    assert f"FILES_DIR=${{FILES_DIR:-{FILES_DIR}}}" in script
    assert f"KEY_DIR=${{KEY_DIR:-{KEY_DIR}}}" in script


def test_there_is_one_policy_file_per_identity() -> None:
    names = sorted(p.stem for p in POLICIES.glob("*.hcl"))

    assert names == ["app-key", "app-secrets", "bootstrap-reader", "operator-key"]


def test_the_running_application_reads_under_its_base_path_only_adr_0134_point_14() -> None:
    assert _policy("app-secrets") == {"secret/data/openplanner/*": {"read"}}


def test_the_bootstrap_prefix_is_outside_the_base_the_application_may_read() -> None:
    (base,) = _policy("app-secrets")
    (bootstrap,) = _policy("bootstrap-reader")

    assert _policy("bootstrap-reader") == {bootstrap: {"read"}}
    assert not bootstrap.startswith(base.removesuffix("*"))
    assert base.removesuffix("*") not in bootstrap


def test_the_pod_may_only_decrypt_and_read_the_metadata_of_the_one_key_adr_0133_point_5() -> None:
    # A policy cannot scope a read to one key version: `read` on the key's path is the whole of its
    # metadata (versions and times, no key material), and nothing else on any other key.
    assert _policy("app-key") == {
        "transit/decrypt/openplanner-settings": {"update"},
        "transit/keys/openplanner-settings": {"read"},
    }


def test_the_operator_may_wrap_and_rewrap_but_not_decrypt_adr_0133_point_5() -> None:
    policy = _policy("operator-key")

    assert policy == {
        "transit/datakey/wrapped/openplanner-settings": {"update"},
        "transit/rewrap/openplanner-settings": {"update"},
        "transit/keys/openplanner-settings": {"read"},
    }
    assert not any("decrypt" in path or "rotate" in path for path in policy)


def test_no_policy_has_a_wildcard_in_the_middle_a_delete_or_sudo() -> None:
    for file in POLICIES.glob("*.hcl"):
        for path, caps in _capabilities(file.read_text()).items():
            assert "*" not in path.removesuffix("*"), file.name
            assert not caps & {"delete", "sudo", "create", "list", "patch"}, file.name


def test_the_seeded_values_are_obvious_fakes_for_two_organisations() -> None:
    script = SEED.read_text()
    values = re.findall(r"\b\w+=(fake-[\w-]+)", script)

    assert "openplanner/acme/" in script
    assert "openplanner/demo/" in script
    assert len(values) == len(set(values))  # no two objects share a value
    assert not re.findall(
        r"\b(?:secret|key|token|password)\w*=(?!fake-)\w{8,}", script, re.IGNORECASE
    )


def test_only_the_applications_tokens_are_readable_by_other_users() -> None:
    script = SEED.read_text()

    assert re.search(r'issue_token app-secrets "\$FILES_DIR/secret-store-token" 0644', script)
    assert re.search(r'issue_token app-key "\$KEY_DIR/key-service-token" 0644', script)
    assert re.search(r'issue_token operator-key "\$ADMIN_DIR/operator-token" 0600', script)
    assert re.search(
        r'issue_token bootstrap-reader "\$ADMIN_DIR/bootstrap-reader-token" 0600', script
    )
    assert 'chmod "$mode" "$file.new"' in script  # no fixed mode that ignores the argument
    assert "chmod 0644" not in script


def test_the_smoke_test_refuses_to_start_next_to_a_run_that_is_still_up() -> None:
    script = SMOKE.read_text()
    guarded = re.findall(r"refuse_a_second_run\n\s*(?:\[ \"\$\{KEEP|start)", script)

    assert "compose ps --all --quiet" in script
    assert len(guarded) == 2  # the `up` action and the default `all` run


def test_the_smoke_test_shows_the_image_build_output_when_the_build_fails(tmp_path: Path) -> None:
    result, _ = _run_up_with_fake_docker(tmp_path, build_rc=3)

    assert result.returncode == 1
    assert "the build blew up" in result.stderr  # a failed build is never silent
    assert "the image build failed" in result.stderr


def test_the_smoke_test_gives_a_slow_docker_daemon_time_to_answer() -> None:
    script = SMOKE.read_text()

    assert "DOCKER_WAIT_SECONDS=${DOCKER_WAIT_SECONDS:-60}" in script
    assert 'timeout "$DOCKER_WAIT_SECONDS" docker info' in script
    assert "timeout 20 " not in script  # Docker Desktop answers `docker info` in 4 to 20 s


def test_the_seal_key_and_the_certificate_sit_where_the_config_reads_them() -> None:
    config = (STORE / "openbao.hcl").read_text()
    projected = [
        item["path"]
        for source in _manifests("StatefulSet")[0]["spec"]["template"]["spec"]["volumes"]
        if source["name"] == "tls"
        for entry in source["projected"]["sources"]
        for item in entry["secret"]["items"]
    ]

    for name in ("server.pem", "server-key.pem", "seal.key"):
        assert f"/openbao/tls/{name}" in config
        assert name in projected  # the cluster's projected volume has the same file names
    assert 'listener "tcp"' in config
    assert "tls_disable" not in config


def test_the_config_uses_what_openbao_2_7_still_has() -> None:
    """The first live run (2026-12-20) refused `storage "file"`; mlock has no setting any more."""
    config = (STORE / "openbao.hcl").read_text()
    code = "\n".join(line for line in config.splitlines() if not line.lstrip().startswith("#"))

    assert 'storage "raft"' in code
    assert 'storage "file"' not in code
    assert "disable_mlock" not in code
    assert "api_addr" in code
    assert "cluster_addr" in code  # raft wants both, even for one node


def test_the_token_period_fits_under_the_stores_lease_ceiling() -> None:
    """Without `max_lease_ttl` the seed's year-long period was capped at 768 h by the store."""
    seed = SEED.read_text()
    period = re.search(r"TOKEN_PERIOD=\$\{TOKEN_PERIOD:-(\d+)h\}", seed)
    ceiling = re.search(r'^max_lease_ttl\s*=\s*"(\d+)h"', (STORE / "openbao.hcl").read_text(), re.M)

    assert period
    assert ceiling
    assert int(ceiling.group(1)) >= int(period.group(1))


def test_the_smoke_script_builds_json_bodies_outside_command_substitutions() -> None:
    """The `sh` of macOS (bash 3.2) garbles escaped quotes inside "$(...)"."""
    script = SMOKE.read_text()

    assert not re.findall(r'"\$\(api [^\n]*\{\\"', script)


def test_the_cluster_store_is_reachable_from_the_openplanner_pods_only() -> None:
    policy = _manifests("NetworkPolicy")[0]
    ingress = policy["spec"]["ingress"]

    assert policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
    assert policy["spec"]["egress"] == []
    assert len(ingress) == 1
    assert ingress[0]["from"] == [
        {"podSelector": {"matchLabels": {"app.kubernetes.io/name": "openplanner"}}}
    ]  # no namespaceSelector: the same namespace only
    assert ingress[0]["ports"] == [{"port": 8200, "protocol": "TCP"}]
    assert policy["spec"]["podSelector"] == _manifests("StatefulSet")[0]["spec"]["selector"]


def test_the_cluster_store_is_one_replica_without_privileges() -> None:
    spec = _manifests("StatefulSet")[0]["spec"]["template"]["spec"]
    container = spec["containers"][0]

    assert _manifests("StatefulSet")[0]["spec"]["replicas"] == 1
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert spec["automountServiceAccountToken"] is False


def test_every_object_the_cluster_manifest_needs_from_outside_is_in_its_readme() -> None:
    readme = (CLUSTER.parent.parent / "README.md").read_text()
    spec = _manifests("StatefulSet")[0]["spec"]["template"]["spec"]
    needed = {v["configMap"]["name"] for v in spec["volumes"] if "configMap" in v}
    needed |= {
        s["secret"]["name"]
        for v in spec["volumes"]
        if "projected" in v
        for s in v["projected"]["sources"]
    }

    assert needed == {
        "openbao-config",
        "openbao-seed",
        "openbao-policies",
        "openbao-tls",
        "openbao-seal",
    }
    for name in needed - {"openbao-tls"}:  # made by the Certificate of the manifest itself
        assert name in readme


def test_the_smoke_test_skips_cleanly_without_docker(tmp_path: Path) -> None:
    path = _tools_dir(tmp_path, "sh", "dirname", "mktemp", "rm")

    result = subprocess.run(  # noqa: S603
        [str(path / "sh"), str(SMOKE)],
        env={"PATH": str(path), "TMPDIR": os.environ.get("TMPDIR", str(tmp_path))},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "skipped" in result.stdout


FAKE_DOCKER = """#!/bin/sh
# `docker info` answers FAKE_INFO (the three proxy fields); `compose build` records its arguments in
# FAKE_LOG and exits with FAKE_BUILD_RC; every other call succeeds.
case "$1" in
info) echo "$FAKE_INFO" ;;
compose)
	case " $* " in
	*" build "*)
		printf '%s\\n' "$@" > "$FAKE_LOG"
		[ "${FAKE_BUILD_RC:-0}" = 0 ] || { echo "the build blew up"; exit "$FAKE_BUILD_RC"; }
		;;
	esac
	;;
esac
exit 0
"""


def _tools_dir(tmp_path: Path, *names: str, optional: tuple[str, ...] = ()) -> Path:
    """A directory holding only the named real tools, to use as the whole of PATH.

    A tool in `names` that the host lacks fails here, by name; one in `optional` may be missing
    (the script copes without `timeout`, which macOS does not ship).
    """
    for tool in (*names, *optional):
        found = shutil.which(tool)
        assert found or tool in optional, f"the test needs {tool} on the host"
        if found and not (tmp_path / tool).exists():
            (tmp_path / tool).symlink_to(found)
    return tmp_path


def _run_up_with_fake_docker(
    tmp_path: Path, info: str = "||", build_rc: int = 0
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Runs the script's `up` with a fake `docker`; returns the run and the build's arguments."""
    log = tmp_path / "build-args"
    (tmp_path / "docker").write_text(FAKE_DOCKER)
    (tmp_path / "docker").chmod(0o755)
    path = _tools_dir(
        tmp_path, "sh", "dirname", "mktemp", "rm", "curl", "tr", optional=("timeout",)
    )
    result = subprocess.run(  # noqa: S603
        [str(path / "sh"), str(SMOKE), "up"],
        env={
            "PATH": str(path),
            "TMPDIR": str(tmp_path),
            "FAKE_INFO": info,
            "FAKE_LOG": str(log),
            "FAKE_BUILD_RC": str(build_rc),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, log.read_text().split() if log.exists() else []


def test_the_build_gets_the_proxy_of_the_docker_daemon_with_a_scheme(tmp_path: Path) -> None:
    # A build step does not inherit Docker Desktop's proxy: on a host that reaches the internet
    # only through it, `uv sync` timed out on its first wheel, run after run.
    result, args = _run_up_with_fake_docker(
        tmp_path, "proxy.test:3128|https://proxy.test:3129|*.local,localhost"
    )

    assert result.returncode == 0, result.stderr

    assert "HTTP_PROXY=http://proxy.test:3128" in args
    assert "HTTPS_PROXY=https://proxy.test:3129" in args  # a scheme the daemon reported is kept
    assert "NO_PROXY=*.local,localhost" in args  # a list, never a URL
    assert args.index("secret-store-tls") == len(args) - 1


@pytest.mark.parametrize(
    "proxy",
    [
        "http://127.0.0.1:3128",
        "localhost:3129",
        "http://user:xxxxx@localhost:3128",  # Docker shows the user and hides the password
        "http://us@er:xxxxx@127.0.0.1:3128",  # an @ inside the password
        "HTTP://LocalHost:3128/",
        "http://[::1]:3128",
        "127.1.2.3:3128",
    ],
)
def test_a_proxy_on_the_hosts_loopback_address_is_not_passed_into_the_build(
    tmp_path: Path, proxy: str
) -> None:
    # Inside a build, 127.0.0.1 is the container itself: the proxy would only break the build.
    result, args = _run_up_with_fake_docker(tmp_path, f"{proxy}|{proxy}|*.local")

    assert result.returncode == 0, result.stderr
    assert not [arg for arg in args if arg.startswith(("HTTP_PROXY=", "HTTPS_PROXY="))]
    assert "NO_PROXY=*.local" in args


def test_a_proxy_whose_name_only_starts_like_an_address_is_still_passed_on(tmp_path: Path) -> None:
    result, args = _run_up_with_fake_docker(tmp_path, "127.0.0.1.example.test:3128||")

    assert result.returncode == 0, result.stderr
    assert "HTTP_PROXY=http://127.0.0.1.example.test:3128" in args


def test_the_build_has_no_proxy_arguments_when_the_daemon_has_none(tmp_path: Path) -> None:
    result, args = _run_up_with_fake_docker(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "secret-store-tls" in args
    assert not [arg for arg in args if arg.endswith("_PROXY") or "PROXY=" in arg]
    assert "--build-arg" not in args


@pytest.mark.skipif(
    os.environ.get("OPENPLANNER_SECRET_STORE_SMOKE") != "1" or not shutil.which("docker"),
    reason="set OPENPLANNER_SECRET_STORE_SMOKE=1 with Docker running to start the real store",
)
def test_the_store_comes_up_and_every_identity_does_only_its_own_work() -> None:
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(SMOKE)], capture_output=True, text=True, check=False, timeout=900
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped" not in result.stdout
    assert "all checks passed" in result.stdout


def test_no_installer_or_production_file_turns_the_test_store_on() -> None:
    for path in ("scripts/install.sh", "deploy/helm/openplanner/values.yaml"):
        assert PROFILE not in (REPO / path).read_text(), path
