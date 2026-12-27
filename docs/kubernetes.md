# OpenPlanner on Kubernetes (trial, ADR 0114)

A second way to run the same signed images: one pod on a Kubernetes cluster, installed with a
Helm chart. Meant for hosting OpenPlanner externally without a server of your own. It is a
**trial**: written against the Kubernetes API and TransIP's published facts, and tested by
rendering the chart; the first real cluster run is step 3 of the ADR.

> On OpenStack without a cluster? One virtual machine with the host installation is the simpler
> route: `docs/openstack.md`.

## What you get, and what you do not

- One pod with `web` and `worker` on one volume. **One replica, never more**: the database is a
  single SQLite file with one writer. A node failure restarts the pod elsewhere after the volume
  detaches (minutes). For availability beyond that, see ADR 0036.
- The cluster's own ingress and certificates instead of the bundled Caddy.
- The login of your own identity provider (`OIDC_*`); the bundled Keycloak is for hosts
  (`docs/install.md`).
- Updates with `helm upgrade`, not from the portal's *Updates* page.

## What you need

- A cluster with a default `ReadWriteOnce` block storage class (TransIP: `transip-fast-storage`),
  an ingress controller and, for HTTPS, cert-manager or a certificate of your own. Use a
  maintained controller, for example Traefik: the Kubernetes project retired ingress-nginx in
  March 2026, and it gets no security fixes any more. TransIP includes no controller (*TransIP
  notes* below). The ingress keeps no access log and writes no request line to its error log:
  paths carry management tokens (as the runbook asks of every reverse proxy of your own).
- `kubectl` and Helm 3, and the chart from this repository (`deploy/helm/openplanner`).
- A public name for the installation, DNS pointing at the ingress, and the settings of
  `.env.example` for production: the login, the mail server, `PUBLIC_BASE_URL`.
- The image: the public package `ghcr.io/3corners-labs/openplanner-public` has every release:
  the minor releases from `0.4.0` and the patches from the first patch after ADR 0116 step 6
  (ADR 0108, ADR 0116 point 10). Only a release candidate is in the private package
  `ghcr.io/3corners-labs/openplanner` alone: for one, create an image pull secret with a token
  that has `read:packages` and set `imagePullSecrets`.

## Install

1. Create a namespace and the Secret with the four secrets (generate them; never reuse a value):

   ```sh
   kubectl create namespace openplanner
   kubectl -n openplanner create secret generic openplanner-secrets \
     --from-literal=SETTINGS_ENCRYPTION_KEY="$(openssl rand -base64 48)" \
     --from-literal=MANAGEMENT_TOKEN_KEY="$(openssl rand -base64 48)" \
     --from-literal=SESSION_SECRET="$(openssl rand -base64 48)" \
     --from-literal=OIDC_CLIENT_SECRET='<the client secret from your identity provider>'
   ```

   Back these four values up apart from the database: without `SETTINGS_ENCRYPTION_KEY` the
   stored integration secrets cannot be read (runbook).

   The chart mounts the Secret at `/run/secrets` with `defaultMode: 0400` and passes each key
   as `X_FILE`. Because the pod sets `fsGroup`, the kubelet adds group-read and gives the files
   to that group, so inside the pod they show as `-r--r----- root 10001`. The application
   accepts that: group-read is allowed when the file's group is the process's own group, and
   the chart runs the containers with `runAsGroup` equal to `fsGroup`. Any other group bit, or
   any bit for others, still logs `settings.secret_file_readable` at start-up (ADR 0042 §9).

