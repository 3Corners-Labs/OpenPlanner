"""OpenPlanner cluster updater (ADR 0114 point 12): the host updater's work on Kubernetes.

Run by the chart's CronJob, in the application image (for Python and httpx only: nothing of
``app`` is imported), with ``kubectl`` and ``cosign`` mounted read-only from their own images.
It carries out the update requests a superuser makes in the portal, or the worker files itself
(``UPDATE_AUTO_APPLY``), exactly as ``scripts/updater/openplanner-update.sh`` does on a host. The
application never touches the cluster: it only stores requests, and this updater talks to it
through ``python -m app.cli`` inside the ``web`` container (``kubectl exec``).

    update   resolve <image>:<version> to its digest -> cosign verify that digest -> upgrade
             path (the new image's MIN_UPGRADE_FROM, ADR 0116) -> record the previous image
             and Alembic revision -> maintenance on -> backup -> Deployment on the digest ->
             rolled out and ready?
               yes: report succeeded, maintenance off
               no:  scale to 0, restore the backup in a Job, end all admin sessions, previous
                    image, scale to 1 -> report rolled_back, maintenance off
    restore  (within 24 h of an update) maintenance on -> backup -> scale to 0 -> alembic
             downgrade <previous revision> in a Job of the newer image -> previous image, scale
             to 1 -> ready?
               yes: report succeeded, maintenance off
               no:  restore the backup, newer image again -> report rolled_back

Only a digest that ``cosign verify`` accepted for the configured signer ever reaches the
Deployment (ADR 0006): the updater pins ``<image>@sha256:...``, never a tag. There is no switch
to skip the check.

The state a restore needs (previous image, revision and version, the newer image) is kept in
annotations on the Deployment itself, so a restored database never carries it and no other
object or right is needed. ``openplanner.nl/running-image`` and ``running-version`` record what
the updater runs, so the chart keeps that image on a later ``helm upgrade`` (``_helpers.tpl``).

Everything that comes from the cluster or the container is data, never code: it is checked
against the patterns below before use and passed as list arguments, never through a shell.
"""

import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

import httpx

VERSION_RE = re.compile(r"^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(-rc\.[0-9]{1,4})?$")
STOP_RE = re.compile(r"^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$")
REVISION_RE = re.compile(r"^[0-9A-Za-z_]{1,32}$")
REPOSITORY_RE = re.compile(r"^[a-z0-9.-]+(:[0-9]{1,5})?/[a-z0-9._/-]+$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
IMAGE_RE = re.compile(r"^[a-z0-9.:/_-]+(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]{64})?$")
ID_RE = re.compile(r"^[0-9]{1,9}$")

PREFIX = "openplanner.nl/"
STATE_KEYS = ("previous-image", "previous-revision", "previous-version", "newer-image")
FIELD_MANAGER = "openplanner-updater"
ACTOR = "host-updater"
"""How the application audits this updater: the one name every version knows (ADR 0038)."""

MANIFESTS = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)


def log(message: str) -> None:
    """Write one line to the pod's log (no personal data passes through here)."""
    sys.stderr.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {message}\n")


@cache
def runnable(path: str, scratch: str) -> str:
    """Return a path ``path``'s program can be started from.

    The tools come from image volumes, which a cluster may mount ``noexec``: such a program is
    copied once per run into ``scratch`` (the pod's own volume) and started from there.
    """
    if not scratch:
        return path
    path = shutil.which(path) or path
    if os.access(path, os.X_OK):
        return path
    os.makedirs(scratch, mode=0o700, exist_ok=True)
    copy = os.path.join(scratch, os.path.basename(path))
    shutil.copyfile(path, copy)
    os.chmod(copy, 0o500)  # noqa: S103 - the updater's own copy, read and run by itself only
    return copy


def version_key(version: str) -> tuple[int, ...]:
    """Return the sort key of ``X.Y.Z`` (a stop is never a candidate)."""
    return tuple(int(part) for part in version.split("."))


