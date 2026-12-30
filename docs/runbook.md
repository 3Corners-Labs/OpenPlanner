# Runbook

Status: skeleton (work package 1). Hosting and backup ownership are open (HANDOVER O7);
sections marked *TBD* are completed in work package 9.

**Evidence for auditors and the client.** The checklists for the identity provider, the host,
Cisco and the data controller, with the commands that show each requirement, are in
`docs/assurance/` (start with its `README.md`). The host checklist there complements the
sections *Production settings*, *Backup and restore* and *Verifying the image signature* below.

## Deploy

A host is installed, and repaired, with `scripts/install.sh` from the checkout in
`/home/<user>/openplanner`: see `docs/install.md` for prerequisites, the layout of every file
and what to do when it stops. Every Compose command on the host afterwards:

```sh
cd ~/openplanner
docker compose --env-file .env.update up -d
docker compose --env-file .env.update ps     # web and worker must report "healthy"
```

`.env.update` pins the signed release by digest and carries the installation's profiles (`tls`
in production). `web` applies pending Alembic migrations before it starts serving. The worker
starts after `web` is healthy.

### First install: the bootstrap keys (ADR 0042 §9)

A new installation needs three random keys: `SETTINGS_ENCRYPTION_KEY`, `MANAGEMENT_TOKEN_KEY`
and `SESSION_SECRET`. On a host, `scripts/install.sh` generates them into `secrets/secrets.env`
and moves keys an older installation kept in `.env` there (`docs/install.md`). By hand, generate
them once, before the first `up`:

```bash
mkdir -m 700 secrets
```

```bash
docker compose run --rm --no-deps --user "$(id -u):$(id -g)" -v "$PWD/secrets:/srv/secrets" web python -m app.cli init
```

`init` writes `secrets/secrets.env` (mode 0600), which `docker-compose.yml` reads next to
`.env`, and lists the other class A and B variables to fill in (`docs/settings.md`). It prints
no key, and it refuses to overwrite an existing file: a new `SETTINGS_ENCRYPTION_KEY` makes
every secret stored in the database unreadable.

- **Back up the keys apart from the database backup.** A backup that holds both the database
  and `SETTINGS_ENCRYPTION_KEY` undoes the encryption at rest; losing the key loses every
  stored integration secret.
- Production never generates keys at start-up; only development does (`app/keys.py`).

**From a secret store instead of a file.** Each of the three keys and `OIDC_CLIENT_SECRET`
may come from a file named by `X_FILE`, e.g. a Docker or Kubernetes secret:

```yaml
services:
  web:
    environment:
      SETTINGS_ENCRYPTION_KEY_FILE: /run/secrets/settings_encryption_key
    secrets: [settings_encryption_key]
secrets:
  settings_encryption_key:
    file: ./secrets/settings_encryption_key
```

The file holds the value (a trailing newline is ignored). The service refuses to start when
both `X` and `X_FILE` are set, or when the file is missing or empty; a file that others can
read is accepted with the warning `settings.secret_file_readable` (variable name only).
Kubernetes mounts secrets with mode 0644 unless the volume sets `defaultMode: 0400`; set it.
With `fsGroup` the kubelet still adds group-read for that group; that is accepted when the
process runs with the same group (`runAsGroup`), as the Helm chart does (`docs/kubernetes.md`).
On a Compose host the same holds for a bind-mounted file of mode 0640 whose group is the
container's gid 10001; give that gid to no other account on the host, or keep the file at 600.
`settings list` shows such a secret with source `file`.

## Verifying the image signature

Only deploy images signed by the `main` workflow of this repository. Every version has two:
the application `ghcr.io/<owner>/<repo>` and the HTTPS proxy `ghcr.io/<owner>/<repo>-proxy`
(ADR 0064 step 2), signed by the same workflow run:

```sh
cosign verify ghcr.io/<owner>/<repo>@sha256:<digest> \
  --certificate-identity-regexp '^https://github\.com/<owner>/<repo>/\.github/workflows/main\.yml@refs/(heads/main|tags/v.*)$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Deploy by digest, not by tag. The installer and the host updater do exactly this for both
images (`OPENPLANNER_IMAGE` and `OPENPLANNER_PROXY_IMAGE` in `.env.update`).

### As an outsider (public images, ADR 0108)

Every release (`vX.Y.Z`; minor and major releases from 0.4.0, patches from the first release
after ADR 0116 step 6, also patches from a maintenance line) is also pushed, with the same digest
and the same signature, to two public packages: `ghcr.io/<owner>/<repo>-public` and
`ghcr.io/<owner>/<repo>-proxy-public`. No account or login is needed to pull or verify them.
Release candidates are never public. The release notes of the release list
both references with their digests and the exact commands; they come down to:

```sh
cosign verify ghcr.io/<owner>/<repo>-public@sha256:<digest> \
  --certificate-identity https://github.com/<owner>/<repo>/.github/workflows/main.yml@refs/tags/vX.Y.Z \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
cosign verify-attestation ghcr.io/<owner>/<repo>-public@sha256:<digest> --type cyclonedx \
  --certificate-identity https://github.com/<owner>/<repo>/.github/workflows/main.yml@refs/tags/vX.Y.Z \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

**First release only (an organisation administrator, once):** the first push creates both
packages private. Under the organisation's *Packages*, open each `-public` package, *Package
settings → Change visibility → Public* (this cannot be undone), and link it to the repository.
The release job `publish` checks anonymously that both references can be pulled
(`scripts/check-public-image.sh`) and is red until that is done; set the visibility and re-run
the job, the push is repeated with the same digest and nothing else changes.

## Health

| Check | Healthy | Meaning when unhealthy |
|---|---|---|
| `GET /healthz` | `200 {"status":"ok"}` | web process down or hung |
| `GET /readyz` | `200 {"status":"ok"}` | `503`: database unreachable; see `readiness.database_unavailable` in the log. `200 {"status":"degraded"}`: the data volume is short of space; see *Logs and disk space* |
| worker container health | `healthy` | heartbeat older than 120 s: worker stuck or database unreachable (`worker.database_unavailable`) |

Logs are JSON on stdout: `docker compose logs -f web worker`. They rotate at 5 files of 20 MB
per container (see *Logs and disk space*). Levels, the record and the `TRACE` points are in
`docs/logging.md`; `settings set LOG_LEVEL TRACE --hours 1` traces every request, job step,
outgoing call, slow statement and page render for an hour, without personal data.

`database_busy` errors mean a booking waited longer than 5 s for SQLite's write lock. At the
expected volume (peak 20 bookings/min) this indicates a stuck transaction or a slow disk, not
load: check for long-running admin exports or a full volume.

### Scaling: when one server is no longer enough (ADR 0036)

The installation is one host with one SQLite file. ADR 0036 names when that stops being enough;
raise the ADR for the step beyond one host (an external database and more than one `web`) when
one of these holds:

| Trigger | Where to read it |
|---|---|
| Sustained load above 2,000 bookings per working day, or p95 web write time above 1 s | *Database load* on **System status**: *Slowest 5 % of writes take*. The portal warns above `LOAD_P95_WARN_MS` (class C, default 1000). Bookings per day: the *Reports* screen |
| `database is locked` errors in production | *Database load*: *Writes that gave up waiting* (any count above 0 warns); `database_busy` in the log |
| An availability need above one host with a tested restore (recovery under 15 minutes, or outside office hours) | A decision with the client, not a measurement |
| A client that hosts on its own managed database or on a platform without a persistent single-host volume | A decision with the client, not a measurement |

The figures are the write transactions of `web` and `worker` together, per hour, kept for
`LOAD_RETENTION_DAYS` (class C, default 30). Counts and milliseconds only. Until the step is
taken, scale the one host up first (CPU, memory, faster disk). Settings that are ready for it:
`RATE_LIMIT_STORAGE_URI` (class B, default `memory://`) puts the rate-limit counters in a store
that several `web` processes share, and backups go through one interface
(`app/adapters/db/backup.py`, `database_backup`), which another database implements.

#### Settings of this section (ADR 0036)

| Key | Class | Default | Bounds | Where |
|---|---|---|---|---|
| `RATE_LIMIT_STORAGE_URI` | B (secret, also as `_FILE`) | empty, meaning `memory://` | a scheme the limits library knows | `.env.example`; tied to the host: only the host knows the shared store; its address may carry credentials |
| `LOAD_P95_WARN_MS` | C | 1000 | 100 to 10000 | System status, the p95 write time above which it warns (point 2) |
| `LOAD_RETENTION_DAYS` | C | 30 | 7 to 365 | System status, how long the hourly measurements are kept |

Hard-coded on purpose: the duration buckets of the measurement (a storage format: counts of one
set of edges cannot be added to another), the quantile (95 %) and the period System status sums
(24 hours), both from the triggers' wording, how often a process writes its counts (a minute: only
how fresh System status is) and how often the worker prunes (six hours). A busy timeout warns at
the first one: the trigger of point 2 is "any", not a rate. The percentile is read from the web
process's writes only: the worker's job-queue polls are tens of thousands a day and would bury the
writes people wait for.

When a shared rate-limit store is configured and unreachable, slowapi raises on every limited
endpoint (fail closed); whether to degrade to a process-local count instead is decided with the
ADR of point 5, which also adds the flow (caller addresses in an external store) to
`docs/dataflow.md` and `docs/threat-model.md`.

## Consequences

- The decision of 2026-10-23 stands; this ADR explains its limits and gives reviewers a
  concrete answer to "does it scale?".
- The three seams cost little and are testable now: the contract test for the write lock runs
  against the SQL unit of work and the in-memory fake alike.
- A client with a hard high-availability requirement today cannot be served by this shape; the
  answer is to take the step in point 5 first, not to stretch one VM.
- `docs/runbook.md` gets the triggers and where to read the measurements.

## Production settings

**Which environment am I in?** `ENVIRONMENT` decides, and it defaults to `prod`, so a forgotten
setting is the safe one. Production refuses to start with development defaults (missing keys,
http addresses, `SIMULATOR_ENABLED=true`). Outside production every admin page shows a striped
bar, "Ontwikkelomgeving" or "Testomgeving" ("not for real appointments of participants"); in
production there is no bar. An acceptance environment where real participants book must run with
`ENVIRONMENT=prod`.

The image refuses to start in production (`ENVIRONMENT` defaults to `prod`) without
`MANAGEMENT_TOKEN_KEY` and an `https` `PUBLIC_BASE_URL`. With the bundled TLS proxy (next
section; the installer's default) nothing else is needed. Behind a reverse proxy of your own
(`scripts/install.sh --no-tls`) also set:

- `FORWARDED_ALLOW_IPS=<proxy address>` (read by uvicorn), so rate limits see the visitor's IP
  instead of one shared proxy address. Without it, a single bot can exhaust the booking limit
  for everyone. It is also what makes the app trust the proxy's `X-Forwarded-Proto`: without
  it the app thinks it is reached over `http` and its own redirects (for example `/admin` to
  `/admin/`) send the browser to `http://`. Use the address the `web` container sees the proxy
  connect from, not the proxy's own: a proxy on the same host that connects to the published
  port arrives from the gateway of the compose network
  (`docker network inspect openplanner_default --format '{{(index .IPAM.Config 0).Gateway}}'`).
  Check it from outside: `curl -sI https://<host name>/admin` must answer with a
  `Location: https://…`.
- A request body limit on the proxy (for example 64 KB for `/g/*` and `/b/*`).
- No access log on the proxy, and no request line in its error log: paths carry management
  tokens. nginx, for one, writes `request: "GET /b/<token> …"` and the upstream's URL with the
  path at level `error` when the upstream is down, so set its `error_log` to `crit`; that keeps
  out the usual lines, while a rare `crit` line written during a request (a connection refused
  by SELinux, a temporary file that cannot be written) still carries both.
- Answer plain `http://` requests for `/api/*` and `/webhooks/*` with `403` and no `Location`
  header, and redirect only the browser paths. A redirect makes a bot or Webex Connect flow that
  was configured with `http://` repeat its POST, with the client secret or webhook body, in
  clear text and still succeed, so nobody notices. The bundled proxy does this; in Caddy:
  `@machine path /api/* /webhooks/*`, `handle @machine { respond "HTTPS required" 403 }`, then
  `handle { redir https://{host}{uri} 308 }`. Also let `TRACE` reach the app (it answers 405) and
  do not serve `/static/` from the proxy itself. `scripts/check-proxy.sh` shows what to expect.

### Address and proxy (ADR 0086)

**Behind another edge (ADR 0129).** A reverse proxy, WAF or load balancer of the organisation may
sit in front of the bundled proxy. Without more, every visitor then arrives with the edge's
address: one rate-limit bucket for everyone, one caller pseudonym, and webhook source networks
that see the edge. Name the edge's own addresses in `PROXY_TRUSTED_NETWORKS` (`proxy.env`, or
`--trusted-proxies` of the installer) and restart the proxy. It then takes the visitor's address
from the edge's `X-Forwarded-For`, read right to left (`trusted_proxies_strict`), and hands web
exactly that one address. The proxy's log says at start which networks it trusts; a range of
length 0, a name or more than 32 entries stop it. The edge must send `X-Forwarded-For` and
`X-Forwarded-Proto`, and speak https to the bundled proxy.

**Behind a load balancer at layer 4 (ADR 0129 step 2b).** A balancer that passes TCP through
cannot add `X-Forwarded-For`. When it speaks the PROXY protocol, name its own addresses in
`PROXY_PROTOCOL_NETWORKS` (`proxy.env`, or `--proxy-protocol` of the installer) and restart the
proxy; the log names them at start. Switch the protocol on at the balancer at the same moment: a
proxy that reads it accepts a connection from the balancer without a header (the visitor is then
the balancer), but a proxy that does not read it fails every TLS handshake from a balancer that
sends one. A header from an address that is not named refuses the connection. The list follows the
rules of `PROXY_TRUSTED_NETWORKS` and is the host's alone; *Advanced settings › Proxy* shows it.
Both lists together (a reverse proxy or WAF behind a layer-4 balancer): the proxy reads the PROXY
header first and judges `X-Forwarded-For` against the header's address, so `PROXY_TRUSTED_NETWORKS`
names the reverse proxy's own address, never the balancer's or a range that holds visitors.

**The proxy's own lines (ADR 0129 step 3).** The proxy writes its lines (Caddy's runtime log
and the entrypoint's) as JSON to `proxy.log` on `proxy-status`, rolled at 1 MiB with two old
files kept. The worker reads the new ones each round and logs them masked as `proxy.line` or
`proxy.security`; *System status* shows the latest. `docker compose logs proxy` still has them
in clear, unmasked: that is the host's own view. No lines on System status: the worker or web
lacks the volume (`docker compose up -d worker web`), or the proxy image predates step 3.

**The proxy's settings in the portal (ADR 0129 step 2a).** *Advanced settings › Proxy* shows
the proxy's own report: whether it runs with the portal's last settings, which networks it
trusts and which timeouts it applies. The portal can only stop trusting an entry of
`PROXY_TRUSTED_NETWORKS` and shorten a timeout below the host's `PROXY_MAX_*_SECONDS`.
`web` writes the document `proxy-settings` to `portal-certs`; the proxy's watcher reads it every
`TLS_PORTAL_POLL_SECONDS` and reloads Caddy.

- *The proxy refused the settings (line …)*: a document this image cannot read, usually a proxy
  image older than web. The proxy keeps its last good configuration; update the proxy image.
- *Caddy refused the new configuration*: the reload failed and the last good configuration
  stays; `docker compose logs proxy` says why.
- *No readable report*: the proxy image predates step 2a or the volume `proxy-status` is
  missing (`docker compose up -d proxy web` creates it). Until then the networks cannot be
  changed in the portal.
- To take a part out of the portal's hands, set `PROXY_PORTAL_LOCKED=networks`, `timeouts`,
  `waf` or `all` in `proxy.env` and restart the proxy; the portal then shows it read-only.

### The WAF (ADR 0129 step 4)

The proxy inspects every request with OWASP Coraza and the Core Rule Set (paranoia level 1).
Webhooks and the configuration package are not inspected; portal text fields (admin POST
arguments) and login passwords are not read. `PROXY_MIN_WAF_MODE` in `proxy.env` is the least
mode (`off`, `detect`, `block`; default `detect`); the portal's `proxy_waf_mode` can raise it to
`block`.

- *A rule refuses ordinary use (false positive)*: take the rule id from the security log
  (`proxy.waf.finding`, field `rule_id`) and the page's path class. Until an exclusion is
  released, set `PROXY_MIN_WAF_MODE=detect` and `PROXY_PORTAL_LOCKED=waf` in `proxy.env` and
  restart the proxy: findings are still logged, nothing is refused.
- *Kill switch*: `PROXY_MIN_WAF_MODE=off` with `PROXY_PORTAL_LOCKED=waf`, then restart the proxy.
  The portal cannot switch the WAF off and cannot override the lock.
- *`waf.burst` in the audit log*: one caller pseudonym had `waf_burst_findings` findings within
  `waf_burst_minutes`. To tie it to an address from the edge's own logs, run
  `docker compose exec web python -m app.cli client-pseudonym ADDRESS` and compare. Block the
  address at the edge or raise the mode to `block`. The burst is also an alert in the portal and
  at the platform's alert targets, at most one message per `alert_repeat_hours` (ADR 0156); raise
  `waf_burst_findings` when scanners make it too frequent.
- Reading findings: one request gives several. Each matching rule is a finding with action
  `warned`, also in block mode; the anomaly evaluation (rule 949110) adds them up and, in block
  mode, is the one with action `blocked`, its phase and score. So `waf_burst_findings` counts
  findings, not requests: the default 30 is about five attack requests.
- A finding never carries the path, query, headers or body: the proxy's own log encoder
  (`deploy/proxy/waflog`) keeps the rule, action, severity, attack class, phase, score, the part
  of the request and the path class. The visitor's address is in the proxy's own log only,
  and the worker passes it on as a pseudonym.

*Advanced settings* → *System status* → **Address and proxy** shows what the installation
believes about its own address: the shape (bundled proxy, own reverse proxy, no proxy), the
public address and the webhook address, the proxy address that `FORWARDED_ALLOW_IPS` trusts, the
OIDC redirect URI to register at the identity provider and the widget loader URL for the
embedding site. All of it is class B (set on the server, a change needs a restart): a wrong
`PUBLIC_BASE_URL` would lock every administrator out at the next login, so it is not editable
in the portal.

The worker asks `GET {PUBLIC_BASE_URL}/api/v1/instance?probe={nonce}` through the public
address, exactly as a participant's browser would, every `tls_check_interval_hours`, and the
same for `WEBHOOK_BASE_URL` when that differs. `docker compose exec web python -m app.cli
address-check` does it at once and exits 1 on a finding; run it as the last step of an
installation and as part of the go-live checklist (`--ca-file <PEM>` trusts only that CA instead
of the host's bundle, for a proxy whose certificate comes from an internal CA). What each finding means and what to change
on the host:

| Finding | Meaning | What to do |
|---|---|---|
| `ok` | The name reaches this installation over https and the proxy is trusted | nothing |
| `unreachable` | No answer; the reason (timeout, connection refused or name not found, TLS refused, an HTTP status) is on the page, as the network or the server gave it | DNS, firewall, proxy or certificate; for a network without hairpin NAT set `PUBLIC_ADDRESS_CHECK_ENABLED=false` (the page then says *not checked*) |
| `other_instance` | The name reaches another installation: stale DNS, a moved host, a copied `.env` | Point the name at this host, or correct `PUBLIC_BASE_URL`; links in emails lead to the wrong place until then |
| `not_https` | The app saw `http`: the proxy does not pass `X-Forwarded-Proto`, or `PUBLIC_BASE_URL` is not https. Session cookies will not travel | Let the proxy set `X-Forwarded-Proto`; use an `https` address |
| `proxy_not_trusted` | The headers are there and the app ignored them: `FORWARDED_ALLOW_IPS` does not name the proxy | See below |
| `no_proxy_headers` | No `X-Forwarded-*` header arrives: the proxy sets none, or `web` is published directly | Configure the proxy; do not publish `web` on a public interface |
| `redirected` | The address answers with a redirect to another name (`www` for the apex) | Set `PUBLIC_BASE_URL` to the final address |

A finding other than `ok` is a system event `public_address` (superuser only) the first time
and every `tls_alert_repeat_hours` while it lasts; the return to `ok` is recorded once. The
event carries the finding, the address kind and the network's reason, never an address of a
visitor.

**Proxy not trusted (the tunnel trial of 1 November 2026).** Without the right
`FORWARDED_ALLOW_IPS` the app ignores the proxy's `X-Forwarded-Proto: https`, so its own
redirects (`/admin` to `/admin/`) send the browser to `http://`, and every visitor shares the
proxy's address, so one bot exhausts the booking limit for everyone. The right value is the
address the `web` container sees the proxy connect from, which is the gateway of the compose
network for a proxy on the same host, not the proxy's own address (see *Production settings*
above and *TLS from a proxy on another machine*). Two places show this without waiting for the
worker. The *Proxy* row of the overview and the block itself count the requests that came with
`X-Forwarded-For` or `X-Forwarded-Proto` while the app ignored them, per web process since its
start, with the class of the peer; only for a private or loopback peer (the proxy) the address
is shown, never that of a public peer, which is a visitor. And the first such request in every
repeat period leaves the system event. The page also warns while `FORWARDED_ALLOW_IPS` names a
proxy other than the bundled one and web serves no TLS (the unencrypted hop of ADR 0091). Fix
`FORWARDED_ALLOW_IPS` in `.env`, restart `web`, run `address-check`: the finding returns to
`ok` and the count stops growing (it starts at zero after the restart).

**Visitors over IPv6 (the bundled proxy).** With an `AAAA` record, a visitor over IPv6 must reach
the app with their own address too, or all of them share one booking limit and one caller
pseudonym (ADR 0053). Docker forwards the published ports 80 and 443 to the proxy with NAT, which
keeps the visitor's address, only for an address family the proxy's network has. For the other
family its userland proxy (`docker-proxy`) accepts the connection and opens a new one from the
bridge's own address, and that address is what the proxy puts in `X-Forwarded-For` (seen on a
dual-stack host on 5 November 2026: every visitor over IPv6 arrived as `172.31.240.8`). So the
`edge` network in `docker-compose.yml` is dual-stack, with a unique local IPv6 subnet that nothing
outside the host routes to. Web still sees the proxy at `172.31.240.2` alone: it listens on IPv4
only, so `FORWARDED_ALLOW_IPS` does not change. On the host:

- **Docker Engine 27 or newer, with `ip6tables` on** (the default from 27). With an older engine,
  or `"ip6tables": false` in `/etc/docker/daemon.json`, the userland proxy takes over again and
  every visitor over IPv6 arrives from the bridge's IPv6 address; the installer warns about both.
- **The network has IPv6:** `docker network inspect openplanner_edge -f '{{.EnableIPv6}}'` says
  `true`. On a host installed before the network became dual-stack, Compose 2.31 recreates it at
  the next `up -d`; Compose 2.29 kept the IPv4-only one until
  `docker compose --env-file .env.update down` and `up -d`. The installer does that itself when
  it finds one (a few seconds offline).
- **The forwarding is NAT:** `sudo ip6tables -t nat -S DOCKER | grep 'dport 443'` shows a `DNAT`
  rule to the proxy's IPv6 address on `edge`. No such rule means the userland proxy does the
  work and the addresses are lost.

A kernel booted with `ipv6.disable=1` cannot make a dual-stack network at all. There the installer
writes `OPENPLANNER_EDGE_IPV6=false` to `.env.update` and `edge` stays IPv4 only; such a host is
not reachable over IPv6 anyway. The other way round, the containers on `edge` (web, the proxy, the
bundled identity provider) now also have an IPv6 route out through the host, with NAT. They still
prefer IPv4 for a name that has both (RFC 6724: with only a unique local IPv6 address of their
own, IPv4 comes first), but an egress firewall on the host must cover IPv6 as well
(`docs/assurance/hosting.md`, V13.2.5). CI asserts a visitor's IPv6 address on the wire to web
(`scripts/check-proxy.sh`, `ipv6_client_check`). With a reverse proxy of your own, the same holds
for its network: it must see and pass on the visitor's address for IPv4 and IPv6 alike.

### Webhooks behind your own proxy or ingress (ADR 0124 point 11)

The platforms call `/webhooks/*` from the internet, without a login. The bundled proxy gives that
path a rule of its own (`docs/install.md`, *Webhooks*); a proxy, WAF or ingress of your own has to
keep the same contract. Each point is something the bundled proxy does and `make proxy-check`
asserts.

1. **Let through `POST /webhooks/*` and nothing else, from outside, when the portal is internal.**
   Give the webhooks a name of their own (`WEBHOOK_BASE_URL`) and publish only that name; the
   portal's name answers `/webhooks/*` with 404. Two names behind one listener must not be asked
   for over each other's handshake (a request's `Host` must be the name its TLS handshake asked
   for; Caddy's `strict_sni_host`, nginx `ssl_reject_handshake` for names it does not serve,
   Traefik's host rule per router).
