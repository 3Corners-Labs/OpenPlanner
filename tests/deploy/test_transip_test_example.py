"""The kick-start for a TransIP test cluster (ADR 0114 step 3a, ADR 0124 step 5a).

The files in ``deploy/kubernetes/transip-test/`` are examples an operator applies by hand; these
tests keep them in step with the chart and with the webhook contract: they render, only
``/webhooks/*`` is on the public host, and no edge list or trusted range admits everyone.
"""

import ipaddress
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
EXAMPLE = ROOT / "deploy" / "kubernetes" / "transip-test"
CHART = ROOT / "deploy" / "helm" / "openplanner"
HELM = shutil.which("helm")


def _load(name: str) -> list[dict]:  # type: ignore[type-arg]
    return [d for d in yaml.safe_load_all((EXAMPLE / name).read_text()) if d]


@pytest.mark.skipif(HELM is None, reason="helm is not installed")
def test_the_example_values_render_with_the_chart() -> None:
    assert HELM
    result = subprocess.run(  # noqa: S603
        [HELM, "template", "t", str(CHART), "-f", str(EXAMPLE / "values" / "openplanner.yaml")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    public = [
        rule
        for d in docs
        if d["kind"] == "Ingress"
        for rule in d["spec"]["rules"]
        if rule["host"] == "hooks.planner.example.nl"
    ]
    paths = [p["path"] for rule in public for p in rule["http"]["paths"]]
    assert paths
    assert all(p.startswith("/webhooks/") for p in paths)


def test_every_middleware_the_values_name_exists() -> None:
    names = {m["metadata"]["name"] for m in _load("manifests/middlewares.yaml")}
    values = (EXAMPLE / "values" / "openplanner.yaml").read_text()
    used = {
        ref.removeprefix("openplanner-").removesuffix("@kubernetescrd")
        for line in values.splitlines()
        if "router.middlewares:" in line
        for ref in line.split(":", 1)[1].strip().split(",")
    }
    assert used
    assert used <= names


def test_no_edge_list_admits_everyone() -> None:
    for middleware in _load("manifests/middlewares.yaml"):
        allow = middleware["spec"].get("ipAllowList")
        if allow is None:
            continue
        for entry in allow["sourceRange"]:
            assert ipaddress.ip_network(entry).prefixlen > 0, entry


def test_the_webhook_body_limit_is_the_applications() -> None:
    (limits,) = [
        m for m in _load("manifests/middlewares.yaml") if m["metadata"]["name"] == "webhook-limits"
    ]
    assert limits["spec"]["buffering"]["maxRequestBodyBytes"] == 64 * 1024


def test_the_controller_keeps_no_access_log_and_trusts_the_load_balancer_alone() -> None:
    (values,) = _load("values/traefik.yaml")
    assert values["accessLog"]["enabled"] is False
    for port in ("web", "websecure"):
        trusted = values["ports"][port]["proxyProtocol"]["trustedIPs"]
        assert trusted
        assert all(ipaddress.ip_network(r).prefixlen > 0 for r in trusted)
    assert values["ports"]["websecure"]["forwardedHeaders"] == {"trustedIPs": [], "insecure": False}