@dataclass(frozen=True)
class Config:
    """What the CronJob hands the updater through its environment.

    Attributes:
        namespace: The release's namespace (downward API).
        deployment: The release's Deployment.
        image: The repository releases are taken from: ``<image>:<version>``.
        identity: The signer's certificate identity, a regular expression (ADR 0006).
        issuer: The OIDC issuer of that identity.
        health_timeout: Seconds a new version may take to be rolled out and ready.
        job_timeout: Seconds a restore or downgrade Job may take.
        kubectl: Path of the kubectl binary.
        cosign: Path of the cosign binary.
        docker_config: Directory of a ``config.json`` with registry credentials, if any.
        tools_dir: Where a tool that cannot run from its volume is copied; empty: never.
    """

    namespace: str
    deployment: str
    image: str
    identity: str
    issuer: str = "https://token.actions.githubusercontent.com"
    health_timeout: int = 300
    job_timeout: int = 600
    kubectl: str = "kubectl"
    cosign: str = "cosign"
    docker_config: str = ""
    tools_dir: str = ""

    def tool(self, path: str) -> str:
        """Return where the tool at ``path`` is started from (see ``runnable``)."""
        return runnable(path, self.tools_dir)

    @classmethod
    def from_env(cls, env: dict[str, str]) -> "Config":
        """Read the configuration; a missing or malformed value stops the updater.

        Raises:
            SystemExit: when a required value is missing or the image is no repository.
        """
        try:
            config = cls(
                namespace=env["UPDATER_NAMESPACE"],
                deployment=env["UPDATER_DEPLOYMENT"],
                image=env["UPDATE_IMAGE"],
                identity=env["CERT_IDENTITY_REGEXP"],
                health_timeout=int(env["HEALTH_TIMEOUT"]),
                job_timeout=int(env["JOB_TIMEOUT"]),
                kubectl=env.get("KUBECTL", "kubectl"),
                cosign=env.get("COSIGN", "cosign"),
                docker_config=env.get("DOCKER_CONFIG", ""),
                tools_dir=env.get("TOOLS_DIR", ""),
            )
        except (KeyError, ValueError) as error:
            raise SystemExit(f"updater configuration incomplete: {error}") from error
        if not REPOSITORY_RE.fullmatch(config.image) or not config.identity.startswith("^"):
            raise SystemExit("updater configuration invalid: UPDATE_IMAGE or the identity")
        return config


Runner = Callable[[Sequence[str], str | None], subprocess.CompletedProcess[str]]