2. **Hand on the caller's address from a trusted hop.** The application takes the address the
   server derived from `FORWARDED_ALLOW_IPS` and nothing a caller wrote. Name the hops in front
   as single addresses, send `X-Forwarded-For` with the caller appended or replaced (never a
   caller's own value passed through), or speak the PROXY protocol at a layer-4 balancer and end
   it at the proxy: the application never reads it. Without this a list of networks on a webhook
   address cannot be evaluated, and every call to such an address is refused (`source_unknown`).
3. **The size limit: 64 KiB**, on the path, before the body is read in full, and a deadline for
   reading the body (the application has none of its own).
4. **No bodies in an access log.** A delivery's body and path are not for a log; log the status
   and the timing.
5. **An allow-list at the edge where the edge can do it.** The contact center publishes the
   addresses its deliveries come from (the tenant's region); the video platform publishes none.
   The application's own lists per connection are defence in depth, never the only protection.
6. **Check it with the signed test delivery.** `python -m app.cli webhooks-health`, or *Test
   delivery* on *Koppelingen*, sends signed test events through `WEBHOOK_BASE_URL` and shows, for
   each, the address the application saw the call come from. Read it before you rely on a list:
   it must be the address the chain is meant to keep (this server's own outbound address when the
   test goes out and in again, a hop of yours when the chain does not hand the caller on). It also
   asks the portal's name for `/webhooks/webex` with a wrong signature: anything but a 404 there
   is the portal's name still serving webhooks. A portal name that cannot be reached from this
   server counts as refusing (an internal name is meant to be), so a typo in `PUBLIC_BASE_URL`
   hides this check: confirm the name once from outside. The address is the one the application
   derived, never a forwarded header, and it is shown to anyone who may run the test.

Three set-ups cannot use a list of networks in the application, and the list is refused rather
than passed:

- **A proxy trusted by a network, not an address** (an ingress whose pods change): any pod in the
  range could hand the application an address. Pin the ingress as single addresses (the chart's
  `ingressAddresses`, `docs/kubernetes.md`), or keep the list at the edge.
- **A content delivery network in front of the proxy.** The caller the proxy sees is the
  network's address, and listing it would admit every customer of the network. No list belongs
  there; the signature is the protection, and the network's own rules the rest.
- **A supplier that calls a public name from a private address** (split DNS). The caller is
  private while the public address is public, so the application refuses the call as
  `source_unknown`. Give the supplier the public name, or keep the list at the edge.

### TLS from a proxy on another machine to web (ADR 0091 point 3)

With the bundled proxy the hop to `web` is plain HTTP on the `edge` network of one host, a
recorded exception (`docs/threat-model.md`): whoever can read that bridge already has the host.
A reverse proxy of your own on **another machine** crosses a real network, and then the visitor's
names, booking data and management links travel in clear text unless `web` serves HTTPS.

1. **Get a certificate and key for `web`.** Any CA your proxy trusts: an internal CA (the usual
   choice), or a self-signed pair that the proxy is told to trust. Its name must be the name the
   proxy connects to (for example `openplanner-web.internal`). Put the PEM files in `./web-tls/`
   next to `docker-compose.yml`; `web` mounts it read-only at `/web-tls`. The key must be
   readable by uid 10001 and nobody else (`chown 10001 web-tls/key.pem; chmod 600
   web-tls/key.pem`). Keep it out of backups and out of the repository (`web-tls/` is ignored).
2. **Set both variables in `.env`** (class B, both or neither; web refuses to start with one):

   ```
   WEB_TLS_CERT_FILE=/web-tls/cert.pem
   WEB_TLS_KEY_FILE=/web-tls/key.pem
   FORWARDED_ALLOW_IPS=<the proxy's address as the web container sees it>
   ```

   `FORWARDED_ALLOW_IPS` must be the address the `web` container sees the proxy connect from,
   not the proxy's own address on its machine: a proxy behind NAT, a tunnel or the Docker
   gateway shows up under another address, and with the wrong one every visitor shares one IP
   and one bot exhausts the booking limit for everyone (proven in the tunnel trial of 1
   November 2026). Never `*`. The check from the section above applies: `curl -sI
   https://<host name>/admin` must answer with a `Location: https://…`; with a wrong address it
   answers `http://`.
3. **Make the port reachable for the proxy only.** `docker-compose.yml` publishes web on
   `127.0.0.1:8000`. For a proxy on another machine publish it on the internal interface in a
   `docker-compose.override.yml` (`ports: !override ["10.0.0.7:8000:8000"]`) and close it to
   everything but the proxy with the host firewall. Never `0.0.0.0` on a public interface.
4. **Restart and check.** `docker compose up -d web`, then from the proxy machine
   `curl --cacert ca.pem https://<web name>:8000/healthz` must answer `ok`. The container's own
   healthcheck switches to HTTPS by itself (`python -m app.healthcheck`; it checks that web
   answers on the loopback, not the certificate). If you use the host updater, set
   `READY_URL=https://127.0.0.1:8000/readyz` in `updater.env`; it then skips the certificate
   name check on the loopback.
5. **Point the proxy at `https://`.** Caddy: `reverse_proxy https://<web name>:8000 { transport
   http { tls_trust_pool file /etc/caddy/ca.pem } }`. nginx: `proxy_pass https://<web name>:8000;
   proxy_ssl_verify on; proxy_ssl_trusted_certificate /etc/nginx/ca.pem;`. Verify the
   certificate; an unverified hop protects against nobody.
6. **Renewal.** Uvicorn reads the files at start. After replacing the pair run
   `docker compose restart web`; calendar the expiry yourself, nothing in OpenPlanner watches
   this certificate. A web that is down because the certificate expired shows up as a failing
   public address check and a failing `web` healthcheck.

**System status** (*Address and proxy*, ADR 0086) warns while `FORWARDED_ALLOW_IPS` names an address other
than the bundled proxy's (`172.31.240.2`) and `WEB_TLS_*` is not set: that points to a proxy on
another machine whose traffic runs unencrypted. If the proxy really is on the same host and
reaches web over the loopback or the compose gateway, the hop never leaves the machine; record
that as your own exception and ignore the warning.

**What is configured, and from where?** Every setting and its class (ADR 0042) is listed in
`docs/settings.md`. On the host, without sending anyone the `.env`:

```bash
docker compose exec web python -m app.cli settings list
```

It shows each variable with its class, its source (`env`, `file`, `portal` or `default`),
whether the environment locks it, and its value; secrets show only `set` or `not set`. The
portal values come from the database; when it cannot be read, the first line says so. The same
overview is in the portal under *Advanced settings* (superuser and auditor), with *System
status* for the class A and B variables (set or not, never the value).
`settings show RATE_LIMIT_BOOKINGS` shows one setting with its portal bounds.

Change or reset a class C setting from the host, audited as `system:cli`, within the same
bounds as the portal (ADR 0042 §10):

```bash
docker compose exec web python -m app.cli settings set ADMIN_SESSION_HOURS 4
docker compose exec web python -m app.cli settings set LOG_LEVEL DEBUG --hours 2
docker compose exec web python -m app.cli settings reset ADMIN_SESSION_HOURS
docker compose exec web python -m app.cli settings reset --all-class-c
```

A setting the environment locks is refused; change the variable and restart instead.

**Moving a value from `.env` into the portal** (ADR 0042 §12): on *Advanced settings* a locked
setting has *Manage this here from now on*. It copies the current value into the portal
(a password or token sealed under `SETTINGS_ENCRYPTION_KEY`); then remove the variable from
`.env` and restart `web` and `worker`. Secrets set in the portal make the key backup more
important still: without `SETTINGS_ENCRYPTION_KEY` they cannot be read. A value set in
the environment outside the portal bounds still applies, but is marked
`! outside portal bounds`. A stored portal value that no longer meets the rules (for example a
row edited by hand) is not applied and is marked `! stored portal value ignored`. A change
applies within 10 seconds in `web` and in the next loop of the worker, without a restart.

## HTTPS certificate (ADR 0030, ADR 0064)

The `proxy` service (Caddy, profile `tls`) gets a certificate from Let's Encrypt over ACME and
renews it on its own; nobody has to install or renew a certificate by hand. The installer runs
it in `production` and `test` mode by default and in a `lab` with `--tls-domain`; `--no-tls`
leaves HTTPS to a load balancer of your own.

**Where to look.** *Platform → Advanced settings → System status* shows the certificate of the
public address: issuer, valid until, days left, when it was last checked, and one finding
(*in orde*, *verloopt binnenkort*, *niet vertrouwd*, …). The worker probes it every
`TLS_CHECK_INTERVAL_HOURS` (6) and writes a system event `tls.certificate` when the finding
changes or keeps failing (every `TLS_ALERT_REPEAT_HOURS`); below `TLS_EXPIRY_WARNING_DAYS`
(20) left the finding is *expiring*, which means Caddy's renewal (at 30 days) is failing. On
the host:

```bash
docker compose --env-file .env.update exec web python -m app.cli tls-check
```

prints the same and exits 1 on any finding (`--host`/`--port` probe another server without
storing). *Unreachable* from the worker while browsers are fine means the host cannot reach its
own public address (hairpin NAT or a firewall rule); open it, or accept the finding.

First start:

1. Point DNS for the host name (an `A`/`AAAA` record) at this server. If the domain has a `CAA`
   record, it must allow `letsencrypt.org`.
2. Open ports 80 and 443 from the internet. Port 80 is needed for the ACME challenge and
   redirects everything else to https.
3. `scripts/install.sh --mode production --acme-staging` does steps 3 and 4 (`docs/install.md`;
   `--mode test` or `--mode lab --tls-domain <host>` for an acceptance or lab host).
   By hand: `cp proxy.env.example proxy.env` and fill in `TLS_DOMAIN=<host name>` and
   `ACME_EMAIL=<operations mailbox>`. The proxy reads only this file, not `.env`, so it never
   holds the app's secrets and works with `--env-file .env.update` (updater, ADR 0029) too.
   In `.env`: `PUBLIC_BASE_URL=https://<host name>`; leave `FORWARDED_ALLOW_IPS` unset, its
   default is the proxy's fixed address.
4. Trial run first, to stay clear of Let's Encrypt's rate limits: in `proxy.env`
   `ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory`, then
   `docker compose --env-file .env.update up -d` and look for `certificate obtained
   successfully` in `docker compose --env-file .env.update logs proxy`. Browsers will not trust
   the staging certificate, and System status says *niet vertrouwd* with the staging issuer;
   that is expected.
5. Remove `ACME_CA` (default: Let's Encrypt production), delete the staging certificate with
   `docker compose --env-file .env.update stop proxy && docker compose --env-file .env.update rm -f proxy && docker volume rm openplanner_proxy-data`,
   and start again with `docker compose --env-file .env.update up -d`.

Day to day:

- **Renewal** happens inside the running proxy when a third of the lifetime is left (about 30
  days before expiry for 90-day certificates), with retries. A restart is not needed.
- **The expiry date is watched** by the worker (above): the finding *expiring* on System
  status, the system event `tls.certificate` and `python -m app.cli tls-check` all say so, and
  Let's Encrypt sends no expiry mail. Less than 20 days left means renewal is failing: read
  `docker compose logs proxy` (`tls.obtain` / `tls.renew`). Usual causes: port 80 or 443
  closed, DNS changed, a `CAA` record. By hand:
  `echo | openssl s_client -connect <host>:443 -servername <host> 2>/dev/null | openssl x509 -noout -enddate`.
- **Keep the `proxy-data` volume** and include it in the backup. It holds the certificate, its
  private key and the ACME account; without it every start requests a new certificate, and
  more than 5 per week for the same name are refused.
- **Another ACME CA** (for example ZeroSSL, or a corporate CA that speaks ACME): set `ACME_CA`
  in `proxy.env` to its directory URL and restart the proxy.
- **Updates from the admin portal** (ADR 0029) also update the proxy (ADR 0064 step 2): the
  updater pulls and verifies `ghcr.io/<owner>/<repo>-proxy` at the new version, pins it as
  `OPENPLANNER_PROXY_IMAGE` next to the application image and recreates `web`, `worker` and
  `proxy` together, so the public address answers nothing for the seconds the proxy restarts
  (inside the maintenance window). The certificate stays in the `proxy-data` volume, so no
  new certificate is requested. A proxy that does not become healthy rolls the whole update
  back, and a rollback or a restore returns the previous proxy image as well. `.env.update`
  carries `COMPOSE_PROFILES=tls` and `OPENPLANNER_TLS=1`, so `docker compose --env-file
  .env.update up -d` keeps the proxy in the stack. No host builds the proxy: `deploy/proxy/`
  is built only in CI (and by `make proxy-check`).
- **Webhooks**: with a public domain, `WEBHOOK_BASE_URL` can stay empty; Webex and WxCC use
  `PUBLIC_BASE_URL`. A name of its own (`WEBHOOK_BASE_URL` in `.env` and `proxy.env`) keeps the
  portal on an internal name; `WEBHOOK_PROXY_NETWORKS` in `proxy.env` admits only some sources to
  `/webhooks/*`; the proxy answers anything but `POST` with 405 and a body over 64 KiB with 413
  (`docs/install.md`, *Webhooks*, ADR 0124 point 11).
- `web` stays reachable on `127.0.0.1:8000` of the host itself, without the proxy's limits;
  keep shell access to the host restricted.
- `make proxy-check` (also in CI) runs the whole flow against Pebble, Let's Encrypt's test CA,
  then the own-certificate mode below, and `tls-check` against both.

### Own certificate instead of ACME (ADR 0064)

For a PKIoverheid or other organisation-validated certificate, or any CA without ACME:

1. Put the certificate chain (server certificate first, then the intermediates, PEM) and the
   private key in `~/openplanner/certs/` as `fullchain.pem` and `privkey.pem`. The proxy runs
   as uid 10001 and must read them: `sudo chown 10001:10001 certs/*.pem && chmod 600 certs/*.pem`
   (the directory itself stays 755).
2. `scripts/install.sh --own-certificate` writes `proxy.env` with `TLS_CERT_FILE=/certs/fullchain.pem`
   and `TLS_KEY_FILE=/certs/privkey.pem` (by hand: those two lines, `ACME_EMAIL` may go) and
   restarts the stack. The proxy's log says `own certificate from /certs/fullchain.pem`.
3. System status shows the new issuer and expiry date. **Renewal is now yours**: put a calendar
   entry at the expiry date minus a month, replace the two files and run
   `docker compose --env-file .env.update restart proxy`. The worker's finding *expiring* is the
   safety net, not the plan.

Back to ACME: remove `TLS_CERT_FILE` and `TLS_KEY_FILE` from `proxy.env`, make sure
`ACME_EMAIL` is there, and restart the proxy; it obtains a certificate again.

### Own certificate from the portal (ADR 0070)

On a small installation (the bundled proxy, the installer's default) the superuser manages the
certificate source without the host: *Platform → Advanced settings → System status →
Certificate source*. The private key never leaves the host: it lives in the `portal-certs`
volume (uid 10001, mode 600), never in the database, so a database backup never carries it.

1. **Make a key and a request**: *Make a new key and request*. `web` makes an ECDSA P-256 key
   and a certificate signing request for the public address in the volume (`pending.key`,
   `pending.csr`). The page shows the request as text and offers it as `openplanner.csr`.
   Hand it to the CA (PKIoverheid or any other); a request does not disturb a certificate in
   use, and a new request replaces an earlier one.
2. **Place the chain** the CA issued under *Place or replace the certificate chain* (PEM,
   server certificate first, then the intermediates). The upload is refused with the reason
   when the file is not PEM, the chain does not belong to a key on this host, does not cover the
   public address, or is expired. The pending key becomes the served key (`privkey.pem`); the
   page shows fingerprint, subject, names, expiry and *Private key on this server: present*.
3. **Switch the source** to *Own certificate* and save. `web` writes `fullchain.pem` and
   `serial` next to the key; the proxy's watcher sees the new `serial` within
   `TLS_PORTAL_POLL_SECONDS` (10) and reloads Caddy with the pair. The proxy's log says
   `portal certificate <fingerprint> applied`.
4. **Check now** probes the public address at once: *System status* shows the new issuer and
   the finding (*in orde* for a publicly trusted CA, *niet vertrouwd* for a private one).
5. **Renew** before expiry: with the same key, place the new chain (one upload, served at once
   while the source is *own*); with a new key, make a new request first. **Renewal is the
   organisation's**: the worker's *expiring* finding and the system event `tls.certificate`
   are the safety net, so put a calendar entry at the expiry date minus a month.
6. **Back to Let's Encrypt**: switch the source to *Let's Encrypt*. `serial` and the chain are
   withdrawn from the volume, the watcher reloads Caddy without them and ACME applies again;
   the key stays for the next chain. *Remove the uploaded certificate* deletes the chain from
   the database (never the key) and is allowed only while Let's Encrypt is the source.

**Migrating an existing certificate**: place the chain and, in the second field, its private
key (unencrypted PEM) together. The key goes straight to the volume, write-only; it is not
kept anywhere else and never shown. Use this once; afterwards renew with requests.

**After a database restore on another host** the chain is there but the key is not: the page
says *Private key on this server: missing*, *own* cannot be chosen, and the proxy serves Let's
Encrypt until you make a new request and place its chain (or import the pair again). The
`portal-certs` volume is left out of the database backup on purpose (*Backup and restore*).

Precedence in the proxy: files named in `proxy.env` (`TLS_CERT_FILE`/`TLS_KEY_FILE`, above) win
over the portal, then the portal's pair, then ACME. The installer's `--own-certificate` also
writes `TLS_CERTIFICATE_SOURCE=own` into `.env`, which locks the portal setting: the page then
says the host manages the certificate and offers no forms. An operator who wants the choice out
of the portal altogether sets `TLS_CERTIFICATE_SOURCE=acme` in `.env` (ADR 0042 lock). Behind a
load balancer of your own (`--no-tls`) the block says the source does not apply.

Every request, upload, import and removal is in the audit log with the fingerprint and the
expiry date only. On the host, the volume and the proxy's view of it:

```bash
docker compose --env-file .env.update exec web ls -l /srv/portal-certs
```

```bash
docker compose --env-file .env.update logs proxy | grep 'portal certificate'
```

### Internal certificate authority for a lab (ADR 0112)

For a host without a public name (docker01: the name answers on the lab network only), Caddy
can issue the certificates itself.

1. `proxy.env`: `TLS_DOMAIN=<host>` and `TLS_INTERNAL=true` (no `ACME_EMAIL`); the installer
   writes this with `--internal-ca`. `PUBLIC_BASE_URL` is `https://<host>`.
2. Start the proxy (`docker compose --env-file .env.update up -d proxy`). The log says
   `internal certificate authority` and then `internal CA root published`.
3. **Install the root once per machine** that opens the portal. *Platform → Advanced settings →
   System status → HTTPS certificate* offers *Download root certificate* (a public certificate,
   no secret). macOS: open the file, add it to *Keychain Access* → *System*, set *Always
   Trust*. Windows: double-click → *Install* → *Local Machine* → *Trusted Root Certification
   Authorities*. iOS/Android: install the profile and enable full trust in the settings. Firefox
   uses its own store (*Settings → Privacy & Security → Certificates → Import*) unless it is told
   to use the system's.
4. The host's own checks (certificate probe, round trip to the public address) trust the root
   by themselves; System status says *in orde*, not *niet vertrouwd*.

Where it lives: the authority's private key stays in the volume `proxy-data` of the proxy, and
only the root certificate is copied to the volume `internal-ca`. Wiping `proxy-data` makes a new
authority: every machine must then install the new root. Not for production.

#### A lab that is not in DNS (docker01)

Moving docker01 from plain http to this took these steps, all without root, because
`.env.update` belongs to the host updater:

1. `git fetch --tags && git merge --ff-only v<rc>` in the checkout, so compose has the volume
   `internal-ca` and the `idp` service on the `edge` network.
2. `proxy.env` with `TLS_DOMAIN`, `TLS_INTERNAL=true` and `IDP_UPSTREAM`: then `idp:8080`, since
   ADR 0125 step 2 the provider's fixed address `172.31.240.4:8080`, which the installer writes.
   From step 3 the proxy refuses a name there.
3. `docker-compose.override.yml`: `proxy` and `idp` under the profile the installer set
   (`profiles: !override [dev]`), the proxy image pinned by hand
   (`ghcr.io/3corners-labs/openplanner-proxy:<rc>`; the updater pins it only when
   `.env.update` has it), the old `keycloak` under an inactive profile, and for `web` and
   `worker` `extra_hosts: ["<host>:host-gateway"]`: the name resolves on the lab network only,
   so without it the certificate and address checks cannot reach their own host.
4. `.env`: `PUBLIC_BASE_URL=https://<host>`; remove `OIDC_DISCOVERY_URL`, `OIDC_ISSUER`,
   `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` (the render script writes them to
   `secrets/keycloak-app.env`); `TLS_CERTIFICATE_SOURCE=own`.
5. `secrets/keycloak.env`: set `KC_OPENPLANNER_BASE_URL=https://<host>` (an existing value wins
   over `PUBLIC_BASE_URL`), run `scripts/render-keycloak-realm.sh`, and recreate `idp`.
6. An existing realm is not re-imported: set the redirect URI, web origin and post-logout URI of
   client `openplanner-admin` to the https address with `kcadm.sh` (today through the helper of
   *Opening the admin console*, which logs in on `http://localhost:8080/idp` itself).
7. `docker compose --env-file .env.update up -d --force-recreate web worker proxy`.
8. Verify with `oidc-check`, `tls-check` and `address-check` from `web`.
9. Since ADR 0126 (with the release that brings it): follow *Opening the admin console* (under
   *Bundled identity provider*), then check that `https://<host>/idp/admin/` answers 404 from
   another machine.

#### The bundled identity provider behind the proxy

With `IDP_UPSTREAM=172.31.240.4:8080` in `proxy.env`, the provider's fixed address on `edge` (ADR
0125 step 2), the proxy serves the bundled Keycloak under `/idp` on the same host name and
certificate. Run `scripts/render-keycloak-realm.sh` after `PUBLIC_BASE_URL`
is `https://<host>`: it writes `KC_HOSTNAME=https://<host>/idp`, `KC_HTTP_RELATIVE_PATH=/idp` and
`KC_PROXY_HEADERS=xforwarded` for Keycloak, and the whole login (`OIDC_DISCOVERY_URL`,
`OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, the admin URL) into
`secrets/keycloak-app.env`, which web and worker read after `.env`. Remove the same names from
`.env` so one place holds them, recreate `idp`, `web` and `worker`, and log in to the portal,
which sends you to Keycloak's login under `https://<host>/idp/realms/openplanner/`. Port 8780 is
no longer needed: remove any published port of `idp` other than `127.0.0.1:8080` from
`docker-compose.override.yml`.

Only the login is public (ADR 0126, `deploy/proxy/idp.caddy`): the proxy passes
`/idp/realms/openplanner/*` (the login, its OIDC endpoints and the account console) and
`/idp/resources/*`, and answers 404 itself for the rest of `/idp`, the admin console
(`/idp/admin`) and realm `master` among it. It removes the portal's cookies before a request
reaches Keycloak, keeps every cookie Keycloak sets under `/idp/`, drops the answers' headers that
act on the whole host, and adds a policy that lets a Keycloak page fetch and post only under
`/idp/`. The admin console is on the host's loopback: see *Opening the admin console* under
*Bundled identity provider*. The staff directory and the login's back channel use the
provider's fixed address (`http://172.31.240.4:8080/idp/...`) on the internal network and do
not pass the proxy.

A reverse proxy of your own in front of the bundled Keycloak must do the same: pass only those
two paths, and refuse a path that is one of them only once decoded or resolved (an encoded slash,
dot or backslash, a dot segment, a `;`), remove the `Cookie` pairs whose name starts with `__Host-` and the one named `lang`,
rewrite every `Path` attribute of a `Set-Cookie` that lies outside `/idp/` to `/idp/` (a
browser uses the last one) and drop its `Domain`, drop
`Service-Worker-Allowed`, `Clear-Site-Data`, `Alt-Svc`, `NEL`, `Report-To`,
`Reporting-Endpoints`, `Accept-CH` and `Critical-CH`, send the portal's own
`Strict-Transport-Security` and `Permissions-Policy`,
`Cross-Origin-Opener-Policy: same-origin-allow-popups` and the added `Content-Security-Policy`,
and refuse a request with a `Service-Worker` header. It sets `X-Forwarded-For` to the visitor's
address alone (Keycloak records the first address it is given, so an appended one lets a
visitor choose theirs; nginx's `$proxy_add_x_forwarded_for` appends) and sets or removes
`X-Forwarded-Proto`, `-Host` and `-Port` itself. Every answer it makes itself (a refusal, an
error page, a body over its limit) must carry the portal's own security headers, as
`handle_errors` in `deploy/proxy/Caddyfile` does for Caddy's handlers. `deploy/proxy/idp.caddy` is the reference.

### Test the certificate flow end to end (ADR 0064)

On a host with a public DNS name and ports 80 and 443 open (docker01 in the lab):

1. `scripts/install.sh --mode lab --tls-domain <host> --acme-staging` (or `--mode test`). The
   proxy obtains a staging certificate; the log says `certificate obtained successfully`.
2. Open *Platform → Advanced settings*: the certificate block shows the staging issuer and the
   finding *niet vertrouwd*; the audit log (superuser) has a system event `tls.certificate`
   with reason `untrusted`. The browser warns, as expected.
3. Remove `ACME_CA` from `proxy.env`, delete the staging certificate
   (`docker compose --env-file .env.update stop proxy && docker compose --env-file .env.update rm -f proxy && docker volume rm openplanner_proxy-data`)
   and start again. Within the check interval (or at once with `tls-check`) System status says
   *Let's Encrypt* and *in orde*, and the system event records the return to `ok`.
4. The renewal itself is Caddy's: it runs when 30 days are left. The status page shows the new
   expiry date then, and *expiring* appears only if it did not happen.
5. Optionally the own-certificate path: a self-signed pair in `certs/`, `--own-certificate`,
   System status says *niet vertrouwd* with your own issuer; back to ACME as above.
6. The portal path (ADR 0070): on *Advanced settings* make a request, sign it with any test CA
   (or import a self-signed pair for the host with its key), place the chain, switch the source
   to *own*, press *Check now* and see your own issuer with *niet vertrouwd*; switch back to
   Let's Encrypt and see *ok* again, without touching the host.

### Standards the proxy and the address follow (ADR 0086)

The standards below are the yardstick for the TLS proxy, the certificate processes and the proxy
headers; the table is the one place that says which version is followed. A change of a standard
(a new NCSC version, a change on the Forum Standaardisatie list) is a new ADR that amends it.
"Asserted by" is what fails when the installation drifts; `scripts/check-proxy.sh` (`make
proxy-check`, CI step *proxy check*) runs against the bundled proxy in every certificate mode
(ACME, the portal's certificate, an own certificate from files).

| Process | Standard | What OpenPlanner does | Asserted by |
|---|---|---|---|
| Obtaining and renewing a certificate | ACME, RFC 8555, `http-01`; CAA, RFC 8659 | Caddy as ACME client, renewal at a third of the lifetime; ask your DNS operator for a CAA record that allows your CA (Let's Encrypt: `0 issue "letsencrypt.org"`) | `check-proxy.sh` pass 1 against Pebble |
| Certificate contents and chain | X.509, RFC 5280; names in `subjectAltName`, RFC 6125 | An uploaded chain is validated for order, validity, names and key match (ADR 0070); the probe verifies the served chain against the system CA bundle (ADR 0064) | `tests/domain/test_own_certificate.py`, `tls-check` |
| Private key of an own certificate | NCSC TLS guidelines (key types, sizes); PKIoverheid CPS: the subscriber makes the key | ECDSA P-256 made on the host, never transported, never in the database or a backup (ADR 0070) | `tests/domain/test_tls_source.py` |
| TLS versions and cipher suites | NCSC-NL *ICT-beveiligingsrichtlijnen voor TLS* v2.1 (*Goed*, *Voldoende* at most), RFC 8446 | TLS 1.3 and 1.2 only, AEAD suites, OCSP stapling: Caddy's defaults, never weakened, no setting | `check-proxy.sh`: TLS 1.0 and 1.1 refused, 1.2 (with a GCM or ChaCha20 suite) and 1.3 accepted |
| HTTPS and HSTS | Forum Standaardisatie *pas toe of leg uit* (HTTPS, HSTS); RFC 6797; `max-age` of at least one year | Port 80 redirects with 308 and otherwise answers only ACME; the app sends `Strict-Transport-Security: max-age=63072000; includeSubDomains` (two years), never on port 80 | `check-proxy.sh`: the redirect, the header on a proxied response (at least a year, `includeSubDomains`), none on port 80 |
| Proxy headers | `X-Forwarded-For`, `-Proto`, `-Host` (de facto; RFC 7239 `Forwarded` is **not** read by uvicorn); OWASP: trust them from named proxy addresses only | Caddy sets them and drops what the client sent; uvicorn honours them from `FORWARDED_ALLOW_IPS` only, never `*` | `check-proxy.sh`: `address-check` through the proxy is `ok` (https seen, headers honoured), and `proxy_not_trusted` with a wrong `FORWARDED_ALLOW_IPS`; a forged `X-Forwarded-For`, `-Proto` and `-Host` from the visitor is replaced by the proxy (read from the wire between proxy and web, in every pass) |
| HTTP security headers | OWASP ASVS 4.0 V14.4 | CSP, HSTS, `X-Frame-Options` on admin, `Referrer-Policy`, `X-Content-Type-Options` come from the app, not the proxy, so an own reverse proxy changes nothing | `tests/api/test_health.py` |
| Responsible disclosure | RFC 9116 | `/.well-known/security.txt` (ADR 0003) | existing test |
| External check of the public address | internet.nl *Website test* (Forum Standaardisatie, NCSC) | The go-live check and the yearly review below | a person |

With a reverse proxy of your own (`--no-tls`) the script does not run against it; ask its
operator for the same: TLS 1.2 and 1.3 only, HSTS (the app already sends it, do not strip it),
`X-Forwarded-*` set and not passed through from the client, the browser's `Sec-Fetch-*` and
`Sec-Purpose` headers passed on unchanged (without them the audited downloads of the admin
portal lose their cross-site guard, see `docs/threat-model.md`), and run `address-check`.

### Go-live check of the public address (ADR 0086)

Before the first real participant and then once a year, and after every change of proxy,
certificate source or domain:

1. `docker compose exec web python -m app.cli address-check` exits 0: the name reaches this
   installation over https and the proxy is trusted (*Address and proxy* on System status says
   the same). Fix a finding with the table in *Address and proxy* above.
2. `docker compose exec web python -m app.cli tls-check` says *in orde*, with the issuer you
   expect and the days left.
3. Run the internet.nl **Website test** (`https://internet.nl/site/<host name>/`) against the
   public address, and the **Email test** for the sender domain (ADR 0073; the worker also
   re-checks every sender domain each `mail_domain_recheck_hours` and raises the system event
   `mail.domain_check` when a record gets worse). Open the report's
   *IPv6*, *DNSSEC*, *HTTPS* (TLS, HTTP headers incl. HSTS, certificate) and *Application
   security options* parts. Expected: 100% on *HTTPS* and *Application security options*; IPv6
   and DNSSEC depend on the host's network and the registrar. A part below 100% is a finding:
   fix it, or write the reason in the record below. Do not paste the report's link into a public
   place. With an `AAAA` record, also check the three points of *Visitors over IPv6* in
   *Address and proxy* above: internet.nl sees that the site answers over IPv6, not whether the
   app sees each visitor's own address.
4. Add a row to the record.

**TLS audit** (date, address, who ran it, score per part, findings and what was done):

| Date | Address | Run by | Website test: HTTPS / security options / IPv6 / DNSSEC | Findings and action |
|---|---|---|---|---|
| (none yet) | | | | |

### Go-live check of the alert recipients (ADR 0162)

Before the first real participant, and again when one of them leaves:

1. Name two people who get the platform's alerts. They are different people, and at least one of
   them is not the administrator who does the daily work: an alert can be about that person.
2. Add both under *Platform → Integrations → Alerts to administrators*. The page proposes the
   first superuser who logged in.
3. Choose **Send a test alert** for each. Each opens the link in the message and chooses
   **Confirm**. The page then says *Confirmed recipients: 2 of 2*.
4. Write the two names in the go-live record. OpenPlanner sees two addresses, not two people.

*System status* and the overview show a warning while fewer than two are confirmed. A recipient is
asked again before `alert_recipient_confirm_days` (180) are over. Nothing stops working when nobody
answers, so read the warning. "The link no longer works": it was used, replaced by a newer test, or
is older than a tenth of the period; send a new test alert. After a change of the mail server or
the bot, every recipient on that route confirms again.

### Who approves a heavy change (ADR 0162)

Choose this before go-live, after the recipients above, under *Advanced settings*, setting
`heavy_change_approval`. Until then nothing waits and *System status* says so. After the update that
brings this, choose once you no longer want to go back to the version before (the portal offers that
for 24 hours): that one does not know the choice.

- `two_people`: take this when there are two superusers who are two people. Each needs an email
  address of their own in the identity provider and has logged in once.
- `one_administrator`: take this when there is one superuser. It is worth something only when a
  recipient of the alerts is somebody else.

Then try it: switch a test destination off, approve or wait, and carry it out.

**The other person is away, or no message arrives.** On the host the choice changes at once, and the
recipients get the signal `protection.weakened`:

```sh
docker compose exec web python -m app.cli settings set heavy_change_approval one_administrator
docker compose exec web python -m app.cli settings set heavy_change_approval none
```

What already waited for two people keeps waiting for two people: stop it and propose it again. Go
back to the stricter choice when the reason is over. Do not lose the superusers' second factor and
the host at the same time: the host is the only way out.

**A configuration document through the machine API is refused with `approval_required`.** It does
something heavy. Apply it in the portal, or on the host with `config apply`.

**The mail server is broken and its repair waits.** With one administrator the waiting time starts
only when a message arrives. Add a recipient on another channel, or repair the server on the host with
`settings set smtp_host` and the other `smtp_` settings. A password cannot be set there: set
`heavy_change_approval` to `none`, enter it in the portal, and choose again.

## The trial booking of a test group (ADR 0139)

`python -m app.cli flow-check` books a test group as a participant and says which step failed,
in codes, on one line. Use it after an update, when a participant reports "no meeting", or to
see what the worker's alert *Trial booking of {group}* (action `flow.check`) found.

```bash
docker compose exec web python -m app.cli flow-check \
  --base-url https://beta.example.org --group acme-test \
  --email flowcheck@example.org --mail-url http://mailpit:8025
```

The steps, in order: `slot` (a free time on `/g/{slug}`), `book`, `mail` (the confirmation arrives
in the test mailbox, Mailpit's API, never published), `confirm`, `meeting` (a meeting and a join
link exist: the worker makes it within a minute), `launch_app` (only with `--expect-launch-app`
and a join page that is open: the join redirect keeps `launchApp=true`, ADR 0075), `cancel`. A
booking the run made is cancelled and the test address is cleared from the mailbox, whatever
failed. Exit code 0: every step that ran went well; 1: `failed <step> <code> after=<steps>`;
2: not configured. Codes: `no_slot`, `video_unavailable` (the gate of ADR 0139 step 3 refuses),
`no_mail`, `no_meeting`, `launch_app_missing`, `cancel_failed`, `http_<status>` and
`network_<error>`.

The worker runs the same check after every update and every `FLOW_CHECK_INTERVAL_HOURS`
(default 24, platform setting) when `FLOW_CHECK_GROUP`, `FLOW_CHECK_EMAIL` and
`FLOW_CHECK_MAIL_URL` are set (environment; an environment without a test group and a test
mailbox leaves them empty and nothing runs). Use a test group of a test organisation and an
address in the test mailbox's domain only.

What the test group must be: not a production contact-center group (a confirmed booking makes a
real meeting and, for a contact-center group, a real dispatch), a group of a test organisation
(the run counts in usage reports), and with a short confirm-by time (a booking whose mail never
came stays pending until then). Run one at a time: the worker and the CLI share the test address
and the mailbox, and one run clears the other's mail. A run you start by hand writes no event, so
an open alert closes at the worker's next run, not at yours.

## Time zones and clock format

Each group has an IANA time zone (default `Europe/Amsterdam`), chosen from a list in the
group settings. Times are stored in UTC and converted only for display, so summer and winter
time need no action: the rules come from the pinned `tzdata` package, which Renovate updates
when IANA publishes a change. A day in the agenda runs from local midnight to local midnight
(23 hours in March, 25 hours in October).

`TIME_FORMAT` sets how clock times are written in the admin portal, booking pages and messages:
`24h` (default, `15:05`), `12h` (`3:05 PM`) or `locale` (24 hours in Dutch, 12 hours in English).
Restart `web` and `worker` after changing it.

## Admin portal login (PingFederate)

Without `OIDC_DISCOVERY_URL` the admin portal is disabled; participants' pages work regardless.
In production also set `SESSION_SECRET` (at least 32 random bytes); the image refuses to start
without it, and with an `http` discovery URL or without `OIDC_CLIENT_SECRET` (ADR 0013). The one
http discovery URL production accepts is the bundled identity provider's internal address,
`http://172.31.240.4:8080/idp/realms/openplanner/...` with an https `OIDC_ISSUER`, as
`scripts/render-keycloak-realm.sh` writes it (a recorded exception, ADR 0125): the provider's
fixed address on the `edge` network, never the name `idp`, which this host's DNS could answer
while the container is down (ADR 0125 step 2). A host whose login still names `idp` (installed
before that step) is refused at start in production; the installer of this release moves it (see
*Fixed addresses on the host* below). A host that
leaves the bundled provider runs the installer with `--idp own`, which deletes
`secrets/keycloak-app.env` (Compose reads that file after `.env`, so its login would otherwise
win over yours), removes the `/idp` route from `proxy.env` and stops the `idp` and `idp-db`
containers; their volumes and `secrets/keycloak.env` stay for the way back.

In PingFederate, create an OIDC client:

| Setting | Value |
|---|---|
| Client type | confidential, authorization code, PKCE (S256) allowed |
| Client ID | `openplanner-admin` (or set `OIDC_CLIENT_ID`) |
| Redirect URI | `https://<host>/admin/callback` |
| Post-logout redirect URI | `https://<host>/admin/logged-out` |
| ID token signing | RS256, PS256 or ES256 (symmetric algorithms are refused) |
| Scopes | `openid profile email` |
| Claims in the ID token | `roles`, `organisations`, `groups` (multi-valued; names configurable with `OIDC_ROLE_CLAIM`, `OIDC_ORGANISATION_CLAIM`, `OIDC_GROUP_CLAIM`) |
| Second factor (ADR 0100) | optional until the IdP team names its values: the ID token must carry an `amr` out of `OIDC_MFA_AMR_VALUES` (default `mfa otp hwk swk`) or an `acr` out of `OIDC_MFA_ACR_VALUES` (empty: `OIDC_ACR_VALUES`, default `mfa`, which OpenPlanner also sends as `acr_values`). Then set `ADMIN_MFA_REQUIRED=true` |
| Role values | `openplanner-superuser`, `openplanner-org-admin`, `openplanner-group-admin`, `openplanner-auditor`, `openplanner-agent` (ADR 0043; configurable with `OIDC_ROLE_*`) |

Organisation and group claims carry the slugs shown in the portal (`/g/<group-slug>`). A claim
without the matching role grants nothing. Fill these claims only from sources that admins
manage (directory groups or attributes users cannot edit themselves); a self-editable attribute
would let anyone grant themselves the superuser role.

Roles are read at login and kept in the session for its lifetime (`ADMIN_SESSION_HOURS`,
default 8). The session lives on the server (table `admin_sessions`, ADR 0098): logging out,
a new login and `admin_idle_minutes` (default 60) end it at once, whatever copy of the cookie
someone holds. After the release that introduced it everyone logs in once more, and once more
after the release that renamed the cookie (below). Changes need a login of at most `ADMIN_REAUTH_MINUTES` (default 60, ADR 0015):
older sessions pass through PingFederate first, which refreshes the roles. A revoked role
therefore stops granting changes within an hour; reading continues until the session ends.
**Heavy changes** (staff by a superuser, identity providers, log destinations, alert targets, the
configuration document, the login mapping, deleting an organisation, API clients) ask a login the
person really makes (ADR 0162). Check this once per provider before go-live: log in, wait two minutes, open *Log
destinations → Add*, and see that the provider asks for the password or second factor
although you are logged in. Asks nothing and the form opens: the provider reports a login that did
not happen; its administrator must honour `prompt=login`. "Logging in failed" with
`login_not_proven` in the audit log: the provider sends no new `auth_time`; have it added to the ID
token. Until then `ADMIN_PROVEN_LOGIN_REQUIRED=false` (and a restart of `web`) lets a
recent login do, which is less safe.

For an urgent revocation, end every session on the host (below) or, as the last resort,
rotate `SESSION_SECRET`.

**Ending all admin sessions (ADR 0098).** On the host, in the `web` container:

```sh
docker compose --env-file .env.update exec web python -m app.cli sessions end-all --reason cli
```

`--reason` is one of `cli` (an operator's choice), `restore` (after a database restore) and
`secret_rotated` (with a `SESSION_SECRET` rotation). The command ends every live session, so
everyone logs in again, and writes one audit event (`admin.sessions_ended_all`, actor
`system:cli`) with the reason and the number of sessions, never an identifier. The worker
deletes ended rows and rows past `ADMIN_SESSION_HOURS` once an hour; the history stays in the
audit log.

**Offboarding a person (ASVS V7.4.2).** Switching a person off at the identity provider does
not end the session OpenPlanner already holds. The route is:

1. Switch the person off at the identity provider (or remove their groups and claims there).
2. End their sessions at once: an organisation admin or the superuser opens the person under
   *Staff* and presses *End all sessions* (permission `staff.manage`, ADR 0098 step 3).
   This ends every session of the person, also those for other organisations, and writes the
   audit event `admin.sessions_ended_by_admin` with the administrator, the person and the number.
3. Without that, their open session lapses at the idle limit (`admin_idle_minutes`, default 60)
   at the latest, and in any case at its absolute end (`ADMIN_SESSION_HOURS`, default 8). Every
   new login needs the identity provider, which now refuses it.
4. Only when the whole installation is at risk, end all sessions on the host (above). It also
   logs out everyone else, who log in again.
5. Suspend the person in the portal (*Staff*, *Suspend staff member*, `staff.manage`, ADR 0046
   step 2): a login is refused whatever the identity provider says, and their sessions end in
   the same step (`staff.suspended`). Lift it with *Lift suspension* if the person returns.
6. The superuser may erase a suspended person's name, roles and memberships (`staff.erase`).
   It also happens by itself after `STAFF_RETENTION_DAYS` (default 365) without a login: the
   worker's daily housekeeping writes `staff.erased` and logs `staff.erased` with a count. A
   `staff.erase_failed` warning in the worker log means the run failed; the next run repeats it
   (it is idempotent). Note the date for the audit trail.

The cookie name follows `PUBLIC_BASE_URL` (ADR 0098 step 4), not `ENVIRONMENT`. On an `https://`
address the cookie is `__Host-op_admin` with `Path=/`, `Secure`, `HttpOnly`, `SameSite=Lax` and
no `Domain`; this also holds on a test host (`ENVIRONMENT=test`). On an `http://` address
(development, or a host that has not moved to HTTPS yet) it stays `op_admin` with
`Path=/admin` and no `Secure`, because browsers refuse a prefixed cookie without it. After
the update that introduced the new name, every administrator on an https host has to log in once
more: the old `op_admin` cookie is no longer read. Setting `PUBLIC_BASE_URL` to the `https://`
address (ADR 0064, ADR 0086) is what switches a host to the new cookie.

Logout sends `client_id` and `post_logout_redirect_uri` to the `end_session_endpoint`, without
`id_token_hint`. Check during set-up that PingFederate accepts this and ends the SSO session;
otherwise the admin is logged straight back in on the next visit. Check a new set-up by logging in with one account per
role and comparing "Mijn rechten" with `docs/authorization.md`; denied attempts and logins are
in the audit log.

If PingFederate is down, admins cannot log in; booking, reminders and dispatch keep working.
Rotating `SESSION_SECRET` logs every admin out. Rotating the client secret needs the new value
in `OIDC_CLIENT_SECRET` and a restart of `web`.

### PingFederate attribute contract: entitlements (ADR 0049)

Next to the three claims above, the portal can take its rights from **one claim with role and
scope per value** (`OIDC_ENTITLEMENT_CLAIM`, default `openplanner_entitlements`, multi-valued in
the ID token). Each value is one right:

| Role reach | Value | Example |
|---|---|---|
| everything | `<prefix>:superuser` | `openplanner:superuser` |
| organisations | `<prefix>:<role>:<org>` | `openplanner:org_admin:org-a` |
| groups | `<prefix>:<role>:<org>/<group>` | `openplanner:group_admin:org-a/balie` |

`<role>` is the role's key (`superuser`, `org_admin`, `group_admin`, `auditor`, `agent` or
`custom.<id>`); `<org>` and `<group>` are the **IdP values** shown on *Koppeling
identiteitsprovider* in the portal (they start as the slugs and are changed there, never by a
rename). The simplest contract is one directory group per value, mapped 1:1 into the claim;
the portal's page offers the full list as a text download. Values without the prefix are
ignored, so the claim may be filled from a shared attribute. A value with the prefix that the
installation does not recognise gives nothing and shows on the person's staff page with the
reason.

Test a contract without a login: put sample claims in a JSON file (`sub` plus the claims) and run

```sh
docker compose exec web python -m app.cli oidc-check --claims /tmp/sample-claims.json
```

It prints the mode, every grant and every refused value with its reason.

**Switching over.** `OIDC_CLAIM_MODE` (environment, restart `web`). `legacy` and `shadow` are
deprecated (ADR 0142): System status says so, and they stop working in the release after the
one that made `entitlements` the default (a host still on them is refused at start from then on):

1. `legacy` (the rollback, and the default before ADR 0049 step 4d): the three claims decide.
   A login whose claims are ambiguous (two roles of one reach while that reach's claim names
   more than one organisation or group) is refused with `ambiguous_claims` and audited: that combination handed out rights nobody gave.
   Before the first release with this check, look for such admins in PingFederate and either
   give them entitlements or split their roles.
2. `shadow`: the three claims still decide; every login also parses the entitlement claim and
   writes `auth.entitlement_mismatch` to the audit log when the two disagree. Run it for a full
   working week; no mismatch means PingFederate is right. System status shows the count of the
   last `idp_mapping_refused_window_days` (default 30), so you need not read the audit log to see
   whether it is zero.
3. `entitlements` (the default since step 4d): only the entitlement claim decides. An
   installation whose identity provider does not send the entitlement claim yet **cannot log in
   to the admin portal after the update** until the IdP team has the claim in place: set
   `OIDC_CLAIM_MODE=legacy` in `.env` before updating, move to `shadow` once the claim is
   sent, and to `entitlements` when `shadow` has run clean for a full working week. The
   bundled Keycloak sends the claim when its realm was imported from a template with the
   `openplanner_entitlements` mapper and the user has the `entitlements` attribute (Keycloak
   imports the realm once); check a user with `oidc-check --claims`. Rollback: set `legacy`
   and restart. `legacy` and `shadow` go away in a later release.

The prefix (`OIDC_ENTITLEMENT_PREFIX`, default `openplanner`) separates installations that
share one PingFederate: give acceptance `openplanner-acc`, and production values never work
there. The claim name and the prefix are class C settings with the dry run of §8; the host
resets them like the other login settings.

### Second factor required (ADR 0100)

`ADMIN_MFA_REQUIRED` (class B, default `false`) makes `web` refuse
a login whose ID token shows no second factor. MFA itself is the identity provider's: with
the bundled Keycloak the realm asks for an authenticator app or a security key (`acr` `mfa`,
level 2) and `super` must register one at the first login (set `ADMIN_MFA_REQUIRED=true` in `.env` for the
bundled Keycloak; the installer does it in step 2 of ADR 0090); with PingFederate the IdP team's
policy must set `amr` or `acr` (see the table above). The web log has `oidc.mfa_missing` and
the security log `admin.login` with reason `mfa_required`; neither holds a claim value.

**MFA locks the superuser out** (lost phone, a policy that does not emit `amr`). There is no
break-glass login. Fix it at the identity provider: with the bundled Keycloak open the admin
console on the host (*Opening the admin console* under *Bundled identity provider*; realm
`openplanner` → *Users* → `super` → *Credentials*, delete the OTP credential; the next login
asks to register a new one). If the IdP cannot be fixed in time, use the host
CLI of the next section (closure, `oidc-check`); lowering the requirement is a deployment
change in `.env` (`ADMIN_MFA_REQUIRED=false` and a restart of `web`), a decision for the
product owner.

### Nobody can log in (ADR 0042 §8)

There is no login bypass, fallback IdP or local account. Diagnose and act from the host:

1. **Check the configuration** without logging in:
   `docker compose exec web python -m app.cli oidc-check`. It reads the discovery document and
   the signing keys only, and reports the signing algorithms, PKCE, the redirect URL
   (`https://<host>/admin/callback`, https in production) and whether a client secret is set,
   followed by the effective claim mapping (`OIDC_ROLE_CLAIM` … `OIDC_ROLE_AUDITOR`) with its
   source (`env` or `default`). It prints no secrets. Exit code 1 means a required check failed.
2. **Logged in, but "no role".** The web log has `oidc.no_role` (or `oidc.no_scope` for an
   organisation or group admin without organisations or groups) with `missing_claim`, the
   claim the mapping looked for and did not find, `role_values_seen`, how many role values
   came in but matched none of `OIDC_ROLE_*`, and `claims_present`, the *names* of the
   claims in the ID token. Values are never logged. Typical cause: the claim or a role value
   was renamed at PingFederate. Fix it there, or set the matching `OIDC_*` variable and
   restart `web`. A mapping changed in the portal (ADR 0042 §8) is undone from the host
   without a restart:

   ```sh
   docker compose exec web python -m app.cli settings reset OIDC_ROLE_CLAIM
   docker compose exec web python -m app.cli settings set OIDC_ROLE_SUPERUSER openplanner-superuser
   ```

   Both are audited as `system:cli`; the portal itself only saves a mapping after a dry run
   on the superuser's own fresh login.
3. **Teams must close while the IdP is down** (ADR 0024, same rules, mails and audit as the
   portal; the audit log shows the actor `system:cli`):

   ```sh
   docker compose exec web python -m app.cli closure start --group SLUG \
     --notice-nl "Door een storing …" --notice-en "Due to an outage …" [--end 2026-11-02T08:00+01:00]
   docker compose exec web python -m app.cli closure lift --group SLUG
   ```

   Use `--organisation SLUG` instead of `--group` for every team of an organisation (teams
   that already have a closure are skipped). `--end` needs an offset; without it the closure
   lasts until it is lifted. Lifting from the host never reinstates appointments: moving,
   reinstating and cancelling wait until someone can log in to the portal (*Noodsluiting*).
   The notices are shown to participants and mailed: plain text, no names or other personal data.

### Staff who stayed away (ADR 0046 point 9b)

The worker suspends a person who has not logged in for 180 days (class D, per organisation:
*staff_auto_suspend_after_days*, 30 to 730), before the retention erases the record. The step
is **on by default**, and the first daily run after an update that brings it suspends everyone
who has already been away longer than that; a superuser is never suspended. If that is not wanted,
switch *staff_auto_suspend_enabled* off per organisation in the portal before updating. A
suspended person is reinstated on the staff page (*Staff*), by an administrator whose scope covers them, and gets a
fresh period from that moment.

## Creating and removing an organisation's contact-center setup (ADR 0132 steps 2 to 4)

The page *Inrichting* under an organisation's contact-center card compares what its groups need
with what its tenant holds. Its button *Apply* creates what is missing, through the
organisation's own Service App, only when the host allows it:
`CONTACT_CENTER_PROVISIONING_WRITE=true` in `.env` (class B, off by default), then restart `web`.
Off, the page only compares and says why. The Service App then needs `cjp:config_write` next to
`cjp:config_read`; without it the first create is refused and the page shows the platform's
reason. *Apply* never changes or deletes an object; it records what it made in
`contact_center_objects`, so a later *Remove* (step 4) can only touch those. To stop all writing
at once, set the switch back to `false` and restart `web`.

Since step 3 *Apply* also imports OpenPlanner's flow for each task kind into the organisation's
Flow Designer project, publishes it, and makes an entry point per asset that starts the group's
flow. A group whose field *Eigen WxCC-flow* names a flow keeps that flow: OpenPlanner reads it by
name and never imports, publishes or changes it; check its branches with **Check integration**
on the group. When groups are added after the first *Apply*, OpenPlanner's flow shows as *out of
date*: *Apply* does not yet publish a new version (step 3b) and makes no new entry point onto it,
so give the new group its branch (and entry point) by hand in Control Hub. Until then a task of
the new group ends in the flow's default branch, which ends the flow: it reaches no queue, not
another group's either, and shows as not taken. A flow that was imported but whose publish was
refused is recorded as made and shows as *present*, so the next *Apply* makes its entry point:
publish it in Flow Designer before the first task.

Since step 4 the card *Verwijderen* on the same page deletes what OpenPlanner recorded, under the
same switch, after the administrator types the prefix: the last made first, each object found by
its platform id and deleted only while its name still carries the prefix. Each flow is exported
first and offered in the answer as a download; OpenPlanner keeps no copy, so the administrator
saves it at once. A flow that cannot be exported is not deleted. When the platform refuses a
delete (an object another one still uses), *Remove* stops and the rest stays recorded: remove what
uses it in Control Hub, or point it elsewhere, and run *Remove* again. Users and their assignments
are never touched. Once nothing is recorded, the prefix on the card can be chosen again.

## Identity providers of organisations (ADR 0083)

Organisations can bring their own identity provider; the superuser registers it on the
organisation's *Login* sub-tab, with its e-mail domains, each verified by a TXT record. Logins
go there only when the host allows it: `ORGANISATION_IDPS_ENABLED=true` in `.env` (class B,
off by default), then restart `web`. With the switch off, `/admin/login` goes straight to the
platform provider and sessions that started at an organisation provider end at their next
request; registrations and domains stay as they are. The worker re-checks every verified
domain every `idp_domain_recheck_hours`; a record that disappears raises the system event
`idp.domain_check` and, after `idp_domain_grace_days`, the domain stops routing.

**Registering an organisation's provider.**
1. In the portal: Organisations › *organisation* › Overview › Authentication › *Add*. Enter the
   discovery URL and the client id, and choose the client authentication:
   - `private_key_jwt` (default): give the organisation's IdP team the JWKS address shown on
     the provider's page;
   - otherwise `client_secret_basic` with their secret.

   Give them the callback URL shown on the page too.
2. Do a test login. It shows the claims and the rights they resolve to, without a session.
   Then switch the provider on.
3. Add the organisation's e-mail domains. Each shows a TXT record
   (`_openplanner-challenge.<domain>` = `openplanner-domain-verification=<token>`); once the
   organisation has published it, press *Verify*.
4. Set `ORGANISATION_IDPS_ENABLED=true` on the host and restart `web` and `worker`. From then
   on the login page asks for the address first.

**Rotating the key** (`private_key_jwt`): *Rotate key* on the provider's page. The new key
signs at once; the old one stays in the JWKS for 24 hours, so the IdP's cache can follow.

**Outside production**, a domain under `.test`, `.example`, `.invalid` or `.localhost` counts as
verified without a TXT record, and the issuer the discovery document announces is pinned even
when it differs from the discovery address. Both serve a lab or the e2e test. Production keeps
both checks strict.

From the host, without the portal (ADR 0083 point 19):

```sh
docker compose --env-file .env.update exec -T web python -m app.cli oidc-check --idp <key>
docker compose --env-file .env.update exec -T web python -m app.cli idp disable <key>
```

The check passes the provider's discovery address through the outbound guard, then reads
its discovery document and key set against the issuer pinned at registration. It also
shows the client authentication method, whether the provider is on, and its domains with
their state. No login is started and no secret is printed.

`idp disable` switches one provider off when the portal cannot be reached, for example
because the provider misbehaves. It is audited as `system:cli`, and the provider's sessions
end at their next request. Switching it on again, and adding or removing providers, stays in
the portal behind a superuser login.

## Bundled identity provider (ADR 0090)

A `test` or `lab` installation can log in without an identity provider of the organisation's
own: the compose profile `idp` runs Keycloak on the host with one client, `openplanner-admin`,
and one user, `super`, who holds every built-in role. It is an identity provider like any other
(ADR 0013 applies, no local account, no bypass); only its secrets are generated on the host.

**Where the secrets are.** `secrets/keycloak.env` (mode 600, next to `secrets/secrets.env`,
never copied off the host) holds the admin console password (`KC_BOOTSTRAP_ADMIN_PASSWORD`,
user `admin`), the client secret (`KC_OPENPLANNER_CLIENT_SECRET`) and the first password of
`super` (`KC_SUPER_PASSWORD`), and the secret of the service account that manages staff
(`KC_DIRECTORY_CLIENT_SECRET`). The script also writes `secrets/keycloak-app.env` (mode 600) with
`KEYCLOAK_ADMIN_URL`, `KEYCLOAK_DIRECTORY_CLIENT_ID` and `KEYCLOAK_DIRECTORY_CLIENT_SECRET`,
which `web` and `worker` read after `.env` (ADR 0106). The realm Keycloak imports is
`secrets/keycloak-realm.json`, rendered from `deploy/keycloak/realm.template.json`:

```sh
cd ~/openplanner
scripts/render-keycloak-realm.sh
docker compose --profile idp up -d idp
```

`scripts/install.sh` runs this for you (`--idp bundled`, the default in `test` and `lab`, ADR 0106
step 5): run the script by hand only to render again after a change of the public address. It
generates every value that is missing, keeps the ones that exist, takes the portal's address
from `PUBLIC_BASE_URL` in `.env` (the redirect URIs, and the https hostname of Keycloak), and
prints no value. The login (`OIDC_DISCOVERY_URL`, `OIDC_ISSUER`, `OIDC_CLIENT_ID`,
`OIDC_CLIENT_SECRET`) is written to `secrets/keycloak-app.env`, so nothing is copied into
`.env`. `OIDC_ISSUER` is `<KC_HOSTNAME>/realms/openplanner`: Keycloak announces its public
address, not the internal address it is fetched on, and the login is refused on any other issuer
(ADR 0097).
`python -m app.cli oidc-check` compares the two and names the issuer to set when they differ.
When Keycloak itself sits behind a TLS proxy and OpenPlanner fetches its discovery document over
https, set `KC_PROXY_HEADERS=xforwarded` (and let the proxy send `X-Forwarded-Proto`): otherwise
Keycloak announces its token endpoint and key set as `http://`, and `oidc-check` fails on
*provider endpoints* in production. With the bundled provider behind the bundled proxy
(`render-keycloak-realm.sh` sets the header), web fetches the document on the internal network at
the provider's fixed address, `http://172.31.240.4:8080/idp/...` (ADR 0112, ADR 0125), the
endpoints follow that address, and `oidc-check` reports them as expected. Keycloak's own address
for browsers is `KC_HOSTNAME` in the same file (default `http://127.0.0.1:8080`): a lab on the
host itself needs nothing more; reaching the login from another machine goes through the proxy
and is step 2. The admin console is never published: the proxy serves the login and nothing
else under `/idp` (ADR 0126), and the console is opened on the host's loopback.

**Opening the admin console (ADR 0126).** Keycloak publishes its port on the host's loopback
only (`127.0.0.1:8080`). From another machine, open a tunnel to it, with that same local port:

```bash
ssh -L 8080:127.0.0.1:8080 <host>
```

Then open `http://127.0.0.1:8080/idp/admin/master/console/`
(`http://127.0.0.1:8080/admin/master/console/` on a host without the proxy) and log in as
`admin` with `KC_BOOTSTRAP_ADMIN_PASSWORD` from `secrets/keycloak.env`. Open that address, not
the bare `/idp/admin/`: Keycloak redirects the bare path to its public host name, where the
proxy answers 404. With the proxy, realm `master` must have the loopback as its frontend
address, or its login form sends the browser to the public address, where the proxy refuses
it. The installer sets it after every start (run it again after updating the checkout, as for
every release that changes the host side); it sets nothing while any port of `idp` is published
beyond the loopback, and says so. On a host set up by hand:

1. Check that `docker port $(docker compose --env-file .env.update ps -q idp)` lists the loopback
   only (`127.0.0.1` or `[::1]`): nothing on `0.0.0.0`, `[::]` or another address, such as the
   8780 of an older override. Remove any other published port from `docker-compose.override.yml`.
2. Recreate `idp` once after updating the checkout, so the container has the helper's mount:
   `docker compose --env-file .env.update up -d idp`.
3. Run, with the address listed for `8080/tcp` (`127.0.0.1:8080` by default):

```bash
docker compose --env-file .env.update exec -T idp sh /opt/openplanner/kcadm-as-admin.sh update realms/master -s attributes.frontendUrl=http://127.0.0.1:8080/idp
```

`deploy/keycloak/kcadm-as-admin.sh` logs `kcadm.sh` in as `admin` inside the container with the
container's own password, so no secret is typed or shown in a process list, and the login is
gone when the command ends. Every `kcadm.sh` step against `idp` in this runbook goes through it:
`kcadm-as-admin.sh ARGS` below stands for
`docker compose --env-file .env.update exec -T idp sh /opt/openplanner/kcadm-as-admin.sh ARGS`.
Realm `openplanner` keeps its public address and issuer; the staff directory and the login are
unaffected. Every step below that names the console uses this one.

**Mail from Keycloak.** Invitations, password resets and the confirmation of a changed e-mail
address of the Staff screen are sent by Keycloak itself, not by OpenPlanner. The installer sets
the realm's mail server from `SMTP_HOST` and the other `SMTP_*` values of `.env` after every start
(`idp_mail`, ADR 0106 step 5); by hand, set one in the
admin console (realm `openplanner` → *Realm settings* → *Email*) or through the helper, with the
body on stdin so a password in it never reaches a process list or the shell history:
`kcadm-as-admin.sh update realms/openplanner -f - < smtp.json`, where `smtp.json` holds
`{"smtpServer":{"host":"…","port":"…","from":"…"}}` (and `"auth":"true"`, `"user"`, `"password"`
for a server with a login; delete the file afterwards). On a lab with the `dev`
profile, Mailpit (`mailpit:1025`, no authentication) catches them. Without it an invitation
creates the person but reports that the mail failed.

**Moving a lab from the development realm to the bundled one (ADR 0106 step 6).** Done on
docker01 on 2026-11-02, without root:

1. Back up `.env`, `docker-compose.override.yml` and the old realm file, and export the users
   with their entitlements (through the helper: `kcadm-as-admin.sh get users -r openplanner -q
   briefRepresentation=false`);
   their passwords do not move.
2. Bring the checkout to the running release (`git merge --ff-only v<version>`), so compose
   has the `idp` service.
3. Write `KC_HOSTNAME` and `KC_OPENPLANNER_BASE_URL` to `secrets/keycloak.env` and run
   `scripts/render-keycloak-realm.sh`.
4. In `docker-compose.override.yml`, switch the old service off and run `idp` under the
   profile the installer set: `keycloak: profiles: !override [lab-old-keycloak]` and
   `idp: profiles: !override [dev]` with its published port.
5. In `.env`, point `OIDC_DISCOVERY_URL` at `http://idp:8080/realms/openplanner/...` (today the
   render script writes the login, at the provider's fixed address, into
   `secrets/keycloak-app.env`, and `.env` holds none of it; ADR 0106 step 5, ADR 0125), set
   `OIDC_CLIENT_SECRET` to `KC_OPENPLANNER_CLIENT_SECRET`, and drop any `KEYCLOAK_*` lines
   (`secrets/keycloak-app.env` holds them).
6. `docker compose --env-file .env.update up -d idp web worker`, then `python -m app.cli
   oidc-check`, set the mail server, log in as `super`, and invite the test users again on
   the Staff screen.

**First login of `super`.** Read the first password on the host
(`grep KC_SUPER_PASSWORD secrets/keycloak.env`), log in to the portal as `super`, and Keycloak
asks for a new password before it returns to the portal (the required action
`UPDATE_PASSWORD`). The first password is then spent; the file keeps it only as the value the
realm was rendered with.

**Staff.** Staff of organisations without a provider of their own are managed in the portal,
Manage › Staff: invite, add or remove a role, disable, send a password reset, change the e-mail
address (ADR 0095). The
actions appear only when `web` has the three `KEYCLOAK_*` values above; restart `web` and
`worker` after a render (`docker compose --profile idp up -d web worker`). A realm imported
before ADR 0095 (such as an older lab realm) has no `openplanner-directory` client; add it with
Keycloak's own CLI, through the helper of *Opening the admin console*, and put its secret in
`secrets/keycloak-app.env` by hand:

```sh
docker compose --env-file .env.update exec -T idp sh /opt/openplanner/kcadm-as-admin.sh \
  create clients -r openplanner \
  -s clientId=openplanner-directory -s serviceAccountsEnabled=true -s publicClient=false \
  -s standardFlowEnabled=false -s directAccessGrantsEnabled=false
docker compose --env-file .env.update exec -T idp sh /opt/openplanner/kcadm-as-admin.sh \
  add-roles -r openplanner \
  --uusername service-account-openplanner-directory --cclientid realm-management \
  --rolename manage-users --rolename view-realm
```

Read the generated secret in the admin console (*Clients* → `openplanner-directory` →
*Credentials*), never in a shell history.

**Forgot password (ADR 0100 point 7).** The login's *Forgot password* runs the realm's flow
`openplanner reset`: the mailed link, then the authenticator app or security key the person
already has, then a new password. The link alone resets nothing, and no new second factor can be added on
the way. Someone without a second factor (an invitation not yet finished) cannot reset by mail;
reset that password in the admin console as below, for `super` and staff alike. A realm imported
before this flow gets it from the installer after the start (`idp_reset_flow`); the installer
says so, or warns that *Forgot password still uses Keycloak's own flow*: run it again. A realm
whose operator bound a reset flow of their own keeps it, with a warning to check it. Check it in
the admin console: realm `openplanner` → *Authentication* → the flow bound as *Reset credentials
flow* is `openplanner reset`. Someone who lost the second factor too goes to whoever opens the
admin console, who deletes the OTP under *Users* → the person → *Credentials*, so the next login
asks for a new one.

**Resetting the password of `super`.** Open the admin console on the host (*Opening the admin
console*, above), log in as `admin` with
`KC_BOOTSTRAP_ADMIN_PASSWORD`, open realm `openplanner` → *Users* → `super` →
*Credentials* → *Reset password*, tick *Temporary* so the next login asks for a new one. The
CLI of ADR 0042 §10 creates no user and starts no session; the admin console is the only way.

**Production mode (ADR 0106 point 4).** In `production` the installer runs Keycloak with
`start` on its own PostgreSQL container `idp-db` (profile `idp-db`, volume `idp-db-data`, user
and password in `secrets/idp-db.env`, the same password as `KC_DB_PASSWORD` in
`secrets/keycloak.env`). The admin console stays on the host's loopback (`127.0.0.1:8080`,
`/idp` there; *Opening the admin console*), the login is served by the proxy and nothing else
under `/idp` (ADR 0126). Back the database up next to the application's:

```bash
docker compose --env-file .env.update exec -T idp-db pg_dump -U keycloak keycloak | gzip > idp-$(date +%F).sql.gz
```

Restore into an empty `idp-db`: stop `idp`, `gunzip -c idp-<date>.sql.gz | docker compose
--env-file .env.update exec -T idp-db psql -U keycloak keycloak`, start `idp`. The dump holds
accounts and password hashes: keep it on the host's backup volume, never copy it off. The
updater takes this dump itself with every update and restore (ADR 0106 step 5c): it lies next to
the application's rollback copy in `data/backups` as `request-<id>.sql.gz` (mode 600, deleted
after 24 hours, counted with it on System status), and a rollback puts both back, stopping
`idp` while it does. If the dump cannot be taken the update stops before anything changes
(`backup_failed`); if the provider cannot be put back the rollback ends as `restore_failed` with
maintenance on, and you restore by hand as above. A running version from before this step
cannot keep the dump: the updater's log then says *this version cannot keep the identity
provider's dump*, and that one update has no copy of the provider's accounts, so take the dump
above first. For disaster recovery the nightly dump on the host stays your job: the rollback copy
lives a day.

**Data.** The named volume `idp-data` holds the staff accounts and their password hashes:
back it up with the database volume, and treat it as personal data (`docs/dataflow.md`).
Deleting it and starting again re-imports the rendered realm, so `super` gets the first
password of `secrets/keycloak.env` back; a changed `KC_OPENPLANNER_CLIENT_SECRET` needs a new
render and a restart of `idp` and `web`.

**Fixed addresses on the host (ADR 0125 step 2).** Every hop between the containers of one
host goes to a fixed address, never to a name: the proxy reaches web at `172.31.240.3:8000`
(`WEB_UPSTREAM`, set in `docker-compose.yml`) and the bundled provider at `172.31.240.4:8080`
(`IDP_UPSTREAM` in `proxy.env`); web and worker reach the provider's login and staff directory at
that address (`secrets/keycloak-app.env`); Keycloak reaches its database at `172.31.240.18:5432`
(`KC_DB_URL_HOST` in `secrets/keycloak.env`) on the internal network `idp-store`, which only
`idp` and `idp-db` join. The addresses are in `scripts/fixed-addresses.sh`, which the installer,
the render script and `scripts/check-proxy.sh` read, and in `docker-compose.yml`; a test keeps
them equal. They lie outside the range Docker hands out, so while a
container is down its address stays free and its hop fails: logging in fails, `/idp` answers
502, and so does the portal while web restarts. (Mailpit, a lab's mail catcher, keeps its name;
it is never in production, ADR 0125 point 5.) Before this step the hops used the names `idp`,
`idp-db` and `web`, which Docker passes to the host's resolver while the container is down.
`scripts/check-proxy.sh` (pass 4) shows it on a real Docker host.

*Moving a host.* After a portal update, bring the checkout to the same release and run the
installer (`docs/install.md`, *Upgrading*). Since step 3 the proxy no longer finds web by its
name: without `WEB_UPSTREAM` from the checkout's `docker-compose.yml`, or with a name in it or in
`IDP_UPSTREAM`, it refuses to start and says which, so bring the checkout to the release first
when the update comes from the portal. The installer writes `IDP_UPSTREAM` with the address, renders the
login, the directory and the database host again and replaces both client secrets
(`KC_OPENPLANNER_CLIENT_SECRET`, `KC_DIRECTORY_CLIENT_SECRET`) unless the render script made them
since this step (`KC_CLIENT_SECRETS_PINNED=true` in `secrets/keycloak.env`): whatever answered the
name `idp` may hold the old ones. Running the render script by hand first does not change that. They change in `secrets/keycloak.env`,
`secrets/keycloak-app.env` and the realm file and, once Keycloak runs, in Keycloak itself
(`kcadm.sh` through `deploy/keycloak/kcadm-as-admin.sh`, logged in as `admin` with
`KC_BOOTSTRAP_ADMIN_PASSWORD`, the values on standard input). Staff cannot log in between the start of web and that moment. When the installer stops
with *did not take its new client secrets*, `KC_BOOTSTRAP_ADMIN_PASSWORD` is not the password
of `admin` in realm `master` (the recovery below changes it): write the current one there with an
editor and run the installer again, which sets the same new pair (it waits in
`secrets/keycloak-secrets.pending` until Keycloak has it). A production host whose login still
names `idp` runs the installer of the new release before its portal update instead: the new
image refuses that address at start, and the updater would roll the update back.

**After an unexplained outage of the bundled provider on a host that ran on the name (ADR 0125
point 8).** Before ADR 0125 step 2, web, worker and the proxy reached Keycloak by the name `idp`,
and the installer of that step moves a host to the fixed addresses above. This recovery is for an
outage of the `idp` container from before the move: while it was down, this host's DNS may have
answered that name, and whoever answered may hold staff passwords and one-time codes, the
portal's session cookie, Keycloak's own session cookies (of the console too) and both client
secrets, all of which work after the outage; it also served pages and script on the portal's own
address. The new client secrets of the move do not replace step 2 below: an administrator planted
in realm `master` during the outage can read them. Nothing logs whether Keycloak's console was
used in that time (the proxy keeps no access log, Keycloak no event log here), so assume it was.
Since the move an outage stops the login, the staff directory and `/idp`, and reaches nothing
else. When the `idp` container was down before the
move and the reason is not known (an update or a restart you did yourself is known), work through
these steps in this order (Keycloak's admin console for them is on the host's loopback, *Opening
the admin console*, ADR 0126; not under `https://<host>/idp`):

1. **Realm `master` first, always**, before any new secret exists (a `master` administrator can
   read every client's secret):
   - give `admin` a new password, using only `A-Z a-z 0-9 _ . : / -`, and write it as
     `KC_BOOTSTRAP_ADMIN_PASSWORD` in `secrets/keycloak.env` with an editor (the installer logs
     in with it to set the realm's mail server, the console's loopback address and the client
     secrets of a move);
   - remove what nobody can explain among what gives administrator rights in `master`: users
     and groups with the realm role `admin` or with roles of the clients `master-realm` and
     `openplanner-realm`, clients with a service account, identity providers, and authentication
     flows added or changed (a fresh installation has the user `admin`, Keycloak's built-in
     clients and flows, and nothing else);
   - sign out every session of realm `master` (*Sessions* → *Sign out all active sessions*).
2. **New client secrets.** In realm `openplanner` → *Clients* → `openplanner-admin`, then
   `openplanner-directory` → *Credentials* → *Regenerate*. The old secrets stop working at once.
   Replace the values of `KC_OPENPLANNER_CLIENT_SECRET` and `KC_DIRECTORY_CLIENT_SECRET` in
   `secrets/keycloak.env` with the new ones, in an editor on the host (never on a command line,
   and do not add second lines: the render script reads the first), and run
   `scripts/render-keycloak-realm.sh`, which writes `secrets/keycloak-app.env` from them.
3. **Check and disable in realm `openplanner`**, now that the old directory secret no longer
   works, and before anyone is signed out, so nothing planted logs in again:
   - its accounts and roles against the invitations and grants in the portal's audit log (not
     against *Manage › Staff*, which reads the realm), and each account's *Credentials* dates (a
     password reset or a removed authenticator nobody asked for); disable what nobody can
     explain;
   - its clients with `realm-management` roles, identity providers, authentication flows (the
     browser flow must still ask for the second factor) and mappers, against
     `deploy/keycloak/realm.template.json`.
4. **Sign everyone out**: in Keycloak, realm `openplanner` → *Sessions* → *Sign out all active
   sessions*; in the portal, restart web and worker and end every admin session:

   ```sh
   docker compose --env-file .env.update up -d web worker
   docker compose --env-file .env.update exec web python -m app.cli sessions end-all --reason cli
   ```

   Staff who used the portal since the outage began clear this site's data in their browser
   (cookies, storage and service workers): whoever answered `idp` could have left script there.
5. **Read the audit log** from the start of the outage to the end of the recovery, and undo what
   nobody can explain: logins, staff changes, API clients created or rotated (revoke them),
   configuration exports and changes to integrations. Staff whose password or authenticator may
   have been used reset it and register their authenticator again.

## Webex meetings and Webex Contact Center

Without a Webex Service App OpenPlanner runs without video and WxCC; bookings keep working.
Contracts and payloads: `docs/webhooks.md`. Decisions: ADR 0017 (video), 0018 (work items),
0019 (direct call), 0026 (cap on open direct calls), 0082 (verification, health, alerts,
fallback).

**The set-up for the organisation's contact-center administrator** (Service App and scopes,
the Control Hub items, the group's fields, *Koppeling controleren* and what its lines mean, the
fallback per group and the bot for alerts) is the manual topic *Contactcenter inrichten* /
*Setting up the contact center*: [nl](manual/nl/contact-center-setup.md),
[en](manual/en/contact-center-setup.md), also in the portal under **Handleiding** and behind
the (i) of the group's contact-center fields. The sections below keep what the host team does
on the server (secrets, tokens, CLI commands) and the detail behind the checks.

### 1. Webex Service App

1. In the Webex developer portal, create a **Service App** with exactly these scopes (what
   the code calls; `docs/webhooks.md` has the payloads). Save the client secret when shown.

   | Scope | Used by | Without it |
   |---|---|---|
   | `meeting:admin_schedule_write` | create and delete meetings on behalf of the group's host | no meetings |
   | `meeting:admin_schedule_read` | `GET /meetings`, org-owned `meetings` webhooks | no live meeting status |
   | `meeting:admin_participants_read` | org-owned `meetingParticipants` webhooks | no participant counts (`register-webhooks`: `meetingParticipants/…: refused (rejected_403)`) |
   | `spark-admin:people_read` (optional) | after a refused meeting only: `GET /people?email=<host>`, to read whether the host is a user of the organisation and on which Meetings site it is a host | *Koppeling controleren* says the host is refused, not whether the user, the licence or the site is the cause |
   | `cjp:task_write` | Create Task v2 (work items), Task Messages (mark cancelled) | no work items |
   | `cjp:task_read` | task access the Work Items guide lists with `cjp:task_write` | – |
   | `cjp:user` (optional) | End Task v1 for cancelled bookings, after the v2 mark (ADR 0021) | cancelled tasks are marked cancelled (v2) but stay open until an agent ends them |
   | `cjp:config_read` | list subscriptions and event types (`GET /v2/event-types`), task search (`wxcc-check`) | `register-webhooks` and `wxcc-check` fail with 403 |
   | `cjp:config_write` | create the WxCC subscription (`register-webhooks`) | no WxCC events |

2. A Control Hub administrator authorises it under **Apps → Service Apps**. Org-owned meeting
   webhooks also need that administrator to be a **Webex site admin** of the meeting sites or a
   **Compliance Officer**. The WxCC calls
   need the authorising administrator to hold a **Contact Center administrator** role and the
   organisation to have Work Items (beta) enabled: a 403 on every WxCC probe of `wxcc-check`
   while Webex works means this step or a `cjp:` scope is missing.
3. Back in the developer portal: select the organisation, paste the client secret and
   generate the tokens. Put the client id, client secret and **refresh token** in the secret
   store as `WEBEX_CLIENT_ID`, `WEBEX_CLIENT_SECRET`, `WEBEX_REFRESH_TOKEN`; add
   `SETTINGS_ENCRYPTION_KEY` (ADR 0008). **Adding a scope later** means: add it to the app,
   have it authorised again, generate new tokens and put the new `WEBEX_REFRESH_TOKEN` in the
   secret store; OpenPlanner notices the new token and starts from it (restart `web` and
   `worker`). Old tokens keep their old scopes.
4. OpenPlanner refreshes the access token (14 days) itself and stores rotated tokens encrypted.
   The refresh token lives 90 days: **Koppelingen** in the admin portal warns two weeks ahead.
   Renew it by generating new tokens (step 3) and restarting `web` and `worker`.
   **One token store only.** A refresh may hand out a new refresh token and retire the old one.
   Run the CLI commands inside the `web` container (same database as `web` and `worker`), never
   with another `DATABASE_URL`: a second database that refreshes from the same
   `WEBEX_REFRESH_TOKEN` leaves the first with a refused token (`webex.token_refresh_refused`),
   and only generating new tokens (step 3) repairs it.
5. Check everything with section 6 (`wxcc-check`).

### 1a. An organisation's own Service App (ADR 0131)

An organisation on a Webex organisation of its own authorises a Service App there, with the
scopes of step 1, and the superuser enters it on organisation → *Overview* → *Koppelingen*,
card **Webex**: the client id, the client secret, the refresh token and, only for another host
than the public one, the API host (https, no path, never an internal address). It is a sealed
record `webex:{organisation id}` with its tokens under `webex-tokens:{organisation id}`; nothing
goes into the secret store and no restart is needed. **Verbinding controleren** on that card runs
the probes of section 6 with the organisation's tokens (6 runs per minute, audited as
`integration.service_app_check` with the organisation), and adds the WxCC probes when the
organisation's contact center is `webex_cc`.

- A `webex_cc` contact center signs in with this connection; its own card then asks for no
  OAuth fields.
- The organisation's meetings (appointment, trial call, embedded call) are made through this
  connection once it is complete, else through the installation's Service App. Each booking
  records which one made its meetings (`bookings.video_connection`: the organisation's id, or
  empty for the installation); deleting, polling and renaming the guest follow that column, so
  connecting or disconnecting moves no meeting. A meeting whose connection was removed is no
  longer reached: OpenPlanner skips its deletion, its status and its guest's rename (job outcome
  `skipped`, reason `no_video_connection` in the audit log), and the card's count tells how many
  upcoming meetings another connection made. Clean those meetings and guests up in Webex by hand
  when the organisation leaves a Service App behind.
- The column names the organisation, not the Service App. A new client id or API host in
  another Webex organisation therefore takes over the meetings the previous one made: their
  deletes and polls are refused there and show as failures on the booking's timeline, and the
  card does not count them as made elsewhere. Change to a Service App in another Webex
  organisation only when the organisation has no upcoming meetings, or clean up the old ones by
  hand.
- The group check of a group in such an organisation runs its probe meetings with the
  organisation's tokens and its probe task through the organisation's contact center (else the
  installation's), and checks the webhooks at the organisation's own addresses with its own
  clients; when those cannot be checked it says so with a warning.
- **Webhooks** (ADR 0131 step 4): the organisation's meetings are reported at its own address
  `/webhooks/webex/{organisation}`, with a secret the server makes when the connection is saved
  (sealed in `webex:{organisation id}`, never shown). On the card, **Webhooks registreren** creates
  or updates one webhook set per host account of its groups with video at that address (and renews
  the subscription of a `webex_cc` contact center at its own address, as a save does), with the
  organisation's token; it never deletes a Webex webhook; webhooks that exist are given the current
  secret in place. Register again after a group's host changes and after another Service App or API
  host is saved (it gets a new secret without a previous one, so the old webhooks are refused until
  they are updated). **Nieuw webhookgeheim maken** gives the new secret to those webhooks in place;
  the previous one verifies for `webhook_secret_overlap_minutes` and housekeeping removes it after.
  **Bezorgingen pauzeren** pauses the address as for a contact center (section *A paused
  connection*). **Registraties controleren** and **Aflevering testen** run `webhooks-list` and
  `webhooks-health` for that organisation (section 8). A meeting the installation's Service App made
  keeps reporting at the installation's address `/webhooks/webex`; at the organisation's own address
  it is unknown work.
- **Which organisation uses which connection** (ADR 0131 step 5): platform *Koppelingen*, card
  *Koppelingen per organisatie*, has one row per organisation with the state of its Webex
  connection, contact center, email, SMS and alert bot, in words. *Via de installatie (tijdelijk)*
  marks an organisation whose tasks still go through the installation's dispatcher (ADR 0032
  point 11): set up its own contact center before the minor that drops that fallback, or its
  groups lose their tasks then. *Via de installatie (standaard)* is the installation's Service App
  or mail server, which stays (ADR 0131 point 4 as decided on 2026-12-20). *Onvolledig* is a connection
  that is stored but cannot sign in; a contact center in that state holds its tasks instead of
  sending them to the installation's tenant. The row links to the organisation's own page; the
  platform page edits nothing of an organisation.
- At start-up the `web` process copies the OAuth fields of every `webex_cc` contact-center
  record without a Webex connection into one, with the tokens already issued, once, audited as
  `integration.moved`. A failure logs `webex.move_failed` and is tried again at the next start;
  the contact center keeps signing in with its own copy meanwhile. The next minor stops
  reading that copy.
- A contact center signs in with the connection only once it is complete (both secrets); until
  then it keeps its own OAuth fields.
- A new client id or API host is another Service App: the card asks for both secrets again and
  drops the tokens and the last check of the previous one. A renewed refresh token for the same
  client is taken up on save. Removing the connection deletes both records and the last check;
  a contact center that still has its own OAuth fields uses them again. The move marks the
  contact-center record (`moved_to_webex`), so a removed connection is not made again.

### 2. Webex site settings (Control Hub)

| Setting | Value |
|---|---|
| Guests | may join meetings from the browser without an account |
| Lobby | guests wait in the lobby until admitted (OpenPlanner sets `allowJoinWithLobby`) |
| Virtual backgrounds | on; blur is the default start for everyone |
| Approved backgrounds | upload the central corporate background (JPG, 1600×900 to 2560×1440); optionally enforce for internal meetings |
| Host accounts | one licensed account per group (or shared), entered per group under **Instellingen → Koppelingen** |

Staff who join signed in with the organisation's account become cohost automatically; check
on a phone that the participant's browser join works with your site settings (mobile browsers may
offer the Webex app).