2. Write a values file (`openplanner.values.yaml`):

   ```yaml
   image:
     tag: "0.4.0"            # or digest: sha256:...
   publicBaseUrl: https://planner.example.nl
   existingSecret: openplanner-secrets
   forwardedAllowIps: 10.244.0.0/16     # the ingress controller's pods, not the whole cluster
   env:
     ENVIRONMENT: prod
     OIDC_DISCOVERY_URL: https://login.example.nl/.well-known/openid-configuration
     OIDC_CLIENT_ID: openplanner-admin
     SMTP_HOST: smtp.example.nl
     SMTP_PORT: "587"
     MAIL_FROM: OpenPlanner <planner@example.nl>
   ingress:
     className: traefik
     host: planner.example.nl
     tlsSecretName: openplanner-tls       # filled by cert-manager
     annotations:
       cert-manager.io/cluster-issuer: letsencrypt
   persistence:
     size: 5Gi
     storageClass: transip-fast-storage   # leave empty for the cluster's default
   networkPolicy:
     enabled: true
     ingressNamespaceLabels:              # the controller's namespace; required, no default
       kubernetes.io/metadata.name: traefik
   ```

   Find the right `forwardedAllowIps` with
   `kubectl -n <the controller's namespace> get pods -o wide` (the pods' addresses) or the pod
   CIDR. Limiting the way out as well is *Outbound traffic* below.

3. Install and check:

   ```sh
   helm install openplanner deploy/helm/openplanner -n openplanner -f openplanner.values.yaml
   kubectl -n openplanner rollout status deployment/openplanner
   kubectl -n openplanner exec deploy/openplanner -c web -- python -m app.cli version
   ```

   The first start runs the database migrations; the pod becomes ready when `/readyz` answers.
   Then open `https://<host>/admin/`. What to do next (organisations, groups, integrations) is in
   `docs/runbook.md`.

## Secrets from a secret manager (ADR 0133)

The chart reads its secrets only through `existingSecret` (*Install*, step 1) and hands each key
to the application as a file (`X_FILE`). The application does not know where the Secret came
from, so anything that fills it works: a central secret manager that rotates the values, audits
who reads them and keeps them out of a manifest in Git. The operator that does this on
Kubernetes and OpenShift is the External Secrets Operator, which has providers for Vault and
OpenBao, AWS Secrets Manager, Azure Key Vault, Google Secret Manager and others. Install it and
a `SecretStore` for your provider as its documentation says; this page covers what OpenPlanner
needs of the Secret.

```yaml
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: openplanner-secrets
  namespace: openplanner
spec:
  refreshInterval: 1h
  secretStoreRef: {kind: SecretStore, name: central-vault}   # in this namespace, yours
  target:
    name: openplanner-secrets        # the name of `existingSecret`
    creationPolicy: Orphan           # the Secret stays if this object is ever removed
  data:
    - {secretKey: SETTINGS_ENCRYPTION_KEY, remoteRef: {key: openplanner-bootstrap/prod, property: settings_encryption_key}}
    - {secretKey: MANAGEMENT_TOKEN_KEY,    remoteRef: {key: openplanner-bootstrap/prod, property: management_token_key}}
    - {secretKey: SESSION_SECRET,          remoteRef: {key: openplanner-bootstrap/prod, property: session_secret}}
    - {secretKey: OIDC_CLIENT_SECRET,      remoteRef: {key: openplanner-bootstrap/prod, property: oidc_client_secret}}
```

What goes wrong most often:

- **The value is the file's content, bare.** Store each value without a line break and do not
  wrap it in a template that adds one. The application removes one line feed (and a carriage
  return before it) at the end of the file, nothing else.
- **The Secret has to exist before the pods can start.** `helm install` renders, but the pods
  wait in `ContainerCreating` until `openplanner-secrets` exists. Check
  `kubectl -n openplanner get externalsecret` for `SecretSynced` first.
- **A changed value reaches the application at its next start, and any start picks up what the
  manager holds at that moment.** The kubelet updates the mounted file after a refresh, but the
  process reads its secrets once, at start. For a planned change: force a sync (annotate the
  ExternalSecret with `force-sync=$(date +%s)`), see `SecretSynced` with a new refresh time, and
  only then restart `web` and `worker` together (`kubectl -n openplanner rollout restart
  deployment/openplanner`). Two deployments on different values cannot open what the other
  sealed. An unplanned pod restart does the same with whatever the manager holds, so a new
  `SETTINGS_ENCRYPTION_KEY` there without `SETTINGS_ENCRYPTION_KEY_PREVIOUS` locks the stored
  secrets until it is put back. Keep that value in its own object with a tight ACL and no
  rotation schedule, or pin its version (`remoteRef.version` for a versioned engine).
- **A rotation of `SETTINGS_ENCRYPTION_KEY` needs two more keys for a while.** Add
  `SETTINGS_ENCRYPTION_KEY_PREVIOUS` (and, for the management link key,
  `MANAGEMENT_TOKEN_KEY_PREVIOUS`) to the `data` list above and to `secretKeys` in the values
  file (a `helm upgrade`), then follow *Rotating secrets* in `docs/runbook.md`.
- **The operations client (ADR 0159) needs one more key.** Add `OPERATIONS_CLIENT_SECRET` to the
  Secret and to `secretKeys`, and set `AGENT_API_ENABLED: "true"` and
  `OPERATIONS_CLIENT_NETWORKS` under `env`. A new value works after a restart of `web`.
- **Scope the store.** A namespaced `SecretStore` (as above) with a role bound to the
  `openplanner` namespace keeps other namespaces from reading the same path. A
  `ClusterSecretStore` needs `conditions` for the same. Keep the bootstrap secrets under their
  own prefix or mount, apart from anything an installation later reads at run time.
- **Do not let the manager and a person both own a value.** Once the manager fills the Secret,
  nobody edits it with `kubectl`: the next refresh overwrites it.

A pod that mounts the manager directly (the Secrets Store CSI driver, the Vault Agent
injector), a key service that holds the settings key, and the secrets an organisation's
administrator types in the portal are ADR 0133 (steps 2 to 4) and ADR 0134.

To try any of this against a real store, the repository has one of its own for tests: OpenBao as
a separate service, on a developer's machine as the compose profile `secret-store`
(`deploy/secret-store/README.md`) and on the TransIP test cluster (`deploy/kubernetes/transip-test/
README.md`, *A test store for secrets*). Its policies, in `deploy/secret-store/policies/`, are the
policy text for a real store: the application reads under `openplanner/` only, the bootstrap
secrets live under `openplanner-bootstrap/`, the pod may only decrypt with the settings key and read its version and
the operator may wrap and rewrap it.

## Upgrade

```sh
helm upgrade openplanner deploy/helm/openplanner -n openplanner -f openplanner.values.yaml \
  --set image.tag=0.5.0
```

With Helm 4, pass `--reset-then-reuse-values` instead of `--reuse-values` when you upgrade
without the full values file: `--reuse-values` misses the defaults a newer chart adds, and the
upgrade fails on a value it does not know (`.Values.openshift.enabled`, for one). Helm 4 applies
server-side, which conflicts with the field manager `openplanner-updater` on the containers'
`image`; add `--force-conflicts`. That is safe: the cluster updater writes the image with
`kubectl patch` and keeps working afterwards.

The pod is replaced (`Recreate`): a few minutes without service, as the database is migrated by
the new version. Before a minor version, take a volume snapshot or copy of the database (below).
Verify the signature of what you deploy (`docs/runbook.md`, *Verifying the image signature*; for
public images, *As an outsider*), preferably by digest, or let the cluster refuse what is not
signed (*Signed images only*).

To know when to upgrade: the release page on GitHub, or `UPDATE_REPOSITORY` in `env`
(`3Corners-Labs/OpenPlanner`) so the portal shows that a newer version exists. Its *Update now*
button applies the update only with the cluster updater on (below); without it the request waits
for nobody and the portal says so after ten minutes. A GitOps tool (Argo CD, Flux) can follow the
chart and the image tag instead; that is yours to set up, not shipped.

With the cluster updater on, the updater chose the running version: a `helm upgrade` that changes
another value keeps the digest it runs (the chart reads it from the Deployment's annotations), and
only an `image.tag` that names a newer release moves the version by hand. To go back to the values'
version on purpose, use *Restore* in the portal within 24 hours: it takes the schema down first.
Switching the updater off does not: the values' older image would then start on a database the
newer version migrated, and `web` refuses to start on a revision it does not know. Past those 24
hours, going back means a backup of before the update (*Backup and restore*).

## The cluster updater

The portal's *Update now*, and the updates the worker files itself (`UPDATE_AUTO_APPLY`,
`UPDATE_WINDOW`), are carried out on a cluster by a CronJob of the chart (ADR 0114 point 12), as
the host updater does on a Docker host:

1. it claims the request (`python -m app.cli update-claim` in the `web` container);
2. *pulling*: it resolves `<image.repository>:<version>` to its digest in the registry;
3. *verifying*: `cosign verify` of that digest against this repository's `main` workflow, and the
   new image's upgrade stop (ADR 0116 point 6); an image that fails is never run;
4. *backing up*: maintenance on, `backup-db request-<id>` on the volume;
5. *starting*: the Deployment's `web` and `worker` run `<image.repository>@sha256:…`, and the
   updater waits until the new pod is rolled out and ready (`updater.healthTimeoutSeconds`);
6. not ready in time: *rolling back*, the Deployment is scaled to 0, a Job puts the backup back
   and ends every admin session, and the previous image runs again; the portal shows
   `rolled_back`.

*Restore* in the portal (24 hours after an update) takes the schema down in a Job of the newer
image and runs the previous one, the same way.

Switch it on in the values:

```yaml
updater:
  enabled: true
  signer:
    candidates: false   # true on a test cluster that follows release candidates (rc channel)
imagePullSecrets:
  - name: ghcr-pull     # the private package (candidates, patches); also read by the updater
```

and set `UPDATE_REPOSITORY` in `env` so there is something to update to. What it needs:

- **Kubernetes 1.35 or later**, with image volumes: `kubectl` and `cosign` are mounted read-only
  from their official images, pinned by digest in `values.yaml`; the updater itself runs in the
  application image. A runtime that mounts those volumes `noexec` is handled: the updater copies
  the tool to its own scratch volume first.
- **A namespace of OpenPlanner's own.** The updater's Role names this Deployment for its patches,
  but `pods/exec` and Jobs reach every pod and Secret of the namespace. Another application in the
  same namespace (an identity provider, for example) is then within its reach.
- **Outbound**: the API server, the registry with the address it sends blob downloads to (for
  GHCR `pkg-containers.githubusercontent.com`; without it the upgrade stop cannot be read and the
  update is refused as `upgrade_path_required`) and Sigstore's trust root
  (`tuf-repo-cdn.sigstore.dev`), on 443. With `networkPolicy.egress.enabled`, list them in
  `updater.egressTo`; nothing may connect to the updater, and its Jobs reach nothing at all.
- **`update_stalled_minutes` above the run's deadline** (the CronJob's `activeDeadlineSeconds`,
  63 minutes at the default timeouts). Set lower, the portal may call a run stalled that is
  still working.

