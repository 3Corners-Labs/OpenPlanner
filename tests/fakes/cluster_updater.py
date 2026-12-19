"""A fake cluster and registry for the cluster updater (the chart's ``files/updater.py``).

``FakeKube`` answers the updater's ``kubectl`` and ``cosign`` calls from a small model of one
Deployment, its pod and its Jobs, and records every call with the image the Deployment ran at
that moment, so a test can assert what the updater did and in which order. ``registry`` is an
``httpx`` transport that serves the release tags as digests and each image's configuration.
"""

import hashlib
import importlib.util
import itertools
import json
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx

SCRIPT = Path(__file__).parents[2] / "deploy" / "helm" / "openplanner" / "files" / "updater.py"
NAMESPACE = "openplanner"
DEPLOYMENT = "openplanner"
REPOSITORY = "ghcr.io/acme/openplanner"
RUNNING = f"{REPOSITORY}:1.3.0"


def load_updater() -> ModuleType:
    """Import the chart's updater script as a module (it is a file of the chart, not a package)."""
    spec = importlib.util.spec_from_file_location("cluster_updater", SCRIPT)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha(content: bytes) -> str:
    return f"sha256:{hashlib.sha256(content).hexdigest()}"


def _config_blob(stop: str) -> bytes:
    env = ["PATH=/srv/.venv/bin"] + ([f"MIN_UPGRADE_FROM={stop}"] if stop else [])
    return json.dumps({"config": {"Env": env}}).encode()


def _manifest(stop: str) -> bytes:
    return json.dumps({"config": {"digest": _sha(_config_blob(stop))}, "layers": []}).encode()


def _index(version: str, stop: str) -> bytes:
    platforms = [
        {"digest": _sha(_manifest(stop)), "platform": {"os": "linux", "architecture": arch}}
        for arch in ("amd64", "arm64")
    ]
    return json.dumps({"manifests": platforms, "annotations": {"version": version}}).encode()


def digest_of(version: str, stop: str = "") -> str:
    """Return the digest of a release's image index, as a registry computes it."""
    return _sha(_index(version, stop))


def reference_of(version: str) -> str:
    """Return the digest reference the updater pins for ``version``."""
    return f"{REPOSITORY}@{digest_of(version)}"


def _container(name: str, image: str) -> dict[str, Any]:
    return {
        "name": name,
        "image": image,
        "command": ["sh", "-c", "alembic upgrade head && exec uvicorn"],
        "ports": [{"name": "http", "containerPort": 8000}],
        "readinessProbe": {"httpGet": {"path": "/readyz", "port": "http"}},
        "env": [{"name": "PUBLIC_BASE_URL", "value": "https://planner.example.nl"}],
        "volumeMounts": [{"name": "data", "mountPath": "/srv/data"}],
        "securityContext": {"readOnlyRootFilesystem": True},
    }