**Trial call (ADR 0071).** A participant's trial call is a meeting of the same host on the same site
that participants may enter before the host (OpenPlanner sets `enabledJoinBeforeHost`,
`enableConnectAudioBeforeHost` and `allowJoin` on it, not on the appointment's own meeting).
The site must allow this. **Koppeling controleren** schedules and deletes a trial probe and
shows `webex.trial_refused` with Webex's reason when it refuses the request, and
`webex.trial_lobby` with the values it kept when it accepts the request but ignores the options
(ADR 0075: the participant would wait in the lobby for nobody; seen on the test site
`acmevideotest.webex.com`, where Control Hub must allow entry before the host first). In
both cases participants cannot use a trial call, and the group's switch can be set to *Nee* until
the site allows it. For a group that opens the Webex web app directly (`join_client`
*browser*), the check also visits the probe's link once and shows `webex.browser_link_lost`
when Webex no longer carries `launchApp=true` through its redirect: nothing breaks then,
participants get Webex's own page with the app or browser question, and the group can be set to
*Webex laat de deelnemer kiezen* so that the texts say so. After a Webex or
site change, run the check and then open a trial call yourself from a test booking: it must
open without the lobby, ask for camera and microphone, and be gone from the host's Webex
calendar a few minutes after it closes.

**Trial calls on an account of their own (ADR 0164).** A site that keeps the lobby on appointments
cannot let participants in before the host on a trial call. Give the trial calls their own
account:

1. Create a licensed host account used for nothing else, on a meeting site where Control Hub
   allows entry before the host and guests without an account.
2. Make sure that site lets a meeting lock as soon as it starts, and that the Service App which
   makes the organisation's meetings is authorised for the Webex organisation of that site.
3. In the organisation's settings, fill in *Webex host for trial calls* and, when the account has
   more than one site, *Webex site for trial calls* (a host name such as `trial.webex.com`).
4. Register the webhooks again (`register-webhooks`, or the organisation's own button), so the
   appointment shows whether the participant got in.
5. Run **Koppeling controleren** on a group. `webex.trial_not_isolated` means that the site did
   not keep the lock or the site: no trial call is given out until it does.
   `webex.trial_isolation_unknown` means that Webex does not say: step 6 then decides.
6. Try it as a participant, not signed in to Webex: open a trial call from a test booking, then
   open the same link in a second browser. The second visitor must not get in.

A trial call that the account cannot hold is refused; it never moves to the group's own host. The
appointments' meetings and their lobby are not touched by these settings.

**A video in the lobby of the appointment.** Webex can show the waiting participant a video of the
organisation. It is set at Webex, per host account, not in OpenPlanner. Check on the devices your
participants use whether it plays and whether they hear it.

### 3. WxCC work items (Control Hub)

Work Items is in beta; the organisation must be enabled by Cisco. The contact-center
administrator creates the channel, asset, entry point, flow and queues in Control Hub, one
screen per step, as the manual topic *Contactcenter inrichten* (steps 2 to 6) describes. What
the host team needs to know about them:

1. **Work Item channel**: e.g. `openplanner-video`. Entered per group as *WxCC work
   item-kanaal*.
2. **Work Item asset** on that channel with a unique **business address** (e.g.
   `openplanner@<your domain>`; per group as *WxCC business address*) and exactly this schema
   (the reference for `wxcc-config-check`, section 7):

   | Field key | Display name | Required | Viewable |
   |---|---|---|---|
   | `bookingReference` | Afspraak | yes | yes |
   | `firstName` | Voornaam | no | yes |
   | `startTime` | Starttijd | no | yes |
   | `groupName` | Team | no | yes |
   | `meetingLink` | Videogesprek | no | yes |
   | `kind` | Soort | no | yes |

   `kind` holds `scheduled`, `direct`, `cancelled` or `probe`. A display name takes letters,
   digits, a space between words, `_` and `-`; the platform refuses anything else.

3. **Entry point and flow** for the asset: `openplannerGroup` Case to **Queue Contact**,
   **Screen Pop** of `meetingLink`, and a **Case** on `kind = probe` that ends the contact
   before any queue (ADR 0082; the manual topic, step 5). Direct calls can get a higher
   priority with **Set Contact Priority** on `kind = direct`. Without the probe branch
   OpenPlanner ends the probe itself (End Task, `cjp:user`) and warns, and an agent may see it
   for a moment. **To verify on the test tenant:** that the flow can read
   `kind` from the work item data; if it cannot, route the probe on a flow setting instead
   (the Case value stays `probe`).
   **Sample flow.** `python -m app.cli wxcc-sample-flow --group <slug>` prints a flow with all of
   this, ready to import in Flow Designer (Flows → Import); how, what it does (with diagram) and
   what is still to confirm live is in [docs/wxcc-sample-flow.md](wxcc-sample-flow.md).
4. **Queues** with channel type Work Item, the **multimedia profile** capacity for work items,
   and a **RONA** timeout.
5. Set `WXCC_API_BASE_URL` to your region's API host.

#### One installation per contact-center tenant (ADR 0121 step 6b)

Work of a new flow that the contact center may have received without answering is matched to
its booking later by the booking reference the task carries as its origin. A reference is
unique within one installation only, so two installations (production next to test or a lab)
must not send work items to the same Webex Contact Center tenant: give each its own tenant, or
keep the other installation's flows on the own queue. An organisation with a connection of its
own receives its tasks' events at its own webhook address only; the installation's address never
matches its references.

**Not yet verified:** whether Webex Contact Center's task events carry the origin OpenPlanner
sends (ADR 0121 follow-up 29). Until it is seen on the test tenant, a task that the platform
made after an unanswered create cannot be recognised: the attempt is still fenced after
`contact_center_reconcile_minutes` and the own queue takes the request, but the late task stays
with an agent at the platform until someone closes it there. Watch the timeline of such
bookings (*outcome_unknown*, *fenced*) and close a stray work item by hand. The check that
settles it is *Checklist G15* below.

**An attempt the watchdog ends** (ADR 0121 step 27). Work the contact center holds that no
agent connected by `request_unresolved_hours` after its appointment's end is expired by the
worker's watchdog round, and work whose booking ended otherwise (a no-show, say) is cancelled.
The round then plans the same end-task job as a cancellation (ADR 0021): the task is marked
cancelled and ended at the platform, and the booking's timeline says *task_end_requested*, or
*end_not_possible* with the platform's code. The `requests.watched` log line counts them in
`tasks_ended`. A cancelled booking's task is ended by its cancellation, not a second time.

#### Checklist G15: does a task event carry the origin? (ADR 0121 step 29)

The last item before `CONTACT_CENTER_FLOWS_READY` may flip
(`docs/service-flows-gate-checklist.md`). A person does it on the test host (docker01) with a
real Webex Contact Center tenant; it takes about fifteen minutes. OpenPlanner sends the booking
reference as the task's `origin.address` in every Create Task; the question is whether the platform
sends it back in its task events, which is what lets a late task be matched to its attempt.
Since step 27 every task event's log line says so, without the value: `webhook.contact_center`
has `origin=reference` (the event carried a booking reference) or `origin=none`.

Before you start (5 minutes):

1. docker01 runs an image with step 27 (`/admin/updates` shows a candidate at or after the
   merge of the PR that closed G13); otherwise **Update now**.
2. A service on docker01 is routed to that tenant (its *Contact center* tab complete) and offers
   a direct call ("start now", ADR 0072), or has an appointment you can book within the
   dispatch lead time. `wxcc-check` is all `OK` and `webhooks-list` shows the subscription at
   docker01's address as active (sections 6 and 8).
3. An agent of the tenant is signed in to Agent Desktop, available in the service's queue.

The check (10 minutes):

1. Note the time. As a participant, start a direct call on the service's page (or book an
   appointment starting a few minutes from now). The booking's timeline in the portal shows
   *task_created* within a minute.
2. In Agent Desktop, accept the work item (the platform sends `task:connected`), then end it
   (`task:ended`). Wait a minute for the events.
3. On docker01, from the installation directory:

   ```
   docker compose logs web --since 15m | grep '"webhook.contact_center"'
   ```

   Find the lines of this task (`kind` `task_created`, `task_connected`, `task_ended`, in that
   order, at the times you noted). Read `origin` on each; `outcome` does not matter for this
   check (a booking's own `task_created` is already known and may say `ignored`).
4. Optional, if the tenant's flow handles it: cancel a second direct call while it waits and
   check that its `task_ended` line says `origin=reference` too.

What to record, in the row G15 of `docs/service-flows-gate-checklist.md` (a docs PR):

- the date, the image version from `/admin/updates`, the tenant's region (`WXCC_API_BASE_URL`
  host, not the organisation id);
- per event kind seen, the `origin` value (`reference` or `none`);
- the verdict: **carries the origin** when `task_created` (the event a late task produces) says
  `reference`; then set the row to `done` with the date and that PR, and say in the PR that the
  constant may flip. **Does not carry it** when `task_created` says `none`: leave the row open,
  say so in the PR and tell the product owner. A late task then cannot be matched, the fence
  still keeps one owner, and a stray task needs closing by hand (above); matching it by another
  field is a new decision.

Never paste a log line with a task id, a name or a reference into the PR or an issue: the
three values above are all the check needs.

The client's flow reads
`openplannerInteraction` (`none`: work without a meeting, an empty `meetingLink`) to route that
work; the asset schema keeps its six keys.

#### Matching a group to its queue

OpenPlanner never names a queue: Create Task v2 has no queue field for work items. Three
values per group (**Instellingen → Koppelingen**) select the asset and tell the flow which
queue to use; the meeting link travels inside the work item, so it always reaches the agent who
picks up that booking.

```text
group: WxCC business address ─► destination.address ─► Work Item asset ─► entry point ─► flow
group: WxCC work item-kanaal ─► channelProperties.channel ─► custom channel (the asset's)
group: Routeringswaarde ─────► workItemData.openplannerGroup ─► Case ─► Queue Contact ─► queue
                               (empty: the group's web address, e.g. balie)
booking: meeting webLink ────► workItemData.meetingLink ─► viewable field + Screen Pop
```

| OpenPlanner group field | Sent as | WxCC item (Control Hub / Flow Designer) | Must match |
|---|---|---|---|
| *WxCC work item-kanaal* | `channelProperties.channel` | Work Item custom channel name | exactly, case included |
| *WxCC business address* | `destination.address` | business address of the Work Item asset on that channel | exactly; unique across assets |
| *Routeringswaarde* (default: web address) | `workItemData.openplannerGroup` (and `flowSettings.openplannerGroup`) | a **Case** on `NewContact.MediaPayload.message.workItemData.openplannerGroup` with a branch of that value → **Queue Contact**; the flow variable `openplannerGroup` stays declared for the check | one Case branch per value, plus a default branch to a fallback queue |
| – | entry point | Work Item entry point linked to the asset, with the flow active | – |
| – | queue | queue of channel type Work Item, agents' team assigned, multimedia profile with work item capacity | – |

Two layouts:

- **One asset, entry point and flow for all groups** (recommended): every group gets the same
  business address and channel; only the routing value differs. A new group is one Case branch
  and a queue. Groups that share a queue may share a routing value.
- **One asset per group**: each group its own business address, entry point and flow; routing
  happens by address and the routing value is ignored. More configuration, fully separate teams.

How a mismatch shows on the booking's timeline: `CHANNEL_ASSET_UNDEFINED` (business address
matches no asset), `ENTRY_POINT_NOT_FOUND` (no active entry point or flow), `rejected_400` at
creation (schema differs from the table above). A routing value without a Case branch ends in
the default branch: check that queue first. **Seen on 2026-12-21:** a value in `flowSettings` does
not arrive in the flow variable of a work item, also not in one that may be set from outside. That
is why the value also travels in the work item's data. The routing variables, skills and
interaction kind of `flowSettings` have the same limit.