Follow a run:

```sh
kubectl -n openplanner get cronjob,jobs -l app.kubernetes.io/instance=openplanner
kubectl -n openplanner logs job/<the newest openplanner-updater-…>
kubectl -n openplanner get deploy openplanner -o jsonpath='{.metadata.annotations}'
```

The log names every step and the outcome; the portal shows the same steps. A restore or downgrade
Job (`openplanner-update-<id>-restore`, `-downgrade`) is kept for a day with its log, and so is
`-report`: when a failed restore leaves no pod running, a Job records the outcome so that the
portal shows `restore_failed` once the application runs again (unless a backup from before that
record is put back: then it ends as `updater_stalled`). Before a
minor release, a volume snapshot (*Backup and restore*) stays yours: the updater's backup lives on
the same volume.

## Signed images only

On a host, the updater verifies every image before it runs (ADR 0006), and so does the cluster
updater (*The cluster updater*). An image deployed by hand or by another tool passes no updater,
so let the cluster check at the door as well: an admission policy that refuses a pod whose image is not signed by
the `main` workflow of this repository. The identity is the installer's for its `production`
mode (`scripts/install.sh`, `identity_regexp`): release tags only. A test cluster that follows
release candidates also accepts `refs/heads/main`, as test and lab hosts do (ADR 0067).