def run(args: Sequence[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command without a shell and return what it did; never raises on a failure."""
    return subprocess.run(  # noqa: S603 - fixed binaries, validated list arguments
        list(args), input=stdin, capture_output=True, text=True, check=False, timeout=3600
    )


class RegistryError(Exception):
    """The registry gave no usable answer: no such tag, no access, or content that lies."""


class Registry:
    """The release image's registry: a tag's digest and an image's configuration.

    Reads only: a ``HEAD`` or ``GET`` of a manifest and a ``GET`` of the configuration blob,
    with the pull secret's credentials when the repository is private. Everything fetched by
    digest is checked against that digest, as ``docker pull`` does; the signature check is
    cosign's, never this class's. Every failure is a ``RegistryError``.
    """

    def __init__(self, config: Config, client: httpx.Client) -> None:
        """Keep the configuration and the HTTP client (its transport is faked in tests)."""
        self._config = config
        self._client = client
        self._host, self._path = config.image.split("/", 1)
        self._token: str | None = None

    def _basic(self) -> tuple[str, str] | None:
        """Return the pull secret's user and password for this registry, if it has them."""
        if not self._config.docker_config:
            return None
        try:
            with open(os.path.join(self._config.docker_config, "config.json")) as file:
                auths = json.load(file).get("auths", {})
        except (OSError, ValueError):
            return None
        entry = auths.get(self._host) or auths.get(f"https://{self._host}") or {}
        if entry.get("username") and entry.get("password"):
            return str(entry["username"]), str(entry["password"])
        if entry.get("auth"):
            user, _, password = base64.b64decode(entry["auth"]).decode().partition(":")
            return user, password
        return None

    def _authorize(self, challenge: str) -> None:
        """Fetch a bearer token for the challenge of a ``401`` (Docker registry token flow)."""
        fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = fields.get("realm", "")
        if not realm.startswith("https://"):
            raise RegistryError("registry token realm is not https")
        params = {"service": fields.get("service", ""), "scope": f"repository:{self._path}:pull"}
        # The pull secret is for this registry: a realm on another host gets no credentials
        # (an anonymous token, which is enough for a public package).
        same_host = httpx.URL(realm).host == httpx.URL(f"https://{self._host}").host
        answer = self._client.get(realm, params=params, auth=self._basic() if same_host else None)
        answer.raise_for_status()
        body = answer.json()
        if not isinstance(body, dict):
            raise RegistryError("the token answer is no object")
        self._token = str(body.get("token") or body.get("access_token") or "")

    def _get(self, url: str, accept: str, method: str = "GET") -> httpx.Response:
        """Request ``url`` once, then once more with a token after a ``401``."""
        try:
            for _ in range(2):
                headers = {"Accept": accept}
                if self._token:
                    headers["Authorization"] = f"Bearer {self._token}"
                answer = self._client.request(method, url, headers=headers, follow_redirects=True)
                if answer.status_code != 401:
                    answer.raise_for_status()
                    return answer
                self._authorize(answer.headers.get("www-authenticate", ""))
            answer.raise_for_status()
        except (httpx.HTTPError, ValueError) as error:
            raise RegistryError(type(error).__name__) from error
        return answer

    def _fetch(self, kind: str, digest: str) -> Any:
        """Return the JSON of a manifest or blob, after checking its bytes against ``digest``."""
        if not DIGEST_RE.fullmatch(digest):
            raise RegistryError("no digest")
        accept = MANIFESTS if kind == "manifests" else "*/*"
        content = self._get(f"https://{self._host}/v2/{self._path}/{kind}/{digest}", accept).content
        if f"sha256:{hashlib.sha256(content).hexdigest()}" != digest:
            raise RegistryError(f"{kind} content does not match its digest")
        try:
            return json.loads(content)
        except ValueError as error:
            raise RegistryError(f"{kind} is no JSON") from error

    def digest(self, tag: str) -> str:
        """Return the digest the tag points to now (the image's index or manifest)."""
        url = f"https://{self._host}/v2/{self._path}/manifests/{tag}"
        found = self._get(url, MANIFESTS, "HEAD").headers.get("docker-content-digest", "")
        if not DIGEST_RE.fullmatch(found):
            raise RegistryError("no digest")
        return found

    def environment(self, digest: str) -> dict[str, str]:
        """Return the environment in the configuration of the image at ``digest``.

        An index is followed to the manifest of this node's architecture (linux).
        """
        try:
            manifest = self._fetch("manifests", digest)
            if "manifests" in manifest:
                arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), "amd64")
                chosen = next(
                    item["digest"]
                    for item in manifest["manifests"]
                    if item.get("platform", {}).get("os") == "linux"
                    and item.get("platform", {}).get("architecture") == arch
                )
                manifest = self._fetch("manifests", str(chosen))
            blob = self._fetch("blobs", str(manifest["config"]["digest"]))
            pairs = [str(line).partition("=") for line in blob.get("config", {}).get("Env") or []]
        except (KeyError, TypeError, AttributeError, StopIteration) as error:
            raise RegistryError("the image's manifest is not as expected") from error
        return {name: value for name, _, value in pairs}


class UpdaterError(Exception):
    """A step failed in a way the updater reports as ``updater_error``."""


