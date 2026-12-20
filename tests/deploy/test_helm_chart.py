"""The Helm chart of the Kubernetes trial (ADR 0114): what it renders, and what it refuses."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from app.config import loose_secret_files
from app.domain.public_address import INSTANCE_PATH
from app.domain.webhook_sources import ChainFault, ProxyChain
from tests.deploy.helm_render import CHART, documents, lint, needs_helm, render

pytestmark = needs_helm

REQUIRED = {
    "image.tag": "0.4.0",
    "publicBaseUrl": "https://planner.example.nl",
    "existingSecret": "openplanner-secrets",
    "forwardedAllowIps": "10.244.0.0/16",
    "ingress.host": "planner.example.nl",
}


def _set(values: dict[str, str]) -> list[str]:
    return [arg for key, value in values.items() for arg in ("--set", f"{key}={value}")]


def _template(
    json_values: dict[str, object] | None = None, **overrides: str
) -> subprocess.CompletedProcess[str]:
    args = _set({**REQUIRED, **overrides})
    for key, value in (json_values or {}).items():
        args += ["--set-json", f"{key}={json.dumps(value)}"]
    return render(*args)


def _all(json_values: dict[str, object] | None = None, **overrides: str) -> list[dict]:  # type: ignore[type-arg]
    return documents(_template(json_values, **overrides))


def _docs(json_values: dict[str, object] | None = None, **overrides: str) -> dict[str, dict]:  # type: ignore[type-arg]
    return {d["kind"]: d for d in _all(json_values, **overrides)}


def test_the_chart_passes_helm_lint() -> None:
    result = lint(*_set(REQUIRED))
    assert result.returncode == 0, result.stdout


def test_it_is_one_pod_that_replaces_itself() -> None:
    deployment = _docs()["Deployment"]
    assert deployment["spec"]["replicas"] == 1
    assert deployment["spec"]["strategy"] == {"type": "Recreate"}
    names = [c["name"] for c in deployment["spec"]["template"]["spec"]["containers"]]
    assert names == ["web", "worker"]


def test_every_container_keeps_the_images_hardening() -> None:
    pod = _docs()["Deployment"]["spec"]["template"]["spec"]
    assert pod["securityContext"]["runAsUser"] == 10001
    assert pod["automountServiceAccountToken"] is False
    for container in pod["containers"]:
        context = container["securityContext"]
        assert context["readOnlyRootFilesystem"] is True
        assert context["allowPrivilegeEscalation"] is False
        assert context["capabilities"] == {"drop": ["ALL"]}


def test_secrets_are_files_never_values() -> None:
    pod = _docs()["Deployment"]["spec"]["template"]["spec"]
    for container in pod["containers"]:
        env = {e["name"]: e.get("value") for e in container["env"]}
        for key in ("SETTINGS_ENCRYPTION_KEY", "MANAGEMENT_TOKEN_KEY", "SESSION_SECRET"):
            assert env[f"{key}_FILE"] == f"/run/secrets/{key}"
            assert key not in env
    secret = next(v for v in pod["volumes"] if v["name"] == "secrets")["secret"]
    assert secret["secretName"] == "openplanner-secrets"
    assert secret["defaultMode"] == 0o400


# The kubelet's own rule for a Secret volume when the pod sets fsGroup: it adds group-read
# and gives the files to that group (``SetVolumeOwnership``, read-only mask 0440).
_KUBELET_FSGROUP_READ = 0o440


def test_the_mounted_secrets_raise_no_warning_at_start_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pod = _docs()["Deployment"]["spec"]["template"]["spec"]
    context = pod["securityContext"]
    # The chart's fsGroup owns the mounted files; this runner's own group stands in for it,
    # and the process's group is whatever the chart's runAsGroup maps to (none if it differs).
    local = {context["fsGroup"]: os.getegid()}
    monkeypatch.setattr("app.config.os.getegid", lambda: local.get(context["runAsGroup"], -1))
    mode = next(v for v in pod["volumes"] if v["name"] == "secrets")["secret"]["defaultMode"]
    mounted = mode | _KUBELET_FSGROUP_READ
    for container in pod["containers"]:
        environ: dict[str, str] = {}
        for variable in container["env"]:
            if variable["name"].endswith("_FILE"):
                path = tmp_path / container["name"] / Path(variable["value"]).name
                path.parent.mkdir(exist_ok=True)
                path.write_text("value")
                path.chmod(mounted)
                os.chown(path, -1, local[context["fsGroup"]])
                environ[variable["name"]] = str(path)
        assert environ, container["name"]
        assert loose_secret_files(environ) == [], container["name"]


def test_only_web_migrates_and_only_web_listens() -> None:
    containers = {
        c["name"]: c for c in _docs()["Deployment"]["spec"]["template"]["spec"]["containers"]
    }
    assert "alembic upgrade head" in " ".join(containers["web"]["command"])
    assert containers["worker"]["command"] == ["python", "-m", "app.jobs.worker"]
    assert "ports" not in containers["worker"]
    assert containers["web"]["readinessProbe"]["httpGet"]["path"] == "/readyz"


def test_the_claim_survives_an_uninstall_and_is_one_writer() -> None:
    claim = _docs()["PersistentVolumeClaim"]
    assert claim["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert claim["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"


def test_web_tls_switches_the_probes_to_https() -> None:
    web = _docs(**{"webTls.enabled": "true", "webTls.secretName": "w"})["Deployment"]["spec"][
        "template"
    ]["spec"]["containers"][0]
    assert web["readinessProbe"]["httpGet"]["scheme"] == "HTTPS"
    assert {"WEB_TLS_CERT_FILE", "WEB_TLS_KEY_FILE"} <= {e["name"] for e in web["env"]}


@pytest.mark.parametrize(
    "missing", ["image.tag", "publicBaseUrl", "existingSecret", "ingress.host"]
)
def test_a_missing_required_value_fails_the_render(missing: str) -> None:
    result = render(*_set({k: v for k, v in REQUIRED.items() if k != missing}))
    assert result.returncode != 0
    # The refusal names the value that is missing, not just any failure that says "required".
    assert f"{missing} " in result.stderr
    assert "is required" in result.stderr


def test_trusting_every_forwarder_must_be_said_aloud() -> None:
    assert _template(forwardedAllowIps="").returncode != 0
    assert _template(forwardedAllowIps="", allowAnyForwarder="true").returncode == 0


POLICY_ON = {"networkPolicy.enabled": "true"}
INGRESS_NAMESPACE = {
    "networkPolicy.ingressNamespaceLabels": {"kubernetes.io/metadata.name": "edge"}
}
MAIL_SERVER = {"cidr": "198.51.100.7/32", "ports": [587, 465]}
PROVIDER = {"cidr": "203.0.113.0/24", "ports": [443]}


def _policy(**json_values: object) -> dict:  # type: ignore[type-arg]
    return _docs({**INGRESS_NAMESPACE, **json_values}, **POLICY_ON)["NetworkPolicy"]["spec"]


def test_the_network_policy_names_the_ingress_namespace_or_refuses() -> None:
    # An empty selector would admit every namespace, and a guessed controller blocks everyone.
    result = _template(**POLICY_ON)
    assert result.returncode != 0
    assert "networkPolicy.ingressNamespaceLabels is required" in result.stderr


def test_without_egress_the_policy_guards_the_way_in_only() -> None:
    spec = _policy()
    assert spec["policyTypes"] == ["Ingress"]
    assert "egress" not in spec
    allowed = spec["ingress"][0]["from"][0]["namespaceSelector"]["matchLabels"]
    assert allowed == {"kubernetes.io/metadata.name": "edge"}


def test_egress_allows_the_cluster_dns_and_the_listed_destinations_only() -> None:
    spec = _policy(
        **{"networkPolicy.egress.enabled": True, "networkPolicy.egress.to": [MAIL_SERVER, PROVIDER]}
    )
    assert spec["policyTypes"] == ["Ingress", "Egress"]
    dns, mail, provider = spec["egress"]
    assert dns["to"] == [
        {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
        }
    ]
    assert dns["ports"] == [{"port": 53, "protocol": "UDP"}, {"port": 53, "protocol": "TCP"}]
    assert mail == {
        "to": [{"ipBlock": {"cidr": "198.51.100.7/32"}}],
        "ports": [{"port": 587, "protocol": "TCP"}, {"port": 465, "protocol": "TCP"}],
    }
    assert provider["ports"] == [{"port": 443, "protocol": "TCP"}]


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"networkPolicy.egress.to": []}, "networkPolicy.egress.to is required"),
        ({"networkPolicy.egress.to": [{"ports": [443]}]}, "needs a cidr"),
        ({"networkPolicy.egress.to": [{"cidr": "203.0.113.0/24"}]}, "needs ports"),
        (
            {"networkPolicy.egress.to": [PROVIDER], "networkPolicy.egress.dns.podLabels": None},
            "networkPolicy.egress.dns",
        ),
    ],
)
def test_egress_refuses_to_guess_where_the_pod_may_go(
    values: dict[str, object], message: str
) -> None:
    result = _template(
        {**INGRESS_NAMESPACE, "networkPolicy.egress.enabled": True, **values}, **POLICY_ON
    )
    assert result.returncode != 0
    assert message in result.stderr


OPENSHIFT = {"openshift.enabled": "true"}
FIXED_IDS = ("runAsUser", "runAsGroup", "fsGroup")


def test_openshift_leaves_the_user_and_group_to_the_platform() -> None:
    # SCC restricted-v2 (ADR 0130) assigns a uid and an fsGroup from the namespace range and
    # rejects a pod that names one outside it.
    pod = _docs(**OPENSHIFT)["Deployment"]["spec"]["template"]["spec"]
    for field in FIXED_IDS:
        assert field not in pod["securityContext"]
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    for container in pod["containers"]:
        for field in FIXED_IDS:
            assert field not in container["securityContext"]
        assert container["securityContext"]["allowPrivilegeEscalation"] is False
        assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
        assert container["securityContext"]["readOnlyRootFilesystem"] is True


def test_openshift_serves_through_a_route_not_an_ingress() -> None:
    docs = _docs(**OPENSHIFT)
    assert "Ingress" not in docs
    route = docs["Route"]
    assert route["apiVersion"] == "route.openshift.io/v1"
    assert route["spec"]["host"] == "planner.example.nl"
    assert route["spec"]["to"] == {"kind": "Service", "name": "t", "weight": 100}
    assert route["spec"]["port"] == {"targetPort": "http"}
    assert route["spec"]["tls"] == {
        "termination": "edge",
        "insecureEdgeTerminationPolicy": "Redirect",
    }


def test_without_openshift_nothing_changes() -> None:
    docs = _docs()
    assert "Route" not in docs
    assert "Ingress" in docs
    assert docs["Deployment"]["spec"]["template"]["spec"]["securityContext"]["fsGroup"] == 10001


def test_openshift_with_web_tls_re_encrypts_and_names_the_ca() -> None:
    tls = {"webTls.enabled": "true", "webTls.secretName": "w", **OPENSHIFT}
    result = _template(**tls)
    assert result.returncode != 0
    assert "openshift.route.destinationCACertificate is required" in result.stderr
    route = _docs(
        {"openshift.route.destinationCACertificate": "-----BEGIN CERTIFICATE-----"}, **tls
    )["Route"]
    assert route["spec"]["tls"]["termination"] == "reencrypt"
    assert route["spec"]["tls"]["destinationCACertificate"] == "-----BEGIN CERTIFICATE-----"


def test_openshift_without_the_ingress_publishes_nothing() -> None:
    docs = _docs(**{"ingress.enabled": "false"}, **OPENSHIFT)
    assert "Route" not in docs
    assert "Ingress" not in docs


def test_openshift_refuses_a_certificate_the_route_would_ignore() -> None:
    # Ignored in silence, the router would serve its default certificate under the public name.
    result = _template(**{"ingress.tlsSecretName": "openplanner-tls"}, **OPENSHIFT)
    assert result.returncode != 0
    assert "ingress.tlsSecretName is not used by a Route" in result.stderr


def test_the_values_documented_for_openshift_open_its_dns_port_and_labels() -> None:
    # OpenShift's DNS pods listen on 5353: a policy that opens 53 stops all name resolution.
    section = (CHART.parents[2] / "docs" / "kubernetes.md").read_text().split("## OpenShift (")[1]
    values = yaml.safe_load(section.split("```yaml")[1].split("```")[0])
    result = _docs({"networkPolicy": values["networkPolicy"]}, **OPENSHIFT)
    spec = result["NetworkPolicy"]["spec"]
    router = spec["ingress"][0]["from"][0]["namespaceSelector"]["matchLabels"]
    assert router == {"policy-group.network.openshift.io/ingress": ""}
    dns = spec["egress"][0]
    assert dns["to"] == [
        {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "openshift-dns"}},
            "podSelector": {"matchLabels": {"dns.operator.openshift.io/daemonset-dns": "default"}},
        }
    ]
    assert dns["ports"] == [{"port": 5353, "protocol": "UDP"}, {"port": 5353, "protocol": "TCP"}]


def test_the_images_writable_paths_are_group_zero_writable() -> None:
    # A random uid has group 0 (restricted-v2), so the volume paths of the image must be
    # writable by that group (ADR 0130).
    dockerfile = (Path(__file__).parents[2] / "Dockerfile").read_text()
    assert "chgrp 0 /srv/data /srv/portal-certs" in dockerfile
    assert "chmod g=u /srv/data /srv/portal-certs" in dockerfile


WEBHOOK_HOST = {
    "webhookIngress.enabled": "true",
    "webhookIngress.host": "hooks.planner.example.nl",
    "webhookIngress.tlsSecretName": "hooks-tls",
}


def _webhook_ingresses(docs: list[dict]) -> list[dict]:  # type: ignore[type-arg]
    return [
        d
        for d in docs
        if d["kind"] == "Ingress"
        and d["metadata"]["labels"].get("app.kubernetes.io/component") == "webhooks"
    ]


def _env(docs: list[dict]) -> dict[str, dict[str, str | None]]:  # type: ignore[type-arg]
    deployment = next(d for d in docs if d["kind"] == "Deployment")
    return {
        c["name"]: {e["name"]: e.get("value") for e in c["env"]}
        for c in deployment["spec"]["template"]["spec"]["containers"]
    }


def test_without_a_webhook_host_the_chart_adds_nothing() -> None:
    docs = _all()
    assert _webhook_ingresses(docs) == []
    assert all("WEBHOOK_BASE_URL" not in env for env in _env(docs).values())


def test_the_webhook_host_serves_webhooks_only_and_names_itself_to_the_platforms() -> None:
    docs = _all(**WEBHOOK_HOST)
    (ingress,) = _webhook_ingresses(docs)
    assert ingress["spec"]["tls"] == [
        {"hosts": ["hooks.planner.example.nl"], "secretName": "hooks-tls"}
    ]
    (rule,) = ingress["spec"]["rules"]
    assert rule["host"] == "hooks.planner.example.nl"
    assert [p["path"] for p in rule["http"]["paths"]] == ["/webhooks"]
    # Web registers the addresses and the worker renews them: both get the same base.
    for env in _env(docs).values():
        assert env["WEBHOOK_BASE_URL"] == "https://hooks.planner.example.nl"


def test_the_webhook_host_answers_the_address_check_on_one_exact_path() -> None:
    # The worker's round trip asks INSTANCE_PATH through the webhook address (ADR 0086); the
    # host serves that one path exactly, with the host's annotations and nothing else.
    docs = _all({"webhookIngress.annotations": {"edge/entry": "websecure"}}, **WEBHOOK_HOST)
    (probe,) = [
        d
        for d in docs
        if d["kind"] == "Ingress"
        and d["metadata"]["labels"].get("app.kubernetes.io/component") == "webhooks-probe"
    ]
    assert probe["metadata"]["annotations"] == {"edge/entry": "websecure"}
    (rule,) = probe["spec"]["rules"]
    assert rule["host"] == "hooks.planner.example.nl"
    assert rule["http"]["paths"][0]["path"] == INSTANCE_PATH
    assert [p["pathType"] for p in rule["http"]["paths"]] == ["Exact"]


def test_each_route_is_an_ingress_of_its_own_with_its_own_annotations() -> None:
    routes = [
        {"path": "/webhooks/contact-center", "annotations": {"edge/list": "contact-center"}},
        {"path": "/webhooks/webex", "annotations": {"edge/limit": "route"}},
    ]
    docs = _all(
        {"webhookIngress.routes": routes, "webhookIngress.annotations": {"edge/limit": "host"}},
        **WEBHOOK_HOST,
    )
    first, second = _webhook_ingresses(docs)
    assert first["metadata"]["annotations"] == {
        "edge/list": "contact-center",
        "edge/limit": "host",
    }
    # A route's own value wins over the host's.
    assert second["metadata"]["annotations"] == {"edge/limit": "route"}
    paths = [i["spec"]["rules"][0]["http"]["paths"][0]["path"] for i in (first, second)]
    assert paths == ["/webhooks/contact-center", "/webhooks/webex"]


@pytest.mark.parametrize("path", ["/", "/admin", "/webhooksx", "/webhooks/../admin", ""])
def test_the_webhook_host_refuses_a_route_outside_webhooks(path: str) -> None:
    result = _template({"webhookIngress.routes": [{"path": path}]}, **WEBHOOK_HOST)
    assert result.returncode != 0
    assert "is not under /webhooks" in result.stderr


@pytest.mark.parametrize(
    ("values", "json_values", "message"),
    [
        ({"webhookIngress.host": ""}, {}, "webhookIngress.host is required"),
        ({"webhookIngress.host": "planner.example.nl"}, {}, "must differ from ingress.host"),
        ({"webhookIngress.tlsSecretName": ""}, {}, "webhookIngress.tlsSecretName is required"),
        ({"env.WEBHOOK_BASE_URL": "https://other.example.nl"}, {}, "remove it from env"),
        ({}, {"webhookIngress.routes": []}, "needs at least one route"),
    ],
)
def test_the_webhook_host_refuses_what_cannot_work(
    values: dict[str, str], json_values: dict[str, object], message: str
) -> None:
    result = _template(json_values, **{**WEBHOOK_HOST, **values})
    assert result.returncode != 0
    assert message in result.stderr


REQUIRE_LISTS = {"env.WEBHOOK_SOURCE_NETWORKS_REQUIRED": "true"}

# What forwardedAllowIps may hold, read once by the application and once by the chart.
TRUST_TABLE = [
    "10.0.0.5",
    "10.0.0.5/32",
    "10.0.0.5, 10.0.0.6/32",
    "fd00::1",
    "fd00::1/128",
    "::1",
    "2001:db8:0:0:0:0:0:1",
    "fd00::1/128,10.0.0.7",
    "10.244.0.0/16",
    "10.0.0.5,10.244.0.0/24",
    "fd00::/32",
    "fd00::/64",
    "*",
    "traefik",
    "10.0.0.5,traefik",
    "300.1.2.3",
    "1:2:3",
    "1::2::3",
    "fd00::1/128 10.0.0.7",
]
# Single hosts to the application that the chart does not recognise: it then refuses to demand
# lists, which is the safe side (the operator writes the address in its plain form).
CHART_IS_STRICTER = ["::ffff:10.0.0.5", "10.0.0.5/255.255.255.255"]


def _trust(value: str) -> dict[str, str]:
    """Return ``forwardedAllowIps`` as a ``--set`` override; helm splits ``--set`` on commas."""
    return {"forwardedAllowIps": value.replace(",", "\\,")}


def test_a_trust_list_with_commas_reaches_the_pod_whole() -> None:
    # One backslash per comma: helm reads it as a literal comma, so the parity table below
    # judges the value the operator wrote, not a value cut at its first comma.
    trust = "10.0.0.5, 10.0.0.6/32"
    env = _env(_all(**_trust(trust)))
    assert env["web"]["FORWARDED_ALLOW_IPS"] == trust


def _gate_faults(trust: str) -> tuple[ChainFault, ...]:
    return ProxyChain.of(
        forwarded_allow_ips=trust,
        tls_proxy_bundled=False,
        webhook_base_url="https://hooks.planner.example.nl",
    ).standing_faults()


@pytest.mark.parametrize("trust", TRUST_TABLE)
def test_the_chart_reads_single_hosts_as_the_gate_does(trust: str) -> None:
    # The gate refuses every listed address behind wide or unreadable trust (ADR 0124 point 4);
    # the chart refuses to demand lists in exactly those cases, so the two readings must agree.
    faults = _gate_faults(trust)
    result = _template(**_trust(trust), **REQUIRE_LISTS)
    assert (result.returncode == 0) is (faults == ()), (faults, result.stderr)
    if faults:
        assert "not single hosts" in result.stderr


@pytest.mark.parametrize("trust", CHART_IS_STRICTER)
def test_where_the_chart_is_stricter_it_refuses(trust: str) -> None:
    assert _gate_faults(trust) == ()
    result = _template(**_trust(trust), **REQUIRE_LISTS)
    assert result.returncode != 0
    assert "not single hosts" in result.stderr


@pytest.mark.parametrize("switch", ["true", "1", "yes", "on", "t", "y", "TRUE"])
def test_every_value_the_application_reads_as_on_is_checked(switch: str) -> None:
    result = _template(
        **_trust("10.244.0.0/16"), **{"env.WEBHOOK_SOURCE_NETWORKS_REQUIRED": switch}
    )
    assert result.returncode != 0
    assert "not single hosts" in result.stderr


@pytest.mark.parametrize("switch", ["false", "0", "no", "off"])
def test_the_switch_off_renders_behind_wide_trust(switch: str) -> None:
    result = _template(
        **_trust("10.244.0.0/16"), **{"env.WEBHOOK_SOURCE_NETWORKS_REQUIRED": switch}
    )
    assert result.returncode == 0, result.stderr


def test_the_policy_can_admit_the_controller_pods_alone() -> None:
    spec = _policy(**{"networkPolicy.ingressPodLabels": {"app.kubernetes.io/name": "traefik"}})
    (peer,) = spec["ingress"][0]["from"]
    assert peer["namespaceSelector"]["matchLabels"] == {"kubernetes.io/metadata.name": "edge"}
    assert peer["podSelector"]["matchLabels"] == {"app.kubernetes.io/name": "traefik"}


# The ingress pinned as single addresses (ADR 0124 step 5b).

PINNED = {"ingressAddresses": ["10.244.1.5", "fd00::5/128"]}


def test_the_pinned_ingress_is_what_the_pod_trusts_and_lets_lists_be_required() -> None:
    docs = _all(PINNED, forwardedAllowIps="", **REQUIRE_LISTS)
    assert _env(docs)["web"]["FORWARDED_ALLOW_IPS"] == "10.244.1.5,fd00::5/128"


def test_the_pinned_ingress_is_the_only_way_in_when_the_policy_is_on() -> None:
    # No namespace labels are needed: the addresses are the peers, an ipBlock each.
    docs = _docs(PINNED, forwardedAllowIps="", **POLICY_ON)
    (rule,) = docs["NetworkPolicy"]["spec"]["ingress"]
    assert rule["from"] == [
        {"ipBlock": {"cidr": "10.244.1.5/32"}},
        {"ipBlock": {"cidr": "fd00::5/128"}},
    ]
    assert rule["ports"] == [{"port": 8000, "protocol": "TCP"}]


def test_without_pinned_addresses_the_policy_still_names_the_namespace() -> None:
    (peer,) = _policy()["ingress"][0]["from"]
    assert "ipBlock" not in peer
    assert peer["namespaceSelector"]["matchLabels"] == {"kubernetes.io/metadata.name": "edge"}


@pytest.mark.parametrize(
    ("values", "overrides", "refusal"),
    [
        (PINNED, {}, "set one"),  # forwardedAllowIps is also set
        ({"ingressAddresses": ["10.244.0.0/16"]}, {"forwardedAllowIps": ""}, "single addresses"),
        ({"ingressAddresses": ["traefik"]}, {"forwardedAllowIps": ""}, "single addresses"),
        ({"ingressAddresses": ["*"]}, {"forwardedAllowIps": ""}, "single addresses"),
        (PINNED, {"forwardedAllowIps": "", "allowAnyForwarder": "true"}, "set one"),
        (  # the policy's selectors would be ignored in silence
            {**PINNED, "networkPolicy.ingressPodLabels": {"app": "traefik"}},
            {"forwardedAllowIps": ""},
            "set one way",
        ),
    ],
)
def test_the_ingress_is_named_one_way_and_as_single_addresses(
    values: dict[str, object], overrides: dict[str, str], refusal: str
) -> None:
    result = _template(values, **overrides)
    assert result.returncode != 0
    assert refusal in result.stderr


# The cluster updater (ADR 0114 point 12).

UPDATER_ON = {"updater.enabled": "true"}
PULL_SECRET = {"imagePullSecrets": [{"name": "ghcr-pull"}]}
SCRIPT = CHART / "files" / "updater.py"
TAG_SIGNER = (
    "https://github.com/3Corners-Labs/OpenPlanner/.github/workflows/main.yml@refs/tags/v0.7.0"
)
MAIN_SIGNER = (
    "https://github.com/3Corners-Labs/OpenPlanner/.github/workflows/main.yml@refs/heads/main"
)


def _updater(json_values: dict[str, object] | None = None, **overrides: str) -> dict[str, dict]:  # type: ignore[type-arg]
    return _docs(json_values, **{**UPDATER_ON, **overrides})


def _updater_pod(json_values: dict[str, object] | None = None, **overrides: str) -> dict:  # type: ignore[type-arg]
    cron = _updater(json_values, **overrides)["CronJob"]
    return cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def _updater_env(json_values: dict[str, object] | None = None, **overrides: str) -> dict[str, str]:
    container = _updater_pod(json_values, **overrides)["containers"][0]
    return {e["name"]: e.get("value", "") for e in container["env"]}


def test_without_the_updater_the_chart_has_no_account_and_no_cronjob() -> None:
    kinds = {d["kind"] for d in _all()}
    assert kinds.isdisjoint({"CronJob", "ServiceAccount", "Role", "RoleBinding", "ConfigMap"})


def test_the_updater_keeps_the_release_one_pod_without_a_token() -> None:
    docs = _updater()
    deployment = docs["Deployment"]["spec"]
    assert deployment["replicas"] == 1
    assert deployment["strategy"] == {"type": "Recreate"}
    assert deployment["template"]["spec"]["automountServiceAccountToken"] is False
    assert docs["PersistentVolumeClaim"]["spec"]["accessModes"] == ["ReadWriteOnce"]


def test_the_updater_runs_one_at_a_time_under_its_own_account() -> None:
    cron = _updater()["CronJob"]["spec"]
    assert cron["concurrencyPolicy"] == "Forbid"
    assert cron["jobTemplate"]["spec"]["backoffLimit"] == 0
    pod = cron["jobTemplate"]["spec"]["template"]["spec"]
    assert pod["serviceAccountName"] == "t-updater"
    assert pod["automountServiceAccountToken"] is True
    assert _updater()["ServiceAccount"]["automountServiceAccountToken"] is False


def test_a_run_ends_before_the_application_calls_it_stalled() -> None:
    # UPDATE_STALLED_MINUTES defaults to 120: the longest run, at the highest bounds, stays below.
    deadline = _updater(
        **{"updater.healthTimeoutSeconds": "900", "updater.jobTimeoutSeconds": "900"}
    )["CronJob"]["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"]
    assert deadline < 120 * 60


def test_the_updater_container_keeps_the_images_hardening() -> None:
    pod = _updater_pod()
    assert pod["securityContext"]["runAsUser"] == 10001
    context = pod["containers"][0]["securityContext"]
    assert context["readOnlyRootFilesystem"] is True
    assert context["allowPrivilegeEscalation"] is False
    assert context["capabilities"] == {"drop": ["ALL"]}


def test_on_openshift_the_updater_also_leaves_its_ids_to_the_platform() -> None:
    # restricted-v2 refuses a Job's pod that names its own uid or fsGroup, as it does the app's.
    pod = _updater_pod(**OPENSHIFT)
    for field in FIXED_IDS:
        assert field not in pod["securityContext"]
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    for container in pod["containers"]:
        for field in FIXED_IDS:
            assert field not in container["securityContext"]


def test_the_updaters_rights_are_namespaced_and_name_this_deployment() -> None:
    docs = _updater()
    assert "ClusterRole" not in {d["kind"] for d in _all(None, **UPDATER_ON)}
    rules = docs["Role"]["rules"]
    deployments = next(r for r in rules if r["resources"] == ["deployments"])
    assert deployments["resourceNames"] == ["t"]
    assert "delete" not in deployments["verbs"]
    resources = {resource for rule in rules for resource in rule["resources"]}
    assert resources == {"deployments", "pods", "pods/exec", "jobs"}, "never Secrets or roles"
    assert all("*" not in rule["verbs"] for rule in rules)
    binding = docs["RoleBinding"]
    assert binding["roleRef"] == {
        "apiGroup": "rbac.authorization.k8s.io",
        "kind": "Role",
        "name": "t-updater",
    }


def test_the_updater_script_is_the_one_in_the_chart() -> None:
    assert _updater()["ConfigMap"]["data"]["updater.py"] == SCRIPT.read_text().rstrip("\n")
    assert _updater_pod()["containers"][0]["command"] == ["python", "/updater/updater.py"]


def test_the_tools_are_pinned_by_digest_and_mounted_read_only() -> None:
    pod = _updater_pod()
    volumes = {v["name"]: v for v in pod["volumes"]}
    for tool in ("kubectl", "cosign"):
        reference = volumes[tool]["image"]["reference"]
        assert re.fullmatch(r"[a-z0-9./-]+:v[0-9.]+@sha256:[0-9a-f]{64}", reference), reference
    mounts = {m["name"]: m for m in pod["containers"][0]["volumeMounts"]}
    assert mounts["kubectl"]["readOnly"]
    assert mounts["cosign"]["readOnly"]


@pytest.mark.parametrize(
    ("candidates", "accepted", "refused"),
    [
        ("false", [TAG_SIGNER], [MAIN_SIGNER]),
        ("true", [TAG_SIGNER, MAIN_SIGNER], []),
    ],
)
def test_only_images_signed_by_the_main_workflow_are_accepted(
    candidates: str, accepted: list[str], refused: list[str]
) -> None:
    identity = _updater_env(**{"updater.signer.candidates": candidates})["CERT_IDENTITY_REGEXP"]
    pattern = re.compile(identity)
    assert all(pattern.fullmatch(signer) for signer in accepted)
    others = [
        *refused,
        TAG_SIGNER.replace("OpenPlanner", "OpenPlanner-fork"),
        TAG_SIGNER.replace("main.yml", "release.yml"),
        TAG_SIGNER.replace("github.com", "githubXcom"),
        TAG_SIGNER + "-evil",
    ]
    assert not any(pattern.search(signer) for signer in others)


def test_a_signer_that_is_no_repository_is_refused() -> None:
    result = _template(**{**UPDATER_ON, "updater.signer.repository": ".*"})
    assert result.returncode != 0
    assert "updater.signer.repository" in result.stderr


def test_the_updater_reads_the_registry_with_the_pull_secret() -> None:
    env = _updater_env(PULL_SECRET)
    assert env["DOCKER_CONFIG"] == "/registry"
    assert env["UPDATE_IMAGE"] == "ghcr.io/3corners-labs/openplanner-public"
    secret = next(v for v in _updater_pod(PULL_SECRET)["volumes"] if v["name"] == "registry")
    assert secret["secret"]["secretName"] == "ghcr-pull"
    assert secret["secret"]["items"] == [{"key": ".dockerconfigjson", "path": "config.json"}]
    assert "DOCKER_CONFIG" not in _updater_env()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("updater.healthTimeoutSeconds", "59"),
        ("updater.healthTimeoutSeconds", "901"),
        ("updater.jobTimeoutSeconds", "901"),
    ],
)
def test_the_updaters_timeouts_stay_within_their_bounds(key: str, value: str) -> None:
    result = _template(**{**UPDATER_ON, key: value})
    assert result.returncode != 0
    assert key in result.stderr


def test_with_a_network_policy_nothing_may_reach_the_updater() -> None:
    policies = [
        d
        for d in _all(INGRESS_NAMESPACE, **{**UPDATER_ON, **POLICY_ON})
        if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == "t-updater"
    ]
    (spec,) = [p["spec"] for p in policies]
    assert spec["ingress"] == []
    assert spec["policyTypes"] == ["Ingress"]
    assert spec["podSelector"]["matchLabels"]["app.kubernetes.io/name"] == "openplanner-updater"


def test_with_egress_the_updater_reaches_only_its_listed_destinations() -> None:
    values = {
        **INGRESS_NAMESPACE,
        "networkPolicy.egress.enabled": True,
        "networkPolicy.egress.to": [PROVIDER],
    }
    result = _template(values, **{**UPDATER_ON, **POLICY_ON})
    assert result.returncode != 0
    assert "updater.egressTo is required" in result.stderr
    api = {"cidr": "10.96.0.1/32", "ports": [443]}
    docs = _all({**values, "updater.egressTo": [api]}, **{**UPDATER_ON, **POLICY_ON})
    spec = next(
        d["spec"]
        for d in docs
        if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == "t-updater"
    )
    dns, *rest = spec["egress"]
    assert {port["port"] for port in dns["ports"]} == {53}
    assert "ipBlock" not in dns["to"][0]
    assert rest == [
        {"to": [{"ipBlock": {"cidr": "10.96.0.1/32"}}], "ports": [{"port": 443, "protocol": "TCP"}]}
    ]


def test_the_updaters_jobs_are_closed_to_the_network() -> None:
    # They carry the application's Secrets and volume and work on the local database only.
    values = {
        **INGRESS_NAMESPACE,
        "networkPolicy.egress.enabled": True,
        "networkPolicy.egress.to": [PROVIDER],
        "updater.egressTo": [{"cidr": "10.96.0.1/32", "ports": [443]}],
    }
    spec = next(
        d["spec"]
        for d in _all(values, **{**UPDATER_ON, **POLICY_ON})
        if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == "t-updater-jobs"
    )
    assert spec["policyTypes"] == ["Ingress", "Egress"]
    assert spec["ingress"] == []
    assert spec["egress"] == []
    labels = spec["podSelector"]["matchLabels"]
    assert labels == {
        "app.kubernetes.io/name": "openplanner-update-job",
        "app.kubernetes.io/instance": "t",
    }
    script = (CHART / "files" / "updater.py").read_text()
    assert '"app.kubernetes.io/name": "openplanner-update-job"' in script, "the Jobs carry it"


def test_without_a_cluster_the_render_takes_the_image_from_the_values() -> None:
    # The live Deployment's updater annotations are read with `lookup`, which `helm template`
    # does not have; the trial on a cluster checks that path (docs/kubernetes.md).
    pod = _updater()["Deployment"]["spec"]["template"]["spec"]
    assert {c["image"] for c in pod["containers"]} == {
        "ghcr.io/3corners-labs/openplanner-public:0.4.0"
    }