With the Sigstore policy-controller installed, label the namespace
(`kubectl label namespace openplanner policy.sigstore.dev/include=true`) and apply:

```yaml
apiVersion: policy.sigstore.dev/v1beta1
kind: ClusterImagePolicy
metadata:
  name: openplanner-signed
spec:
  mode: warn                      # enforce once the checks below pass
  images:
    - glob: "ghcr.io/3corners-labs/openplanner**"
  authorities:
    - keyless:
        url: https://fulcio.sigstore.dev
        identities:
          - issuer: https://token.actions.githubusercontent.com
            subjectRegExp: '^https://github\.com/3Corners-Labs/OpenPlanner/\.github/workflows/main\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$'
      ctlog:
        url: https://rekor.sigstore.dev
```

Kyverno's `verifyImages` rule takes the same issuer and subject. Either way:

- **Not yet run on a cluster** (ADR 0114 step 3): it follows the controller's documented
  resources; check it before you rely on it.
- CI signs with cosign 3, in the newer Sigstore bundle format (the reason a host needs cosign 3,
  runbook *When the host says the signature is invalid*). Use a policy-controller or Kyverno
  version that verifies that format; an older one finds no signature, so in `enforce` mode it
  refuses every pod.
- Check in `warn` mode first: the running release passes without a warning, and the same policy
  with a wrong identity (for example `@refs/tags/v0\.0\.0$`) warns about it. Then switch to
  `enforce`.
- Deploy by `image.digest`, so the image that was checked is the image that runs.

## Outbound traffic

`networkPolicy.egress` limits where the pod may connect: the cluster DNS, and the address ranges
in `networkPolicy.egress.to`, each with its TCP ports. It is the cluster's form of the egress
rule in `docs/assurance/hosting.md` (V13.2.5); the application's own guard
(`app/adapters/outbound.py`) is a second line, not the network control.

```yaml
networkPolicy:
  enabled: true
  ingressNamespaceLabels:
    kubernetes.io/metadata.name: traefik
  egress:
    enabled: true
    to:
      - {cidr: 198.51.100.7/32, ports: [587]}   # the mail server
      - {cidr: 192.0.2.0/24, ports: [443]}      # the identity provider
      - {cidr: 203.0.113.10/32, ports: [443]}   # the installation's own public address
```

- **What to list:** every row of *Outbound connections and the hop to web* in
  `docs/dataflow.md` that the installation uses: the identity providers, the mail server, the
  SMS provider, Webex and Webex Contact Center, the log destinations, the release check
  (`api.github.com`, when `UPDATE_REPOSITORY` is set), and the public address itself, where the
  worker checks the certificate and the round trip.