@dataclass
class FakeKube:
    """The Deployment, its pod, the app inside it and the Jobs, as ``kubectl`` sees them.

    Attributes:
        claim: What ``app.cli update-claim`` prints.
        revision: What ``alembic current`` prints.
        fail: Operations that exit 1: ``backup-db``, ``maintenance``, ``update-progress``,
            ``upgrade-path-check``, ``patch``, ``restore-job``, ``downgrade-job``,
            ``report-job``, ``exec``.
        unsigned: Digest references ``cosign verify`` refuses.
        unhealthy: Images whose rollout never becomes ready.
        lingering: A pod that does not go away when the Deployment is scaled to 0.
        annotations: The Deployment's annotations.
        calls: Every call as ``(argv, image running then)``.
        jobs: Every Job manifest created.
    """

    claim: str = ""
    revision: str = "0122_tasks (head)"
    fail: set[str] = field(default_factory=set)
    unsigned: set[str] = field(default_factory=set)
    unhealthy: set[str] = field(default_factory=set)
    lingering: bool = False
    image: str = RUNNING
    replicas: int = 1
    annotations: dict[str, str] = field(default_factory=dict)
    calls: list[tuple[list[str], str]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)

    def __call__(
        self, args: Sequence[str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Answer one command as the cluster would."""
        argv = list(args)
        self.calls.append((argv, self.image))
        if argv[0] == "cosign":
            return self._done(argv, 1 if argv[2] in self.unsigned else 0)
        assert argv[:3] == ["kubectl", "-n", NAMESPACE], argv
        rest = argv[3:]
        if rest[0] == "exec":
            return self._exec(argv, rest[rest.index("--") + 1 :])
        if rest[:2] == ["get", "deployment"]:
            return self._done(argv, 0, json.dumps(self.deployment()))
        if rest[:2] == ["patch", "deployment"]:
            return self._patch(argv, json.loads(rest[-1]))
        if rest[:2] == ["rollout", "status"]:
            ready = self.replicas == 1 and self.image not in self.unhealthy
            return self._done(argv, 0 if ready else 1)
        if rest[:2] == ["get", "pods"]:
            running = self.replicas or self.lingering
            return self._done(argv, 0, "pod/openplanner-1\n" if running else "")
        if rest[:2] == ["delete", "job"]:
            return self._done(argv, 0)
        if rest[:2] == ["create", "-f"]:
            assert stdin is not None
            self.jobs.append(json.loads(stdin))
            return self._done(argv, 0)
        if rest[:2] == ["get", "job"]:
            return self._job(argv, rest[2])
        raise AssertionError(f"unexpected kubectl call: {argv}")

    def deployment(self) -> dict[str, Any]:
        """Return the Deployment as ``kubectl get -o json`` prints it."""
        labels = {"app.kubernetes.io/name": "openplanner", "app.kubernetes.io/instance": "t"}
        return {
            "metadata": {"name": DEPLOYMENT, "annotations": dict(self.annotations)},
            "spec": {
                "replicas": self.replicas,
                "selector": {"matchLabels": labels},
                "template": {
                    "metadata": {"labels": labels},
                    "spec": {
                        "automountServiceAccountToken": False,
                        "securityContext": {"runAsUser": 10001},
                        "containers": [
                            _container("web", self.image),
                            _container("worker", self.image),
                        ],
                        "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "d"}}],
                    },
                },
            },
        }

    def app_calls(self) -> list[list[str]]:
        """Return the ``python -m app.cli`` commands run in the web container, in order."""
        return [argv[argv.index("app.cli") + 1 :] for argv, _ in self.calls if "app.cli" in argv]

    def reports(self) -> list[list[str]]:
        """Return the outcomes reported to the application."""
        return [call[1:] for call in self.app_calls() if call[0] == "update-report"]

    def steps(self) -> list[str]:
        """Return the steps reported to the application."""
        return [call[2] for call in self.app_calls() if call[0] == "update-progress"]

    def patches(self) -> list[dict[str, Any]]:
        """Return the bodies of every patch of the Deployment."""
        return [
            json.loads(argv[-1]) for argv, _ in self.calls if argv[3:5] == ["patch", "deployment"]
        ]

    def _done(
        self, argv: list[str], code: int, stdout: str = ""
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, code, stdout, "")

    def _exec(self, argv: list[str], command: list[str]) -> subprocess.CompletedProcess[str]:
        if self.replicas == 0 or "exec" in self.fail:
            return self._done(argv, 1)
        if command[:2] == ["alembic", "current"]:
            return self._done(argv, 0, self.revision + "\n")
        name = command[3]
        if name == "update-claim":
            return self._done(argv, 0, self.claim)
        failing = name if name != "backup-db" or "--prune" not in command else "prune"
        return self._done(argv, 1 if failing in self.fail else 0)

    def _patch(self, argv: list[str], body: dict[str, Any]) -> subprocess.CompletedProcess[str]:
        if "patch" in self.fail:
            return self._done(argv, 1)
        for key, value in body.get("metadata", {}).get("annotations", {}).items():
            if value is None:
                self.annotations.pop(key, None)
            else:
                self.annotations[key] = value
        spec = body.get("spec", {})
        self.replicas = spec.get("replicas", self.replicas)
        containers = spec.get("template", {}).get("spec", {}).get("containers", [])
        images = {c["image"] for c in containers}
        assert len(images) <= 1, "web and worker always run one image"
        if images:
            self.image = images.pop()
        return self._done(argv, 0)

    def _job(self, argv: list[str], name: str) -> subprocess.CompletedProcess[str]:
        kind = name.rsplit("-", 1)[-1] + "-job"
        status = {"failed": 1} if kind in self.fail else {"succeeded": 1}
        return self._done(argv, 0, json.dumps({"status": status}))


def job_commands(job: dict[str, Any]) -> list[list[str]]:
    """Return the commands of a Job's pod in the order they run (init containers first)."""
    pod = job["spec"]["template"]["spec"]
    return [c["command"] for c in [*pod.get("initContainers", []), *pod["containers"]]]


def job_images(job: dict[str, Any]) -> set[str]:
    """Return the images a Job's pod runs."""
    pod = job["spec"]["template"]["spec"]
    return {c["image"] for c in [*pod.get("initContainers", []), *pod["containers"]]}


@dataclass
class FakeRegistry:
    """The release registry: tags, their digests, each image's ``MIN_UPGRADE_FROM``.

    Content is addressed as in a real registry: a tag names the digest of an image index, the
    index the digests of its platform manifests, a manifest the digest of its configuration.

    Attributes:
        tags: The versions that exist.
        stop: ``MIN_UPGRADE_FROM`` in every image's configuration; empty: none.
        private: Whether a token, fetched with the pull secret's credentials, is required.
        lying: Serve a configuration whose bytes do not match the digest asked for.
        realm: The token service a ``401`` names.
        token_requests: The ``Authorization`` header of every token request.
    """

    tags: set[str] = field(default_factory=lambda: {"1.4.0", "1.4.0-rc.2"})
    stop: str = ""
    private: bool = False
    lying: bool = False
    realm: str = "https://ghcr.io/token"
    token_requests: list[str] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        """Return the transport an ``httpx.Client`` of the updater uses."""
        return httpx.MockTransport(self._handle)

    def _content(self) -> dict[str, bytes]:
        blob = _config_blob(self.stop)
        found = {_sha(blob): blob + (b" " if self.lying else b"")}
        found[_sha(_manifest(self.stop))] = _manifest(self.stop)
        for tag in self.tags:
            found[digest_of(tag, self.stop)] = _index(tag, self.stop)
        return found

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            self.token_requests.append(request.headers.get("authorization", ""))
            return httpx.Response(200, json={"token": "t0ken"})
        if self.private and request.headers.get("authorization") != "Bearer t0ken":
            challenge = f'Bearer realm="{self.realm}",service="ghcr.io"'
            return httpx.Response(401, headers={"www-authenticate": challenge})
        path = request.url.path
        prefix = "/v2/acme/openplanner/"
        assert path.startswith(prefix), path
        kind, _, ref = path[len(prefix) :].partition("/")
        if kind == "manifests" and not ref.startswith("sha256:"):
            if ref not in self.tags:
                return httpx.Response(404)
            return httpx.Response(200, headers={"docker-content-digest": digest_of(ref, self.stop)})
        content = self._content().get(ref)
        return httpx.Response(404) if content is None else httpx.Response(200, content=content)


def config(module: ModuleType, **overrides: Any) -> Any:
    """Return the updater's ``Config`` for the fake release, with ``overrides``."""
    values: dict[str, Any] = {
        "namespace": NAMESPACE,
        "deployment": DEPLOYMENT,
        "image": REPOSITORY,
        "identity": "^https://github\\.com/acme/openplanner/.+$",
        "kubectl": "kubectl",
        "cosign": "cosign",
    }
    return module.Config(**{**values, **overrides})


@contextmanager
def updater_for(
    module: ModuleType, kube: FakeKube, registry: FakeRegistry, **overrides: Any
) -> Iterator[Any]:
    """Yield an ``Updater`` wired to the fakes; waiting is instant, the clock moves 1 s a look."""
    settings = config(module, **overrides)
    ticks = itertools.count()
    cluster = module.Cluster(settings, kube, sleep=lambda _: None, clock=lambda: float(next(ticks)))
    with httpx.Client(transport=registry.transport()) as client:
        yield module.Updater(settings, cluster, module.Registry(settings, client))
