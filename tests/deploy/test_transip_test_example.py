"""The kick-start for a TransIP test cluster (ADR 0114 step 3a, ADR 0124 step 5a).

The files in ``deploy/kubernetes/transip-test/`` are examples an operator applies by hand; these
tests keep them in step with the chart and with the webhook contract: they render, only
``/webhooks/*`` is on the public host, port 80 refuses machine paths, and no edge list or trusted
range admits everyone.
"""

import ipaddress
from pathlib import Path

import yaml

from app.domain.inbound_gate import MAX_BODY_BYTES
from app.domain.public_address import INSTANCE_PATH
from tests.deploy.helm_render import ROOT, documents, needs_helm, render

EXAMPLE = ROOT / "deploy" / "kubernetes" / "transip-test"
MIDDLEWARES = "traefik.ingress.kubernetes.io/router.middlewares"


def _load(path: Path) -> list[dict]:  # type: ignore[type-arg]
    return [d for d in yaml.safe_load_all(path.read_text()) if d]


def _manifests(kind: str) -> list[dict]:  # type: ignore[type-arg]
    found = [d for path in sorted((EXAMPLE / "manifests").glob("*.yaml")) for d in _load(path)]
    return [d for d in found if d["kind"] == kind]


def _ingresses() -> list[dict]:  # type: ignore[type-arg]
    rendered = documents(render("-f", str(EXAMPLE / "values" / "openplanner.yaml")))
    return [d for d in rendered if d["kind"] == "Ingress"]


@needs_helm
def test_the_public_host_serves_webhooks_only() -> None:
    paths = [
        p["path"]
        for ingress in _ingresses()
        for rule in ingress["spec"]["rules"]
        if rule["host"] == "hooks.planner.example.nl"
        for p in rule["http"]["paths"]
    ]
    assert paths
    # Beside the webhooks only the address check's one exact path (ADR 0086).
    assert all(p.startswith("/webhooks/") or p == INSTANCE_PATH for p in paths)


@needs_helm
def test_every_ingress_is_served_on_https_only() -> None:
    for ingress in _ingresses():
        annotations = ingress["metadata"].get("annotations", {})
        assert annotations.get("traefik.ingress.kubernetes.io/router.entrypoints") == "websecure"


@needs_helm
def test_every_middleware_the_ingresses_name_exists() -> None:
    names = {m["metadata"]["name"] for m in _manifests("Middleware")}
    used = {
        ref.strip().removeprefix("openplanner-").removesuffix("@kubernetescrd")
        for ingress in _ingresses()
        for ref in ingress["metadata"].get("annotations", {}).get(MIDDLEWARES, "").split(",")
        if ref.strip()
    }
    assert used
    assert used <= names


def _admits_everyone(ranges: list[str]) -> bool:
    """Return whether the ranges together cover a whole address family, not one by one."""
    networks = [ipaddress.ip_network(r) for r in ranges]
    for version in (4, 6):
        family = [n for n in networks if n.version == version]
        if any(n.prefixlen == 0 for n in ipaddress.collapse_addresses(family)):  # type: ignore[type-var]
            return True
    return False


def test_two_halves_of_a_family_admit_everyone() -> None:
    assert _admits_everyone(["0.0.0.0/1", "128.0.0.0/1"])
    assert _admits_everyone(["::/1", "8000::/1", "192.0.2.0/24"])
    assert not _admits_everyone(["0.0.0.0/1", "192.0.2.0/24"])


def test_no_edge_list_admits_everyone() -> None:
    for middleware in _manifests("Middleware"):
        allow = middleware["spec"].get("ipAllowList")
        if allow is not None:
            assert not _admits_everyone(allow["sourceRange"]), middleware["metadata"]["name"]


def test_the_webhook_body_limit_is_the_applications() -> None:
    (limits,) = [m for m in _manifests("Middleware") if m["metadata"]["name"] == "webhook-limits"]
    assert limits["spec"]["buffering"]["maxRequestBodyBytes"] == MAX_BODY_BYTES
    assert limits["spec"]["buffering"]["memRequestBodyBytes"] == MAX_BODY_BYTES


def test_machine_paths_over_plain_http_are_refused_not_redirected() -> None:
    (route,) = _manifests("IngressRoute")
    assert route["spec"]["entryPoints"] == ["web"]
    (rule,) = route["spec"]["routes"]
    assert "PathPrefix(`/webhooks`)" in rule["match"]
    assert "PathPrefix(`/api`)" in rule["match"]
    (refuse,) = [m for m in _manifests("Middleware") if m["metadata"]["name"] == "refuse"]
    assert [m["name"] for m in rule["middlewares"]] == ["refuse"]
    # An Ingress router's priority is the length of its rule, far below this one.
    assert rule["priority"] >= 10_000
    allow = refuse["spec"]["ipAllowList"]
    assert allow["rejectStatusCode"] == 403
    assert all(
        ipaddress.ip_network(r).subnet_of(ipaddress.ip_network("192.0.2.0/24"))
        for r in allow["sourceRange"]
    )
    # The redirect is the lowest router on port 80, so this route and the ACME challenge win.
    (values,) = _load(EXAMPLE / "values" / "traefik.yaml")
    assert values["ports"]["web"]["http"]["redirections"]["entryPoint"]["priority"] == 1


def test_the_controller_keeps_no_access_log_and_trusts_the_load_balancer_alone() -> None:
    (values,) = _load(EXAMPLE / "values" / "traefik.yaml")
    assert values["accessLog"]["enabled"] is False
    for port in ("web", "websecure"):
        trusted = values["ports"][port]["proxyProtocol"]["trustedIPs"]
        assert trusted
        assert not _admits_everyone(trusted)
    assert values["ports"]["websecure"]["forwardedHeaders"] == {"trustedIPs": [], "insecure": False}