- **Addresses, not names:** a network policy matches address ranges. For a service whose
  addresses change (Webex, GitHub), take the ranges its provider publishes, or use a network
  plugin that allows host names (for example Cilium's `toFQDNs`) or an egress proxy.
- **A destination inside the cluster** (for example an identity provider in another namespace)
  is not an address range. Add a NetworkPolicy of your own next to the chart's; the rules of
  policies add up.
- **Outside this policy:** the ingress controller, cert-manager and the load balancer live in
  their own namespaces or at the provider.
- **After switching it on:** log in, open *System status* and make a test booking (the
  confirmation mail). A missing destination shows there as a time-out.
- The chart refuses to render egress without destinations, and refuses an entry without
  `cidr` or `ports`.

## Backup and restore

The database is the file on the volume (`/srv/data`). It holds personal data until the
retention purge has run (`docs/dataflow.md`), and so does every copy of it.

**Before an upgrade**, take a copy on the volume with the application's own command; it is
consistent while the pod runs:

```sh
kubectl -n openplanner exec deploy/openplanner -c web -- python -m app.cli backup-db before-0.5.0
```

The copy lands in `data/backups` next to the database (mode 600), and the worker deletes it after
24 hours, as on a host (ADR 0102). It never leaves the volume.

**Volume snapshots**, where the provider offers them (TransIP: the class `team-blue-k8s`):

```yaml
apiVersion: snapshot.storage.k8s.io/v1
kind: VolumeSnapshot
metadata:
  name: openplanner-before-0-5-0
  namespace: openplanner
spec:
  volumeSnapshotClassName: team-blue-k8s
  source:
    persistentVolumeClaimName: openplanner-data
```

A snapshot is a copy with personal data too: delete it
(`kubectl -n openplanner delete volumesnapshot openplanner-before-0-5-0`) once the upgrade has
proved itself.

**Restoring a snapshot** follows the fixed order of the runbook (*Restoring a copy by hand*):

1. Make a claim from the snapshot:

   ```yaml
   apiVersion: v1
   kind: PersistentVolumeClaim
   metadata:
     name: openplanner-restored
     namespace: openplanner
   spec:
     accessModes: [ReadWriteOnce]
     storageClassName: transip-fast-storage
     resources:
       requests:
         storage: 5Gi
     dataSource:
       apiGroup: snapshot.storage.k8s.io
       kind: VolumeSnapshot
       name: openplanner-before-0-5-0
   ```

2. Start on it in maintenance mode:

   ```sh
   helm upgrade openplanner deploy/helm/openplanner -n openplanner -f openplanner.values.yaml \
     --set persistence.existingClaim=openplanner-restored --set env.MAINTENANCE_MODE=true
   ```

3. The copy is older than the live data, so run the sweep and end the sessions it brought back:

   ```sh
   kubectl -n openplanner exec deploy/openplanner -c web -- python -m app.cli purge-overdue
   kubectl -n openplanner exec deploy/openplanner -c web -- python -m app.cli sessions end-all --reason restore
   ```

4. Run `helm upgrade` again without `env.MAINTENANCE_MODE`, keeping `persistence.existingClaim`.
   Delete the old claim once the restored one holds: it holds personal data as well.

Test a restore in a second namespace before you rely on it. `helm uninstall` keeps the volume
claim on purpose.

**Disaster recovery** (a copy that leaves the cluster) belongs to the hosting party, under ADR
0102 point 8 and, for the hosted models, ADR 0116 point 13. The copy must be:

- encrypted;
- kept for a fixed term, bounded by the retention holds;
- accessible to named people only;
- destroyed with a record of it;
- covered by a tested restore.

It never goes to a personal machine. TransIP says its snapshots do not replace an external
backup, so arrange this before go-live.

## TransIP notes

From TransIP's published documentation, read on 5 November 2026; the trial (ADR 0114 step 3)
confirms or corrects them.

- **Storage.** The classes are `transip-fast-storage` (NVMe, the default) and
  `transip-big-storage` (HDD); use the fast one. Volumes are `ReadWriteOnce`, one node at a time,
  at most 15 per node. Volume snapshots use the class `team-blue-k8s`.
- **Ingress.** None is included.
  - A `LoadBalancer` Service becomes a TransIP HA-IP Pro, billed separately.
  - By default the load balancer hides the visitor: every request seems to come from it, and the
    rate limits count all visitors as one.
  - Switch on the PROXY protocol on both sides: put the annotation
    `service.beta.kubernetes.io/transip-loadbalancer-protocol: "proxy"` on the controller's
    Service, and turn on the PROXY protocol in the controller for the load balancer's addresses
    only (Traefik: `entryPoints.<name>.proxyProtocol.trustedIPs`).
  - TransIP's own guide (knowledge base 7207) shows this with ingress-nginx; the same settings
    exist in a maintained controller.
- **IPv6.** Dual-stack clusters are not supported, so the installation is reachable over IPv4
  only. The internet.nl website test of the go-live (runbook, *Go-live check of the public
  address*) then scores IPv6 below 100%: write that reason in its record.
- **Upgrades** of the cluster come from the control panel, one minor version at a time. TransIP
  publishes no list of the versions on offer.
- **Access.** A TransIP account has one login and no extra users, so whoever holds it holds the
  cluster. Name those people as `docs/assurance/hosting.md` asks for host access.
- **Not documented, so ask TransIP or check on the cluster:**
  - encryption at rest of the volumes, and of the cluster's own store (etcd, where the Secret
    lives);
  - the network plugin: whether a NetworkPolicy is enforced, and whether egress can be limited
    by host name;
  - whether the outbound mail ports (25, 465 and 587) are blocked on nodes, as they are on a new
    VPS;
  - audit logs of the Kubernetes API;
  - an SLA;
  - who patches the nodes' operating system.

  Note the answers here after the trial.