@dataclass
class Cluster:
    """The release's Deployment and the ``web`` container, through ``kubectl``.

    Attributes:
        config: The updater's configuration.
        runner: Runs a command (faked in tests).
        sleep: Waits between two looks (faked in tests).
        clock: Monotonic seconds (faked in tests).
    """

    config: Config
    runner: Runner = run
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic

    def kubectl(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        """Run ``kubectl`` in the release's namespace."""
        return self.runner(
            [self.config.tool(self.config.kubectl), "-n", self.config.namespace, *args], stdin
        )

    def app(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``python -m app.cli ARGS`` in the running ``web`` container."""
        return self.kubectl(
            "exec", f"deploy/{self.config.deployment}", "-c", "web", "--",
            "python", "-m", "app.cli", *args,
        )  # fmt: skip

    def web(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run a command in the running ``web`` container."""
        return self.kubectl("exec", f"deploy/{self.config.deployment}", "-c", "web", "--", *args)

    def deployment(self) -> dict[str, Any]:
        """Return the Deployment as the API server has it.

        Raises:
            UpdaterError: when it cannot be read.
        """
        done = self.kubectl("get", "deployment", self.config.deployment, "-o", "json")
        if done.returncode != 0:
            raise UpdaterError("the Deployment cannot be read")
        try:
            found = json.loads(done.stdout)
        except ValueError as error:
            raise UpdaterError("the Deployment is no JSON") from error
        if not isinstance(found, dict):
            raise UpdaterError("the Deployment is no object")
        return found

    def pod_spec(self) -> dict[str, Any]:
        """Return a copy of the Deployment's pod template spec.

        Raises:
            UpdaterError: when the Deployment has no ``web`` container.
        """
        try:
            spec: dict[str, Any] = self.deployment()["spec"]["template"]["spec"]
            next(c for c in spec["containers"] if c["name"] == "web")
        except (KeyError, TypeError, StopIteration) as error:
            raise UpdaterError("the Deployment has no web container") from error
        return spec

    def image(self) -> str:
        """Return the image the ``web`` container runs now."""
        return str(next(c["image"] for c in self.pod_spec()["containers"] if c["name"] == "web"))

    def scaled_down(self) -> bool:
        """Whether the Deployment is at 0 and no pod of it holds the volume any more."""
        try:
            if self.deployment().get("spec", {}).get("replicas") != 0:
                return False
            return self._no_pods(self._selector())
        except (UpdaterError, AttributeError):
            return False

    def _selector(self) -> str:
        """Return the label selector of the Deployment's pods.

        Raises:
            UpdaterError: when the Deployment has no selector.
        """
        try:
            labels = self.deployment()["spec"]["selector"]["matchLabels"]
            return ",".join(f"{key}={value}" for key, value in sorted(labels.items()))
        except (KeyError, TypeError, AttributeError) as error:
            raise UpdaterError("the Deployment has no selector") from error

    def _no_pods(self, selector: str) -> bool:
        """Whether no pod matches ``selector`` (an unanswered question counts as some)."""
        done = self.kubectl("get", "pods", "-l", selector, "-o", "name")
        return done.returncode == 0 and not done.stdout.strip()

    def annotations(self) -> dict[str, str]:
        """Return the updater's annotations on the Deployment, without the prefix."""
        found = self.deployment()["metadata"].get("annotations") or {}
        return {k[len(PREFIX) :]: v for k, v in found.items() if k.startswith(PREFIX)}

    def patch(
        self,
        image: str | None = None,
        replicas: int | None = None,
        annotations: dict[str, str | None] | None = None,
    ) -> None:
        """Change the containers' image, the replicas or the annotations in one patch.

        An annotation set to ``None`` is removed.

        Raises:
            UpdaterError: when the API server refuses the patch.
        """
        body: dict[str, Any] = {}
        if annotations:
            body["metadata"] = {"annotations": {PREFIX + k: v for k, v in annotations.items()}}
        spec: dict[str, Any] = {}
        if replicas is not None:
            spec["replicas"] = replicas
        if image is not None:
            containers = [{"name": "web", "image": image}, {"name": "worker", "image": image}]
            spec["template"] = {"spec": {"containers": containers}}
        if spec:
            body["spec"] = spec
        done = self.kubectl(
            "patch", "deployment", self.config.deployment, "--type=strategic",
            f"--field-manager={FIELD_MANAGER}", "-p", json.dumps(body),
        )  # fmt: skip
        if done.returncode != 0:
            raise UpdaterError("the Deployment cannot be patched")

    def ready(self) -> bool:
        """Wait until the Deployment's new pod is rolled out and ready, or the time is up."""
        done = self.kubectl(
            "rollout", "status", f"deployment/{self.config.deployment}",
            f"--timeout={self.config.health_timeout}s",
        )  # fmt: skip
        return done.returncode == 0

    def serving(self) -> bool:
        """Whether the Deployment runs a pod and it is rolled out and ready."""
        try:
            if (self.deployment().get("spec", {}).get("replicas") or 0) < 1:
                return False
        except (UpdaterError, AttributeError):
            return False
        return self.ready()

    def stopped(self) -> bool:
        """Scale to 0 and wait until no pod of the release holds the volume any more."""
        self.patch(replicas=0)
        selector = self._selector()
        deadline = self.clock() + self.config.health_timeout
        while True:
            if self._no_pods(selector):
                return True
            if self.clock() >= deadline:
                return False
            self.sleep(5)

    def job(self, name: str, image: str, steps: Sequence[Sequence[str]]) -> bool:
        """Run ``steps`` one after another in a Job on the release's volume; return success.

        The Job's pod is the ``web`` container of the Deployment's own pod template (its
        settings, secrets, volume and hardening) with ``image`` and each step's command; it
        carries no label the Service or the Deployment selects. Only while the Deployment is
        scaled to 0: the volume has one writer.
        """
        template = self.pod_spec()
        web = next(c for c in template["containers"] if c["name"] == "web")
        for key in ("ports", "startupProbe", "readinessProbe", "livenessProbe", "lifecycle"):
            web.pop(key, None)
        containers = [
            {**web, "name": f"step-{index}", "image": image, "command": list(step), "args": []}
            for index, step in enumerate(steps)
        ]
        pod = {
            **template,
            "restartPolicy": "Never",
            "initContainers": containers[:-1],
            "containers": containers[-1:],
        }
        labels = {
            "app.kubernetes.io/name": "openplanner-update-job",
            "app.kubernetes.io/instance": self.config.deployment,
        }
        manifest = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": name, "labels": labels},
            "spec": {
                "backoffLimit": 0,
                "activeDeadlineSeconds": self.config.job_timeout,
                "ttlSecondsAfterFinished": 86400,
                "template": {"metadata": {"labels": labels}, "spec": pod},
            },
        }
        self.kubectl("delete", "job", name, "--ignore-not-found", "--wait=true")
        if self.kubectl("create", "-f", "-", stdin=json.dumps(manifest)).returncode != 0:
            log(f"job {name}: could not be created")
            return False
        deadline = self.clock() + self.config.job_timeout + 60
        while True:
            done = self.kubectl("get", "job", name, "-o", "json")
            if done.returncode == 0:
                try:
                    status = json.loads(done.stdout).get("status") or {}
                except (ValueError, AttributeError):
                    status = {}
                if status.get("succeeded"):
                    return True
                if status.get("failed"):
                    log(f"job {name}: failed (kubectl -n {self.config.namespace} logs job/{name})")
                    return False
            if self.clock() >= deadline:
                log(f"job {name}: no outcome in time")
                return False
            self.sleep(5)


class Updater:
    """Claims one request and carries it out (the host updater's flow, on a cluster)."""

    def __init__(self, config: Config, cluster: Cluster, registry: Registry) -> None:
        """Keep the configuration, the cluster and the registry."""
        self.config = config
        self.cluster = cluster
        self.registry = registry
        self.maintenance_reason: str | None = None

    # The application, through the running web container. None of these fail the run: an
    # older version may lack a command, and a rollback must still go on.

    def report(self, request: str, status: str, reason: str = "") -> None:
        """Record the outcome in the portal.

        When a failed restore leaves the Deployment at 0 there is no container to run the
        command in: the outcome is then recorded by a Job on the volume, so the portal shows
        ``restore_failed`` once the application is started again, not a stall.
        """
        command = ["update-report", request, status, *([reason] if reason else [])]
        recorded = self.cluster.app(*command).returncode == 0
        if not recorded and self.cluster.scaled_down():
            try:
                image = self.cluster.image()
                recorded = self.ours(image) and self.cluster.job(
                    f"{self.config.deployment}-update-{request}-report",
                    image,
                    [["python", "-m", "app.cli", *command]],
                )
            except UpdaterError:
                recorded = False
        note = "" if recorded else " (could not be recorded in the portal)"
        log(f"request {request}: {status} {reason}{note}")

    def step(self, request: str, step: str) -> None:
        """Record the step that starts (ADR 0048)."""
        self.cluster.app("update-progress", request, step)
        log(f"request {request}: {step}")

    def maintenance(self, state: str, reason: str = "update") -> None:
        """Switch maintenance mode (ADR 0038) on or off."""
        done = self.cluster.app("maintenance", state, "--reason", reason, "--by", ACTOR)
        self.maintenance_reason = reason if state == "on" else None
        log(f"maintenance {state}" + ("" if done.returncode == 0 else ": could not be switched"))

    def recover(self) -> None:
        """After an error: end this run's maintenance if a version serves, else leave it on.

        A version that is rolled out and ready serves its own schema (a migration runs in one
        transaction), so visitors need not wait for an operator; with no pod ready, maintenance
        stays on as after ``restore_failed``.
        """
        if self.maintenance_reason and self.cluster.serving():
            self.maintenance("off", self.maintenance_reason)

    def ours(self, image: str) -> bool:
        """Whether ``image`` is a release of the configured repository (by digest or tag)."""
        return bool(IMAGE_RE.fullmatch(image)) and (
            image.startswith(f"{self.config.image}@sha256:")
            or image.startswith(f"{self.config.image}:")
        )

    # The two actions.

    def switch(self, image: str, version: str) -> None:
        """Run ``image`` (a digest reference) and remember it for the chart."""
        self.cluster.patch(
            image=image,
            replicas=1,
            annotations={"running-image": image, "running-version": version},
        )

    def put_back(self, request: str, backup: str, image: str, version: str) -> bool:
        """Restore ``backup`` with ``image`` stopped, end every admin session, run ``image``.

        Every session is ended because a restored database may bring back sessions that ended
        after the backup (ADR 0098 point 10).
        """
        if not self.cluster.stopped():
            return False
        restored = self.cluster.job(
            f"{self.config.deployment}-update-{request}-restore",
            image,
            [
                ["python", "-m", "app.cli", "restore-db", backup],
                ["python", "-m", "app.cli", "sessions", "end-all", "--reason", "restore"],
            ],
        )
        if not restored:
            return False
        self.switch(image, version)
        return self.cluster.ready()

    def upgrade_path_refused(self, target: str, digest: str) -> bool:
        """Whether the new image's stop (ADR 0116 point 6) refuses this database.

        A stop applies only to a target above it; a stop that is no version is a refusal.
        """
        stop = self.registry.environment(digest).get("MIN_UPGRADE_FROM", "")
        if not stop:
            return False
        if not STOP_RE.fullmatch(stop):
            return True
        release = target.split("-", 1)[0]
        if version_key(stop) >= version_key(release):
            return False
        done = self.cluster.app(
            "upgrade-path-check", "--image-version", target, "--stop", stop
        )  # fmt: skip
        return done.returncode != 0

    def update(self, request: str, target: str, current: str) -> None:
        """Update to ``target``; on an unhealthy start, return to the backup and old image."""
        previous = self.cluster.image()
        backup = f"request-{request}"
        self.step(request, "pulling")
        try:
            digest = self.registry.digest(target)
        except RegistryError as error:
            log(f"request {request}: {target} not found ({error})")
            self.report(request, "failed", "image_not_found")
            return
        reference = f"{self.config.image}@{digest}"
        self.step(request, "verifying")
        verified = self.cluster.runner(
            [
                self.config.tool(self.config.cosign), "verify", reference,
                "--certificate-identity-regexp", self.config.identity,
                "--certificate-oidc-issuer", self.config.issuer,
            ],
            None,
        )  # fmt: skip
        if verified.returncode != 0:
            self.report(request, "failed", "signature_invalid")
            return
        try:
            refused = self.upgrade_path_refused(target, digest)
        except RegistryError as error:
            log(f"request {request}: the upgrade stop cannot be read ({error})")
            refused = True
        if refused:
            self.report(request, "failed", "upgrade_path_required")
            return
        self.step(request, "backing_up")
        revision = self.cluster.web("alembic", "current").stdout.split(" ", 1)[0].strip()
        if not REVISION_RE.fullmatch(revision) or not self.ours(previous):
            self.report(request, "failed", "backup_failed")
            return
        self.maintenance("on")
        if self.cluster.app("backup-db", backup).returncode != 0:
            self.report(request, "failed", "backup_failed")
            self.maintenance("off")
            return
        state = dict(zip(STATE_KEYS, (previous, revision, current, reference), strict=True))
        self.cluster.patch(annotations=dict(state))
        log(f"request {request}: {current} -> {target} ({reference})")
        self.step(request, "starting")
        self.switch(reference, target)
        if self.cluster.ready():
            self.report(request, "succeeded")
            self.maintenance("off")
            return
        log(f"request {request}: {target} did not become ready; rolling back")
        self.step(request, "rolling_back")
        if self.put_back(request, backup, previous, current):
            self.report(request, "rolled_back", "health_check_failed")
            self.maintenance("off")
        else:
            self.report(request, "failed", "restore_failed")
        self.forget()

    def forget(self) -> None:
        """Remove the restore state: after a rollback there is nothing to return to."""
        try:
            self.cluster.patch(annotations=dict.fromkeys(STATE_KEYS))
        except UpdaterError:
            log("the restore state could not be removed from the Deployment")

    def restore(self, request: str, target: str) -> None:
        """Return to the version the last update replaced, its schema taken down first."""
        state = self.cluster.annotations()
        previous, revision = state.get("previous-image", ""), state.get("previous-revision", "")
        newer, version = state.get("newer-image", ""), state.get("previous-version", "")
        running = state.get("running-version", "")
        if (
            version != target
            or not self.ours(previous)
            or not newer.startswith(f"{self.config.image}@sha256:")
            or not self.ours(newer)
            or not REVISION_RE.fullmatch(revision)
            or not VERSION_RE.fullmatch(running)
        ):
            self.report(request, "failed", "updater_error")
            return
        backup = f"request-{request}-restore"
        self.step(request, "backing_up")
        self.maintenance("on", "restore")
        if self.cluster.app("backup-db", backup).returncode != 0:
            self.report(request, "failed", "backup_failed")
            self.maintenance("off", "restore")
            return
        self.step(request, "migrating")
        down = self.cluster.stopped() and self.cluster.job(
            f"{self.config.deployment}-update-{request}-downgrade",
            newer,
            [["alembic", "downgrade", revision]],
        )
        if not down:
            # The downgrade runs in one transaction: the database is still the newer version's.
            self.switch(newer, running)
            ready = self.cluster.ready()
            self.report(request, "failed", "migration_failed")
            if ready:
                self.maintenance("off", "restore")
            else:
                log(f"request {request}: the newer version did not become ready again")
            return
        log(f"request {request}: back to {target} ({previous})")
        self.switch(previous, target)
        if self.cluster.ready():
            self.step(request, "starting")
            self.report(request, "succeeded")
            self.maintenance("off", "restore")
            self.forget()
            return
        log(f"request {request}: {target} did not become ready; returning to the newer version")
        self.step(request, "rolling_back")
        if self.put_back(request, backup, newer, running):
            self.report(request, "rolled_back", "health_check_failed")
            self.maintenance("off", "restore")
        else:
            self.report(request, "failed", "restore_failed")

    def once(self) -> int:
        """Prune old backups, claim one request and carry it out; return an exit code."""
        if self.cluster.app("backup-db", "--prune").returncode != 0:
            log("could not prune old backups")
        claim = self.cluster.app("update-claim")
        if claim.returncode != 0:
            log("could not ask for requests")
            return 1
        if not claim.stdout.strip():
            return 0
        parts = claim.stdout.split()
        if len(parts) != 4 or not ID_RE.fullmatch(parts[0]):
            log("unexpected claim from the container; ignored")
            return 1
        request, action, target, current = parts
        if not (VERSION_RE.fullmatch(target) and VERSION_RE.fullmatch(current)):
            self.report(request, "failed", "updater_error")
            return 1
        try:
            if action == "update":
                self.update(request, target, current)
            elif action == "restore":
                self.restore(request, target)
            else:
                self.report(request, "failed", "updater_error")
        except (UpdaterError, subprocess.SubprocessError) as error:
            log(f"request {request}: the updater stopped on an error ({error})")
            self.report(request, "failed", "updater_error")
            self.recover()
            return 1
        except Exception:
            # A fault of this script: the portal hears of it now, the pod log has the trace.
            self.report(request, "failed", "updater_error")
            self.recover()
            raise
        return 0


def main() -> int:
    """Run once, as the CronJob does every minute."""
    config = Config.from_env(dict(os.environ))
    with httpx.Client(timeout=30.0) as client:
        return Updater(config, Cluster(config), Registry(config, client)).once()


if __name__ == "__main__":
    sys.exit(main())