### 4. Webhooks

Set `WEBEX_WEBHOOK_SECRET` and `WXCC_WEBHOOK_SECRET` (random, at least 32 characters, from the
secret store), deploy, check the scopes with `wxcc-check` (section 6), then run once:

```sh
docker compose exec web python -m app.cli register-webhooks
```

It registers the Webex webhooks (meetings started/ended, participants joined/left) **per
group host account** (`hostEmail` filter, from each group's *Video host e-mail*) and the WxCC
subscription (task events) on `WEBHOOK_BASE_URL` (or `PUBLIC_BASE_URL` when that is not set),
and skips what exists. **Run it again after giving a group a new host account.** Unfiltered
webhooks from earlier versions are listed as `stale`: remove them with `webhooks-reset`
(section 8), or OpenPlanner keeps receiving every meeting of the organisation. Webex and WxCC
only call **https on port 443 with a public domain**; in production `WEBHOOK_BASE_URL` must be
https. Afterwards, verify with `webhooks-list` and `webhooks-health` (section 8).

**On a laptop (tunnel).** Keep `PUBLIC_BASE_URL=http://127.0.0.1:8000`, so the Keycloak login
redirect and the links in mails keep working, and give the webhooks their own address:

1. Start a tunnel to the web container: `cloudflared tunnel --url http://localhost:8000`
   (or `ngrok http 8000`). Note the `https://…` address it prints.
2. Set `WEBHOOK_BASE_URL=https://<that address>` in `.env` and restart `web`
   (`docker compose up -d web`). **Koppelingen** now shows the tunnel's webhook addresses.
3. Run `register-webhooks`. A quick tunnel gets a new address on every start: after a
   restart, run `webhooks-reset --yes --reregister` (section 8). It deletes the
   registrations on the old address and registers on the new one.
4. Check delivery with `webhooks-health` (section 8): it sends signed test events through
   the tunnel. A live check: a test meeting's start and the participant counts appear on the
   booking's timeline; `docker compose logs web | grep webhook` shows `webhook.webex` lines
   (`webhook.rejected` means the gate refused a call; its `reason` says why: `invalid_signature`
   is a wrong secret, `stale` a clock more than 300 s off, `unknown_address` an address or
   connection that does not exist, see `docs/webhooks.md`).

**After changing `WXCC_API_BASE_URL`** (for example to the right region), `register-webhooks`
and `webhooks-list` see subscriptions on the new host only; a subscription made earlier
through another host stays. Before the change, run `webhooks-reset --yes` with the old host to
remove it; otherwise remove it with `DELETE /v2/subscriptions/{id}` on the old host, or
events may arrive twice. Webex lists
org-owned webhooks only with `ownedBy=org`; `register-webhooks` asks for that and treats a
`409` (already exists) as `exists`.

**Webex quirk (seen 2026-10-25):** a create that Webex answers with `403` can still leave an
active org-owned webhook behind, which the Service App then cannot delete (`403` from the
webhook engine), and which does not show up for an admin's own token in **List Webhooks**.
Register only after `wxcc-check` shows `GET /webhooks (org-owned)` as `OK`. `webhooks-list`
shows such a webhook as `STALE` (no hostEmail filter), and `webhooks-reset --yes` reports
`refused (rejected_403): Webex quirk` for it and continues with the rest. A left-over
webhook does no harm beyond extra events (unknown meetings are ignored); it goes inactive once
its target stops answering, or Cisco developer support can remove it by id.

Only `/webhooks/*` needs to be reachable through the tunnel; the admin portal is behind OIDC
anyway, but a named tunnel with an ingress rule for that path alone is the tidier option.

**On Kubernetes (ADR 0114, ADR 0124 step 5a).** The chart gives the webhooks a host of their own
(`webhookIngress`): it serves `/webhooks/*` and the address check's exact `/api/v1/instance`
only, sets `WEBHOOK_BASE_URL` to `https://<that host>`,
and lets each route carry its own allow-list at the ingress, so the portal's host can stay
internal. TLS ends at the cluster's own ingress, never at a third party's tunnel. Run
`register-webhooks` with `kubectl -n openplanner exec deploy/openplanner -c web -- python -m
app.cli register-webhooks`. The set-up for a TransIP test cluster, with the contact center's
published addresses at the edge, is `docs/kubernetes.md`, *A test cluster on TransIP with public
webhooks*.

**A tunnel and a list of source networks do not mix by default.** A delivery through a tunnel
arrives from the tunnel's hop (a loopback or private address, or the tunnel client itself), not
from the supplier's network. Once a list applies to the address, that delivery is refused, as
`source_unknown` (a private or loopback caller while the public address is public, or the caller is
the trusted proxy) or `network`. In a lab, either leave the address without a list (the default,
and the signature still protects it), or give `FORWARDED_ALLOW_IPS` the tunnel client's address as
the single trusted proxy and let the tunnel hand on the caller's address in `X-Forwarded-For`;
a quick tunnel that does not do that cannot be used with a list. Do not set
`WEBHOOK_SOURCE_NETWORKS_REQUIRED` in a lab that uses a tunnel.

### 5. Following calls

- **Groep → Agenda** shows today's bookings with meeting and task state, whether the agent
  joined, participants and a *Niet opgepakt* flag; **Details** shows the timeline.
- **Koppelingen** shows the Service App, token expiry, WxCC and the webhook addresses.

| Timeline reason | Meaning | Action |
|---|---|---|
| `rejected_400` on a task | the work item does not match the asset schema | compare the schema with the table above |
| `ENTRY_POINT_NOT_FOUND` | the asset has no active entry point | link the entry point and flow to the asset |
| `CHANNEL_ASSET_UNDEFINED` | the business address matches no asset | fix the group's business address |
| `ORG_DIGITAL_CONTACT_LIMIT_EXCEEDED` | WxCC's limit of active digital contacts | wait or raise the limit with Cisco |
| `unauthorized` | the Service App token was refused | renew the tokens (section 1) |
| `meeting_missing` (retrying) | the work item waits for the meeting | check Webex reachability and the host account |
| `messaging_not_configured` on a task | the contact center refused a conversation task: the messaging feature or channel is not set up for the organisation (ADR 0123 step 7a); no work item is made instead | have the contact-center administrator switch the feature on and create the messaging channel and asset, then check the service's channel name; or set the service's task kind back to *Work item* |
| `conversation_open` on a task | the contact center holds an open conversation for this appointment already | end it in Agent Desktop, then dispatch again |
| `end_not_possible` `rejected_403` | End Task v1 refused: no `cjp:user` | the task was marked cancelled through v2; end it in Agent Desktop, or add `cjp:user` (section 1) |
| `end_not_possible` other code | WxCC refused End Task (e.g. the task already ended) | check the task in Agent Desktop |

#### Chat messages of a conversation task (ADR 0123 step 7b)

A service with a conversation task needs the contact center to deliver the staff member's
messages to OpenPlanner. In the portal, on the organisation's *Koppelingen* page, card *Contact
center*, section *Chat messages*: **Make a secret for this address**; the next page shows the
address (`{WEBHOOK_BASE_URL}/webhooks/contact-center/webex_cc/{org}/messages`) and the secret
once. Set both as the webhook address and secret of the messaging asset in Control Hub. The task
events (including `task-message:appended` and `task-message:append-failed`) keep arriving through
the subscription of this section. If messages do not show: the address does not exist until a
secret is made (the platform gets a 404); a refused call is a `webhook.rejected` event with its
reason (`invalid_signature` after a secret was changed in only one of the two places, `stale`
when a clock is off by more than 300 seconds); a paused connection answers 204 and drops the
message; and an unreachable address ends the task in the flow before a staff member sees it.
Rotating the message secret keeps the old one valid for `webhook_secret_overlap_minutes`. Backups
hold the chat text of appointments that are not yet purged; restoring a database that predates
the migration `0121` loses nothing it knew, and a downgrade to before it drops the table.

*The participant's side (step 7c).* The side bar of the call page sends through
`POST /b/m/{ref}/call/chat` and reads through `GET /b/m/{ref}/call/chat`; both are open during
maintenance like the call itself. A participant who says a message did not arrive: the message is
stored first and taken back when the contact center cannot be reached, and the page then says "not
sent" and keeps the text (a `503` with `unavailable`): look at the connection's card on the organisation's *Koppelingen*
and the contact center's status; a `403` on the append is `messaging_not_configured` (the feature or
channel is not set up) and never turns into a work item. A message that stays *Verzonden* (sent)
was accepted, or its answer was lost after the request may have arrived (it is then not taken back), and not confirmed: the subscription must include `task-message:appended`. A chat that
closes by itself means the task ended or the platform refused a message after the end; the thread
stays readable. `embedded_call_chat_per_minute` (platform) limits what one participant may send in
a minute, `embedded_call_chat_max_chars` (organisation) the longest message; the most one
appointment's chat holds is fixed at 500. The words of a message are in no log; to find a booking's
chat, use its timeline (codes only).

### 6. Checking the Service App (`wxcc-check`)

After creating the Service App, after changing its scopes or authorisation in Control Hub, and
whenever calls fail with `unauthorized` or `rejected_403`, press **Service App controleren**
on **Koppelingen** in the admin portal (`integrations.manage`, fresh login, 6 runs per minute;
audited as `integration.service_app_check`, the last verdicts stay on the page; ADR 0082), or
run the same probes on the command line:

```sh
docker compose exec web python -m app.cli wxcc-check
```

It refreshes the token and makes every kind of call OpenPlanner makes, harmlessly: reads, an
empty work item and an empty task message (WxCC answers 400) and End Task on a task id that
cannot exist (WxCC answers 202: it accepts the request and processes it asynchronously). Per call it prints the verdict, the HTTP status and, on 401/403,
the scope that is probably missing. Work items are v2 (beta) and v2 is primary: Webex and the
v2 probes print `OK`/`FAIL` and decide the exit code (1 while one fails); the v1 probes are
secondary and print `WARN`. It never prints tokens, secrets or response bodies.

| Probe | Expected | On 403 add |
|---|---|---|
| token refresh | ok | (refused: generate new tokens, section 1 step 3) |
| `GET /meetings`, `GET /webhooks (org-owned)` | 200 | `meeting:admin_schedule_read`, `meeting:admin_participants_read`; org-owned webhooks also need the authorising admin to be a Webex site admin or Compliance Officer |
| `GET /v2/subscriptions`, `GET /v2/event-types` | 200 | `cjp:config_read`, and the Contact Center administrator authorisation (step 2) |
| `POST /v2/tasks (empty body)` | 400 | `cjp:task_write`, Work Items enabled |
| `POST /v2/tasks/{nil}/messages` | 400 | `cjp:task_write` |
| v1, `WARN` only: `POST /v1/tasks/{nil}/end` | 202 | `cjp:user` (optional) |
| v1, `WARN` only: `GET /v1/tasks` (task search) | 200 | `cjp:config_read` |

A 404 on the WxCC reads means `WXCC_API_BASE_URL` points at the wrong region; the last line,
**WxCC region**, checks it against the configuration service and names the right host (the
task and subscription APIs answer on every regional host, the configuration only on the
organisation's own). Once all lines are `OK`, run `wxcc-config-check` (section 7) and then
`register-webhooks` (section 4). Token expiry and webhook delivery are in `webhooks-health`
(section 8).

### 7. Checking the WxCC routing configuration (`wxcc-config-check`)

Before the first live work item, and after any change in Control Hub or in a group's WxCC
fields, run:

```sh
docker compose exec web python -m app.cli wxcc-config-check
```

It reads the configuration (`cjp:config_read`; read-only) and walks, for every group with a
WxCC channel and business address, the chain from section 3 ("Matching a group to its queue").
It prints names, ids, business addresses and schema keys only; asset webhook secrets and queue
agents are never requested. `FAIL` lines block routing, `WARN` lines are advice; the exit code
is 1 while a `FAIL` remains.

| Line | `FAIL` when | Fix |
|---|---|---|
| WxCC region | the configuration lives in another region | set `WXCC_API_BASE_URL` to the host it names |
| channel | no Work Item channel with the group's channel name | fix the group field or create the channel |
| asset | no asset with the group's business address, or on another channel | fix the group field or the asset |
| asset schema | an OpenPlanner key is missing, or the asset requires a key other than `bookingReference` | make the schema the table in section 3 (`WARN`: a key is not viewable) |
| entry point | no active Work Item entry point with a flow for the asset | link entry point and flow |
| flow | the flow cannot be exported | check the flow is published |
| flow routing | the flow has no `openplannerGroup` variable while several groups share the asset (`WARN` for one group) | add the variable and a Case on it |
| flow branch (`WARN`) | no Case branch with the group's routing value | add the branch, or work items take the default branch |
| flow queues | the flow queues to no known queue, or to a non-Work Item queue | fix Queue Contact |
| queue naming (`WARN`) | no queue in the flow is named after the routing value | rename, or accept the default |
| screen pop (`WARN`) | the flow has no Screen Pop | add one with `meetingLink` |
| screen pop tab (`WARN`) | a Screen Pop does not open in a new browser tab (`target` is not `newBrowserTab`) | set its Display Settings to New browser tab; in the desktop's own tab the link leaves the agent desktop (*Leave site?*) |

**Naming rule (advice).** Name each team's queue so that it contains the group's routing value
as a name part; `-`, `_`, spaces and case count as the same. With routing value `balie`,
`ORG_videoafspraak_balie_01` matches, `balies_video` does not. The check then shows
per group which queue it will use, and a wrong Case branch stands out. Prefer routing values
without spaces (the web address of the group is a good default).

Once the routing is right, register the webhooks (section 4) and verify them (section 8).

### 8. Listing, cleaning up and testing webhooks

Three commands for registrations at Webex and WxCC. Run them in the `web` container, like the
others: they share its database (one token store, section 1 step 4) and its secrets. Each one
stores its result, which **Koppelingen** in the admin portal shows (time, states, delivery
outcomes). The superuser can run `webhooks-list` and `webhooks-health` from there too, with the
buttons **Registraties controleren** and **Aflevering testen** (same code, audited as
`integration.registrations_check` and `integration.delivery_test`). Cleaning up happens only
here, on the command line.

```sh
docker compose exec web python -m app.cli webhooks-list
docker compose exec web python -m app.cli webhooks-reset            # dry run
docker compose exec web python -m app.cli webhooks-reset --yes --reregister
docker compose exec web python -m app.cli webhooks-health
docker compose exec web python -m app.cli webhooks-list --organisation acme
docker compose exec web python -m app.cli webhooks-reset --organisation acme          # dry run
docker compose exec web python -m app.cli webhooks-reset --organisation acme --yes
```

With `--organisation {slug}` (ADR 0131 point 8) `webhooks-list` and `webhooks-reset` work on that
organisation's own registrations: listed with its own Webex connection (and its `webex_cc`
contact center), compared with its own addresses `/webhooks/webex/{slug}` and
`/webhooks/contact-center/webex_cc/{slug}`, and stored as its report on its **Koppelingen**. A
registration of OpenPlanner at another organisation's address or the installation's is
`FOREIGN` (reason *another OpenPlanner address*), listed with its full address and never
deleted from that scope. `--reregister` is refused there: register in the portal with
**Webhooks registreren**. Without a settings key, or for an organisation without a connection of
its own, the command says so and does nothing. So run `webhooks-reset --organisation` before an
organisation's Webex connection is removed: afterwards its webhooks stay at Webex, pointing at an
address that answers 404 without reading the body, and only the Webex administrator can delete
them.

**`webhooks-list`** lists every org-owned Webex webhook (`ownedBy=org`) and every WxCC
subscription on `WXCC_API_BASE_URL`. Per registration it shows the state, platform, event,
filter, status, whether a secret is set (never the value), target and id. The target has no
query string; for a foreign registration it shows only the host. It ends with `MISSING` lines
for registrations the groups need that do not exist. The exit code is 0 only when everything
is current and nothing is missing.

| State | Meaning | Reasons |
|---|---|---|
| `CURRENT` | OpenPlanner's, on `WEBHOOK_BASE_URL`, for a host account a group uses | – |
| `STALE` | OpenPlanner's (path `/webhooks/webex`, `/webhooks/wxcc` or `/webhooks/contact-center/webex_cc`, or named "OpenPlanner …") but no longer right | other address (old tunnel or base URL), no `hostEmail` filter, host account no group uses, event not used, inactive, duplicate |
| `FOREIGN` | another application's | never touched |

**`webhooks-reset`** deletes the `STALE` registrations. Without `--yes` it only prints
`would delete …` lines. With `--yes` it deletes them and prints one line per registration:
`deleted`, `already gone` (404), `refused (rejected_403)` (Webex quirk, section 4; WxCC: needs
`cjp:config_write`) or `failed` (busy or failing; run again). Then it lists again for
**Koppelingen**. `--reregister` (with `--yes`) runs `register-webhooks` afterwards; use it
after a new tunnel address. `CURRENT` and `FOREIGN` registrations are never deleted. The exit
code is 1 when something was refused or failed.

**`webhooks-health`** shows token health (refresh, access and refresh token expiry; `WARN`
two weeks before the refresh token expires). It then sends two test events per endpoint to
`WEBHOOK_BASE_URL`/webhooks/webex and /wxcc: one signed with this environment's secret
(expected `204`) and one with a wrong signature (expected `401`). The events carry ids
(`openplanner-selftest-…`) that belong to no meeting or task, so no booking changes.

| Result | Meaning | Fix |
|---|---|---|
| signed `204`, wrong signature `401` | delivery and verification work | – |
| signed `401` | the secret here differs from the `web` container's (WxCC also: clock) | run the command in `web`; check the secrets |
| `404` | `web` has no secret for this endpoint, or the address reaches something else | set the secret, check `WEBHOOK_BASE_URL` |
| `502`, `530` and other 5xx | proxy or tunnel error | restart the tunnel, then `webhooks-reset --yes --reregister` |
| unreachable | DNS or no tunnel | check `WEBHOOK_BASE_URL` |
| wrong signature `204` | verification is off | stop: report it as a security incident |
| `FAIL WEBHOOK_BASE_URL` | the base is not https | Webex and WxCC deliver to https only |

A passing self-test proves that the address, the tunnel and the secrets work. It does not
prove that Webex or WxCC send events. For that, check `webhooks-list` (all `CURRENT`, nothing
`MISSING`, status `active`) and a test meeting's timeline (section 4, tunnel step 4).

#### Webhooks refused for their network (ADR 0124)