## OpenShift (restricted-v2, ADR 0130)

The platform's default constraint `restricted-v2` assigns the user id and `fsGroup` itself and
refuses a pod that names its own. Install with `--set openshift.enabled=true`: the pod, and the
updater's Job when `updater.enabled` is on, then name no user or group, and a `Route` (edge termination, redirect from http) replaces the `Ingress`
(`ingress.host` is the route's host). With `webTls.enabled` the route re-encrypts and
`openshift.route.destinationCACertificate` must hold the PEM of the CA that issued the pod's
certificate. `forwardedAllowIps` still names the router pods. The image's `/srv/data` is writable
for group 0, which the assigned user belongs to. Still one replica: a platform upgrade restarts
the pod and the site is down for the minutes the volume needs to detach. Not yet run on a real
cluster (ADR 0130 step 2).

- **The certificate of the public name.** The Route names none, so the router serves its default
  certificate, which covers only the platform's own wildcard domain. For a name outside it, let
  the platform team add the certificate to the Route or to the router before go-live. Leave
  `ingress.tlsSecretName` empty: the chart refuses it here rather than ignoring it.
- **Network policy.** The router's namespace and the DNS pods differ from the defaults, and the
  DNS pods listen on 5353 instead of 53. With port 53 no name resolves, so the login and the mail
  fail:

  ```yaml
  networkPolicy:
    enabled: true
    ingressNamespaceLabels:
      policy-group.network.openshift.io/ingress: ""
    egress:
      enabled: true
      dns:
        port: 5353
        namespaceLabels:
          kubernetes.io/metadata.name: openshift-dns
        podLabels:
          k8s-app: null                          # removes the chart's default label
          dns.operator.openshift.io/daemonset-dns: default
      to:
        - {cidr: 198.51.100.7/32, ports: [587]}  # and the rest of Outbound traffic
  ```

  Check the labels on the cluster first: `oc get pods -n openshift-dns --show-labels`.
- **Without a Route.** `ingress.enabled=false` renders neither an Ingress nor a Route, for a
  platform that publishes the Service itself.

## A test cluster on TransIP with public webhooks

The video platform and the contact center call OpenPlanner back on `https://<name>:443` with a
public certificate (`docs/webhooks.md`). A test cluster on TransIP can take those calls while the
portal stays closed to the internet: the kick-start in `deploy/kubernetes/transip-test/` (ADR 0114
step 3a, ADR 0124 step 5a) sets that up. Nothing in it has run on a cluster yet; the trial
(ADR 0114 step 3b) confirms it and writes its findings here.

```text
platform ──https:443──► TransIP HA-IP ──TCP + PROXY protocol──► Traefik (TLS, edge lists)
                                                                  │
                    hooks.<name>: /webhooks/* only ◄──────────────┤──► pod: web + worker
                    <name>: portal and pages, testers' networks ◄─┘        (one SQLite volume)
```

- **TLS ends at our own ingress**, Traefik in the cluster, with certificates from cert-manager;
  never at a tunnel or a content delivery network of a third party. Webhook bodies carry personal
  data (a first name, chat messages), and a third party in front would also hide the caller.
- **The load balancer** is a `LoadBalancer` Service that TransIP turns into an HA-IP. It speaks the
  PROXY protocol to Traefik, which trusts it from the load balancer's range only
  (`89.41.168.0/26`, TransIP knowledge base 7207), so Traefik sees each caller's own address.
  Traefik replaces any `X-Forwarded-For` a caller sends, and keeps no access log. Port 80
  redirects to https, answers the ACME challenge, and refuses `/webhooks/*` and `/api/*` with 403
  (`manifests/plain-http.yaml`), as the bundled proxy does.
- **Two hosts.** The portal's host (`ingress.host`) admits the testers' own networks only
  (`portal-sources`). The webhook host (`webhookIngress.host`) serves `/webhooks/*` and, for the
  worker's round trip to that address (ADR 0086), exactly `/api/v1/instance`; nothing else. The
  chart renders one Ingress per route, refuses a route outside `/webhooks`, and sets
  `WEBHOOK_BASE_URL` to that host for `web` and the worker.
- **The lists live at the edge.** The contact center's task events must come from the addresses
  Cisco publishes for the tenant's region (*Security Settings for Webex Contact Center*; for
  region EU2 the section *Germany*), in `contact-center-sources`. The video platform publishes no
  fixed addresses for its webhooks, and none are published for the chat deliveries of ADR 0123:
  those routes have the body limit only, and the signature decides. In the application, the
  addresses keep no list and `WEBHOOK_SOURCE_NETWORKS_REQUIRED` stays off, because
  `forwardedAllowIps` names the pod network and a list cannot be evaluated behind it (next
  section); the chart refuses to render the switch on with wide trust.
