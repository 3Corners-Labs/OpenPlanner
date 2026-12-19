# 0114. A Kubernetes trial: one replica, a Helm chart, updates by the cluster's own tooling

Status: accepted (2026-11-03), requested by the product owner for the 0.5.0 release
candidates. Partly built: steps 0 to 2a, 3a (the kick-start for a test cluster on TransIP) and 4
(the cluster updater of point 12); the trial on a cluster (3b) and the published chart (5) are
open. Extends ADR 0036 (scaling envelope: still one writer on one SQLite file) and
ADR 0108 (public images); sits beside ADR 0050 (the host installer) as a second way to run the
same signed images.
Note (2026-11-05): ADR 0116 point 9 withdraws the channel level `minor` of point 11 in favour of
the line pin `update_line`; the rest of point 11 stands.
Note (2026-11-08): ADR 0116 point 10 (built in #612) makes the public package hold every
release, patches included; point 9's "minor releases only" no longer holds.
Note (2026-11-16): ADR 0130 makes the chart run under OpenShift's `restricted-v2`; point 8's
"OpenShift" no longer holds.
Note (2026-12-18): the product owner chose a cluster updater over the notice of step 4: point 12
amends point 6 and the Kubernetes part of point 11, and step 4 builds it.

## Context

The product owner wants to try hosting OpenPlanner on Kubernetes, first on TransIP's managed
Kubernetes (<https://www.transip.nl/kubernetes/>), to host it externally without rebuilding it.
Horizontal scaling is a later question (ADR 0036, possibly 0.6.0).

What TransIP states (page and knowledge base entry 6452, read 2026-11-03): a managed control
plane at no charge; nodes from a shared 1 vCPU / 1 GB class to a dedicated 32 vCPU class; block
storage through the classes `transip-fast-storage` (NVMe, the default) and `transip-big-storage`
(HDD) as `ReadWriteOnce` claims, in 1 GB steps, at most 15 volumes per node; a `LoadBalancer`
Service for exposure; data in the Netherlands. **Not stated, so to verify on the cluster:** an
ingress controller or cert-manager (the knowledge base shows only a `LoadBalancer` Service),
snapshots or backups of volumes, the Kubernetes versions offered, and the pod security level.

What the application is: `web` and `worker` share one SQLite file in WAL mode (ADR 0002, 0036).
SQLite has one writer per file, on local block storage; two pods on the file, even for the
seconds of a rolling update, risk a corrupted or locked database. The images already run as uid
10001 with a read-only root filesystem and dropped capabilities, read settings from the
environment and `X_FILE` files (ADR 0042 section 9), log JSON on stdout and answer `/healthz`
and `/readyz`. What does not carry over: the host installer and the host updater (systemd,
`docker compose`), the bundled HTTPS proxy (Caddy) and the bundled Keycloak.

## Decision

1. **One replica, always.** The chart has no `replicas` value; the Deployment is `replicas: 1`
   with `strategy: Recreate`, and `web` and `worker` are two containers of that one pod, so a
   `ReadWriteOnce` volume serves both. Scaling out is ADR 0036's work and not offered here.
2. **A Helm chart in `deploy/helm/openplanner/`**, plain Helm templates, no operator, no
   dependency on a chart repository. It sets the same hardening as `docker-compose.yml`
   (non-root, read-only root filesystem, no capabilities, no service-account token, a memory
   `/tmp`) and the same start command (`alembic upgrade head`, then `uvicorn`; only `web`
   migrates).
3. **Secrets as files.** The four bootstrap secrets come from a Secret the operator creates
   (`existingSecret`), mounted read-only and passed as `X_FILE`; no secret value is a chart
   value or sits in the pod's environment. Other settings are plain `env` values (class B).
4. **The proxy is the cluster's.** The chart brings an `Ingress` (and an optional
   `NetworkPolicy`) instead of Caddy. `forwardedAllowIps` is required: the ingress controller's
   pods, because `web` trusts `X-Forwarded-For` only from there (ADR 0030); `*` needs the
   explicit `allowAnyForwarder: true`. Between ingress and pod, HTTPS is available through
   `webTls` (ADR 0091 point 3); the decision whether the in-cluster hop must be encrypted in a
   given installation is recorded as the exception ADR 0091 asks for.
5. **The login is the organisation's own.** No bundled Keycloak on Kubernetes in this trial
   (ADR 0090 is for test and lab hosts): `OIDC_*` point at the organisation's provider.
6. **Updates are the cluster's, not the portal's.** `helm upgrade --set image.tag=X.Y.Z`
   (or `image.digest`), by hand, by CI or by a GitOps tool. The image signature is verified by
   the operator (`cosign verify`, runbook) or by an admission policy; the host updater does not
   exist here. The hourly release check may stay on (`UPDATE_REPOSITORY`) so the portal still
   shows that a newer version exists; its *Update now* button then creates a request nobody
   claims. Hiding that button on Kubernetes is a follow-up (step 4).
7. **Volume rules.** Block storage only, never network file storage for SQLite; the claim
   carries `helm.sh/resource-policy: keep`; size 5 Gi by default. The application's own backup
   (ADR 0029, 0036) is not enough on a cluster: the operator takes volume snapshots if the
   provider offers them, or copies the database with `python -m app.cli` (runbook), and tests a
   restore.
8. **Not supported here:** more than one replica, OpenShift (random uid, `Route`), the bundled
   Keycloak, the portal-managed certificate sources (ADR 0070), the internal CA (ADR 0112).
   Each needs its own step.
9. **The public images only give minor releases.** ADR 0108 publishes `vX.Y.0` only. A patch
   release (a security fix) is in the private package: a cluster that must follow patches needs
   a pull secret for it (`imagePullSecrets`), or ADR 0108 changes. The chart supports both.
10. **Everything is published, the administrator subscribes** (product owner, 2026-11-03).
    The chart goes to `oci://ghcr.io/<owner>/charts/openplanner` for every release candidate,
    patch and minor or major release, signed like the images; the choice of what to follow is
    the administrator's, not ours. A chart holds no personal data and no secret, so its package
    is public (ADR 0108's reason to limit images does not apply); the images it points to keep
    ADR 0108's visibility, so following candidates or patches needs a pull secret.
11. **The subscription is the update channel, with a third level.** `update_channel` (class C,
    ADR 0059, 0067: `release` or `rc`) gains `minor`, which follows `X.Y.0` only, so there are
    three levels: `minor` (minor and major releases), `release` (every release, patches
    included, the default) and `rc` (candidates too; not in production). The superuser sets it
    in the portal as today. On Kubernetes the portal does not apply the update but shows what
    the channel offers and the exact `helm upgrade` command for it (step 4). For a GitOps tool
    the same choice is a version range on the chart: `>=0.5.0-0` follows candidates, `~0.5.0`
    follows patches of one minor. A range that follows minor releases only cannot be written in
    semver, so for that level the portal's notice or a pinned version is the way.

12. **A cluster updater carries out the portal's requests** (product owner, 2026-12-18; amends
    point 6 and the Kubernetes part of point 11). With `updater.enabled` the chart adds a CronJob
    that does on the cluster what the host updater does on a host (ADR 0029, 0048, 0116 point 6):
    it claims the request through `python -m app.cli` in the `web` container, resolves the
    version's tag to its digest, verifies that digest with cosign against this repository's
    `main` workflow (release tags; with `updater.signer.candidates` also `refs/heads/main`, where
    candidates are signed, ADR 0067), checks the new image's upgrade stop, switches maintenance
    on, backs up, pins the Deployment to the verified digest and waits until it is rolled out and
    ready; otherwise it scales the Deployment to 0, restores the backup in a Job, ends every
    admin session and runs the previous image again. *Update now*, `UPDATE_AUTO_APPLY`,
    `UPDATE_WINDOW` and the restore within 24 hours work as on a host. The choices of step 4:
    - **A CronJob every minute**, one run at a time (`concurrencyPolicy: Forbid`), like the host
      updater's timer; a run that dies is ended by `update_stalled_minutes`, and its deadline
      stays below that setting's default.
    - **The Deployment's image is patched, never `helm upgrade`**: helm would need the chart and
      rights over every object of the release. The chart keeps the digest the updater chose on a
      later `helm upgrade` (`lookup` of the updater's annotations), unless `image.tag` names a
      newer release, so changing another value never takes the database back to an older version.
    - **The updater runs in the application image** (its Python and httpx; nothing of `app`
      runs), with `kubectl` and `cosign` mounted read-only from their official images, pinned by
      digest, as image volumes (Kubernetes 1.35 or later). No image of our own to build and sign.
    - **Least rights, namespaced**: a Role on this Deployment (get, watch, patch), pods (read,
      exec) and Jobs (create, read, delete); no Secrets, no cluster scope, and the only pod of the
      release with an API token is the updater's. Exec and Jobs reach every pod and Secret of the
      namespace, as any updater that may change the image can: OpenPlanner gets a namespace of
      its own.
    - **The state for a restore** is kept in annotations on the Deployment, not on the volume a
      restore replaces.
    - **No volume snapshot** by the updater: the application's backup on the volume, as on a host;
      a snapshot before a minor release stays the operator's (point 7).
    - **No value switches the signature check off.** An admission policy (*Signed images only*)
      stays the second check at the door. What the registry serves by digest (manifests, the
      configuration with the upgrade stop) is checked against that digest, and a restore runs
      only images of `image.repository` (the newer one by digest).
    - **The updater's Jobs** (restore, downgrade, and recording an outcome while no pod runs) are
      the `web` container without ports or probes; with `networkPolicy.enabled` nothing reaches
      them and, with egress on, they reach nothing.
    Off by default: without it, point 6 stands as written.

## Settings

None in the application. The chart values are deployment parameters (class B, ADR 0042: tied
to where the installation runs): `image.*`, `publicBaseUrl`, `forwardedAllowIps`, `env`,
`existingSecret`, `persistence.*`, `ingress.*`, `webTls.*`, `networkPolicy.*`, `resources.*`.
Step 4, as point 12 amends it, adds no application setting (the channel level `minor` was
withdrawn by ADR 0116 point 9, and *Update now* works, so no deployment shape hides it); it adds
the chart values `updater.*`, class B: `enabled` (default off), `schedule` (every minute),
`healthTimeoutSeconds` (300, bounds 60–900), `jobTimeoutSeconds` (600, bounds 60–900),
`signer.repository` (`3Corners-Labs/OpenPlanner`) and `signer.candidates` (off: release tags
only), `registrySecret` (default the first pull secret), `kubectl` and `cosign` (images pinned by
digest), `resources` and `egressTo`. Defaults are in `deploy/helm/openplanner/values.yaml`; the three that must be set (`image.tag`
or `digest`, `publicBaseUrl`, `existingSecret`, with `forwardedAllowIps`) fail the render when
missing, so nothing runs on a guess.

**Fixed on purpose:** one replica and the `Recreate` strategy (a second writer corrupts SQLite);
uid 10001 and the read-only root filesystem (the image's own contract); the probe paths. For the
updater: the signature check itself and the OIDC issuer of the signer (no value skips them); the
Role's rules; the run's deadline, derived from the two timeouts (four waits for the pods and
three Jobs plus ten minutes, below the default `update_stalled_minutes` at the highest bounds);
the plumbing of the CronJob and its Jobs: a missed start is skipped after 120 s, the last run and
three failed runs are kept, a run for an hour and a restore Job for a day, the updater looks every
5 s, a command may take an hour and a registry answer 30 s.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted; TransIP facts read | #495 | merged |
| 1 | `deploy/helm/openplanner/` chart, rendering tests | #495 | merged |
| 2 | `docs/kubernetes.md`: install, upgrade, backup, TransIP notes; `docs/install.md` pointer | #495 | merged |
| 2a | Outbound rules in the NetworkPolicy (`networkPolicy.egress`), no ingress-nginx default (retired in March 2026); `docs/kubernetes.md`: *Signed images only* (the admission policy of ADR 0116 step 9), *Outbound traffic*, backups on the volume and snapshots instead of a copy to a laptop, TransIP notes from its published facts (PROXY protocol, snapshot class, no dual-stack, open questions) | #536 | merged |
| 3a | The kick-start for the trial: Traefik values with the TransIP load balancer's PROXY protocol and no access log, cert-manager issuers and certificates, the edge's middlewares, the chart's values for a test cluster with public webhooks (`deploy/kubernetes/transip-test/`); validated by rendering and `kubeconform`; *A test cluster on TransIP with public webhooks* in `docs/kubernetes.md` | #925 | merged |
| 3b | Trial on TransIP: ingress and certificates, volume snapshot, a real upgrade and a restore; findings written into `docs/kubernetes.md` (a person with a cluster) | | planned |
| 4 | The cluster updater of point 12 (it replaces the deployment-shape notice; `minor` withdrawn by ADR 0116): `templates/updater.yaml` (CronJob, ServiceAccount, Role, RoleBinding, ConfigMap, NetworkPolicy), `files/updater.py`, the image kept by `lookup` in `_helpers.tpl`, `updater.*` values; `tests/deploy/test_k8s_updater.py`, `tests/deploy/test_helm_chart.py`; *The cluster updater* in `docs/kubernetes.md`, runbook | #928 | merged |
| 5 | The chart published as an OCI artifact for every candidate and release, signed, package set to Public once (`helm install oci://ghcr.io/...`); the chart's `appVersion` and default tag follow the release | | planned |

## Consequences

- A second way to run the same signed images, with the same data model and the same one-writer
  limit. High availability is not on offer: a node failure means the pod restarts elsewhere
  once the volume detaches, which can take minutes.
- The chart is tested by rendering (`helm lint`, `helm template`), not by a cluster in CI.
  Step 3 is where a real cluster tests it; until then it is a trial.
- Nothing in `app/` changes in this decision.
- With the updater (point 12) a cluster updates itself from the portal, and an update costs the
  same few minutes without service as on a host, plus the image pull after the old pod is gone.
  The updater's account can change what runs in the namespace; a namespace of OpenPlanner's own
  keeps that power to OpenPlanner. Nothing in `app/` changes for it either: the claim, the steps
  and the report are the host updater's.