A webhook address can carry a list of allowed source networks: an organisation's own list on its
connection card (the organisation's *Koppelingen*, contact center), and the installation's defaults under *Advanced
settings* (`WEBHOOK_SOURCE_NETWORKS_VIDEO`, `WEBHOOK_SOURCE_NETWORKS_CONTACT_CENTER`, class C). A
list is defence in depth: the supplier's ranges are shared by all its customers, so the signature is
what stops a stranger, and a list that has gone stale refuses the supplier itself. Calls refused for
their network are security events `webhook.rejected` with the reason `network` (the caller is outside
the list) or `source_unknown` (a list applies and the caller's address cannot be trusted); the caller
gets a 403 with an empty body for both. Deliveries that stop arriving while the platform shows no
error of its own are the first sign.

How to read what you see:

| Where | What it says | What to do |
|---|---|---|
| Card or System status: *not restricted* | No list applies; any source may call, the signature decides | Enter the supplier's published ranges, or leave it as it is knowingly |
| *restricted to N networks* | A list applies (the connection's own, else the default) | Nothing; keep it current |
| *a list is required and missing* | `WEBHOOK_SOURCE_NETWORKS_REQUIRED=true` and no list applies: the address accepts no call | Enter a list on the card, or set the installation's default |
| *refused* with `FORWARDED_ALLOW_IPS` is `*` or wide | The caller's address cannot be trusted: any peer could claim any address | Set `FORWARDED_ALLOW_IPS` to the proxy's own address (a single host), restart `web` |
| *refused* with an entry of `FORWARDED_ALLOW_IPS` that is no address or network | The server cannot read who is trusted (a socket path, a name, a typing mistake) | Name the proxy by the address web sees it connect from, restart `web` |
| *the list cannot be read* | The stored list is damaged or refused by the rules; every call to the address is refused with `network` | Set the allowed networks again on the card (or the default under *Advanced settings*) |
| Events with reason `source_unknown` (no card finding: decided per call) | A call arrived with `X-Forwarded-*` headers that web did not use because its peer is not a trusted proxy, or the caller's address was a trusted proxy, or loopback or private while the public address is public | Name the proxy that sends them in `FORWARDED_ALLOW_IPS` (the address web sees it connect from), restart `web`; a stranger's own forged header only refuses that stranger's call |

Deliveries refused for their network (a stale list):

0. The first sign is the system event `webhook.refusal_alert` for the organisation (reasons in its
   detail, written once per group, address and event window, threshold
   `webhook_refusal_alert_count`; group `list` is the one for this section, and a stranger who
   knows the address can raise it while real deliveries arrive, so check the supplier's ranges
   first; group `signed` is something else: stale, refused from inside the list, or unknown
   work), and
   the connection card's *Deliveries seen* (*Last accepted*, *Last refused* with its reason). The
   card is the web process's memory since the window began: after a restart it starts empty.
1. Find the refusals: the security events `webhook.rejected` (the audit log and your log destinations), reason `network`,
   `source:wxcc` or `source:webex` and, at an organisation's address, `organisation:<slug>`.
2. Ask the supplier for its current source ranges and compare. A supplier that moved addresses is
   the usual cause; the events started on the day of the change.
3. Update the list on the card (or the installation's default), or empty the card's list so that
   the default applies. Saving the list changes neither the webhook secret nor the subscription,
   so nothing is lost on the way and nothing needs to be registered again.
4. Events refused in between were answered 403: the platform may retry (WxCC does for a while);
   anything it gave up on is found by the reconcile of the contact-center tasks (section 11).

`source_unknown` for deliveries that used to work: the proxy or its address changed. Check
*Address and proxy* first (the proxy it trusts, and the line about forwarded headers that were ignored), then the proxy's own configuration
(it must hand the caller's address on in `X-Forwarded-For`). The bundled proxy does.

### 9. Checking one group from the admin portal ("Koppeling controleren")

Each group's **Instellingen** page has a card **Koppeling controleren**. Whoever may edit the
group (`group.edit`: the organisation admin, the superuser) can press **Nu controleren**. It
runs what sections 6–8 check, but for that one group:

- **Webex:** a probe meeting ("OpenPlanner controle", tomorrow, 30 minutes, no invitation
  mail) is scheduled for the host exactly as a booking schedules one and deleted at once
  (ADR 0065). That proves licence, scope, host, time zone and meeting options in one go; a
  refusal shows Webex's own reason on the line. Nothing else is written at the platforms.
- **Webex Contact Center:** region, channel, asset, asset schema, entry point, flow
  (`openplannerGroup` and a branch for the routing value, a `probe` branch), queue, Screen
  Pop. These are the same rules as `wxcc-config-check`. Then a **probe work item** (ADR
  0082): created on the group's channel and business address exactly as a booking's would be
  (`kind: probe`, reference `probe-…`, first name "Probe", the probe meeting's link), and
  watched on `/webhooks/wxcc` until its `task:new` and `task:ended` arrive, at most
  `INTEGRATION_PROBE_TIMEOUT_SECONDS` (platform setting, default 60, 10–300). That proves the
  token, the scopes, the asset, the subscription and the webhook path in one go. OpenPlanner ends
  the probe itself (a flow cannot end a work item); the flow's branch keeps it from staff.
  `wxcc.probe.no_events`: nothing came back (subscription inactive, or the webhook does not
  reach OpenPlanner); `wxcc.probe.not_ended`: OpenPlanner ended it, but `task:ended` did not arrive;
  `wxcc.probe.ended_here` (warning): no branch, OpenPlanner ended the probe itself;
  `wxcc.probe.left` (warning): it could not (no `cjp:user`), end it in Agent Desktop. The
  probe's requests are request events at the group's level, like the probe meeting's.
- **A conversation task** (ADR 0123 step 7d): for a service whose task is a conversation (and
  while the call page is on) the work item's chain and its probe are replaced by the
  conversation's chain, which walks the same head (channel, asset, entry point, flow export)
  for custom messaging; no probe task is sent, because it would reach a staff member. Each code
  is `wxcc.conversation.<link>.<state>`; a link that cannot be read is a warning, never an OK:

  | Code | Level | What to do |
  |---|---|---|
  | `feature.unknown` | warning, always | the API has no read of the messaging feature and the check never writes: look in Control Hub (Contact Center > Digital settings shows the custom channels); if they are not there, ask the supplier to switch the feature (`wxcc_digital_byoc`) on |
  | `channel.ok` / `channel.missing` / `channel.wrong_type` | ok / error / error | the service's channel must be a custom messaging channel, not the work item's |
  | `asset.ok` / `asset.missing` / `asset.wrong_channel` | ok / error / error | an asset with the business address on that channel |
  | `entry.ok` / `entry.missing` / `entry.no_flow` / `entry.inactive` | ok / error | an active custom messaging entry point on the asset, with a flow |
  | `address.ok` / `address.other` / `address.unknown` / `address.no_connection` | ok / error / warning / error | the asset's webhook address must be `{WEBHOOK_BASE_URL}/webhooks/contact-center/webex_cc/{org}/messages` (section *Chat messages of a conversation task*); it exists only on the organisation's own connection |
  | `flow.not_exported` / `flow.messages_first` / `flow.unknown` | error / error / warning | the published flow queues at once: no greeting or wait for a first message before the queue |
  | `queues.ok` / `queues.none` / `queues.wrong_type` | ok / error / error | the queue the flow reaches before any message step is a custom messaging queue |
  | `team.ok` / `team.missing` / `team.unknown` | ok / error / warning | the queue's distribution group names a team |
  | `staff.ok` / `staff.none` / `staff.no_capacity` / `staff.unknown` | ok / error / error / warning | a member of that team whose multimedia profile (own, else the team's) allows custom messaging |
  | `sessions.ok` / `sessions.none` / `sessions.unknown` | ok / warning / warning | a session of the team in the last `CONTACT_CENTER_CHECK_SESSION_DAYS` (platform setting, default 7, 1-30) logged in to custom messaging, read through the Search API |

  The rest of the chain is in the webhooks part of the same check, for such a service only:
  `webhooks.wxcc_no_messages` (warning) names the message events (`task-message:appended`,
  `task-message:append-failed`) the current subscription lacks. *Register webhooks* registers
  the four task events only, so add the two message events to the subscription through the API
  until it does. `webhooks.no_message_secret` (error) means the organisation's message address
  has no secret yet; make one on the card. With a secret the message address gets the signed
  and wrongly signed test of the other addresses (`webhooks.delivery_ok` /
  `webhooks.delivery_failed` naming `/webhooks/contact-center/webex_cc/{org}/messages`).
- **Webhooks:** `WEBHOOK_BASE_URL` is https; this host's webhooks and the WxCC subscription
  exist on the current address; a signed self-test event arrives.
- **Worker:** alive, version, claims the meeting jobs (group with a host) and the work item
  jobs (group that dispatches: `worker.no_dispatch_jobs` means the worker started without
  `WXCC_API_BASE_URL`), failed and overdue jobs of the group.

Each line says OK, Waarschuwing, Fout or Overgeslagen, and what to change. The latest result
stays on the page with its time, and every run is audited as `integration.check`. Save
changes first: the check uses the saved settings. It is limited to 6 runs per minute.

**The worker runs the same check on its own** (ADR 0065 step 2). Every group with a Webex host
or a contact-center mapping (ADR 0082) is checked once per `INTEGRATION_CHECK_INTERVAL_HOURS` (platform setting, default 24, 1–168;
the worker looks every ten minutes which groups are due) and right after an admin saves a new
host address. The result replaces the group's latest check on its settings page, exactly as
the button's does, and a broken chain is a system event `integration.check` at the group's
level: outcome *mislukt*, the reason is the first failing line's code (for instance
`webex.schedule_refused`) and Webex's own answer stands under it. The audit log (Logboek,
kind *Systeem*) shows it to the group's and the organisation's admins and the superuser; it
repeats once per interval while the chain stays broken, and a check that is fine again is
recorded once as *gelukt*. Without a Service App, or for a group with neither a host nor a
mapping, the worker checks nothing. The log line `integration.checked` says how many groups a sweep checked.

When a meeting still fails later, the booking's timeline (Agenda → the booking) shows the
code and, under it, Webex's own answer ("Antwoord van Webex: ..."); the audit log shows the
same under the job's outcome, also in the chain view ("Hele keten"). The worker log keeps
the `trackingId` for Cisco support at `integration.refused`.

### 10. Trying the flows without agents (simulator, not in production)

With `SIMULATOR_ENABLED=true` (off by default; the service refuses to start with it when
`ENVIRONMENT=prod`), an admin booking page (Agenda → a booking) has a card **Simulator (alleen
in test)**. The environment bar then also says "Simulator staat aan". Whoever may edit the
group can:

1. **Nep-meeting en -taak aanmaken** for a booking without them. This sets stand-in ids
   (`simulated-meeting-<id>`, `simulated-task-<id>`, a join link on `.invalid`) and records
   "meeting created" and "task created" with detail `simulated`. Real ids are never replaced.
   A booking that may open a trial call right now (ADR 0071: the group has a video host and
   the trial call on, the appointment has not started, the limit is not reached) also gets an
   open stand-in trial call (`simulated-trial-<id>`) for the group's trial call minutes,
   recorded as "trial call opened" with detail `simulated`; the participant's trial page then
   offers the way in. A real or still open trial call is left as it is.
2. Play events in the order of a call: agent accepts the task, agent joins, participant joins,
   participant leaves, meeting started or ended, task not picked up, task ended; and for the
   trial call, participant enters and leaves it (recorded as the trial kinds of ADR 0076, never
   on the appointment's call status).

Each event is signed with this installation's `WEBEX_WEBHOOK_SECRET` or
`WXCC_WEBHOOK_SECRET` and posted in-process to `/webhooks/webex` or `/webhooks/wxcc`. It takes
the real path (signature, time window, parsing, deduplication, timeline, call status) without
a tunnel. Without a secret the endpoint does not exist and the page says so. Every action is
audited (`simulator.prepare`, `simulator.event`). Without the switch the card is not shown and
the route answers 403.

A quick end-to-end try without Webex: create a group with opening hours and "Direct gesprek
starten", start a call as a participant (`/g/<slug>/direct`), open the booking in the agenda,
create the stand-ins, and play "agent accepts" and "agent joins". The participant's waiting page
then shows the matching status.

The participant's whole journey (trial call, join link, the call, and what the admin sees of
it) runs this way in CI: `e2e/tests/video-journey.spec.ts`, on the bookings that
`seed-closures` adds to the team "Demo: reis van de deelnemer". What it cannot cover is
Webex itself: entering the meeting, the lobby and the Webex app on the tester's computer
(ADR 0075 step 3) stay a check by a person against the real Webex site.

The three states of ADR 0139 (a group without a host, with a failed check, with a working chain)
run the same way: `seed-closures` adds the organisation "Keten-acme" with three groups
(`keten-zonder-host`, `keten-mislukt`, `keten-werkt`) and `e2e/tests/chain-gate.spec.ts` opens
their public pages. The working chain has a stored dummy Webex connection of its own (so no other
team sees a provider), and a passed check; the gate does not read the worker.

### 11. When the contact center is down: the fallback and the own queue (ADR 0082, ADR 0043)

**Automatic fallback (ADR 0082 point 11).** A group with **Terugval als het contactcenter
uitvalt** set to *Eigen wachtrij* (`dispatch_fallback = own_queue`, `group.edit`) falls back
to OpenPlanner's own queue by itself; its `dispatch_kind` stays *Contactcenter*:

- **per booking**: when a booking's `dispatch_contact_center_task` job (stored as `dispatch_wxcc_task` before 0.7) fails for good after its retries
  (ADR 0068), the booking lands in the group's **Wachtrij**, flagged *Terugval*, with the
  timeline event `fallback_queued` (detail `dispatch_failed`);
- **per group**: while the organisation's WxCC health is `down` (*Koppelingen*, *Gezondheid*:
  failures above `integration_down_failure_percent`, a refused token refresh, or a failed
  probe of the group check), the worker sets the group in fallback (`groups.fallback_active_since`).
  Dispatch jobs that come due meanwhile skip with reason `fallback` and their bookings land in
  the queue (detail `contact_center_down`); the queue shows the banner *Terugval actief*, the agenda the
  *Terugval* flag, and the system event `dispatch.fallback` (failure `on`, detail
  `fallback.on`) is an alert to the organisation's targets and, when the group set
  `fallback_space_room_id`, a message in the team's Webex space through the organisation's bot;
- **return**: once the health is `ok` again (after `integration_recovery_minutes` of healthy
  requests, platform setting, default 10), the fallback ends (`dispatch.fallback` success,
  detail `fallback.off`): bookings not yet claimed in the queue get a fresh dispatch job and go
  to the contact center after all (timeline `fallback_ended`); claimed ones stay with their
  agent;
- **by hand**: whoever has `bookings.manage` on the group (organisation or group admin) can end
  it earlier with **Terugval beëindigen** on the group's **Wachtrij** (fresh login; audited as
  `bookings.manage`, detail `fallback.off`). While the contact center is still down, the next
  health sweep puts the group back in fallback.

The team's space receives per booking the start time, the first name and a link to the queue,
never the host join link; those messages stay in Webex after the purge (the privacy note is in
the manual topic, step 10, and in `docs/dataflow.md`). Direct calls follow the same rule and
take the own-queue path while the fallback is on. The participant notices nothing.

**Manual switch (ADR 0043).** For a group without the fallback, or for a longer outage, a group
admin with `group.edit` (organisation admin or superuser) can switch a group to OpenPlanner's
own queue: **Groepen › (groep) › Instellingen › Hoe afspraken bij medewerkers komen › Eigen
wachtrij van OpenPlanner**. From then on:

- bookings whose dispatch job has not run yet create no WxCC task; already dispatched ones keep
  theirs;
- the team's agents sign in to the admin portal (IdP role `OIDC_ROLE_AGENT`, default
  `openplanner-agent`, with the group in the group claim) and open the **Wachtrij** tab;
- participants can cancel until the start and move until `participant_change_lead_minutes` before it
  (ADR 0069), as with the contact center.

Switch back the same way once the contact center works again. Both changes are in the audit
log (`group.edit`, detail `dispatch_kind`).

## Mail

The worker sends mail when `SMTP_HOST` is set (`SMTP_PORT`, `SMTP_STARTTLS`, `SMTP_USERNAME`,
`SMTP_PASSWORD`, `MAIL_FROM`). Failed deliveries are retried after 1, 5 and 15 minutes and then
marked `failed` in the `jobs` table (`last_error` holds the exception type). Without
`SMTP_HOST`, message jobs stay pending until mail is configured.

## Mail and SMS (ADR 0022)

Each organisation's mail server and SMS service are set by a superuser under the organisation's **Overview →
Koppelingen** (`/admin/organisations/{org}/integrations`). Passwords and SMS API keys are
stored encrypted with `SETTINGS_ENCRYPTION_KEY`; without that key they cannot be saved
(the form says so). Changes apply to the next message, no restart needed.

- **Mail.** An organisation without its own SMTP settings uses the installation's server from
  `SMTP_HOST` (`SMTP_PORT`, `SMTP_STARTTLS`, `SMTP_TLS`, `SMTP_USERNAME`, `SMTP_PASSWORD`,
  `MAIL_FROM`; `SMTP_USER` and `SMTP_USER_PASSWORD` are accepted as aliases); Mailpit in
  development. Use STARTTLS on 587 or TLS on 465 (port 465 always means TLS). In production
  the channel form refuses *Security: none* (ADR 0091), because mail carries names, addresses and
  join links. A relay on a trusted network without TLS needs the host setting
  `SMTP_PLAINTEXT_RELAY_ALLOWED=true` (class B, default `false`; set it in `.env`, restart
  `web` and `worker`) and is a recorded exception. The services refuse to start with a login but
  neither STARTTLS nor TLS.

  *Upgrading.* A plain configuration saved before this rule (an organisation's stored server
  or the `SMTP_*` fallback without `SMTP_STARTTLS`/`SMTP_TLS`) kept sending in the first minor
  release that shipped it, and **System status** showed it as an error (*Mail*, with the count).
  Since the next minor release, sending refuses it like saving does: no connection is opened, the
  job fails at once as `plaintext_refused`, and the test email says why. Fix it by switching the
  server to STARTTLS or TLS under **Berichtkanalen** (or set `SMTP_STARTTLS=true` /
  `SMTP_TLS=true`), or record the exception with `SMTP_PLAINTEXT_RELAY_ALLOWED=true`. Outside
  production nothing is refused.
- **SMS.** Choose the provider (ADR 0028), then enter its API address, API key, the sender
  and the country code for national numbers (31). For **Webex Connect**: create a service
  with an SMS number or alphanumeric sender, copy the service key (service → Messaging API)
  as the API key and the tenant's API host (for example `https://api.us.webexconnect.io`). Organisation admins then add SMS reminders per group under
  **Herinneringen**; the group's form must ask for a phone number.

**Testing mail.** Under **Berichtkanalen**, *Testbericht versturen* sends one message through
the server the worker uses for that organisation (its own settings, else `SMTP_HOST`) and says
what failed: server unreachable, TLS, login, sender or recipient refused. Save changes first;
the test uses the saved settings. Each test is audited (`smtp.test.ok` or `smtp.test.<code>`).

Failed deliveries are retried after 1, 5 and 15 minutes (timeouts, 429, 5xx, SMTP 4xx,
`unreachable`) and then marked `failed` in the `jobs` table (`last_error` holds the exception
type or code). Refusals fail at once: `unauthorized` (wrong SMS API key or SMTP login),
`plaintext_refused` (production, a server without TLS and no `SMTP_PLAINTEXT_RELAY_ALLOWED`, ADR 0091),
`tls_failed` (wrong security setting for the port, or an invalid certificate), `not_supported`
(the server offers no STARTTLS or login), `sender_refused` (the account may not send from the
sender address), `recipient_refused`, `rejected_<status>` (for example an invalid number or
an SMTP 5xx), `channel_not_configured` (the organisation has no sender on that channel) or
`integration_not_ready` (the settings key is missing). The reminders page of a group warns
when a rule's channel is not configured.

## The public website, openplanner.nl (ADR 0087, ADR 0113)

The website is static: `site/` in the repository, built by `scripts/build_site.py` and
built by the job `site` of `main.yml` on every merge to `main` and on every release tag, and
deployed by the job `deploy-site` at a minor or major release (`vX.Y.0`), or by hand from
`main` with the workflow *publish website* (ADR 0154). It is hosted on a TransIP web hosting package, apart from the application; the application
never reads from it and it never calls the application. TransIP deploys what is pushed to the
package's git repository, so the deploy is a `git push` (`scripts/deploy-site.sh`): the job
clones that repository, replaces the site files with the build, commits `site: <tag or branch>
<commit>` and pushes. The repository keeps every deployed version.

| Event | What runs | Result |
|---|---|---|
| Merge to `main` | `site`, after the candidate job: build with the releases from GitHub, upload the artifact | the artifact `site` (fourteen days); the live site does not change (its release list is read live, ADR 0110) |
| Tag `vX.Y.Z` (patch) | the same after `publish`, plus `gh release upload` | `site-X.Y.Z.tar.gz` on the release page; the live site does not change |
| Tag `vX.Y.0` (minor or major) | the same, then `deploy-site` in the environment `website` | `site-X.Y.0.tar.gz` on the release, and the build pushed to TransIP; red when the environment lacks its remote or key |
| Tag `vX.Y.Z` (also) | `tour` (`.github/workflows/tour.yml`): the e2e stack, `e2e/tour/tour.spec.ts`, the captions | `tour.webm`, `tour.jpg`, `tour.nl.vtt`, `tour.en.vtt`, `tour.json` and a still per main chapter (`tour-<chapter>.jpg`) on the release; the `site` job puts the newest one on the page, the stills as a gallery |
| Release candidate (by hand) | *Actions → tour → Run workflow* with the `vX.Y.Z-rc.N` tag: candidates are tagged by `GITHUB_TOKEN` and start no workflow, so they are recorded only on request | the recording on that candidate; the next minor release puts it on the page |
| By hand, between releases | *Actions → publish website → Run workflow*, branch `main` (`.github/workflows/site.yml`, ADR 0154): the same build (`scripts/site-ci-build.sh`), then the same deploy in the environment `website` | the head of `main` pushed to TransIP; refused on any other branch; the next `vX.Y.0` replaces it. Before you start it, read the site's hero, features and enterprise sections against the README, as before a minor release: the site may describe a feature that is not released yet |
| Pull request, fork | nothing (`main.yml` only) | a local `make site` is the preview |

### Once: the deploy settings

A repository administrator, once. In the GitHub environment `website` (*Settings → Environments*;
create it, with *Deployment branches and tags* limited to the branch `main` and the tag pattern
`v*.*.*`, so a pull request, a fork or another branch never reads the key;
`.github/guardrails.json` holds this as the baseline, ADR 0109, ADR 0154). Only the job
`deploy-site` of `main.yml` and the job `deploy` of `site.yml` run in it:

| Name | Kind | Value |
|---|---|---|
| `SITE_DEPLOY_REMOTE` | variable | `openplannernl@openps.ssh.transip.me:auto.git` |
| `SITE_DEPLOY_KNOWN_HOSTS` | variable | the output of `ssh-keyscan -t ed25519,rsa openps.ssh.transip.me`, after checking it against the fingerprints below |
| `SITE_DEPLOY_KEY` | secret | the private key of a deploy-only pair: `ssh-keygen -t ed25519 -C openplanner-site-deploy -f site-deploy -N ""`; the public key `site-deploy.pub` goes on the TransIP package's SSH keys |
| `SITE_DEPLOY_DIR` | variable | `www`: TransIP AutoGit serves the `www/` folder of the repository |
| `SITE_DEPLOY_BRANCH` | variable | `main`: the *Git production branch* in TransIP's panel (AutoGit); a push to another branch is received but not deployed |

Host key fingerprints of `openps.ssh.transip.me` as read on 2026-10-31; compare them with what
TransIP publishes before trusting them:

```text
256  SHA256:0dGaYR9rj5YLPxqCTQgehcNaIjH+oIBkFPN6bBpZp24 (ED25519)
3072 SHA256:j0TdSEUGqyqnH+qe8BPxA+1482UvW4bLrPOfFVRsvik (RSA)
```

In the real repository `deploy-site` fails without `SITE_DEPLOY_REMOTE`, `SITE_DEPLOY_KEY` or
`SITE_DEPLOY_KNOWN_HOSTS` (ADR 0110 point 5), so a release whose site was not deployed is a red
run; nothing is deployed half. A fork and a local run build and print a notice. The web root
mirrors the build: a page removed from `site/` disappears from the host. If the environment is
not configured when a minor release is tagged, set it and re-run the failed `deploy-site` job
(the `site` artifact `site-dist` lives one day; after that re-run the whole `main.yml` run of the tag).
If a hand publish from `main` went live after that tag, run *publish website* instead: a re-run
of the tag's deploy puts its older site back.

TransIP AutoGit (panel: *Shared Hosting* → openplanner.nl → *Advanced* → *AutoGit*) deploys the
production branch on every push: it needs `.autogit.yml` in the repository root, which the
script writes from `site/deploy/autogit.yml`, and serves `www/`. It keeps the two newest
releases. First push on 2026-11-01: deployed, `www` pointing at the release. HTTPS for
openplanner.nl and `www` is on in the panel (*SSL*, Let's Encrypt) and http redirects to https;
`.htaccess` adds HSTS (one year) and sends `www` to the apex (ADR 0113 step 4b). If the
certificate ever lapses, visitors who saw the header cannot reach the site until it is back:
renew before sending a release, and check with `curl -sI https://openplanner.nl/`.

### The recorded walkthrough (ADR 0087 step 3)

Every release tag records the walkthrough against the release's own code: a participant books,
confirms, moves, tries the video and joins; the team signs in, sees groups and staffing, sets
the own queue, follows the agenda and picks the call up. The simulator stands in for Webex and
the contact center, pressed in a context that is not recorded; the test-environment bar is
hidden in the recording, nothing else. The page shows the newest release that carries a
recording, with the version and date next to it.

Record a release again (after a change to the script, or when a recording failed): GitHub →
*Actions* → *tour* → *Run workflow*, with the tag. The tag's own code is recorded, so a release
older than the script cannot be recorded. Locally, against a stack on port 8010 (the e2e recipe
in `CONTRIBUTING.md`):

```sh
cd e2e
BASE_URL=http://127.0.0.1:8010 PLAYWRIGHT_CHROMIUM_CHANNEL=chrome npm run tour
npm run tour:captions -- local
```

`TOUR_PACE_MS` sets how long each screen rests (default 1800); a second local run needs another
participant address (`TOUR_EMAIL`), since an address may hold only a few bookings per group.

### Rotating the deploy key

Make a new key pair, add the new public key on the TransIP package, replace `SITE_DEPLOY_KEY`,
run *Actions → publish website* on `main` (re-running the `deploy-site` job of the last minor
release would put that release's site back over a newer hand publish), then remove the old public key
from TransIP. Nothing else holds the key.

### Rolling back

Revert the last commit in the TransIP repository and push it, or re-run the whole `main.yml` run
of the previous minor release tag. The build of every run is also its artifact `site` (fourteen days) and
every release carries `site-X.Y.Z.tar.gz`.

### The web server

Serve `openplanner.nl` and `www.openplanner.nl` (redirect `www` to the apex) over HTTPS only,
with HSTS, and these headers, which the page also sets as meta tags where it can:
`Content-Security-Policy: default-src 'self'; connect-src https://api.github.com; img-src 'self' data:; media-src 'self';
frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`.
On TransIP web hosting these go in an `.htaccess` in the web root (step 4 of ADR 0087). The site
sets no cookie; its script asks `api.github.com` for the public release list (ADR 0110) and nothing else; the host's access log is TransIP's and is not shipped anywhere by us. The job `deploy-site` of `main.yml` fails when the environment `website` has no deploy remote or key (ADR 0110), so a release without its site shows as a red run.

## Management token key

`MANAGEMENT_TOKEN_KEY` (ADR 0011) is required in production. Rotate it with
`MANAGEMENT_TOKEN_KEY_PREVIOUS` (next section, ADR 0094): links in mails already sent keep
working, and so does the link in every message sent afterwards to a booking made under the
old key. Without the previous key a message sent after the rotation to an open booking
(reminder, change, confirmation) carries a link that no longer works, and agents no longer
see their earlier claims as their own (ADR 0043 pseudonyms).

**Guests of the call page (ADR 0123 point 7).** The guest's subject at the video platform is
derived from this key. After the purge a job renames the guest to a neutral word, under the
current and, while it is set, the previous key. Keep `MANAGEMENT_TOKEN_KEY_PREVIOUS` configured
for at least the longest span from a booking to its purge (the booking's time, plus the 24 hours
of retention, plus any closure hold up to `closure_max_retention_days`); a guest minted under a
key that is no longer configured keeps the participant's first name at the video platform. A
worker that cannot rename (it has no key) skips the job and writes one system event
`job.rename_guest` with the outcome `skipped` and the reason `no_guest_key`, with no name and no
token; the audit log shows it. When the Webex connection that made the booking's meetings is gone
(the organisation removed its own, ADR 0131), the reason is `no_video_connection`: the guest keeps
the first name at that Webex organisation until its administrator removes it there.

## Releasing a version (ADR 0052, ADR 0079)

A merge to `main` is **not** a release. An installation only sees a new version after a tag
`vX.Y.Z` on `main` has gone through `main.yml`. The product owner does two clicks in the
workflow *release* (GitHub → *Actions* → *release* → *Run workflow*) and sets one label;
everything else is automatic and visible in the Actions tab and in the release PR.

### What happens where

| Event | What runs | Result | Offered to installations? |
|---|---|---|---|
| PR | `ci.yml` | checks only | no |
| Merge to `main` | `main.yml`: ZAP, then build, sign, tag `vX.Y.Z-rc.N`, pre-release (ADR 0059); mutation runs alongside | application and proxy images `:X.Y.Z-rc.N`, `:main` and `:sha-<commit>` (the application with `APP_VERSION=X.Y.Z-rc.N` and `APP_COMMIT`); pre-release page with both SBOMs | only on the `rc` channel (below) |
| Dispatch *release* with `step = release-pr` | `release.yml`: the release PR | PR `chore(release): vX.Y.Z` with auto-merge | no |
| Dispatch *release* with `step = tag` | `release.yml`: the checks of ADR 0052 point 4, the annotated tag | tag `vX.Y.Z` on the merged release commit | not yet |
| Tag `vX.Y.Z` pushed | `main.yml`: tag check, ZAP, mutation, build, sign, SBOM, GitHub release | application image `:X.Y.Z` with `APP_VERSION` and `APP_COMMIT`, proxy image `:X.Y.Z` (ADR 0064 step 2); release page with `sbom.cdx.json` and `sbom-proxy.cdx.json` | yes, within an hour |

### Once: the secrets the workflow needs

Set by a repository admin under *Settings → Secrets and variables → Actions*, never in the
repository:

| Name | Kind | What | Why |
|---|---|---|---|
| `RELEASE_APP_CLIENT_ID` | variable in the environment `release` | the client ID of the release app (ADR 0107) | the release jobs take a short-lived token from the app: a PR or tag made with the workflow's own `GITHUB_TOKEN` starts no workflow, and only the app may create a `v*` tag |
| `RELEASE_APP_PRIVATE_KEY` | secret in the environment `release` | a private key of the release app (PEM) | as above; the environment `release` may only be used from `main` and the maintenance lines `release/[0-9]*` |
| `RELEASE_RUNNER` | variable, optional | the label of a self-hosted runner | default `ubuntu-24.04`; see *Self-hosted runner* below |

A real run stops at the app-token step without the release app; a dry run needs none of
them. The release-candidate job of `main.yml` uses the same app, so without it no candidate
is tagged after a merge.

**The release app (ADR 0107), once.** Under *Organization settings → Developer settings →
GitHub Apps → New GitHub App*: a name such as `openplanner-release`, the repository as
homepage, webhook off, repository permissions *Contents* and *Pull requests* read and write
and nothing else, installable on this account only. Install the app on this repository only.
The key: *Edit* next to the app → *Credentials* → *Key pairs* → *New key* (a `.pem` is
downloaded; GitHub keeps only the public part). Then:

```bash
gh variable set RELEASE_APP_CLIENT_ID --env release --repo 3Corners-Labs/OpenPlanner --body "<client id>"
gh secret set RELEASE_APP_PRIVATE_KEY --env release --repo 3Corners-Labs/OpenPlanner < key.pem
```

Delete the `.pem` afterwards. The key does not expire; to rotate it, add a new key under *Key pairs*,
store it the same way and delete the old one there. The tag ruleset `release tags`
lets only the app and repository administrators create, move or delete a `v*` tag; an
administrator can still tag by hand when the app is broken.

The secret `OPENAI_API_KEY` of the former audit job is no longer used (ADR 0128); a repository
admin deletes it under *Settings → Secrets and variables → Actions*.

### Step 1: the release PR (one click)

*Run workflow* on `main` with `step = release-pr`. Leave `version` empty for the number the
rules of ADR 0052 give (breaking → MAJOR, from 1.0; `feat` or a changed migration → MINOR,
ADR 0116; anything else → PATCH),
or type a higher one, for example `1.0.0` for the first production release. Tick `dry_run`
to see the result first: the run's summary shows the diff and the PR body, and nothing is
opened.

The job `release PR` then:

1. computes the number (`scripts/release_pr.py plan`) from the commits since the last release
   tag, the same as `make release-plan`;
2. sets `version = "X.Y.Z"` in `pyproject.toml` and `uv.lock`, `softwareVersion` and
   `releaseDate` in `publiccode.yml` (ADR 0054), renames `## Unreleased` in
   `CHANGELOG.md` to `## X.Y.Z (date)` with a fresh empty `## Unreleased` above it;
   gathers the release notes of `docs/release-notes/unreleased/` into
   `docs/release-notes/X.Y.Z.toml` and writes their English text into that changelog
   section (ADR 0144; nobody writes the changelog by hand);
3. pushes `release/vX.Y.Z`, opens the PR `chore(release): vX.Y.Z` with the PR template filled
   in (the dispatcher's login is in it: that is the recorded instruction) and enables
   auto-merge.

No release waits for an audit by a second model (ADR 0128). Now and then, when the product
owner wants a second opinion, someone with the Codex CLI and their own account runs
`make release-audit` in a checkout of the release branch: a review of everything since the
last release in a read-only sandbox. The findings may go into the PR under `## Release audit`;
nothing reads a verdict there.

### Step 2: decide, label (the product owner)

1. Open the release PR. When an occasional audit was run, its findings that block the release
   are fixed first, in their own PRs; the rest become issues.
2. Set the label `po:approved`. The PR is a decision (ADR 0078): with the label and green CI
   the merge queue squash-merges it. The gate checks the label again in the queue (ADR 0088),
   so removing the label before the merge sends the PR back. Only a label set by an
   administrator of the repository counts, and a push by anyone else takes it off (ADR 0104).

### Step 3: the tag (one click)

*Run workflow* on `main` with `step = tag` and `version = X.Y.Z`. The job:

1. finds the merged `chore(release): vX.Y.Z (#NN)` on `main`, checks that `pyproject.toml` at
   that commit says `X.Y.Z`, that no release note is left in `docs/release-notes/unreleased/`
   there and that the tag does not exist yet;
2. sets the annotated tag `vX.Y.Z` on that commit with the message
   `vX.Y.Z: tagged on the instruction of <your login> on <date>` and pushes it; `main.yml`
   takes over.

If the job says that release notes are still waiting, a change with a note merged while the
release PR was open (ADR 0144). Run step 2 again for the same version: the new release PR adds
those notes to `docs/release-notes/X.Y.Z.toml` and to the release's changelog section. Merge
it, then run this step again; the tag goes on the newest release commit.

Before a minor or major release (`vX.Y.0`), the site goes live with the tag (ADR 0113), so read
the README's opening and *What it does today* against `site/content/{nl,en}.json` (hero,
features, enterprise) and correct the site in a PR before the release PR merges.
`tests/scripts/test_site_matches_readme.py` already holds the quick start in line.

Do **not** use "Draft a new release" on GitHub: `main.yml` creates the release itself after
the image is signed, and a hand-made release would make that step fail.

If the publish job stops at *deny list (SBOM and Go build information of the pushed digest)*,
the proxy image holds a module of `scripts/sbom_denylist.json`. The image was pushed by digest
only: it has no tag and no signature. `:latest` still names the previous release, the new
version tag does not exist, and the GitHub release is not created, so no installation is
offered the version. The application image of the same run may already be tagged and signed;
an updater pointed at that version by hand on a host with the proxy finds no proxy image and
stops with `image_not_found` before it changes anything. Fix the build in
a PR and tag again with the next patch number; never remove the entry from the deny list to get
the release through. The untagged digest can be deleted in the package's settings on GitHub
(*Package settings*, *Manage versions*), but it does no harm where it is.

### Laptop fallback

When the forge cannot run the workflow, the same scripts work in a checkout on `main`:
`python -m scripts.release_pr plan`, `python -m scripts.release_pr prepare --version X.Y.Z
--body body.md` (then branch, commit `chore(release): vX.Y.Z`, `gh pr create --body-file
body.md`, `gh pr merge --auto --squash`), and after the merge `python -m scripts.release_pr tag-check --version X.Y.Z`
followed by `git tag -a vX.Y.Z <commit> -m "<message it printed>"` and `git push origin vX.Y.Z`.

### Self-hosted runner

Set the repository variable `RELEASE_RUNNER` to the runner's label. The runner needs git,
Python 3.11 or newer, the `gh` CLI and network access to the forge. On an internal forge (Forgejo or Gitea Actions) the YAML runs as is
with its `vars` and `secrets`; the three `gh` calls (list and open the PR, auto-merge) are the places to swap for that forge's CLI.

### Step 4: watch it go out

1. GitHub → *Actions* → workflow *main* for `v0.3.0`. First "release tag matches main and
   pyproject.toml" (fails if the tag is not on `main` or `pyproject.toml` says another
   version), then ZAP and mutation, then *build, push and sign the release* (the application
   image, then the proxy image).
2. When it is green, GitHub → *Releases* shows `v0.3.0` with `sbom.cdx.json` and
   `sbom-proxy.cdx.json`.
3. Within an hour the superuser sees the update banner in the portal and starts the update on
   `/admin/updates` (section *Updates from the admin portal* below).

### Step 5: check what runs

- In the portal: `/admin/updates` → *Running now* `0.3.0` and *Commit* (links to GitHub).
- On the host: `docker compose --env-file .env.update exec web python -m app.cli version`.
- Has a given fix landed? In a checkout: `git tag --contains <fix commit>` lists every release
  that holds it. If the running version is not in that list, the fix is not live.

### When the host says the signature is invalid

The updater verifies with the host's `cosign`. A newer cosign in CI can write a signature
format an older host cannot read (cosign 3 writes OCI bundles; cosign 2 then reports
`no signatures found` and the portal says *signature invalid; nothing changed*). The image is
fine. Bring the host's tools up to date first, then update again: on the host
`git fetch --tags && git checkout vX.Y.Z && ./scripts/install.sh` (it upgrades cosign and the
updater, and keeps the pinned release), then "Update now" in the portal. In general: when a
release changes the host side (installer, updater, compose file, cosign), the installer runs
before the portal update, not after it.

### When the tag was wrong

If the tag check failed, nothing was published. Remove the tag and set it on the right commit:

```sh
git push --delete origin v0.3.0 && git tag -d v0.3.0
```

Once a release has been published, never move or reuse its tag: installations may already run
it. Fix forward with the next number.

### Maintenance lines (ADR 0116 point 3)

A security fix normally ships as the next patch from `main`. When `main` already holds a
`feat` since the last minor `vX.Y.0`, a patch from `main` would carry that feature (and make
itself a minor). Then the fix ships from a **maintenance line** `release/X.Y`, cut from the newest release of the minor (`vX.Y.0`, or a later patch that
still came from `main`). A line takes fixes only: every candidate and release on it is a patch `X.Y.Z` with
`Z > 0`, and a `feat` or a migration on a line fails its candidate job (a patch carries no
migration, point 4).

| Step | How | What runs |
|---|---|---|
| Cut the line (once per minor, only when needed) | *Run workflow* on `main`, `step = cut-line`, `version = X.Y` (tick `dry_run` first) | `scripts/release_line.py cut` checks that a release of X.Y exists, the line does not, and `main` holds a `feat` since its newest release; the release app pushes `release/X.Y` and the label `backport:X.Y` is created |
| Fix | the usual PR to `main`, merged through the queue, with the label `backport:X.Y` set before the merge; a label set after the merge needs `gh workflow run backport.yml -f pull_request=N` (ADR 0120) | `backport.yml` starts from the merge's push to `main` (or the dispatch); its job `find` fails, and is re-run, when a listed PR is not merged yet or is not the one the push merged; it cherry-picks the merge commit onto `backport/X.Y/pr-N` and opens the PR against `release/X.Y` with auto-merge; a pull request into a line runs the full lane itself (a line has no merge queue) and must be up to date with the line; when the cherry-pick does not apply it comments on the PR, and a Claude Code session makes the backport by hand (`git cherry-pick -x`) |
| Candidate | the merge on the line | `main.yml` tags `vX.Y.Z-rc.N` from `scripts/release_plan.py --candidate --branch release/X.Y` and publishes it as on `main` (no mutation run: the fix ran it on `main`) |
| Release | *Run workflow* on `release/X.Y`, `step = release-pr`, then `step = tag` on `release/X.Y` | the release PR goes to the line (a patch); the tag sits on the line's merge commit; `main.yml` accepts a tag on `main` or a patch tag on its own line (`scripts/release_line.py tag-allowed`); a line's release is never GitHub's *Latest* release and never moves `:latest` |
| Changelog | the next release PR on `main` | `release_pr.py prepare` takes over the released sections of every `origin/release/X.Y` that `main` lacks, in version order |

Two rulesets cover `release/[0-9]*`, both in `.github/guardrails.json`, which the hourly
guardrail audit compares with GitHub. `release lines` has the rules of `main` (pull request,
the same required checks, no force push, no deletion) and, like `main`, no bypass. Only the
merge queue is missing: GitHub refuses one on a wildcard ref, so a line's pull request must be
up to date with the line (`strict`) and runs the full CI lane on the pull request (`ci.yml`). A
test fails when its rules drift from `main`'s otherwise. A pull request runs the `ci.yml` of its own merge
commit, so a line cut from a release before #605 (0.5.x and earlier) skips the full lane until
#605 itself is the line's first backport; cut such a line, then backport #605 first. With
`strict` and auto-merge, a second backport waits until someone updates its branch (an
administrator, so a decision PR keeps `po:approved`). `release line creation` only
restricts creating a line, and its bypass lets the release app (and administrators) do that.
The environment `release` allows `main` and `release/[0-9]*`, so a line's candidate, release
and tag jobs get the app's token. A release PR's branch `release/vX.Y.Z` matches neither. To
apply them from the baseline (administrator, after the PR that changed them merged):

```bash
for name in "release lines" "release line creation"; do
  jq --arg name "$name" '.rulesets[$name] | {name: $name, target, enforcement, conditions, bypass_actors,
    rules: (.rules | to_entries | map({type: .key} + (if (.value | length) > 0 then {parameters: .value} else {} end)))}' \
    .github/guardrails.json | gh api -X POST repos/3Corners-Labs/OpenPlanner/rulesets --input -
done
gh api -X POST repos/3Corners-Labs/OpenPlanner/environments/release/deployment-branch-policies -f name='release/[0-9]*' -f type=branch
```

A line's candidates are signed by `main.yml` on `refs/heads/release/X.Y`. A test or lab host's
updater trusts `main` and release tags only (`scripts/install.sh`), so it does not install a
line candidate offered on the `rc` channel; line candidates are tried on a host that pins one
by hand, and the line's release tag installs everywhere as usual.

A line lives as long as its minor is in the support window (`N-1` from 1.0.0, `SECURITY.md`),
or longer as a paid extended line. Deleting a line means an administrator switches the
ruleset `release lines` off for it, as on `main` (it has no bypass); its tags stay.


### Offline updates (ADR 0116 point 11)

For an installation without a route to GitHub or the registry. Every release `vX.Y.Z` carries
`openplanner-bundle-X.Y.Z.tar`: the application and proxy images (`docker save`), both SBOMs, the
Helm chart, the release notes, `index.json` (the release and the support lines the portal shows)
and `SHA256SUMS` with its Sigstore signature. The release job signs `SHA256SUMS` keyless with the
identity that signs the images, so the host checks the bundle with the same certificate identity as
a pull from the registry (ADR 0006), without a network: `cosign verify-blob` needs Sigstore's trusted
root on the host. The updater runs with `HOME=/var/lib/openplanner-updater`, so fill its cache while
online with `sudo HOME=/var/lib/openplanner-updater cosign initialize` (and as the operator for the
installer), or keep the file `trusted_root.json` and set `BUNDLE_TRUSTED_ROOT=/path/to/it` in
`/etc/openplanner/updater.env` (and in the installer's environment). Without a trusted root every
bundle fails as `signature_invalid`. **The bundle brings no trust of its own**; an altered file, an
extra file, a link or a path that leaves the directory, a missing signature or a signature of another
workflow all stop the run before anything is loaded.

First install: `./scripts/install.sh --mode production --bundle /path/openplanner-bundle-X.Y.Z.tar
--update-source /var/lib/openplanner-bundles`. The installer verifies, loads the images, pins them
by tag, writes `UPDATE_INDEX_URL=file:///srv/data/release-index.json` to `.env`, copies the index
into the data volume after the start, and leaves host packages alone (`--no-packages` is implied: install
Docker, Compose and cosign yourself).

Each later release: put `openplanner-bundle-X.Y.Z.tar` into the update source directory. Within a
minute the host updater reads only the signed head of the newest bundle (it is the first part of
the archive), verifies it and copies the index to the worker, so *Updates* in the portal offers the
release (`announced release X.Y.Z from its bundle` in `journalctl -u openplanner-updater`). The
update itself is requested in the portal as always; the updater then unpacks the whole bundle,
verifies it, loads the images and pins them by tag (`repository:X.Y.Z`); it never pulls. The
updater copies the bundle first, so a source directory that others can write cannot change it
between the check and the unpacking. Only a bundle newer than every announced release replaces the
release index (an old signed bundle cannot bring old support lines back), and a bundle that fails is
not read again until its size changes. A refusal
is reported as `signature_invalid` (not verified) or `image_not_found` (no bundle for that
version, or one that does not hold it).

A registry mirror needs no bundle: push the images there and point `UPDATE_IMAGE` at it.

**Not proven yet.** The verification has been tested against fake `cosign`, `docker` and `tar`
only. ADR 0116 requires that offline verification is proven on a disconnected VM, with a real
release bundle, before it is promised to a customer; until that is done and written down here, do
not promise it. The steps are in *Proof on a disconnected VM*, below.

#### Proof on a disconnected VM (ADR 0116 step 7a)

One person, one VM, about two hours. Nothing here is automated: the point is that the real
`cosign`, `docker` and GNU `tar` accept a real bundle without a network. Write every result in
the table at the end.

**What to bring**

- A real bundle `openplanner-bundle-X.Y.Z.tar` of a published `vX.Y.Z` (not a candidate: the
  bundle version is plain `X.Y.Z`). For the update scenario (D) also the bundle of the release
  before it, and a second, older one for the replay check (F) when one exists.
- A Linux VM with Docker, Compose, bash, GNU `tar` (not BSD) and `cosign` installed, and the
  repository checkout of `vX.Y.Z` (for `scripts/install.sh`). Copy everything by USB or `scp`.
- Sigstore's `trusted_root.json`, fetched while the VM could still reach the network (or on
  another machine), kept on the VM and named in `BUNDLE_TRUSTED_ROOT` (see above). Without it
  every bundle is refused as `signature_invalid`; that is scenario G, not a failure of the proof.

**A. The VM is disconnected.** Block the VM's route to the internet (unplug, or a firewall rule
that drops everything but your own SSH or console), then show it:

```sh
docker pull ghcr.io/<owner>/<repo>:X.Y.Z   # must fail: no route, no registry
curl -sS --max-time 10 https://github.com                # must fail
```

Keep the output. A proof on a VM that can still reach the registry proves nothing.

**B. Look at the signed head.** The first members of the archive are the signed head; list them
without any tool of ours:

```sh
mkdir -p /tmp/head && tar -xf openplanner-bundle-X.Y.Z.tar -C /tmp/head SHA256SUMS SHA256SUMS.sigstore.json
cat /tmp/head/SHA256SUMS | head -n 3
```

The real verification is part of step C: the installer runs `cosign verify-blob` with the release
workflow's identity and the trusted root, and refuses the bundle if it fails. Expected here: the
three files open, `SHA256SUMS` lists the images and the other members.

**C. First install.**

```sh
cd openplanner && sudo mkdir -p /var/lib/openplanner-bundles && sudo cp /path/openplanner-bundle-X.Y.Z.tar /var/lib/openplanner-bundles/
BUNDLE_TRUSTED_ROOT=/path/trusted_root.json ./scripts/install.sh --mode production \
  --bundle /var/lib/openplanner-bundles/openplanner-bundle-X.Y.Z.tar \
  --update-source /var/lib/openplanner-bundles
docker compose ps                        # web and worker healthy
docker compose exec web python -m app.cli version   # X.Y.Z
docker images | grep openplanner         # tags X.Y.Z, no digests pulled
```

Expected: the images are loaded and pinned by tag, `.env` holds `UPDATE_INDEX_URL=file:///srv/data/release-index.json`,
and `/admin/updates` shows *Running now* `X.Y.Z` and the release notes from the bundle.

**D. Update from the previous release.** Install the *previous* release's bundle as in C (so a
real N-1 runs), then put the newer bundle in the update source and wait about a minute:

```sh
sudo cp /path/openplanner-bundle-X.Y.Z.tar /var/lib/openplanner-bundles/
sudo journalctl -u openplanner-updater -n 20     # announced release X.Y.Z from its bundle
ls /var/lib/openplanner-updater/                 # announced-X.Y.Z
```

Then request the update in the portal (*Updates*). Expected: the request moves through backup,
loading from the bundle, pin by tag, health check; `Running now` becomes `X.Y.Z`; the journal
shows no pull. Rollback after a failed health check is ADR 0029's and is not repeated here.

**E. Altered bundle is refused.** Change one byte inside a member and keep the member order:

```sh
mkdir /tmp/alt && tar -xf openplanner-bundle-X.Y.Z.tar -C /tmp/alt
printf x >> /tmp/alt/index.json
tar -cf /tmp/openplanner-bundle-X.Y.Z.tar -C /tmp/alt $(tar -tf openplanner-bundle-X.Y.Z.tar)
```

Put it in the update source under the same name, as a release the host has not announced yet
(so after removing `announced-X.Y.Z` on a test host, or for a newer version number). Expected:
the journal says *the bundle for X.Y.Z could not be announced (not signed, or altered)*, the file
`rejected-X.Y.Z` appears in `/var/lib/openplanner-updater/`, and nothing is loaded. A request
for that version ends as `signature_invalid`.

**F. An older bundle does not announce.** With `X.Y.Z` already announced, copy the older bundle
into the update source. Expected: no `announced release` line for it, and the portal's release
list does not go back to the older support lines.

**G. No signature, no trust.** Remove `SHA256SUMS.sigstore.json` from a copy of the bundle (repack
as in E, without it), and, separately, point `BUNDLE_TRUSTED_ROOT` at a missing file. Expected:
both are refused as in E, and none of the images in the bundle is loaded (`docker images`
unchanged).

**Results** (fill in; a failed row is a defect to fix before the bundle is promised):

| Scenario | Release / bundle | Date, who, VM | Result |
|---|---|---|---|
| A disconnected | | | |
| C first install | | | |
| D update from N-1 | | | |
| E altered bundle | | | |
| F older bundle | | | |
| G no signature or root | | | |

When every row passes, replace *Not proven yet* above with the date and release, set row 7a of
ADR 0116 to `merged` with the PR that records the results, and update its Status line.

### Release candidates (ADR 0059)

Every merge to `main` is also a **release candidate** `vX.Y.Z-rc.N`: `X.Y.Z` is the number
`make release-plan` would give (or `pyproject.toml`'s, once the release PR is merged) and `N`
counts the candidates of that version. CI tags it, publishes the signed image `:X.Y.Z-rc.N`
and a GitHub *pre-release* with the SBOM, about three minutes after the merge (it waits for the
ZAP baseline only; the mutation test runs alongside and still fails the run). Nobody tags a
candidate by hand: the tag check refuses an `-rc.` tag.

A candidate's number follows `main`'s commit order. When the runs of two merges finish out of
order (the later merge's ZAP baseline came first), the older merge's run finds its commit
already inside a candidate and tags nothing: the Actions log says *no release candidate: a later
merge is already a candidate*. `git tag --list 'v*-rc.*' --contains <sha>` shows which one.
Without that check `v0.4.0-rc.179` (#480) was tagged after `v0.4.0-rc.176` (#481, its
descendant) on 2026-11-03, and docker01 went back past the fix.

**No candidate while the last release tag is not published.** A release tag `vX.Y.Z` is tagged
first and published later: `main.yml` builds, signs and attaches everything on the tag, and
the GitHub release exists only when that run is done (on 2026-11-15 the run of `v0.6.0` waited
about three hours for the mutation test, and was tagged a second time after a first failure).
Merges in between used to become `v0.7.0-rc.N` and `v0.6.1-rc.N` while `v0.6.0` was not out.
Now `release_plan --candidate` asks GitHub (`gh release view`, `GH_TOKEN` is the job's token)
and, as long as the last release tag has no published release, prints nothing: the log says
*no release candidate: ... the last release tag is not published yet*, and the next merge after
the release is the first candidate. Nothing is lost: a candidate is cumulative. If GitHub
cannot answer (an HTTP error), the step fails with the error rather than guess; re-run it. If
a release tag is abandoned for good (its run will not be finished), retag it or delete the tag
(release app, ADR 0107) before candidates can resume.

Installations on the `rc` channel are offered candidates and releases alike, and move to the
release when it comes. The superuser chooses the channel in the portal (`update_channel`, class
C, settings page or `/admin/updates`; not usable in production, ADR 0067), and with
`update_auto_apply` the worker requests the update itself, so a lab host such as docker01 runs
every merge within the hour, or within a minute after "Update now". Installations on `release`
(the default) never see a candidate. The host side needs nothing for a channel switch: the
installer mode (`test`, `lab`) already trusts images signed on `main`. The candidates of a
released version may be deleted afterwards:

```sh
git tag --list 'v0.4.0-rc.*' | xargs -n1 -I{} sh -c 'gh release delete {} --yes --cleanup-tag'
```

### Test host on the rc channel (ADR 0059 step 3)

docker01 (installer mode `lab`, `ENVIRONMENT=test`) follows channel `rc` with
`UPDATE_AUTO_APPLY=true` since 2026-10-30, first candidate `v0.4.0-rc.5`. Every merge to
`main` is running there within the hour (the worker's check interval), or within a minute after
"Update now" on `/admin/updates`. Nothing is backed up beyond what the updater does; the lab
data is disposable.

Which candidate runs:

- In the portal: `/admin/updates` → *Running now* `0.4.0-rc.5`, *Channel* `rc`, and the request
  list shows the auto requests as actor `system` (`update.auto_request`).
- On the host: `docker compose --env-file .env.update exec web python -m app.cli version`
  (version and commit), and `grep UPDATE_ ~/openplanner/.env` for the channel and auto-apply.
- Has a given merge landed? `git tag --contains <merge commit>` lists the candidate that
  carries it; compare with *Running now*.

The first hop onto the channel went through the installer, because a release image does not
know the channel yet and cannot offer a candidate itself:

```sh
cd ~/openplanner && git fetch --tags && git checkout v0.4.0-rc.5 \
  && ./scripts/install.sh --channel rc --version 0.4.0-rc.5
```

It writes `UPDATE_CHANNEL=rc` to `.env`, verifies and pins the candidate, starts it, and
rewrites `/etc/openplanner/updater.env` so the updater also accepts images signed on `main`
(needs sudo). Later candidates need nobody: the worker requests them itself.

Back to releases only (`stable`): on the host, with the tag of the release to run (a release
is older than the candidates built after it, so the updater will not go there by itself):

```sh
cd ~/openplanner && git fetch --tags && git checkout vX.Y.Z \
  && ./scripts/install.sh --channel release --version X.Y.Z
```

That rewrites `UPDATE_CHANNEL=release`, narrows the updater's identity to release tags again
and pins the release. Remove `UPDATE_AUTO_APPLY=true` from `.env` by hand if updates should
wait for a superuser's click again, then `docker compose --env-file .env.update up -d`.

### Security fixes

Release on the day the fix is merged (ADR 0052 §6): run the same steps; `make release-plan`
gives a PATCH when only fixes are waiting, otherwise a MINOR that also carries the features on
`main`. Keep the release notes free of exploit details until installations have updated.

### The vulnerability watch (ADR 0155)

Every day `vulnerability-watch.yml` scans the published images and keeps the issue
`Vulnerability watch <date>` with every finding from P0 to P2; it closes the issue when there
are none. A red run means a P0 (the issue says which) or a feed it could not read (the run's
log says which; run it again by hand once CISA or FIRST answers).

| Priority | Means | What to do |
|---|---|---|
| P0 | On CISA's list of exploited vulnerabilities | The same day: the fix as a patch release (above), and a word to the operators so they contain their installation until it is updated. Containment is the operator's own action, with the switch of the component: in the portal the call page (`EMBEDDED_CALL_ENABLED` off) or the WAF (`PROXY_WAF_MODE` to block); on the host the machine API (`AGENT_API_ENABLED=false`) or `MAINTENANCE_MODE=true`. The maintainers switch nothing in an installation |
| P1 | EPSS ≥ 0.10, critical, or severe without a fix | Within 7 days, as a patch. Without a fix: raise past it, replace or remove the dependency, and put it on `scripts/sbom_denylist.json` |
| P2 | High, with a fix | Within 30 days, with the next release; usually a Renovate PR is already open |
| P3 | Medium, low, unknown | Nothing beyond the Renovate updates |

Never add a scanner exclusion to make the issue close (ADR 0051).

CVE-2026-154739 and CVE-2026-154740 (SQLite's full-text search, which the application does not use)
stay in the issue on purpose: they wait for SQLite's fix (ADR 0157). Look every week whether Alpine
has it (the column *Fixed in*); then raise `sqlite-libs` in the `Dockerfile` and ship it as a P1. The
wait also ends when either becomes P0 or can be reached without running SQL, and on 2027-03-26,
when the product owner decides again. Any other P1 without a fix is answered as the table says.

Renovate follows the digest of the app image's base (`python:3.12-alpine3.25`), not the next Alpine
release. Raise the tag in the `Dockerfile` by hand within a month after the official Python image
offers the next one, and drop or raise the pinned packages below it: an Alpine release the
official image no longer builds gets no updates.

### The OpenSSF Scorecard

Every Wednesday `scorecard.yml` measures how this repository is set up and puts the findings in
the Security tab of GitHub (*Code scanning*, tool *Scorecard*). Nothing waits for it. For each new
finding: fix it, or dismiss it there with the reason. Never change something only to raise the
score. Expect these to stay:

- *Code-Review*: build work merges on green checks without a second person (ADR 0078).
- *CII-Best-Practices*: we did not apply for that badge.
- *Branch-Protection*: `main` asks for no approving review and no code owner, the choice of
  ADR 0078.

A red run means the measurement itself failed; run it again by hand and read its log. The score is
not published on scorecard.dev by this workflow, but the findings are in the run's log, which anyone
can read. OpenSSF also measures public repositories by
itself, so a score may appear there without us.

### The accessibility watch (ADR 0161)

Every Wednesday `accessibility-watch.yml` compares `docs/accessibility/criteria.toml` with what W3C
and ETSI publish and keeps the issue `Accessibility watch <date>` with what a person has to do. What
each line asks is in `docs/accessibility/README.md`. A red run means that a source could not be read:
open the address in the workflow file; when W3C or ETSI moved it, correct it there.

### The attack watch (ADR 0163)

Every Thursday `attack-watch.yml` compares `docs/attacks/register.toml` with what MITRE and OWASP
publish and keeps the issue `Attack watch <date>` with the lists to read again and the attacks to
try. What each line asks is in `docs/attacks/README.md`. A red run means that a source could not be
read. A weakness that is found goes to a private report, never into that issue.

## Build steps as issues and the ADR drift report (ADR 0078)

Every ADR from 0059 on ends with a *Build status* table. The workflow `adr drift`
(`.github/workflows/adr-drift.yml`) turns it into work on GitHub, after every merge to `main`
that touches an ADR and on Tuesday mornings:

- Every row that is `planned` or `follow-up` has one open issue `ADR NNNN step S: <what>`
  with the label `adr:NNNN`. The pull request that builds the step sets the row to `in PR #N`
  and closes the issue with `Closes #N`; a row that moved to `merged`, `built` or `live`
  closes it as well. The table is the source of truth: a closed issue for a row that is still
  open is reopened, so change the row, not the issue. Issues without an `adr:` label are
  never touched.
- One issue `ADR drift <date>` lists what no longer agrees: a row of `docs/adr-status.md`
  whose category contradicts the ADR's table, rows that say `in PR #N` for a pull request
  that is merged or closed, and `adr:` issues whose row is gone. It is updated in place and
  closed when there is nothing to report.

To see what a run would do without writing anything, or to run it by hand:

```sh
uv run python -m scripts.adr_issues --dry-run
uv run python -m scripts.adr_issues --report
```

The workflow has `issues: write` and nothing else it can change; the logic is in
`scripts/adr_issues.py` (tests in `tests/scripts/test_adr_issues.py`), so another forge
only needs to call it.

## Updates from the admin portal (ADR 0029)

With `UPDATE_REPOSITORY=<owner>/<repo>` the worker looks up the latest GitHub release once an
hour, and the superuser sees a banner on every admin page when it is newer than the running
version (`APP_VERSION`, baked into release images). "Update now" and "Restore previous
version" on `/admin/updates` only store a request; the **host updater** carries it out. Without
the updater, requests stay "requested" and the page says so after 10 minutes: install it with
`scripts/install.sh` (above), which also carries out the waiting request within a minute.
On Kubernetes the **cluster updater** takes the host updater's place (ADR 0114 point 12): a
CronJob of the chart with the same steps, reasons and portal reports, switched on with
`updater.enabled` (`docs/kubernetes.md`, *The cluster updater*). Where this section names the
journal, `updater.env` or `.env.update`, read there the run's log
(`kubectl -n <namespace> logs job/<newest <release>-updater-…>`), the chart's `updater.*` values
and the Deployment's `openplanner.nl/*` annotations.

### An update stops with `data_migration_pending`

A contract migration (a drop, a rename or a tightening) starts with `refuse_while_pending` of
`migrations/data_migration_guard.py` and refuses while the data step it depends on is not done
(ADR 0116 point 8). The updater reports the update as failed and returns to the previous
version, which is the safe outcome. Open `/admin/updates`: the card *Data migrations* shows the
step and its progress. A step that failed names its error type there and in the worker's log
(`data_migration.failed`, with the `step` and the error type only); fix the cause (a full disk, a locked database), and
the worker tries it again after `data_migration_retry_minutes`. When the card has gone, request
the update again. The refusal also names a step that has no row at all: the update jumped over
the minor that introduced it, so update through that minor first. Never mark a step done by hand: the row is the proof that every row was
handled.

### Installing the host updater

`scripts/install.sh` installs it on every run (`docs/install.md`): the script in
`/usr/local/sbin/openplanner-update`, the units in `/etc/systemd/system/`, a drop-in that lets
the service write only the checkout under `/home` (the unit has `ProtectHome=yes`), and
`/etc/openplanner/updater.env` with `COMPOSE_DIR=/home/<user>/openplanner`. It copies the
operator's ghcr.io login to `/var/lib/openplanner-updater/.docker/` so root can pull a private
image; after a new `docker login`, run the installer again. Check it with
`systemctl list-timers openplanner-updater.timer` and `sudo journalctl -u openplanner-updater`.

The updater replaces only the image pins in `.env.update` (`OPENPLANNER_IMAGE` and, where the
HTTPS proxy runs, `OPENPLANNER_PROXY_IMAGE`; ADR 0064 step 2) and keeps the profiles, the TLS
choice and the mode the installer wrote there. The proxy image comes from `UPDATE_PROXY_IMAGE`
in `updater.env` (default: the application image's name plus `-proxy`).

### What the updater does

| Request | Steps | When something fails |
|---|---|---|
| Update | pull `<image>:<version>` and, where the proxy runs, `<image>-proxy:<version>`, take their digests, `cosign verify` both (release tag of this repository), check the upgrade path (the new image's `MIN_UPGRADE_FROM` against the version that last ran, ADR 0116), note the current digests and Alembic revision in `/var/lib/openplanner-updater/previous.env`, switch maintenance on (ADR 0038), back up the database (`data/backups/request-<id>.db`), pin the new digests, `up -d` (`web`, `worker` and `proxy`), wait up to `HEALTH_TIMEOUT` for `/readyz`, a healthy worker and a healthy proxy | Before the switch: nothing changed (`image_not_found`, `signature_invalid`, `upgrade_path_required`, `backup_failed`). After the switch: stop, put the backup back, pin the previous digests, start (`rolled_back`; `failed` with `restore_failed` if that is unhealthy too) |
| Restore previous version (≤ 24 h after an update) | switch maintenance on, back up, stop, `alembic downgrade <previous revision>` with the newer image, pin the previous digests (application and proxy), start, wait for health. Data entered since the update is kept | Downgrade fails: the newer version starts again (`migration_failed`). Unhealthy: back to the newer version with the backup (`rolled_back`) |

### Line, window and upgrade path (ADR 0116)

- **Line** (`UPDATE_LINE`, Advanced settings, class C): `X.Y` offers only the patches of that
  minor; empty offers everything on the channel. A customer on an extended or the previous
  line sets it.
- **Window** (`UPDATE_WINDOW`, class C): up to seven ranges such as `sun 03:00-05:00` in
  `ADMIN_TIMEZONE`. With auto-apply on, the worker files a request only inside a range and the
  updater claims a request the worker filed only inside one; a superuser's request is claimed
  at once or from its *Apply after* moment. In production auto-apply works only with a window
  (the portal stores it, it has no effect without one; `UPDATE_AUTO_APPLY` in the environment
  without `UPDATE_WINDOW` stops the start). This is ring 2 of ADR 0116 point 12: a dedicated
  installation updates itself in its own window.
- **Upgrade path** (`MIN_UPGRADE_FROM`, baked into the image, default `1.0.0`): `web` runs
  `python -m app.cli upgrade-path-check` before `alembic upgrade`, and the updater asks the
  running version the same about the new image before it backs up. A database last run by a
  version older than the stop is refused (`upgrade_path_required`, naming the stop): update to
  the stop first, then on. Images before the stop know no stop, and an image from before the
  check has no such command, which `web` lets pass.
- **Support status**: the updates page shows the running line's status from `support.json` on
  `main` (the release PR keeps it current; every release carries a copy signed with
  `cosign sign-blob`).

Before each step the updater reports it (`python -m app.cli update-progress ID STEP`: pulling,
verifying, backing_up, migrating, starting, rolling_back; ADR 0048), and at the end the outcome
(`update-report`). The updates page shows the steps live; every step is audited as actor
`host-updater`. A step report that fails (a version from before ADR 0048, or `web` restarting)
does not stop the updater. The updater's own log is in the journal:
`journalctl -u openplanner-updater`.

After an update or a restore that succeeded, the updater removes every other release of the
application image (and, where the proxy runs, of the proxy image) from the host. It keeps the
running release and, after an update, the previous one that *Restore previous version* needs.
Each release is about 440 MB; on the `rc` channel with auto-apply a host otherwise fills up
within days. Images of other repositories, build cache and stopped containers are left alone.
An image it cannot remove (still used by a container) is logged as `could not remove ...` and
the update stays `succeeded`. After a rollback nothing is removed.

Every time the updater puts a backup back (a rollback after an unhealthy update or restore) it
runs `sessions end-all --reason restore` before the old version starts (ADR 0098 point 10),
because the restored database may hold sessions that were ended after the backup. If that
command fails (a version from before ADR 0098), the journal says `sessions could not be
ended` and the rollback goes on; run the command by hand afterwards.

A request that stays at "Waiting for the updater" is not picked up: check
`systemctl list-timers openplanner-updater.timer` and the journal.

### Update rings (ADR 0116 point 12)

Installations take a release one group at a time, so a problem shows on the first group before it
reaches the next. A ring is not a feature of the application: it is a convention of this
runbook and two settings per installation, `UPDATE_CHANNEL` and `UPDATE_WINDOW` (plus
`UPDATE_LINE` where an installation stays on a minor). Nothing orders the rings by itself: the
release is the same for all of them, and what differs is when an installation takes it.

| Ring | Which installations | Channel | When it takes a version |
|---|---|---|---|
| 0 | The lab host (docker01) | `rc` | Every merge to `main`, within the check interval; auto-apply on (*Test host on the rc channel*) |
| 1 | Our demo, and the test and evaluation installations that people outside the team use | `release` | The hour after the release is published: auto-apply on, `UPDATE_WINDOW` open from that hour |
| 2 | A dedicated installation of an organisation | `release` | Inside its own window (see *Line, window and upgrade path*) |
| 3 | Shared cells of a hosted model, the canary cell first | `release` | Inside the cell's window, after the canary cell has run the release for the agreed time |

How to put an installation in a ring (superuser, `settings.platform.manage`, on
`/admin/updates` or the settings page, topic *Updates*; the environment variable locks the value
if the operator wants it fixed):

1. Set the channel: `rc` for ring 0, `release` for every other ring. `rc` is not usable with
   `ENVIRONMENT=prod`, whatever is stored (ADR 0067).
2. Set `UPDATE_WINDOW` to the ranges where the installation may update itself, in
   `ADMIN_TIMEZONE`, for example `tue 09:00-11:00` for ring 1 after a release on a Tuesday
   morning. Leave it empty for ring 0, where any time is right.
3. Switch auto-apply on (rings 0 and 1, and a ring 2 or 3 that updates itself). In production
   auto-apply has no effect without a window.
4. Where an installation follows one minor only (an extended or the previous line, ADR 0116 point
   3), set `UPDATE_LINE` to `X.Y`.

Moving between rings means changing these settings. Nobody installs anything on the host, because
the installer mode (`test`, `lab` or `production`) only decides whom the updater trusts (ADR
0067 point 2).

**Evaluation installations are ring 1, not a channel of their own.** An installation that people
outside the team try out, such as a hosted environment for evaluators, wants something calmer than
every merge. It follows `release` with a window right after the release, so it is one step behind
ring 0 and never on a candidate. There is no `beta` value of `UPDATE_CHANNEL`, on purpose: SemVer
orders `X.Y.Z-beta.N` before `X.Y.Z-rc.N`, so a candidate promoted to a beta would count as older
than the one it came from, and the updater only goes forward (ADR 0059 point 5). A calmer train
than the rc channel would need its own ADR (a promotion step in the release workflow, a tag
that sorts after `rc`, the production rule and the signing identity).

What a ring does not give: there is no share of traffic inside one installation, because there is
one writer on one database file (ADR 0036), and nothing watches a ring and holds the next one
back. The person who releases looks at ring 0 and ring 1 (*Step 5: check what runs*) and, for a
hosted model, decides when the canary cell may take it. Ring 3 belongs to a hosted model with
shared cells, which is decided but not built (ADR 0116); the other rings run on what exists
today.

### The cluster updater (Kubernetes)

| Request | What differs from the host |
|---|---|
| Update | The tag is resolved to its digest in the registry (with the pull secret), `cosign verify` checks that digest against `updater.signer`, and the Deployment's `web` and `worker` are patched to it; readiness is `kubectl rollout status` within `updater.healthTimeoutSeconds`. The previous image, revision and version are annotations on the Deployment, not a state file. Rolling back scales the Deployment to 0 and runs `restore-db` and `sessions end-all --reason restore` in a Job (`<release>-update-<id>-restore`) of the previous image before it runs again. No images are removed: the nodes' kubelet collects unused images |
| Restore previous version | `alembic downgrade` runs in a Job (`<release>-update-<id>-downgrade`) of the newer image while the Deployment is at 0 |

A Job keeps its pod and log for a day: `kubectl -n <namespace> logs job/<name> --all-containers`.
When a run ends `failed` with `restore_failed`, the Deployment may be left at 0 replicas with
maintenance on; the outcome is then recorded by a Job (`<release>-update-<id>-report`), so the
portal shows it once the application runs again. Putting back `request-<id>` as below takes the
database to before that record: the request is then running again, and the portal ends it as
`updater_stalled` after `update_stalled_minutes`. Read the restore Job's log, put the backup back by hand as below with a Job of the same
shape (or `kubectl scale deploy/<release> --replicas=1` once the database is right), and switch
maintenance off (`kubectl exec deploy/<release> -c web -- python -m app.cli maintenance off`).

### When the portal shows `failed` with `restore_failed`

Neither version came up. Stop the timer (`systemctl stop openplanner-updater.timer`), look at
`docker compose --env-file .env.update logs web worker`, then put the backup back by hand with
the image from `previous.env`:

```sh
docker compose --env-file .env.update stop web worker
docker compose --env-file .env.update run --rm --no-deps web python -m app.cli restore-db request-<id>
docker compose --env-file .env.update run --rm --no-deps web python -m app.cli sessions end-all --reason restore
sed -i 's|^OPENPLANNER_IMAGE=.*|OPENPLANNER_IMAGE=<PREVIOUS_IMAGE>|; s|^OPENPLANNER_PROXY_IMAGE=.*|OPENPLANNER_PROXY_IMAGE=<PREVIOUS_PROXY_IMAGE>|' .env.update
docker compose --env-file .env.update up -d
```

(`previous.env` has both; an empty `PREVIOUS_PROXY_IMAGE` means the previous version ran a
locally built proxy: remove the `OPENPLANNER_PROXY_IMAGE` line then.)

Backups hold personal data: they stay in the data volume (mode 600) and every updater run
deletes those older than 24 hours (`backup-db --prune`), and so does the worker once an hour (*Backup and restore*). Never copy them off the host.

### The browser shows old styling after an update (versioned static files)

Every stylesheet, script and image under `/static` is linked with the hash of its content
(`/static/admin.css?v=3f9a1c07b2de`), and the response for exactly that URL is cached for a
year (`immutable`). A new release changes the hash of every file it changes, so the next page
load asks for the new URL. Nothing needs clearing on the host or in the browser.

If a page still looks old, its HTML came from a cache: check that the address in the browser is
the portal's own (not an old tab) and that a proxy in front does not cache pages. Pages are sent
with `Cache-Control: no-store`. To see what the host serves:

```bash
curl -sI "https://<host>/static/admin.css?v=0" | grep -i -e cache-control -e etag
```

An unknown or old `v` always answers with the current file and `Cache-Control: no-cache`.

## Rollback

Prefer "Restore previous version" in the portal (above) within 24 hours of an update. By hand:
`./scripts/install.sh --version <previous>` pins both images (application and proxy) at that
version, verified. If the release contained a migration, first run
`docker compose run --rm web alembic downgrade <previous-revision>` with the *new* image, then
deploy the old images. Every migration is reversible (enforced in CI). The downgrade past
migration `0121` (ADR 0123 step 7b) drops `call_messages`: the text of the appointments' chats is
personal data and is deleted, not kept; the contact center's own transcript stays.

**Contact-center jobs written by 0.7 (ADR 0032 CC-1b).** From 0.7 the dispatch job is stored as
`dispatch_contact_center_task`. A 0.6 image reads that value but its queue only claims
`dispatch_wxcc_task`, so a pending dispatch job written by 0.7 waits, and a cancelled booking's job
is not deleted, until 0.7 runs again (the pinned start keeps it harmless then). After going back to
0.6, a booking that starts soon needs its work item planned again from the booking page (ADR 0068, `bookings.manage`)
or the update repeated; the table is not changed by a rollback.

**Services created while an older image ran (ADR 0121 step 2e).** A service (group) that an
image from before the flows was used to create has no legacy capacity pool and no default flows.
After going forward again, the worker repairs this by itself once, when it starts; the host can
see it or repeat it with `docker compose run --rm web python -m app.cli ensure-flows`. The command
only adds what is missing, never changes or deletes a pool or flow, is safe to run again and
prints counts only (`ensure-flows: N groups received pool or flow rows, M failed`). It takes the
write lock only for a group that lacks something. On an error it prints one line
`ensure-flows: failed (<ErrorType>)` to stderr; the exit code is 1 on an error and when `M` is
above zero, and the log lines `flows.repair_failed` and `flows.repair_incomplete` say the same
for the worker's own run.

**Services that use the call page (ADR 0123 step 6a).** Look here before going back to an image
from before step 6a. That image cannot read a group whose client is `embedded` (it builds
`JoinClient(row.join_client)`, which fails on the value), so such a group breaks every page and job
that loads it. Before going back, set every such group to `browser`: on the group's settings form
(Group → Settings → Video, *How the participant gets into the call*), or with a configuration
package that sets `join_client` of those groups (export one first and look for `"join_client":
"embedded"` to find them). Switching `embedded_call_enabled` off is not enough: the stored value
stays. Migration 0120's downgrade does this by itself (it sets every `embedded` group to `browser`),
but only when the schema is downgraded with `alembic downgrade 0119`; starting the previous image
on the current schema does not. The service's own option is lost by that downgrade; the
organisation's value is never touched.

**Call page, step 6b (ADR 0123).** A service that uses the call page has its meetings made
without the video platform's chat, also its trial call; a meeting made before this step keeps its
chat. If the platform refuses the options that turn the chat off (a `400`), the booking's meeting
is created once more with the chat on and the timeline carries the warning *Integration failed*
with the code `chat_options_refused` (check the site's chat settings; no participant is left
without a link). The group check ("Koppeling controleren") shows a captions finding for such a
service: it reports the site's *closed-captions option* (captions entered by a captioner), not
whether live captions work in the call page (that is tried in a real call, step 8). *Off* or
*unknown* means the site does not keep the option for the meeting (switch it on in the site's
settings at the video platform); it never blocks the call. The captions probe is one more
(deleted) meeting at the platform per group check of a call-page group, and none when the base
probe was refused. A group is checked by the worker every `integration_check_interval_hours`
(24 by default, at least 1), once after its host address changes, and by hand by whoever holds
`group.edit` for it, limited per address (`check_limit`); so the cost is at most one extra
meeting per check, bounded by those limits. The conversation task is
made only for a service that uses the page: a service that holds *Conversation* but not the page
makes work items again (the form says so); to stop conversations everywhere switch
`embedded_call_enabled` off. The organisation's privacy statement address is set on the
organisation's Settings tab (`privacy_statement_url`); empty means no link.

**Services, flows and requests (ADR 0121, ADR 0122; proof in `docs/service-flows-compatibility.md`).**
Migrations 0109 to 0115 (minor 0.6) only add: tables, nullable or defaulted columns on
`bookings` and `slots`, and a backfill of one legacy pool and the default flows per service.
Up to 0.6.0 the rollback gate `ROLLBACK_SAFE` was shut, so nothing in production wrote a pool
slot, a request-level record, a contact-center attempt or an immediate request. Since #826 it
is open (checklist G10): such records are written once an administrator activates a non-legacy
flow on the own queue of a service with an own queue; an update activates nothing, and
contact-center flows stay refused. Before activating an on-demand flow, set its pool's waiting
limit (*Skills and capacity*, the pool's staffing page): a new pool has none. Going back to 0.6.0 on a database holding them is proven by
the upgrade matrix (`scripts/upgrade-matrix.sh rollback-release`: 0.6.0 books and claims next to
them, checklist G07 and G43). So:

1. *Going forward* is `alembic upgrade head` as for any release; every booking, slot, job and
   setting keeps its values, every old booking reads as its service's default flow.
2. *Going back* is the normal rollback: start the previous image on the current schema, no
   downgrade (ADR 0116 point 5). The previous image reads and writes as before; services it
   creates get their pool and flows when the new image starts again (above).
3. *Downgrading past the train* (`alembic downgrade 0108`) is the fallback only. Export the
   configuration package first (*Configuration package* below): the downgrade drops the skill
   catalogue, the pools and their staffing, the flows, the skills' contact-center codes and a
   pool's waiting limit, and an upgrade gives each service its legacy pool and flows back, not
   what an administrator configured. It refuses, naming the reason, while a pool slot (0111), a
   request-level record holding personal data (0113), a contact-center attempt (0114) or an
   immediate request (0115) exists. The whole downgrade is one transaction: after a refusal
   the database is still at head with every row, and the new image starts as before. Check the
   revision with `docker compose run --rm web alembic current`; either stay on the new image or
   wait until the retention rules have deleted what the refusal named.

## Backup and restore

OpenPlanner has two kinds of copies of the database, with different purposes (ADR 0102,
`docs/HANDOVER.md` §7). Do not mix them up.

**Rollback copy of an update (built).** The updater copies the database to `data/backups` before
each update (mode 600, directory mode 700). It is not encrypted by the application, so the data
volume **must be encrypted** (a requirement on the host; the go-live checklist asks the host to
confirm it). It lives 24 hours (`BACKUP_LIFETIME`, fixed: the restore window of an update) and
is deleted by the updater (`backup-db --prune`) and, as a second safety net, by the worker's
housekeeping once an hour, so an installation without the updater or its timer keeps no copy.
*System status* (Advanced settings) shows how many copies there are and how old the oldest is,
with a warning when it is more than two hours past 24 hours. If that warning stays: check
`docker compose ps worker` and the log lines `backups.prune_failed` (volume read-only), then
delete the file by hand and report it. Never copy these files off the host.

**Disaster recovery (not built; the hosting party, open point O7).** It is not a setting of
this application. The host's agreement must meet these requirements, and the controller can ask
for proof of each:

| Requirement | What it means |
|---|---|
| Encrypted | copies are encrypted at rest and in transit |
| Term | a fixed maximum age in the agreement, consistent with the DPIA (reference: the PII term plus 7 days) |
| Access | named roles only, with a log of who read or restored a copy |
| Destruction | copies are destroyed at the end of the term, with a record of it |
| Restore test | one per year, documented with its date and outcome |

A restored copy is older than the live data, so it can hold personal data that was already
deleted on the live system. The procedure below therefore always runs the sweep.

### Restoring a copy by hand (ADR 0102 point 9, ADR 0098 point 10)

The updater does the session step itself for its rollbacks (*Updates*). For a restore by hand
(a copy from the host's backup, moving the volume) the order is fixed:

1. `maintenance on`: set `MAINTENANCE_MODE=true` for `web` and restart it when the database is
   unavailable (*Maintenance mode*), otherwise `python -m app.cli maintenance on --reason incident`.
2. Stop `web` and `worker`, restore the copy (`python -m app.cli restore-db NAME`), start them.
3. `python -m app.cli purge-overdue`: a copy is older than the live data and can hold personal
   data that was already deleted (*Retention*). Check that the retention overview shows 0
   bookings holding data past their moment.
4. `python -m app.cli sessions end-all --reason restore`: the copy can bring back sessions
   that were ended after it was made (logout, replaced, idle). Everyone logs in again.
5. `maintenance off`.

Skipping step 4 leaves a window of at most `ADMIN_SESSION_HOURS` in which a session that had
been ended, for example after someone was switched off, works again.

The `portal-certs` volume (ADR 0070: the private key of an own certificate, its signing
request and the served pair) is **not** part of the database backup, on purpose: the database
holds certificates but no private keys. After a restore on another host, make a new request in
the portal and place its chain, or import the pair again (*Own certificate from the portal*);
until then the proxy serves Let's Encrypt. The same holds for `proxy-data` (the ACME key and
account): keep it with the host, or let Caddy obtain a certificate again.


### Backups per model (ADR 0116 point 13)

The updater's copy (24 hours, in the data volume) is the safety net of one switch, nothing more.
Who keeps the backups of the installation depends on who runs it; the regime is in the contract.

| Model | Who | What |
|---|---|---|
| Private (the customer's datacenter) | The customer | A timer on the host: `docker compose exec -T web python -m app.cli backup-db nightly`, then copy `/srv/data/backups/nightly.db` out of the data volume into the customer's own encrypted store within the 24 hours before the application deletes it (`docker compose cp web:/srv/data/backups/nightly.db DIR`). Retention and restore test as below |
| Dedicated or shared, hosted by us | We | A nightly encrypted copy off the host, or a snapshot of the data volume; written into the hosting contract |

Both: the retention of a copy is **no longer than the longest hold of personal data plus 24 hours**.
The longest hold is a booking suspended by an emergency closure, at most `closure_max_retention_days`
of the organisation (ADR 0102, `app/domain/retention.py`; at most 180 days) after the closure, so
state the number in the contract. A restore from an older copy brings back personal data that was
deleted since: after every restore run the order of *Restoring a copy by hand* (`purge-overdue`
before the application is open again). Test a restore **every quarter** on a copy of the
installation, with its date and outcome written down; the yearly test of the table above is the
minimum for a private installation that has no contract. `portal-certs` and `proxy-data` are not in
the copy, on purpose (see above).

### Move an installation (ADR 0116 point 14)

Between models (private, dedicated, shared), or to another host, the database file is the portable
format of the full data; no second one exists. Configuration alone travels as the document of
ADR 0099 (*Configuration document*).

1. On the old installation: `maintenance on`, then `python -m app.cli backup-db move`. Copy
   `/srv/data/backups/move.db` to the new host (it is deleted after 24 hours: copy it at once, over a
   channel that is encrypted; it holds all personal data).
2. Take the **bootstrap keys** of the old installation (`SETTINGS_ENCRYPTION_KEY`,
   `MANAGEMENT_TOKEN_KEY`, `SESSION_SECRET`: *First install: the bootstrap keys*): without the same
   settings key the stored integration secrets cannot be read, without the same management key
   the links in participants' emails stop working. Take the class B environment (`.env`,
   `proxy.env`, the public address) too, adjusted for the new host.
3. On the new host: install the **same release** as the old one (`scripts/install.sh --version X.Y.Z`,
   or `--bundle` offline), with those keys and that environment, stop `web` and `worker`, restore the
   file (`python -m app.cli restore-db move`), then start them. Starting `web` runs
   `alembic upgrade head` (docker-compose.yml), so the target may be a newer release of the same
   line; a version that is more than the upgrade path allows is refused (`MIN_UPGRADE_FROM`, *Line,
   window and upgrade path*).
4. Run the order of *Restoring a copy by hand* from step 3: `purge-overdue`, `sessions end-all
   --reason restore`, then check the retention overview and `/readyz`, and only then switch the
   address (DNS) and take the old installation out of service. Keep the file `move.db` no longer than
   needed and delete it on both hosts.
5. The certificate pair, `portal-certs` and `proxy-data` stay with the old host: ask for a new one
   on the new host (*Own certificate from the portal*).

The move is offered as a service. What does not move is the old installation's audit log shipped to
the log platform (it is already outside the installation, ADR 0034).

## Configuration document (ADR 0099)

The readable successor of the package below: a JSON file (`docs/configuration-document.md`) that
works across versions and on an installation in use. The superuser exports, plans and applies
one on *Advanced settings › Configuration package*, an organisation admin the organisation's own
on *Overview › Configuration*; every step needs a recent login, and the plan page shows what
changes before **Apply plan** writes it. An uploaded document is kept in the memory of the web
process for `CONFIGURATION_REVIEW_MINUTES` (30 by default) between its plan and its apply; a
restart of the web container loses it and the plan is shown again from a new upload. On the
host:

```bash
python -m app.cli config export --format json --passphrase-file pass.txt config.json
python -m app.cli config plan config.json --passphrase-file pass.txt
python -m app.cli config apply config.json --passphrase-file pass.txt --plan-hash HASH
```

Read the plan first: it lists every change by action, kind and natural key, and every refusal.
A refusal (`configuration_object_in_use`, `configuration_capacity_below_booked`,
`configuration_out_of_scope`, `not_permitted`) means nothing is applied. After an apply the web
and worker processes reload the settings within ten seconds. The audit log holds one event per
changed object (`configuration.apply`, with the plan hash prefix). A passphrase file is read
from disk, never from the command line.

**Secrets in clear text (ADR 0099 point 8a).** A document may carry a secret as
`{"plain": "..."}`; reading one needs no setting. *Writing* them, so a file that is easy to edit
and to wrap in your own encryption (an AES zip, `age`, `sops`), is off until the host allows it:
set `CONFIGURATION_PLAINTEXT_EXPORT_ALLOWED=true` in `.env` (class B, never a portal setting) and
restart `web` and `worker` (`docker compose up -d`). Then the superuser sees *Without
encryption* under the export form, and `config export --plain-secrets config.json` and
`X-Plain-Secrets: true` work. Every such export, and every attempt while the switch is off, is an
audit event (`configuration.export,secrets,plain`, with the outcome and never a value). Treat the
file as the secrets themselves: do not leave it in Downloads, a mailbox or git, and switch the
setting off again when you are done.

## The SQLite configuration package is gone (ADR 0089, ADR 0099 step 5)

The SQLite package of ADR 0089 is neither written (since ADR 0099 step 4) nor read (since step 5):
the portal's import form, `PUT /api/agent/v1/configuration/package`, the host commands
`config show`, `config env` and `config import`, and the installer's package route are removed. The
configuration travels as a JSON document (*Configuration document* above). A package that still
exists is converted once, on an installation of release 0.6:

```sh
cd ~/openplanner
printf '%s\n' 'the passphrase of the package' > secrets/package.passphrase
chmod 600 secrets/package.passphrase
docker compose --env-file .env.update cp ./config.sqlite web:/srv/data/config.sqlite
docker compose --env-file .env.update exec web python -m app.cli config import /srv/data/config.sqlite --passphrase-file /dev/stdin < secrets/package.passphrase
docker compose --env-file .env.update exec web python -m app.cli config export /srv/data/config.json --passphrase-file /dev/stdin < secrets/package.passphrase
```

Then copy `config.json` out of the container and delete the package, the document's copy in the
container and the passphrase file: together they are every secret of the platform. The package's
login (`OIDC_*`) is not part of a document: the installer asks for the identity provider, or uses
the bundled one. A host whose earlier installer wrote `secrets/config.env` keeps it: Compose and
the installer still read it, and a value in `.env` wins.

A new host installs from a document in one go: `./scripts/install.sh --mode production
--configuration DOCUMENT.json` (add `--passphrase-file PATH` when it holds sealed secrets;
`docs/install.md`, *Installing from a configuration document*). The installer plans it in the
web container, prints the plan and its hash, and applies it with `--plan-hash` once web is
healthy; a plan with a refusal stops it with nothing applied. Given a SQLite package it stops at
once, before anything is written.

## Guardrail drift (ADR 0109)

Every hour `.github/workflows/guardrail-audit.yml` compares GitHub's settings with
`.github/guardrails.json`: the rulesets, the merge and security settings, the workflow token's
defaults, whose pull requests from a fork wait for approval before their workflows run, private
vulnerability reporting, the environments, who has more than read access, the organisation's
two-factor requirement and the installed apps, and every ruleset bypass of the last day other than the
release app's tags. A difference opens the issue **Guardrail drift <date>** (label
`guardrail-drift`; GitHub mails it); it is updated in place and closes itself once nothing
differs.

When the issue opens:

1. Read what differs. A bypass names the account and the ref; a setting names its path, for
   example `rulesets/main/enforcement`.
2. Not intended: put the setting back in GitHub, or for a bypass find out who did it and why
   (the organisation's audit log under *Settings → Audit log*). The next hourly run closes the
   issue.
3. Intended: take a snapshot and change the baseline in a decision PR:

   ```bash
   scripts/guardrail-fetch.sh /tmp/live 3Corners-Labs/OpenPlanner
   python3 -m scripts.guardrail_audit --live /tmp/live --snapshot
   ```

   Copy the changed section into `.github/guardrails.json`; it lives under `.github/`, so the
   PR waits for `po:approved` (ADR 0078). Your own `gh` login reads everything the audit app
   reads.

**Code of others (ADR 0150).** Three settings keep outside code behind a person, and the
baseline expects them: `fork_pull_requests/approval_policy` is `all_external_contributors`,
`actions/sha_pinning_required` is `true` and `vulnerability_reporting/enabled` is `true`. To put
one back after drift, with an administrator's login:

```bash
gh api -X PUT repos/3Corners-Labs/OpenPlanner/actions/permissions/fork-pr-contributor-approval \
  -f approval_policy=all_external_contributors
gh api -X PUT repos/3Corners-Labs/OpenPlanner/actions/permissions \
  -F enabled=true -f allowed_actions=all -F sha_pinning_required=true
gh api -X PUT repos/3Corners-Labs/OpenPlanner/private-vulnerability-reporting
```

With pinning required, GitHub refuses a run that uses an action by tag, also a reference inside
an action we call. When an update of an action fails that way at the start of its run, keep the
old version until the action pins its own references, or replace the action; never switch the
setting off for it. A pull request from a fork waits twice: its workflows for *Approve and run*
(any maintainer, after reading what the workflows would run), and its merge for an
administrator who first approves its head commit in a review and then sets `po:approved`
(*decision gate*). Approve the commit that was read by naming it, because GitHub otherwise
takes the newest commit at the moment of approving:

```bash
gh api repos/3Corners-Labs/OpenPlanner/pulls/<number>/reviews -f event=APPROVE -f commit_id=<the commit that was read>
```

The order matters: the label's event starts the run that reads both, a review starts none.
When the label was set first, set it again or run the check again. Every push from the fork
asks for both anew, also when the pull request was closed and reopened in between, and so
does a change of its base branch. A gate that says *the head or the reviews cannot be read* failed on GitHub's API
three times: run it again.

**Actions event policies (ADR 0120).** The baseline's section `actions_policies` holds the one
policy the repository needs, `decision gate`. GitHub shows Actions policies only to a token with
*Administration: write*, so the audit app cannot read them and the hourly report lists
`actions_policies` under *Not checked, by design*. Compare them with your own administrator's
login after any change under *Settings → Actions → Policies*, and before every release
(`docs/release-checklist.md`). `--full` says your login reads every section, so nothing counts
as unseen and a section it cannot read is reported:

```bash
scripts/guardrail-fetch.sh "$TMPDIR/live" 3Corners-Labs/OpenPlanner
python3 -m scripts.guardrail_audit --live "$TMPDIR/live" --full
```

`actions_policies` may not appear in that report at all. What the hourly run does see is the
effect of a missing or narrowed policy: every run of the decision gate since the day before,
among its latest 100, that GitHub did not start is listed under *Runs of the decision gate that
GitHub did not start* (the next section says what to do). It reads them with the workflow's own
token (`actions: read`), because the app has no Actions permission.

**The audit app, once.** The same way as the release app (above), with the name
`3corners-openplanner-audit`, *Repository permissions → Administration: Read-only* and
*Organization permissions → Administration: Read-only*, nothing else, installed on this
repository only. Its client ID goes into the variable `AUDIT_APP_CLIENT_ID` and a key from
*Credentials → Key pairs* into the secret `AUDIT_APP_PRIVATE_KEY`, both in the environment
`audit`. Without them every section reads as unreadable and the issue says so.

## The decision gate did not start (ADR 0120)

GitHub blocks `pull_request_target` in public repositories unless an Actions event policy
allows it: enforced from 2 December 2026, before that only during brownouts (the last one on
16 November 2026, 16:00–18:00 UTC). The repository's policy `decision gate` allows it for
`.github/workflows/decision-gate.yml` alone, together with `merge_group`; no other workflow
uses the event (a test keeps it so).

**How it shows.** The required check *decision gate* never reports, on the pull request or in
the merge queue. Its run ended in `startup_failure` and has no job, and `gh run view` only says
it "likely failed because of a workflow file issue". The reason is the annotation on the run
page, which anyone can read without signing in
(`https://github.com/3Corners-Labs/OpenPlanner/actions/runs/<id>`, or
`curl -s -A Mozilla/5.0` on that address and look for *Annotations*). The hourly guardrail
audit lists such runs too.

```bash
gh run list --repo 3Corners-Labs/OpenPlanner --workflow decision-gate.yml --limit 20 \
  --json databaseId,event,conclusion,createdAt,headBranch
```

| The annotation says | Cause | What to do |
|---|---|---|
| a scheduled brownout of the default `pull_request_target` protection | the policy `decision gate` does not exist yet | wait until the window ends, start the gate again (below); an administrator creates the policy (below) |
| `pull_request_target` is blocked by default or by an Actions event policy, outside a brownout | the policy is missing, switched off, narrowed or limited to some actors | an administrator restores it from the baseline (below), then start the gate again |
| an error in the workflow file, on a `merge_group` run | the pull request in the queue breaks `decision-gate.yml` | fix that pull request |

**Starting the gate again.** GitHub does not re-run a run that never started: `gh run rerun
<id>` and *Re-run failed jobs* answer "This workflow run cannot be retried" (HTTP 403; tried on
2026-11-09 after the brownout). A new event on the pull request starts a new run:

- Edit its description (an `edited` event; it changes neither the code nor the approval):

  ```bash
  N=123   # the pull request
  gh pr view "$N" --repo 3Corners-Labs/OpenPlanner --json body --jq .body > "$TMPDIR/body.md"
  printf '\n\nThe decision gate ran again after GitHub refused its run of %s (ADR 0120).\n' \
    "$(date -u +%F)" >> "$TMPDIR/body.md"
  gh pr edit "$N" --repo 3Corners-Labs/OpenPlanner --body-file "$TMPDIR/body.md"
  ```

- Or push the next commit. A push by an administrator keeps `po:approved`; anyone else's push
  takes it off (ADR 0104).
- In the merge queue: the queue drops the pull request once the check has not reported for 60
  minutes. When the cause is gone, queue it again with `gh pr merge "$N" --auto --squash`.

**Creating or restoring the policy (administrator).** From the baseline, in a checkout of
`main`, with your own `gh` login:

```bash
jq '.actions_policies["decision gate"] | {name: "decision gate", enforcement, conditions,
    rules: (.rules | to_entries | map({type: .key, parameters: .value}))}' .github/guardrails.json \
  | gh api -X POST repos/3Corners-Labs/OpenPlanner/actions/policies --input -
gh api repos/3Corners-Labs/OpenPlanner/actions/policies \
  --jq '.policies[] | {id, name, source_type, enforcement, conditions, rules}'
```

A policy of that name that differs: change it with `gh api -X PUT
repos/3Corners-Labs/OpenPlanner/actions/policies/<id> --input -` and the same body, or delete it
(`-X DELETE …/<id>`) and create it again. In the browser it is *Settings → Actions → Policies*:
name `decision gate`, enforcement *Active*, target only `.github/workflows/decision-gate.yml`,
rule *Restrict events* with exactly `pull_request_target` and `merge_group`, no other rule. The
policy is active at once: the next gate run on a pull request and the next one in the queue must
both start, and the local audit with `--full` (*Guardrail drift*, above) must not mention
`actions_policies`.

## Rotating secrets

Which key protects what, who can read it and how it is destroyed is in
[`docs/cryptography.md`](cryptography.md). Bootstrap secrets come from environment variables,
`X_FILE` or `secrets/secrets.env` (`app.cli init`); none are baked into the image. To rotate one, replace the value in that file
or the secret store and restart `web` and `worker`; `init` never overwrites the file, so edit
it or move it away first.

**Rotating `SETTINGS_ENCRYPTION_KEY`** loses nothing (ADR 0094). The key before the rotation
stays readable as `SETTINGS_ENCRYPTION_KEY_PREVIOUS` until every stored secret is sealed
again. Each sealed value carries the id of the key that sealed it. In this order:

1. Make a backup of the database and keep the old key where you can find it.
2. Put the old value in `SETTINGS_ENCRYPTION_KEY_PREVIOUS` (or `…_PREVIOUS_FILE`) and a new
   random value of at least 32 bytes in `SETTINGS_ENCRYPTION_KEY`.
3. Restart `web` and `worker`. Channel secrets, Webex tokens, identity provider secrets and
   log destination secrets keep working; new values are sealed under the new key.
4. `docker compose exec web python -m app.cli rekey`. It seals every stored secret again under
   the current key, one transaction, and writes one audit event with counts only. It prints
   no key or secret. Running it again changes nothing. If it reports that a secret opens
   under no configured key, nothing was changed: the previous key is missing or wrong.
5. Remove `SETTINGS_ENCRYPTION_KEY_PREVIOUS` and restart `web` and `worker`. Do not do this
   before step 4 has reported success: a secret still under the old key becomes unreadable.
   System status (Advanced settings) shows under *Key rotation* how many encrypted secrets are
   still under the previous key, and says when the count is 0 and the key may go.

A configuration package (ADR 0089) can be exported and imported during a rotation: the
installation opens its secrets under either key.

**Bootstrap secrets from a secret manager (ADR 0133).** The procedure above is the same. Two
points differ: the new and the old value go into the manager (and the previous one into the
chart's `secretKeys`, a `helm upgrade`), and the restart in step 3 follows a forced sync of the
Secret and takes both deployments together (`docs/kubernetes.md`, *Secrets from a secret
manager*). The manager must never rotate `SETTINGS_ENCRYPTION_KEY` by itself on a schedule: the
stored secrets stay sealed under the old value until `rekey` has run.

**Rotating `OPERATIONS_CLIENT_SECRET` (ADR 0159)** works at once: put the new value in the
environment and in the operator's vault and restart `web`. The old secret and its tokens then
stop, unless the log of `web` shows `api.operations_client_failed`: the database did not take the
change and the old secret still works, so restart again. Do it before `client_secret_expires_at` of `GET /installation`, and at once when it leaked;
until the restart the superuser can switch the client off under *API clients*. Afterwards look in
the audit log at what `opc_installation-operations` did, above all new organisations and
invitations.

**Rotating a webhook secret (ADR 0124 point 8)** keeps the old secret verifying for
`webhook_secret_overlap_minutes` (class C, default 60, 0 to 1440, *Advanced settings*), so no event
is refused while the platform takes up the new one.

*An organisation's secret*: on the organisation's *Koppelingen* page press *Make a new webhook secret*.
The server makes the secret and tells the platform (the card says what came of it). The card then
says until when the previous secret still works. A rotation inside that time stops the previous
secret at once, together with the one before it. In *Deliveries seen* the count *Verified with the
previous secret* goes to zero once the platform has taken the new one up. **If the old secret
leaked**, an organisation's administrator rotates twice in a row: the first rotation keeps the old
secret valid until the time shown, the second ends it at once. The superuser can instead set the
overlap to 0 first (*Advanced settings*) and rotate once. Either way events already on their way may be
refused. **If the card says registering did not succeed** (a gap, no subscription, or the platform not
told), nothing retries it by itself: check the Service App's rights and press *Save* on the card to
register again; the card says until when the old secret is still accepted. Removal of the
sealed previous secret is housekeeping (an hourly sweep, and any write of the record after 24 hours);
what counts is the clock at each delivery.

*The installation's own secrets* (`WEBEX_WEBHOOK_SECRET`, `WXCC_WEBHOOK_SECRET`) come from the
environment, which the application cannot write:

1. Make the new value (at least 32 random characters; WxCC wants 32 to 256).
2. Set the **new** value as `WEBEX_WEBHOOK_SECRET` (or `WXCC_WEBHOOK_SECRET`) and the **old** value
   as `WEBEX_WEBHOOK_SECRET_PREVIOUS` (or `WXCC_WEBHOOK_SECRET_PREVIOUS`). Like `WEBEX_WEBHOOK_SECRET`
   and `WXCC_WEBHOOK_SECRET` they are class C and take no `_FILE`; set them in the environment.
3. Restart `web` and `worker`. The previous value verifies for the overlap counted from the moment
   the application first saw the new secret (it is kept in the database as a fingerprint, so a later
   restart does not start it again).
4. Tell the platform the new secret straight away, inside the overlap:
   `docker compose exec web python -m app.cli register-webhooks --update-secret`. The video
   platform's webhooks are updated in place; the WxCC subscription is made again before the old one is
   removed (a report line says when the old one had to be removed first, with a gap, or when
   there is no subscription now: run it again). The report never holds a secret.
5. After the overlap, **remove the `_PREVIOUS` variable** and restart. System status (*Address and
   proxy*) shows a finding for a previous value that is still set after its overlap, and for one that
   equals the current secret. A restart with only the new secret set and no previous value refuses the old
   secret at once.

If the database cannot be read when the application first sees a secret, the previous value is not
used until it can: an overlap that cannot be measured is never granted.

**After a restore of the database, or on another host** (a new installation from a backup, a
standby taking over): the first sightings are in the database table `webhook_secret_sightings`. A
restore from before the rotation, or a host with an empty database, has no sighting of the current
secret, so a `_PREVIOUS` value that is still in the environment gets a new overlap, counted from
the first call at the new place. Remove the `_PREVIOUS` variables before such a move once their
overlap has ended; a configuration package neither carries the table nor a previous secret.

**Rotating `MANAGEMENT_TOKEN_KEY`** keeps every link working while the previous key is set
(ADR 0094 point 4):

1. Put the old value in `MANAGEMENT_TOKEN_KEY_PREVIOUS` (or `…_PREVIOUS_FILE`) and a new random
   value of at least 32 bytes in `MANAGEMENT_TOKEN_KEY`.
2. Restart `web` and `worker`. New bookings get their link under the new key; a message to a
   booking made under the old key carries the link it was given; claims made by agents still
   read as their own. Participants' security-event pseudonyms (ADR 0053) start anew.
3. Wait until the bookings made before the rotation are over (the longest booking horizon plus
   the purge period), then remove `MANAGEMENT_TOKEN_KEY_PREVIOUS` and restart. There is
   nothing to run: links are derived when a message is built, so there is nothing to re-seal.
   System status shows under *Key rotation* how many open bookings still have a link under the
   previous key; at 0 the key may go.

Both previous keys are bootstrap secrets (class A): environment or `X_FILE` only, never the
database, and empty outside a rotation.

**Rotating `SESSION_SECRET`** is separate (below).

**Rotating `SESSION_SECRET`** logs every admin out and, in addition, drops the signed login
state (a login in progress, the update snooze, interface choices). In this order, so the
register agrees with the cookies:

1. `docker compose --env-file .env.update exec web python -m app.cli sessions end-all --reason secret_rotated`
2. Replace `SESSION_SECRET` (at least 32 random bytes) in `secrets/secrets.env` or the secret
   store.
3. Restart `web` and `worker`.

A cookie signed with the old secret is invalid from step 3 on; step 1 makes sure no session
stays in the register for a reference that nobody can present any more. 
Channel secrets (SMTP password, Connect service key) are replaced by entering a new value on
the organisation's channels page. Changing `SETTINGS_ENCRYPTION_KEY` without
`SETTINGS_ENCRYPTION_KEY_PREVIOUS` makes every stored channel secret and Webex token
unreadable (ADR 0008); use the procedure above.

### API clients of contact-center bots (ADR 0023)

Client secrets live only in the contact center's vault; OpenPlanner keeps their hash.

- **Rotate** before the date in **API-koppelingen** (a warning shows 30 days ahead): open the
  client, choose a lifetime, **Nieuw secret maken**, copy the new secret into the WxCC
  configuration. The old secret and every token stop working at once, so do it in a quiet
  moment or coordinate with the contact center.
- **Suspected leak:** open the client and **Uitzetten** (its tokens are revoked at once), then
  rotate and switch it on again.
- **Emergency stop for every bot:** **API-koppelingen** → untick **API aan** → save. Tokens are
  refused immediately. To remove the API from a deployment entirely, unset
  `AGENT_API_ENABLED` and redeploy.
- **Network allow-lists** compare the address uvicorn reports. Behind the reverse proxy that
  is only the caller's address when `FORWARDED_ALLOW_IPS` names the proxy alone (see
  *Production settings*); never set it to `*`, or a forged `X-Forwarded-For` passes the list.
- **Who did what:** the audit log shows client changes (`API-koppelingen beheren`), token
  requests and refused calls, with the client id as actor.

## Evidence report for an audit (WP-C2)

For a security officer, an auditor or the identity provider's administrator who asks what this
installation does and has been measured to do. One command bundles what the application already
measures, as Markdown for people and JSON for tools:

```
docker compose exec web python -m app.cli evidence --out data/evidence
docker compose exec web python -m app.cli evidence --format json | jq .
```

`--out DIR` writes `evidence.md` and `evidence.json` (mode 600); without it one format goes to the
terminal. The exit code is 1 when a section failed, so the command can gate a go-live checklist.
Run it on the day, keep the files with the dated checklists of `docs/assurance/`, and say which
version it was made for (the first section tells).

| Section | What it holds | Where it comes from |
|---|---|---|
| Version | release, commit, image digest, environment | `APP_VERSION`, `APP_COMMIT`; the digest only when the host sets `APP_IMAGE_DIGEST` (`unknown` otherwise, then `docker inspect` or the updater state file is the proof) |
| Identity provider | every finding of `oidc-check` (issuer compared exactly, HTTPS back channel, algorithms, PKCE, signing keys), the pinned issuer, and the lists the provider announced: response types, grant types, PKCE methods, token endpoint authentication methods, signing algorithms, `acr` values | the same discovery read as `oidc-check`; there is no `oidc-check --evidence`, because this section is that report |
| Public address, Certificate | the outcome of `address-check` and `tls-check` | both commands run as they do on their own, so System status shows the result too |
| Configured external hosts | scheme and host (never path, query or credentials) of video, contact center, identity providers, mail, SMS, release list, and every log destination | the effective settings and the portal configuration; `docs/dataflow.md` has the full outbound table |
| Log destinations | per destination: host, on or off, level, credential set or not, last test, and per service the state and counters | the status the web and the worker report (ADR 0085); no stored error text |
| Retention | bookings holding personal data, overdue, failed purges, last purge, per group | the retention overview (ADR 0039); counts only, no booking |
| Key rotation | records and open bookings still on the previous key | System status (ADR 0094) |
| Settings | every variable with class, source (`env`, `file`, `portal`, `default`), lock and value | `settings list`; numbers, switches and choices show their value, an address only its host, secrets, text and paths only `set` or `not set` |

The report holds no secret and no personal data. A test sets a marker in every secret, address,
free-text setting and personal field and fails if one appears. A collector that fails (the
database is unreadable, say) turns its own section `failed` with the exception's class name and
the other sections stay. Read the report before it leaves the host anyway: the host names, the
organisation slugs and the group slugs it lists are part of the installation's structure.

What it does not prove: anything on the host or the network (TLS versions and ciphers at the
edge, NTP, volume encryption, the firewall). Those stay with the commands of
`docs/assurance/hosting.md`.

## Emergency closure of a team (ADR 0024)

When a team cannot hold its appointments (outage, illness, closed building):

0. **Prepare (before any emergency).** Fill in the organisation's *Contactalternatieven* and
   prepare a few *scenario's* (outage, strike, building closed) under *Noodsluiting →
   Scenario's beheren*: notice and heading in Dutch and English, if needed their own contact
   options and an image. The manual topic *Scenario's voor een noodsluiting* has examples to
   copy. New installations have none.
1. **Close.** Optionally start from a scenario (*Beginnen met een scenario* → *Gebruiken*): it
   fills in the form, and its contact options and image are copied into the closure. Admin portal → the group → tab *Noodsluiting*. Leave *Begin* empty to close now;
   leave *Einde* empty for "until further notice". Write the notice in Dutch and English (plain
   text; no names or other personal data). For every team of an organisation at once:
   *Noodsluiting* in the main menu (organisation admins).
2. **What happens.** Nothing can be booked inside the closure and direct calls are off. Every
   confirmed appointment inside it is put on hold: reminders and the WxCC task are cancelled and
   the participant gets an email with the notice, the closure's contact options, a link to the
   closure page and a link to choose a new time or cancel (ADR 0037 §5; the image is not
   mailed). The group page shows the closure page. Nothing is deleted.
3. **Keep participants informed.** Change the notice or the end on the same tab and tick *Stuur de
   nieuwe toelichting…* to mail everyone still on hold.
4. **Handle appointments.** In *Opgeschorte afspraken*: move one to a free time (the participant
   gets the new time and a new link), confirm it again, or cancel it; or do this for all at
   once.
5. **Reopen.** *Opheffen*, optionally confirming again every appointment that can still go
   ahead (before its dispatch lead and outside any closure).
6. **Retention.** Appointments still on hold lose their personal data at the earlier of 30 days
   after the end of the closure and `closure_max_retention_days` (organisation setting, default
   90, 30 to 180) after the original appointment, also while the closure has no end (ADR 0102).
   `closure_max_notice_days` (default 14) before that, the worker records the system event
   `closure.retention_notice` at the group, which the group's and the organisation's admins see
   in the audit log: lift or end the closure, or move the appointments, before that date. The
   closure page and the participant's appointment page tell participants the date.

## Onderhoudsmodus (ADR 0038)

Maintenance mode freezes the data of the whole installation (every organisation at once) while
an operator works on the platform. It is not an emergency closure: for one team or one
organisation that cannot take appointments, use the section above.

**When to switch it on**

- An update or restore: the host updater does it itself (below); nothing to do by hand.
- Repairing an integration: expired SMTP credentials, a rotated WxCC or SMS key, webhook
  registrations to renew. Participants then do not book appointments whose confirmation or work
  item would not arrive.
- Investigating an incident with data that must not change underneath.
- Work on the database itself (restore by hand, moving the volume): use the environment
  override, see below.

**How**

- Portal: *Onderhoud* in the menu (`/admin/maintenance`, superuser, fresh login). Choose a
  reason and, if you know it, the expected end. The end is information only: maintenance never
  ends by itself.
- Host: `docker compose --env-file .env.update exec web python -m app.cli maintenance on --reason incident`,
  `... maintenance off`, `... maintenance status` (prints `on since=… by=… reason=…` or `off`).
  Audited as `host-cli`.
- Database unavailable or being restored: set `MAINTENANCE_MODE=true` for `web` and restart it
  (`docker compose --env-file .env.update up -d web`). The web process then does not read the
  database to decide, and the portal shows that the server switched it on and cannot switch it
  off. Remove the variable and restart to end it.

**What still works**

| Area | During maintenance |
|---|---|
| Participants: book, reschedule, cancel, start a direct call | closed: `503` with `Retry-After` (`MAINTENANCE_RETRY_AFTER_SECONDS`), the maintenance page with the expected end and the team's (or organisation's) contact options |
| Participants: view an appointment, join a confirmed call, waiting page | open |
| Machine API | reads and the token endpoint open; writes `503 {"error": "maintenance"}` |
| Worker: reminders, work items, meetings, `purge_pii` and the nightly sweep | continue; the worker never pauses |
| Webhooks from Webex and WxCC | open |
| `/healthz`, `/readyz` | unchanged |
| Admin portal | every page readable; changes refused with "Onderhoudsmodus: alleen lezen" (audited as `maintenance.refused`) |
| Superuser | can still change integrations (SMTP, SMS, Webex/WxCC), use "Koppeling controleren" and the test mail, request updates and switch maintenance |

Maintenance switched on by the server stays on whatever the portal says. An emergency closure
cannot be started or changed during maintenance: end maintenance first if one is needed.

**Updates.** The updater switches maintenance on right before its backup (so the backup has it
on too) and off after `succeeded` or `rolled_back`. A `failed` update after the backup leaves it
on: participants see the maintenance page instead of a half-working system. After fixing it (see
*When the portal shows `failed`* above), switch maintenance off in the portal or with the CLI.
The updater also switches off maintenance that a superuser had switched on before the update;
switch it on again if the work is not done.

**Alert.** Maintenance that is on longer than `MAINTENANCE_ALERT_HOURS` (default 4) is recorded
as the system event *Onderhoudsmodus staat lang aan* in the audit log (global, superuser) and
logged as `maintenance.overdue` (warning), and again every `MAINTENANCE_ALERT_REPEAT_HOURS`
(default 24) while it lasts. Alert on that log event in monitoring. The environment override
is not judged: it is the operator's own doing.

## Personal data not removed on time (ADR 0039)

**Retention** in the admin portal (organisation admins, the compliance role and the superuser)
shows per group how many bookings still hold personal data past their purge moment and how
many `purge_pii` jobs failed. Both should be 0. A booking counts as overdue one hour after its
purge moment (the organisation's period, `personal_data_retention_hours`, 24 h unless it chose
fewer, after the slot end, the cancellation or the deadline to confirm or choose a new time; or for a booking on hold the earlier of closure end + 30 days and the maximum after
its slot, ADR 0102), which leaves
room for the worker and its retries.

| Shown | Likely cause | What to do |
|---|---|---|
| Overdue > 0, failed 0, "last removed" long ago | the `worker` container is not running or not claiming jobs | `docker compose ps worker`, then `docker compose logs worker`; restart it; the backlog clears on its own |
| Failed > 0 | the purge itself failed (database locked or full) | look up the code at **Remove personal data** in the audit log (Problems only); fix the cause and report the code to the developers (below) |
| Overdue > 0 for a suspended booking | the closure was lifted, but no purge job was planned | none: the nightly sweep purges it (below); report it to the developers as a bug |

**The nightly sweep.** Once a day the `worker` purges, directly and without a new job, every
booking that still holds personal data more than one hour past its purge moment, whether its
`purge_pii` job failed, ran out of retries, was never planned or came back with a restored
backup. It is idempotent and needs no action. What it leaves behind is visible three ways:

- the system event **retention.sweep** (audit log, global, superuser) with the counts
  `overdue`, `purged`, `failed` and `backlog`; no event on a night with nothing overdue;
- the system event **closure.retention_notice** (at the group, so its admins see it) once a day
  while a closure's maximum is less than `closure_max_notice_days` away: closure id, number of
  bookings and the date, nothing else;
- the log line `retention.sweep` (warning) with the same counts;
- the log line `retention.backlog` (error) when a booking still held personal data more than
  48 hours after its retention began, or a purge failed. **Alert on this event in monitoring.**
  `retention.sweep_failed` means the sweep itself could not run (database locked or full).

**Old booking rows (ADR 0102 step 4).** The same housekeeping merges booking rows
`booking_row_retention_days` after their purge (default 730 days; the superuser sets it in the
portal) into a count per group, day and status and deletes them. Look for the system event
**booking_rows.rollup** (global, superuser: `rows`, `days`, `skipped`; no event on a day with
nothing to do) and the log line `booking_rows.rollup`. `skipped` above 0 means a row past its
term still holds personal data or has an open job: the retention sweep deals with the first, the
second ends with its job. `booking_rows.rollup_failed` (error) means the run could not finish and
is tried again the next day; the counts and deletions of a finished batch stay.

To run it by hand (for example after a restore from a backup, with maintenance mode on),
inside the `web` container:

```bash
docker compose exec web python -m app.cli purge-overdue --dry-run
docker compose exec web python -m app.cli purge-overdue
```

`--dry-run` prints the overdue bookings per group and changes nothing. The second prints how many
were purged and exits non-zero if any could not be purged. Only counts and group slugs are
printed. A booking that is suspended by a closure without an end date is purged at the maximum
after its original appointment (`closure_max_retention_days`, ADR 0102), like the worker does;
the command reads the organisation's portal value, so it needs the same database as the
worker.

## Usage reporting: the rollup and the backfill (ADR 0117)

Every booking change, call event, queue claim, message and rebooking request writes a small fact
without personal data, and the worker closes each slot two hours after it ended (its capacity, its
shortfall and how its bookings ended; a no-show is a participant who was never seen in the
meeting, so it needs the platform's webhooks or the agenda open); the worker adds the facts to the
hourly figures the reports read, every `reporting_rollup_interval_minutes` (class C, default 15).
*System status* shows **Usage reporting**: the facts waiting and when the worker last finished. A
warning there means facts have waited four intervals: the worker is behind or not running, and the
reports show older figures.

| Look for | Meaning | Fix |
|---|---|---|
| log `usage.rollup_failed` (error) | the run could not finish; the facts wait and the next interval tries again | read the log around it; repeated failures point at the database or a full volume |
| log `usage.fact_dropped` (warning, `kind` only) | a booking change committed but its fact could not be written | one is harmless; many point at the database |
| log `usage.backfill_failed` | the first-start backfill of old bookings did not run | restart the worker, or run the command below |
| log `usage.rolled_up` | facts rolled up, facts and hourly rows pruned | none |
| log `usage.slots_failed` (error) | the closing of ended slots (capacity, shortfall, outcomes) failed; the next interval tries again | read the log around it; repeated failures point at the database |
| log `usage.slots_closed` | slots that ended two hours ago were closed for the reports | none |
| log `usage.message_failed` (warning) | a message went out but its fact was not written | one is harmless; many point at the database |

The worker makes facts of the bookings that existed before reporting once, at its first start after
the upgrade. To see it done, or to run it again, inside the `web` container:

```bash
docker compose exec web python -m app.cli usage-backfill
```

It prints how many bookings it looked at and how many facts it wrote, and is safe to run again: a
booking already done is not done twice. The worker also does it by itself, a bounded pass per loop
until it is complete. What a live fact already covers is not repeated, with one window: a
cancellation of an old booking between the upgrade and the first new booking, confirmation or move
can be counted twice or not at all (the backfill stops at the hour of the first such fact). It reads
only columns the purge leaves. `REPORTING_ENABLED` off makes it do nothing. Who cancelled, in an old
booking, is derived (a planner's reason means the planner, a closure the closure, else the
participant); call durations, the queue method and suspensions have no time on the row and start on
the day the release is installed.

## Display links of the wallboard (ADR 0117 point 20)

A display link opens the wallboard on a screen nobody signs in at: an organisation admin makes it under *Usage*, *Wallboard*, *Display links*, once the organisation has switched on **Allow display links for the wallboard**. The address is `https://<host>/display/start/<token>`, shown once and usable once; the screen then keeps a cookie (`op_display`, `__Host-op_display` on https).

The token is in the URL of that first request only. The application logs the route template (`/display/start/{token}`), never the raw path, and the library access line is switched off; **the reverse proxy's access log is not under the application's control**. Mask or drop the path after `/display/start/` there. In Caddy, for example, add a `log` filter that replaces that path segment (`replace` on `request>uri`); in nginx use a `map` that rewrites `$request_uri` for the log format. A token in an access log is harmless once the link was used (it works once), but an unused link in a log is a working address.

The client address that the ACL and the pin use is the one the trusted proxy chain resolves (`FORWARDED_ALLOW_IPS`, ADR 0086), the same as the rate limiter's. If the proxy is not trusted, every screen appears to come from the proxy and an ACL or a pin means nothing: check *System status*, *Public address* first. A screen whose address changes (DHCP lease, moved cable) is refused with a plain message and needs a new link; the link list shows the pinned range and when the screen last asked. A refusal is one audit event per link and hour with the reason only.

To end a screen: revoke its link on the same page; the screen stops at its next poll. Switching the organisation's setting off ends every screen of the organisation the same way.

## Widget on a host website (ADR 0035)

A web editor reports that `<openplanner-booking>` says the calendar "is not available here".

| Check | Where | Fix |
|---|---|---|
| The page's origin is on the organisation's list, exactly (`https`, `www.`, port) | Admin → **Insluiten** → the organisation | add it; the change is audited |
| The group is switched on | Group settings → **Insluiten op websites** | set it to Yes |
| The script loads | the browser console on the host page; `curl -sI https://<host>/widget/v1/openplanner-booking.js` must give `200` | a `404` means the image has no bundle: rebuild it (the `widget` stage of the Dockerfile) |
| A pinned `integrity` matches | the console says the integrity check failed, typically right after an update | copy the new code from **Insluiten** |
| The host's CSP allows our origin in `script-src` and `connect-src` | the console shows a CSP report | the host adds them (`docs/widget.md`, section 3) |

Refused origins are logged as `widget.origin_refused` with the origin and the group (no
personal data). Many refusals from one unknown origin mean a copied tag: nothing to do, it
cannot book.

## Upgrading: who the participant is told they talk to (ADR 0123 step 5c)

The default of `embedded_call_staff_name` (class D, per organisation) changed on 2026-11-14 from
`name` (the staff member's account name) to `screen_name`: the participant sees the screen name kept
with the staff record, or the organisation's word for staff alone when there is none, and never the
account name. An organisation that stored `name` or `term` keeps it. An organisation that stored
nothing now shows the word alone until a manager fills in the screen names on the staff page (the
staff list marks who has none); it is no loss while the call page is dark behind
`embedded_call_enabled`. To keep showing the account name, set the setting to `name` under
*Organisation settings*.

*Rate limit of the poll.* The call page asks who the participant talks to at the interval of
`embedded_call_chat_poll_seconds` (class C, platform: an organisation cannot change it). The route's
limits follow it and are no setting of their own: a bound per booking of three times the poll rate
(18 a minute at 10 seconds, 60 at the default 3, 90 at 2) and a bound per address of fifty times that
(900, 3000, 4500: fifty calls at three times their normal rate behind one address). The chat (step 7c) is asked for in the same poll, in its own bucket of the same size, so a
booking's chat read and name read each have the bound above.

## The call page's SDK does not work (ADR 0123 step 4c)

The call page (`/b/m/{ref}/call`, only while `embedded_call_enabled` is on) joins a call with the
video supplier's SDK file, vendored under `app/web/static/vendor/webex/`, never installed, and
shipped in the image since ADR 0123 step 2b. The
supplier supports only its latest version and says an older one may stop working after about
eighteen months, so this entry is part of running the product. A service chooses the page with
`join_client = embedded` (Group → Settings → Video, step 6a); only the participants of such a
service are sent to it, and only while `embedded_call_enabled` is on. Every other service keeps the
redirect.

**What you see.**

| Where | What it says | What it means |
|---|---|---|
| *Koppelingen* → Service App check, line *Call page SDK file* (also `python -m app.cli wxcc-check`) | `not placed` | the file is not in the folder (the image carries it, so something removed it, or an image older than step 2b runs): after the device check the participant gets the state "the call is not available in this page yet", with the other way and the contact details as `embedded_call_webex_option` allows, and no token is asked |
| the same line | `no checksum of the pinned version` | the manifest's checksum is of another version than its `version`: a Renovate update moved `version` alone. The page does not offer the file |
| the same line | `the file differs from the manifest's checksum` | the bytes are not the ones the manifest names (a partial copy, another version, a swapped file). The page does not offer the file |
| the participant's page | "The call is not available in this page yet", at once after the device check, though the check line says the file is whole | the browser refused the file (its checksum is not the one the page named: a proxy, a cache or a half-copied file) or it did not load; trying again would not help, so the page does not try, mints no token, and offers the other way and the contact details as `embedded_call_webex_option` allows. Place the file again and clear caches in front of the application |
| the participant's page | "We cannot connect" after the attempts | the file loads but the SDK does not register or join: the supplier's side is down or the SDK has stopped working. The sentence counts the attempts (`embedded_call_connect_attempts`, each `embedded_call_connect_seconds` long) |
| the participant's page | "The call is not available right now" | the token endpoint answered 503: the supplier refused or could not be reached (*Koppelingen*, and *Webex or WxCC is down* below) |

**What to do.**

1. **A participant cannot join in our page.** For a service of the page the confirmation's link
   and `/join/go` lead back to the page unless the service's option allows the other way, so with
   the option `hidden` telling the participant to use the link does not help. Give the participant
   the organisation's contact details, and use item 3 (the service's option) or item 2 (the platform
   switch) so the other way works for them. The redirect itself does not use the SDK.
2. **Switch the page off for everyone.** Set `embedded_call_enabled` off (Platform settings,
   `settings.platform.manage`). The page and the token endpoint then answer as an address that
   does not exist, and every group is back on the redirect (a group that holds `embedded` acts as
   the default client meanwhile and keeps its choice). Nothing else has to change.
3. **Offer the other way meanwhile.** Set the service's option *Way into Webex next to our page*
   (Group → Settings → Video, `group.edit`) to `on_failure` (the link "join another way" in the
   failure state and in the not-available state, and `/join/go` leads to the video platform) or
   `always`. A service that has not set its own follows the organisation's value
   (`embedded_call_webex_option`, Organisation settings). With `hidden` the participant sees the
   organisation's contact details instead and `/join/go` leads back to the page.
4. **The checksum finding.** The image carries the right file, so on an installation the finding
   means the image is not the published one: install the release's image again. In the repository
   (a Renovate pull request, or a new version by hand), replace the file and its checksum
   together: take `umd/meetings.min.js` of the pinned version from the supplier's published
   package (`npm pack webex@<version>`, check the tarball against the `integrity` that
   `npm view webex@<version> dist.integrity` names), place it as `meetings.min.js`, run
   `shasum -a 256` on it and write the version and the hash into `checksum` of `manifest.json`.
   `tests/web/test_vendor.py` fails until both match.
5. **Before you place a new version**, scan it: `python3 -m scripts.check_sdk_policy` lists the hosts
   outside the page's policy, any blob worker, WebAssembly and `eval` in the file. A finding is a
   candidate, not proof; the proof is a join into a real meeting with the browser's console open:
   a policy violation shows there, and the call must still work.
6. **A new version has to be tried in a real meeting** before a production group uses it (the
   ADR's step 8 and point 18): the stand-in of the end-to-end tests proves the page's own
   behaviour, not the SDK's.
7. **Yearly at least**, move to the supplier's latest version: Renovate opens the pull request (the
   version only); the file and its checksum are replaced in the same change.
8. **The weekly advisory check failed** (workflow `freshness`, job *The vendored SDK has no known
   advisory*, or `python3 -m scripts.vendor_advisories` by hand): the pinned version of the
   package has a known advisory in the OSV database. Read it; move to a version without it as in
   item 7, and until then judge whether the call page stays on (item 2). Exit 2 means the
   database did not answer: run it again later, it is not a pass.

The SDK file is committed and in every image since ADR 0123 step 2b (the product owner's decision
of 2026-12-19, point 18). `embedded_call_enabled` stays off on a production installation until the
other conditions of point 18 are met.

**Recording that point 18 is met (production only, ADR 0123 step 2c).** On a production
installation the code holds the call page: with `EMBEDDED_CALL_ENABLED` on in the environment the
web container does not start, the portal refuses to save the switch, and a value stored earlier
is ignored (its row on *Advanced settings* flags it; every other portal value still applies). The host lifts the hold by
setting `EMBEDDED_CALL_PRODUCTION_ALLOWED=true` in the environment of `web` and `worker` and
restarting them, and only when the organisation has, in writing: whether a page may leave the
supplier's name out; the DPIA updated for the call page; the contact center's retention and
deletion of chat transcripts (before chat is used); the manual accessibility pass of step 8 in
`docs/a11y-audit.md` (before a service hides the supplier's app); and either the supplier's way
to deny messaging to guests, shown to hold on the lab tenant, or the organisation's written
acceptance of that risk. Keep those documents with the change record of the host; the setting
itself is the record that they exist. Removing the variable and restarting puts the hold back;
a service that chose the page then falls back to the browser link, as when the switch is off.

## Troubleshooting with the audit log (ADR 0031)

Every admin has an audit log under **Audit log** that lists only their own level: a group admin
sees their groups, an organisation admin sees the organisation and its groups, and the superuser
sees everything, including global events. Besides admin actions it shows **system events**: one
per job the worker ran (confirmation, change, reminder, cancellation, closure messages, video
meeting, WxCC task, purge). Each event shows the outcome, the reason or error code, the attempt
and the channel. Filter on **System events**, **Problems only**, a group, or an appointment
number. A booking id links to that booking's timeline.

| Outcome | Meaning | What to do |
|---|---|---|
| Succeeded | The job did what it should | nothing |
| Skipped, `stale` | The appointment moved or was cancelled after the job was planned | nothing; the new time has its own jobs |
| Skipped, `no_recipient` | No contact details (already purged, or no phone number for an SMS) | nothing, unless it happens for new bookings |
| Will be retried, `<code>` | Failed, tried again after 1, 5, 15 minutes | watch for the next attempt; see the code below |
| Failed, `channel_not_configured` | The organisation has no sender on that channel | set up mail/SMS under the organisation's Koppelingen (superuser) |
| Failed, other `<code>` | Gave up after the last attempt, or a refusal | look up the code under the integration's section of this runbook |

Every category has its own retention (ADR 0040): admin actions `AUDIT_RETENTION_DAYS`
(default 730, the product owner's term), system events `SYSTEM_EVENT_RETENTION_DAYS` (90),
security events `SECURITY_EVENT_RETENTION_DAYS` (365), debug events
`DIAGNOSTIC_EVENT_RETENTION_DAYS` (7). The worker prunes once an hour; a lower value deletes
older rows for good at the next prune, so agree it with the records officer first. Webhook rejections and Webex token-refresh failures are global security events (ADR
0034), so only the superuser sees them: at most one per kind per
`SECURITY_EVENT_WINDOW_MINUTES` (default 15), the next one saying how many were held back.
Many *Webhook geweigerd* entries mean someone is probing the webhook URL or a secret was
rotated on one side only; *Webex-token vernieuwen* with `unauthorized` means the Service App
must be reconnected (see *Webex or WxCC is down*).

Attempts on the public entry points are security events too (ADR 0053), each naming its
caller by pseudonym (`client:<16 hex>`), never by IP address:

| Entry | Means | What to do |
|---|---|---|
| *Te veel verzoeken*, `too_many_requests` (`surface:web`, `surface:widget`, `surface:agent` or `surface:links`) | one caller went over a rate limit | many from one caller: a scanner or bot, block it at the proxy or firewall; from `many` callers: a distributed attack |
| *Verzoek geweigerd*, `honeypot` | a bot filled in the hidden field of the booking form | nothing for one; a stream: look whether *Far more bookings than usual* is open too, and block the callers at the proxy or firewall |
| *Verzoek geweigerd*, `cross_site` / `origin_mismatch` | a form post from another site (CSRF attempt), or a proxy that rewrites `Origin` | check the proxy if it comes from all callers |
| *Inloggen*, outcome denied, `invalid_state` / `invalid_token` / `nonce_mismatch` | a failed admin login | one: an expired login tab; many from one caller: an attack on the login |
| *Onbekende sleutel of link*, `unknown_token` | a bearer token on the machine API that matches nothing | many: token guessing; check the API clients |
| *Onbekende sleutel of link*, `unknown_management_link` | a `/b/...` link that matches no booking, or an `/alerts/confirm/...` link that no longer works | one per caller is normal (purged or mistyped link); a stream from one caller is link guessing |

**Far more bookings than usual** (`booking.wave`, ADR 0160). A service got more new bookings in
24 hours than `booking_wave_factor` times its usual day (the median of the 28 days before) and
more than `booking_wave_minimum`. The event names both numbers. What to do:

1. Ask the team whether a campaign or a letter to participants explains it. Then it is no attack,
   and the alert ends by itself. The alert also ends when an attack lasts so long that it became
   the usual number (about two weeks, or four days for a new or quiet service), so an ended alert
   does not prove that it stopped.
2. If not, open *Review new bookings* (*Nieuwe afspraken nakijken*): the alert leads there, and the
   service's agenda links to it. It lists the bookings by the moment they were made, with what three
   or more share: never confirmed, made in the same ten minutes, the same mail domain.
3. Bookings that nobody confirms lapse by themselves. While it lasts, lower
   `booking_confirm_window_hours` for the organisation: new bookings then lapse sooner. It does
   not change the bookings already made.
4. Tick the false ones there and cancel them together, at most 100 at a time. Look before you
   cancel: a real participant can be among them, and a cancellation cannot be undone. Each
   participant gets the usual message, so many go out at once. More than
   `planner_changes_alert_per_hour` in an hour also records *Many planner changes* in the log;
   here that is expected. The alert itself stays until fewer new bookings come in.
5. Look in the log for `too_many_requests` and `waf.burst` in the same hours, and block those
   callers at the proxy or firewall. An attack from many addresses shows neither.

To check whether an IP address from a firewall or proxy log is the caller in an event, run
`docker compose exec web python -m app.cli client-pseudonym 203.0.113.7` and compare. There
is no way from a pseudonym back to an address. Rotating `MANAGEMENT_TOKEN_KEY` changes every
pseudonym (management links keep working with `MANAGEMENT_TOKEN_KEY_PREVIOUS`). At most `SECURITY_EVENT_MAX_SOURCES` callers (default
1000) are tracked per window and process; beyond that, events count under `client:many`.

### A booking without a video meeting (ADR 0068)

Open the booking from the group's agenda (**Details**). Three blocks tell the story:

1. **Verloop** (timeline): each event names the version that wrote it. On docker01 or another
   host on the `rc` channel, an error of an older version may already be fixed: compare with
   `python -m app.cli version`.
2. **Achtergrondtaken** (jobs): `create_video_room` *Mislukt* with its code. **Opnieuw
   proberen** (needs `bookings.manage`) plans it again; the worker runs it within a minute.
   *Gepland* long past its time means the worker is not taking it: see step 4.
3. **Verzoeken aan Webex en Webex Contact Center**: every call with status, duration and
   Webex's `trackingId`. Give the tracking id to Cisco TAC; it identifies the request in
   Webex's logs. Request events are kept `INTEGRATION_REQUEST_RETENTION_DAYS` (30) and survive
   container restarts and updates, unlike `docker compose logs`.
4. **Koppeling controleren** on the group's settings now also checks the worker: never seen
   or stale (the worker container is down or cannot reach the database), a version that
   differs from web (an update is half way), `worker.no_video_jobs` (the worker started
   without the Webex settings: restart it), failed and overdue jobs of the group (overdue after
   `JOB_OVERDUE_MINUTES`, default 10).

## Log lines and the event schema (ADR 0040)

Every line on stdout is one JSON object in the field names of `openplanner.event/3`
(`docs/audit-events.md`, `docs/logging.md`), so a log platform needs no mapping:

| Field | Meaning |
|---|---|
| `@timestamp` | RFC 3339 in UTC with milliseconds, e.g. `2026-10-27T14:03:12.345Z` |
| `log.level` | `trace`, `debug`, `info`, `warning`, `error`, `critical` |
| `event.category` | `audit`, `system`, `security`, `authz`, `operations`, `diagnostic` |
| `event.action` | the action, e.g. `job.sent`, `storage.degraded`; `docs/logging.md` says what each means and what to do |
| `message` | a readable sentence, e.g. `Disk space is low: 6% free, database 1 MB (free_space_low).` |
| `labels.<name>` | the action's own fields, e.g. `labels.free_percent` |
| `service.name`, `service.version` | `web` or `worker`, and `APP_VERSION` |
| `installation` | `INSTALLATION_NAME` (the installer writes the host's short name; *System status* warns while it is empty and a log destination exists) |
| `trace.id` | one id per HTTP request or worker job; the audit events it writes carry the same id |
| `organisation`, `group` | slugs of the tenant the request or job is about, once known |

Since `openplanner.event/3` (ADR 0103) `message` is a sentence and the code is in
`event.action`: change saved searches and alerts that match `message` against a code to
`event.action`, and searches that parse `detail` to `labels.<name>`. Before that, lines had
`timestamp`, `level` and `event`: change those to `@timestamp`, `log.level` and
`event.action`. To follow one request
or job, search for its `trace.id`; to see one tenant, filter on `organisation` or `group`.
Public pages under `/g/{slug}` carry only `group`; admin routes carry what they act on.
Timestamps are only as good as the host clock: keep NTP (`timedatectl` shows
`System clock synchronized: yes`) on every host.

### Filters and export (ADR 0040)

The audit page filters on minimum level, kind (category), period and trace id; **Hele keten**
on a row shows every event of that request or job, and the same `trace.id` finds its log
lines on the platform. Organisation admins, the auditor and the superuser can download the
current filter as CSV (`AUDIT_EXPORT_MAX_ROWS`, default 100 000; `AUDIT_EXPORT_MAX_DAYS`,
default 366). A refused export says why on the page; every export is an `audit.export` event.

### Diagnostic mode (ADR 0040)

To troubleshoot one team, the superuser switches **Diagnosemodus** on at the top of the audit
log for that group or its whole organisation. While it is on, every worker job of that group
writes a debug event *Taak uitgevoerd (diagnose)* with job type, attempt and duration in ms,
and the group's admins see these with the kind *Diagnose*. It ends by itself after
`DIAGNOSTIC_MODE_HOURS` (default 24) or with **Uitzetten**. At storage grade critical the
worker ends every mode (`diagnostics.braked` in the log, *Diagnosemodus gestopt* in the
superuser's audit log). Debug events never go to the log platform.

## Shipping the log to a log platform (ADR 0034, ADR 0085)

Two routes lead to the same place. Both ship copies of the same masked lines.

**1. In the portal (ADR 0085).** The superuser connects a platform under **Platform → Log
destinations** (`docs/manual/en/logging.md`): syslog over TLS (RFC 5424), Splunk HTTP Event
Collector, Elastic or OpenSearch (`_bulk` into a data stream), or any HTTP endpoint that takes
JSON lines. Add the destination, choose **Send test line** (one real line, with the platform's
status code on the page), then **Switch on**. Each destination has a lowest level, the audit
categories it takes, and opt-ins for trace lines and diagnostic events. The token or key is
stored encrypted and never shown again. Web and worker pick a change up within about 15
seconds and deliver in the background, so a slow or down platform never slows a booking page
or a job. The stored token needs `SETTINGS_ENCRYPTION_KEY`; without it the page says the token
cannot be opened.

What to do when a destination fails (the page shows the reason; the first failure and the
recovery are system events in the audit log):

| Reason | Meaning | What to do |
|---|---|---|
| `unreachable` | no connection: DNS, port, firewall or time-out | check the address and the route from the container (`docker compose exec web python -c ...` or `curl`); `LOG_SHIP_TIMEOUT_SECONDS` raises the time-out |
| `refused` (401, 403) | the platform did not accept the token | enter the token or key again |
| `refused` (400, 413, 422) | the platform will never accept that batch (malformed for it): it is dropped and counted | check the index or data stream and the platform's mapping; lower `LOG_SHIP_BATCH_SIZE` for 413 |
| `tls` | the certificate is not trusted | use the platform's real name in the address, or add its certificate authority (public PEM) on the destination |
| `server` | the platform reported an error (5xx, 429) | wait: it is retried with a growing pause up to `LOG_SHIP_BACKOFF_MAX_SECONDS` (300) |
| `not_ready` | the stored token cannot be opened | `SETTINGS_ENCRYPTION_KEY` is missing or was changed; enter the token again |

Each process keeps its own queue of at most `LOG_SHIP_QUEUE_SIZE` lines (default 10 000) per
destination, in memory only; a restart loses what was still queued, and a platform that stays
away longer than the queue holds loses the oldest lines (the page counts them as dropped).
For a guarantee of delivery use route 2, which reads the rotated files on the host.

**Kill switch.** `LOG_SHIPPING_ENABLED=false` in `.env` and `docker compose up -d` stops every
destination and every test line within about 15 seconds and keeps the configuration. Use it when
the platform's own traffic is the problem during an incident; the screen then says so.
`docker compose logs` is unaffected.

**Trace logging off the platform.** `settings set LOG_LEVEL TRACE --hours 1` writes the trace
lines (every request by route template, job step, outgoing call by host, slow statement and
page render; no personal data; `docs/logging.md`) to stdout, and a destination with the lowest
level `trace` and *Trace lines* ticked receives them. `TRACE` falls back by itself after at
most `TRACE_LEVEL_MAX_HOURS` (4). A destination can only narrow what the platform logs, never
widen it.

**2. On the host (ADR 0034).** After each commit, every audit, system and security event is
written once more to stdout as one JSON line with `"log_type": "audit"` and the fields of
`docs/audit-events.md`; the line ignores `LOG_LEVEL`. Diagnostic events are not written there.
The host ships the container log. Route `log_type = audit` to its own index and alert on
`event.category = security` and on `outcome = denied`.

Docker's `splunk` driver, in `docker-compose.override.yml` (token from the host's secret
store, never committed):

```yaml
services:
  web: &splunk
    logging:
      driver: splunk
      options:
        splunk-url: https://splunk.example.org:8088
        splunk-token: ${SPLUNK_HEC_TOKEN}
        splunk-format: raw
        splunk-sourcetype: _json
        splunk-index: openplanner
        tag: "{{.Name}}"
  worker: *splunk
```

This replaces the rotating `json-file` driver, so `docker compose logs` shows nothing; keep
`json-file` and use a forwarder if operations reads logs on the host.

Splunk Universal Forwarder on the host, reading the rotated `json-file` logs
(`inputs.conf`):

```ini
[monitor:///var/lib/docker/containers/*/*-json.log]
sourcetype = docker:json
index = openplanner
```

Fluent Bit (also for OpenTelemetry collectors or Elastic):

```ini
[INPUT]
    Name   tail
    Path   /var/lib/docker/containers/*/*-json.log
    Parser docker
[FILTER]
    Name   parser
    Match  *
    Key_Name log
    Parser json
[OUTPUT]
    Name   es
    Match  *
    Logstash_Prefix openplanner
```

Check after setup: log in to the portal and find your own `admin.login` with your subject in
`actor` on the platform; its `event_id` equals the row in the portal's audit log. Events of the
host CLI (`docker exec ... python -m app.cli`) are only in the table. If the process dies
between commit and emit, that one event is missing on the platform; compare `event_id`s when
in doubt. Retention on the platform is the organisation's policy, not OpenPlanner's.

## Logs and disk space (ADR 0040)

Three things keep the host from filling up:

- **Container logs rotate.** `docker-compose.yml` gives every service the `json-file` driver
  with `max-size: 20m`, `max-file: 5`, `compress: "true"`: about 100 MB per container at most,
  oldest file dropped first. Other limits: put a `logging:` block in a
  `docker-compose.override.yml`, or set `log-opts` in `/etc/docker/daemon.json`. A log agent
  (Fluent Bit, Splunk forwarder) must read faster than the files rotate.
- **The database gives space back.** The worker returns freed pages to the disk once an hour
  (`database.reclaimed` in the log). A database created before this release is converted once
  at the first start of `web` (`database.auto_vacuum_enabled`); that `VACUUM` needs free space
  about the size of the database. If it logs `database.auto_vacuum_failed`, free some space and
  restart `web`; it tries again on every start.
- **The worker watches the volume.** Every loop it compares the free space of the data volume
  with `STORAGE_LOW_FREE_PERCENT` (default 15) and `STORAGE_CRITICAL_FREE_PERCENT` (default 5),
  and the database (with its WAL) with `DATABASE_MAX_MB` (default: no limit).

| Signal | Where | Meaning |
|---|---|---|
| `storage.degraded`, `warning` | worker log, on change and then hourly | free space below the low limit (`free_space_low`) or database above its maximum (`database_too_large`) |
| `storage.degraded`, `error` | worker log, on change and then hourly | free space below the critical limit (`free_space_critical`) |
| `storage.recovered` | worker log | back to normal |
| *Opslag controleren*, failed | superuser's audit log | the same change of grade, with `free_percent` and `database_mb` |
| Alert *Opslag* (ADR 0061) | portal: a warning in the overview's *Alerts*; at `free_space_critical` an outage banner on every admin page for whoever may see System status | open until the grade is back to ok; *System status* shows free space and database size |
| `{"status":"degraded"}` | `GET /readyz` (still 200) | either grade; alert on it, it does not take the service out |

What to do: `docker system df` and `du -sh /var/lib/docker/volumes/*` show what grows. Usual
causes are old images, logs of containers outside this compose file,
and backups. The database itself shrinks only by retention (`SYSTEM_EVENT_RETENTION_DAYS`) and
the PII purge; never delete rows by hand.

Old OpenPlanner releases: the host updater removes them after every successful update (see
*What the updater does*). A host that ran an updater from before that change, or that was
updated by hand, may still hold them. Remove all but the pinned release and the one in
`previous.env` (`docker image ls ghcr.io/<owner>/<repo>`, then `docker rmi <image>:<tag>`);
`docker builder prune -af` clears build cache from local builds. Never use `docker rmi -f` or
`docker system prune -a` on a host that runs other projects. Below critical, SQLite writes start to fail and
bookings are refused with `database_busy` or an internal error.

## Webex or WxCC is down

Bookings keep working: they are stored first, and meetings and work items are jobs.

- **Transient failures** (timeouts, 429, 5xx) are retried after 1, 5 and 15 minutes; after
  that the job fails and the timeline shows `integration_error` or `task_failed` with the code.
  The agenda shows the affected bookings.
- **A work item cannot be created at T−5:** the participant still has the join link and can wait
  in the lobby. A group with the fallback (`dispatch_fallback = own_queue`) puts the booking in
  its own queue by itself (section 11 under *Webex meetings and Webex Contact Center*). For
  another group, pick the booking from the agenda and contact the participant another way, or
  re-run the job once WxCC is back (set the job's status to `pending` in the `jobs` table).
- **Direct calls** during an outage show "no agent available" after the group's
  not-picked-up limit and offer to book instead.
- **"All agents busy" while agents are free** (group with a cap on direct calls, ADR 0026):
  the count relies on `task:ended` webhooks. If they are missing, a place frees itself after
  the not-picked-up limit (waiting) or 30 minutes after the booking's end (connected); fix the
  webhooks as below, or clear the cap in the group's settings meanwhile.
- **Webhooks missing** (status not updating while calls happen): check **Koppelingen**, the
  secrets, and re-run `register-webhooks`; WxCC sets a subscription to `inactive` after
  repeated delivery errors. Since ADR 0082 step 2 the worker reconciles such tasks itself every
  `task_reconcile_interval_minutes` (timeline detail `reconciled`) and raises the alert
  `integration.webhooks_missing`; *Koppelingen* shows each platform's last inbound event.
- **Health** (ADR 0082 step 2): *Koppelingen* and *System status* show per organisation and
  platform `ok`, `degraded`, `down` or `unknown`, from the request events of the last
  `integration_health_window_minutes`; a transition is the system event `integration.health`
  and an alert (`down` an outage). `down` with `why:token_refresh` in the event's detail: the
  Service App must be authorised again.