- **One replica, one volume** (`transip-fast-storage`, `ReadWriteOnce`), as in every installation
  on Kubernetes (ADR 0114).

### Order

1. Create the cluster in the TransIP control panel (one node is enough for a test) and fetch its
   kubeconfig.
2. cert-manager (`helm install cert-manager oci://quay.io/jetstack/charts/cert-manager
   --version v1.22.0 -n cert-manager --create-namespace --set crds.enabled=true`).
3. Traefik with `values/traefik.yaml` (the command is in the file). Note the HA-IP's address and
   point DNS for both names at it.
4. `kubectl create namespace openplanner`, the Secret of *Install*, step 1, then
   `kubectl apply -f manifests/` (issuers, certificates, middlewares, the refusal on port 80).
   Wait until both certificates are `Ready` from the staging issuer, then switch them to
   `letsencrypt`.
5. OpenPlanner with `values/openplanner.yaml` (*Install*, step 3).
6. In the portal: the integrations with their secrets (`docs/runbook.md`, *Webex meetings and
   Webex Contact Center*), then `register-webhooks` and `webhooks-health`.
7. Optional, the release scenarios (ADR 0147): `manifests/` also holds Mailpit and the reports
   volume for them; set up the organisation `regressie` and the Secret `release-scenarios` as
   `docs/release-scenarios.md` says, then `release-scenarios.sh run`.

### Before relying on it

- `webhooks-health` sends its signed test deliveries from the pod through the public name, so the
  cluster itself is the caller: its outbound address, or a pod address when the cluster routes a
  call to its own load balancer internally. It is refused at `contact-center-sources` (403); add
  that address there for the test, or read the 403 as the edge's answer, not the application's.
  A group's integration check sends the same deliveries (`webhooks.delivery_failed` with
  `network_refused`). For the test cluster the address is `185.10.48.182`, its one node's
  `EXTERNAL-IP` (`kubectl get nodes -o wide`; the same address a pod's outbound call shows), and it
  is in `manifests/middlewares.yaml` since 2026-12-20. The HA-IP is published as a host name, so
  the cluster does not short-circuit the call to its own load balancer and the edge sees the
  node's address. A new or replaced node has an address of its own; add it to the list.
- Confirm that the contact center's subscription deliveries arrive from the listed addresses:
  Cisco names them for flow requests and external webhooks. A task event that never reaches the
  booking's timeline while the subscription reports failures means the list is too narrow; take
  the route's middleware off, observe, and put it back.
- Replace `192.0.2.0/24` in `portal-sources`, the `example.nl` names, and check
  `forwardedAllowIps` against the cluster's pod network.

### Checking the files without a cluster

```sh
helm template t deploy/helm/openplanner -f deploy/kubernetes/transip-test/values/openplanner.yaml \
  | kubeconform -strict -summary -kubernetes-version 1.34.0
helm repo add traefik https://traefik.github.io/charts
helm template traefik traefik/traefik --version 43.3.1 -n traefik \
  -f deploy/kubernetes/transip-test/values/traefik.yaml \
  | kubeconform -strict -summary -kubernetes-version 1.34.0 -skip CustomResourceDefinition
kubeconform -strict -summary -kubernetes-version 1.34.0 -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  deploy/kubernetes/transip-test/manifests/
```

`helm template` of the Traefik chart also checks the values against the chart's own schema.
`tests/deploy/test_transip_test_example.py` keeps the example in step with the chart.

## Webhook source networks and the ingress

An address for webhooks can carry a list of allowed source networks (the connection card, and the
installation's defaults in *Advanced settings*; `docs/webhooks.md`). A list is evaluated only while
the application knows the caller's address for certain, and that needs `forwardedAllowIps` to name
the ingress as **single addresses**. The example above names the whole pod network, and the chart's
fallback is `*`: with either, an address that has a list refuses every call (`source_unknown`)
and System status says why. An address without a list is not affected. The ingress pods change, so
a list is only usable here when the controller keeps fixed addresses (a controller on host
networking, whose pods have their nodes' addresses, or pod addresses the CNI assigns from a pool
you fix for it, for example Calico's `cni.projectcalico.org/ipAddrs` or Cilium's
`ipam.cilium.io/ips` on the controller's pods).

**Pinning the ingress (ADR 0124 step 5b).** Name those addresses once, in `ingressAddresses`:

```yaml
ingressAddresses: [10.244.1.5, fd00::5]   # single addresses; instead of forwardedAllowIps
```

The chart then sets `FORWARDED_ALLOW_IPS` to exactly these addresses, so a list on a webhook
address can be evaluated and `env.WEBHOOK_SOURCE_NETWORKS_REQUIRED` renders, and, with
`networkPolicy.enabled`, admits only these addresses to the pod (an `ipBlock` each, in place of
`ingressNamespaceLabels`). Set `ingressAddresses` or `forwardedAllowIps`, not both; a range or a
name in `ingressAddresses` stops the render, and so does `networkPolicy.ingressNamespaceLabels` or
`ingressPodLabels` beside it (the addresses are the peers). Kubernetes means `ipBlock` for
addresses outside the cluster; whether it matches the controller's pod addresses depends on the
CNI, so check that deliveries arrive (`webhooks-health`) after the first install. A controller that restarts on another address is
refused until the value follows it, so pin only what you keep fixed; otherwise leave the webhook addresses without a list,
put the list at the edge (*A test cluster on TransIP with public webhooks*), and rely on the
signature. The chart refuses `env.WEBHOOK_SOURCE_NETWORKS_REQUIRED` while `forwardedAllowIps` is
wider than single hosts, because every webhook would then be refused. `networkPolicy.ingressPodLabels`
narrows who may reach the pod to the controller's own pods, so only they can hand it an
`X-Forwarded-For` it trusts. A content delivery network in front of the ingress hides the caller
behind its own address: do not list on such an address either.

The contract an ingress of your own keeps for `/webhooks/*` (a name of its own, `POST` only, 64 KiB
and a body deadline, no bodies in the access log, the caller's address handed on from a pinned
hop) is in `docs/runbook.md`, *Webhooks behind your own proxy or ingress*; `webhooks-health` shows
the address the application saw, which is how you check it on this cluster.

## Troubleshooting

| You see | Cause and fix |
|---|---|
| `helm install` stops with *… is required* | one of `image.tag`, `publicBaseUrl`, `existingSecret`, `forwardedAllowIps`, `ingress.host` is missing; with `networkPolicy.enabled`, also `networkPolicy.ingressNamespaceLabels` (`kubectl get namespace <name> --show-labels`) |
| Every visitor appears as one address that is not an ingress pod; bookings hit the rate limit early | the load balancer hides the visitor: switch on the PROXY protocol (*TransIP notes*) |
| With `networkPolicy.egress` on, the login, mail or a *System status* check times out | a destination is missing from `networkPolicy.egress.to` (*Outbound traffic*) |
| A pod is refused by the admission controller | the image is not signed by `main.yml`, the policy's identity is too narrow, or the verifier cannot read cosign 3's bundles (*Signed images only*) |
| `helm install` stops with *webhookIngress…* or *not under /webhooks* | the webhook host needs `host`, `tlsSecretName` and routes under `/webhooks` only, and sets `WEBHOOK_BASE_URL` itself (remove it from `env`) |
| `helm install` stops with *WEBHOOK_SOURCE_NETWORKS_REQUIRED is on* | `forwardedAllowIps` is wider than single hosts: keep the list at the edge and the switch off (*A test cluster on TransIP with public webhooks*) |
| A platform's deliveries get 403 and the application logs no `webhook.rejected` | the edge refused them: the caller is not in the route's allow-list middleware (*Before relying on it*) |
| Pod `Pending` | the claim has no volume: `kubectl describe pvc`, the storage class |
| `web` restarts, log says a secret file is unreadable | a key is missing in the Secret, or its name differs from `secretKeys` |
| Log warns `settings.secret_file_readable` | a secret file is readable by others or by a group that is not the process's own: keep `fsGroup` equal to `runAsGroup`, and mount the Secret with `defaultMode: 0400` |
| Everyone appears as the ingress address in the logs | `forwardedAllowIps` (or `ingressAddresses`) does not contain the ingress pods |
| *database is locked* | a second pod on the volume: it must be one replica, and `Recreate` |
| Login redirects fail | `publicBaseUrl` or the provider's redirect address differs from the real name |
| The portal says no updater picked up the request | `updater.enabled` is off, or the CronJob's pods do not start: `kubectl get jobs`, `kubectl describe pod` (an image volume needs Kubernetes 1.35 or later) |
| The update ends `failed` with *signature is not valid* | the image is not signed by the signer of `updater.signer` (a candidate needs `signer.candidates: true`), or the updater cannot reach Sigstore (`updater.egressTo`); the log of the run says which |
| The update ends `failed` with *image not found* | the version is not in `image.repository`, or the registry refused the pull secret (`updater.registrySecret`) |
| The update ends `rolled_back` | the new pod was not ready within `updater.healthTimeoutSeconds`: `kubectl logs` of the restore Job and of the pod before it; the previous version runs on the backup |
| A `helm upgrade` did not change the version | the cluster updater chose it; give a newer `image.tag`, or use *Restore* within 24 hours (*Upgrade*); switching the updater off runs an older image on a newer schema |
| The update ends `failed` with *upgrade path required* though the version is close | the new image's configuration could not be read: with egress on, the registry's blob address is missing from `updater.egressTo`; the log of the run says so |
