# Architecture

How OpenPlanner is built: context, containers, code structure, domain model, runtime flows,
security and quality assurance. The *why* behind each choice is in the ADRs (`docs/adr/`);
the stakeholder design is in `docs/HANDOVER.md` (Dutch).
The application architecture for architects who fit OpenPlanner into a landscape is
`docs/applicatie-architectuur.md` (Dutch); it refers here for the detailed views.

Status: October 2026, after work package 3 (first demo slice). Parts drawn with a **dashed
border** are designed but not built yet; the roadmap at the end says when.

The same architecture as shareable plates (building blocks, components per layer, integrations
and adapters) plus a building-block register is in `docs/diagrams/`: draw.io, PNG, PDF and
Word, generated from `scripts/diagrams/content.py` with `make diagrams`. Update that content in
the same PR as a change it shows.

### Terms

One word per role (ADR 0077). Code, docs and texts use these; earlier ADRs and `docs/HANDOVER.md` say "participant" or "deelnemer" for the participant.

| Term (en / nl) | Meaning |
|---|---|
| Participant / deelnemer | The person who books, receives the mails and joins the call. Never logs in. |
| Agent / medewerker | The person who takes the video call. Organisations may show another word, such as "behandelaar" (ADR 0077, point 8, not built yet). Not the planner, who is a separate role. |
| Host | The Webex host of the meeting (Webex's word). |
| Appointment / afspraak | The booking of a participant in a time slot. |

## 1. Purpose and scope

Participants book a video call with a team of a contact center (a *group*, one
Webex Contact Center queue). The service offers free time slots, takes the booking, sends
confirmation and reminders, hands the call to the queue just before the start, and deletes
personal data at most 24 hours after the appointment.

Out of scope: the organisation's decision tree (its website links to the group page), agent
scheduling (the WxCC queue assigns agents), and the video call itself (Webex).

## 2. Quality goals

| Priority | Goal | How |
|---|---|---|
| 1 | Privacy | PII only on bookings, purged at end + 24 h; no PII in logs, URLs, jobs or errors |
| 2 | Security | Deny by default, one authorisation dependency, mandatory CI gates, external pentest |
| 3 | Accessibility | WCAG 2.2 AA: works without JavaScript and without a mouse; axe and Lighthouse in CI |
| 4 | Maintainability | Pure domain behind ports, enforced layers, docstrings, no copy-paste |
| 5 | Simplicity | Two containers, SQLite, no message broker; about 80 bookings per working day |

## 3. System context

```mermaid
flowchart LR
    participant([Participant])
    website[Organisation website<br/>decision tree]
    admin([Group / organisation admin])
    agent([Contact center agent])
    bot([Contact-center bot<br/>WxCC AI Agent])

    subgraph op [OpenPlanner]
        service[Booking service]
    end

    smtp[Mail provider<br/>SMTP]
    wxcc[Webex Contact Center<br/>work items, Create Task v2]
    video[Webex Meetings API]
    idp[Identity provider<br/>OIDC]
    sms[SMS provider<br/>today Webex Connect]
    logs[Log platform<br/>syslog, Splunk, Elastic]
    dns[DNS<br/>host resolver]
    whatsapp[WhatsApp]

    website -- links to /g/slug --> service
    participant -- books, changes, cancels --> service
    service -- confirmation, reminders --> smtp --> participant
    admin -. manages groups, texts, settings .-> service
    service -- work item with meeting link at T-5 or now --> wxcc
    wxcc -- offers work item --> agent
    service -- creates meeting, webhooks back --> video
    participant -- joins in the browser --> video
    agent -- joins as cohost, Webex app --> video
    admin -. login .-> idp
    service -- SMS reminders --> sms --> participant
    service -- masked log lines, TLS --> logs
    service -- TXT lookups, domain names only --> dns
    service -. roadmap .-> whatsapp
    bot -- free times, OAuth client credentials --> service

    classDef planned stroke-dasharray: 5 5
    class whatsapp planned
```

| External system | Direction | Purpose | Decision |
|---|---|---|---|
| Mail provider (SMTP) | out | Confirmation, change, reminder, cancellation | ADR 0009; per organisation in the admin UI (ADR 0008, 0022) |
| Webex Contact Center | out, in | Work item per booking or direct call; task events by signed webhook | ADR 0018 (supersedes 0007 in part) |
| Webex Meetings | out, in | Meeting per booking on behalf of the group's host; status by signed webhook; for a service that uses the call page, a guest per booking (pseudonymous subject and a first name) and the SDK's media from the participant's browser | ADR 0017, 0010, 0123 |
| Identity provider | in | Admin login with roles | HANDOVER B8, O3 |
| SMS provider (Webex Connect) | out | SMS reminders, per organisation and provider | ADR 0022, 0028 |
| WhatsApp | out | Reminders | ADR 0009 (roadmap) |
| Log platform (syslog, Splunk, Elastic) | out | Masked log lines and audit events; `syslog+tls` or `https` in production | ADR 0085 |
| DNS (host resolver) | out | TXT lookups of the sender domain (SPF, DKIM, DMARC); domain names only | ADR 0073 |
| Contact-center bot (WxCC AI Agent) | in | Free times through `/api/agent/v1`; changes through the participant's confirmation (next step) | ADR 0023 |

## 4. Containers and deployment

```mermaid
flowchart TB
    browser([Browser])
    acme[Let's Encrypt<br/>ACME CA]
    ownproxy["Own reverse proxy<br/>on another machine (ADR 0086)"]
    logs[Log platform]
    idp[Identity provider]
    cisco[Webex, WxCC, SMS provider]
    dns[DNS resolver]

    subgraph host [One VM]
        proxy["proxy (profile tls)<br/>Caddy: TLS, auto-renewal,<br/>body limit, forwarded IPs"]
        web["web<br/>FastAPI + uvicorn<br/>pages, migrations on start"]
        worker["worker<br/>job loop, heartbeat"]
        volume[("data volume<br/>SQLite (WAL)")]
        certs[("portal-certs volume<br/>own key, CSR, chain")]
        mailpit["mailpit<br/>dev profile only"]
        keycloak["keycloak (profile idp)<br/>bundled identity provider,<br/>ADR 0090 and 0106"]
        idpdata[("idp-data volume")]
        idpdb[("idp-db (profile idp-db)<br/>PostgreSQL, production")]
    end

    smtp[Mail provider]
    github[GitHub releases<br/>GHCR images]
    updater["host updater<br/>systemd timer, cosign"]

    browser -- "https :443" --> proxy -- "http, edge network, web's fixed address (recorded exception)" --> web
    browser -- https --> ownproxy -- "https when WEB_TLS_CERT_FILE is set (ADR 0091)" --> web
    proxy -. "ACME, renewal" .-> acme
    web <--> volume
    worker <--> volume
    worker -- "SMTP, STARTTLS or TLS" --> smtp
    web -- "OIDC, https" --> idp
    web -- "OIDC and directory API (ADR 0095), http, fixed address on edge (recorded exception, ADR 0125)" --> keycloak
    worker -- "directory API, http, fixed address on edge (ADR 0125)" --> keycloak
    keycloak <--> idpdata
    keycloak -- "PostgreSQL, internal network idp-store, fixed address (ADR 0125)" --> idpdb
    proxy -- "/idp route: the login only (ADR 0112, 0126), http, fixed address on edge (ADR 0125)" --> keycloak
    web -- https --> cisco
    worker -- https --> cisco
    web -- "syslog+tls or https" --> logs
    worker -- "syslog+tls or https" --> logs
    worker -- "TXT lookups" --> dns
    worker -- release check (interval setting) --> github
    worker -. "certificate probe, https :443" .-> proxy
    worker -. "round trip: GET /api/v1/instance (ADR 0086)" .-> proxy
    web -- "own certificate (ADR 0070)" --> certs -. "watcher, caddy reload" .-> proxy
    updater -- "app.cli: claim, progress, report, backup" --> web
    updater -- "pull, verify, pin digest" --> github
    worker -. dev .-> mailpit

```

- **TLS at the edge (ADR 0030, ADR 0064).** With `--profile tls` (the installer's default) the
  `proxy` service (Caddy) gets a certificate for `TLS_DOMAIN` from Let's Encrypt and renews it
  on its own, or serves an own certificate from `./certs`; port 80 only redirects. It runs as
  uid 10001 on a read-only filesystem, keeps certificates in the `proxy-data` volume and has a
  fixed address on the `edge` network, the only address `web` accepts `X-Forwarded-For` from.
  It hands web one address, the visitor's: the peer, or behind an edge named in
  `PROXY_TRUSTED_NETWORKS` the first untrusted address of its `X-Forwarded-For`, read right to
  left, or behind a load balancer at layer 4 named in `PROXY_PROTOCOL_NETWORKS` the address of
  its PROXY protocol header (ADR 0129, the proxy as the security shell). The superuser narrows that list and
  shortens the proxy's timeouts on *Advanced settings › Proxy*: `web` writes a validated
  document to `portal-certs`, the proxy's watcher renders it within the floors and locks of
  `proxy.env`, reloads, keeps the last good configuration when a reload fails, and writes its
  report to the volume `proxy-status`, which `web` reads (ADR 0129 step 2a). Its own log lines
  go there too (`proxy.log`); the worker passes them on masked as `proxy.line` and
  `proxy.security`, and System status shows the latest (ADR 0129 step 3). Every request passes
  the proxy's WAF (OWASP Coraza with the Core Rule Set, paranoia level 1) except webhooks and
  the configuration package; `PROXY_MIN_WAF_MODE` is the least mode (`detect` by default), the
  portal can raise it to `block`. A finding leaves the proxy reduced by its own log encoder
  (`deploy/proxy/waflog`) to rule, classes and address; the worker logs it as
  `proxy.waf.finding` with the caller pseudonym and raises `waf.burst` when one caller has many
  (ADR 0129 step 4).
  `edge` is dual-stack, so Docker forwards visitors over IPv6 to the proxy with NAT and their
  own address reaches the rate limits; web listens on IPv4 only, so the proxy reaches it from
  that one trusted address.
  The worker probes the public address every few hours and shows the certificate's issuer,
  expiry and one finding on *System status*; a failing one is a system event. On the same cycle
  it asks the public address for `/api/v1/instance` with a nonce it stored first, and judges the
  round trip (does the name reach this installation, over https, with the proxy trusted;
  ADR 0086), shown in the *Address and proxy* part above the certificate. The superuser
  chooses the source on the *Proxy* sub-tab (ADR 0070, ADR 0129 step 2a): Let's Encrypt, or an own certificate whose key `web`
  makes in the `portal-certs` volume (a signing request for the CA; the chain comes back
  through the portal, the key never enters the database) and whose pair the entrypoint's
  watcher reloads Caddy with on change. Without the profile (`--no-tls`), a
  load balancer of the host does TLS and the source is not the portal's.
- **Bundled identity provider and internal CA (ADR 0090, 0106, 0112).** With `--profile idp` a
  Keycloak runs next to `web`; staff are managed in it from the portal (ADR 0095). In a lab
  without a public name the proxy can issue its certificates from its own certificate authority
  (`TLS_INTERNAL=true`, ADR 0112), publish the root for download on *System status*, and serve
  Keycloak under `/idp` on the same https address; the installer writes `IDP_UPSTREAM` (ADR
  0112 step 6). The route passes only the login of realm `openplanner` and its assets, keeps the
  portal's cookies from Keycloak and drops what an answer could do to the whole origin; the
  admin console is on the host's loopback (ADR 0126).
- **Every hop with personal data is encrypted, or a recorded exception (ADR 0091).** The
  exceptions are all on one host: the bundled proxy to `web` on the `edge` network (ADR 0091),
  and the hops to the bundled Keycloak from `web` and `worker` and from the proxy, and from
  Keycloak to its database `idp-db` (ADR 0125; the browser reaches the proxy over https, and
  production accepts no other http login). Each of them goes to a fixed address, on `edge` or on
  the internal network `idp-store` that only Keycloak and its database join, never to a name
  the host's resolver could answer while a container is down (ADR 0125 step 2). An own reverse proxy
  on another machine gets HTTPS from uvicorn (`WEB_TLS_CERT_FILE`, `WEB_TLS_KEY_FILE`, class B;
  the image's healthcheck follows), and *System status* warns while `FORWARDED_ALLOW_IPS` names
  another proxy and web serves no TLS. All outbound connections are listed in `docs/dataflow.md`
  (*Outbound connections and the hop to web*).
- **One image, two roles.** `web` runs `alembic upgrade head` and then uvicorn; `worker` runs
  `python -m app.jobs.worker` and starts only when `web` is healthy. Both run as uid 10001
  with a read-only root filesystem, no capabilities and `no-new-privileges`.
- **SQLite in WAL mode** on a shared volume: readers never wait; writers take
  `BEGIN IMMEDIATE`. Postgres is not a target (decided 2026-10-23).
- **Health.** `web`: `/healthz` (liveness) and `/readyz` (database). `worker`: a heartbeat file
  checked by `python -m app.jobs.healthcheck`.
- **Configuration** comes from the environment only. `ENVIRONMENT` defaults to `prod`, which
  requires `MANAGEMENT_TOKEN_KEY` and an `https` `PUBLIC_BASE_URL`.
- **Images** are built in CI, pushed to GHCR, signed keyless with cosign and carry an SBOM
  attestation (ADR 0006): the application image `ghcr.io/<owner>/<repo>` and, since ADR 0064
  step 2, the HTTPS proxy image `ghcr.io/<owner>/<repo>-proxy` from `deploy/proxy/`, both for
  every release and release candidate. A host pulls, verifies and pins both by digest
  (`.env.update`) and never builds Caddy; `docker compose` builds the proxy locally only in
  development and in `scripts/check-proxy.sh`. Hosting and backups: open point O7.
- **Updates** (ADR 0029): the worker checks the latest release every `update_check_minutes`
  (default 60) or at once after "Check now" (ADR 0067 point 7); a superuser requests an
  update or a restore in the portal; the host updater (outside the containers, with the Docker
  socket) verifies the signatures of both images, backs up, switches the pinned digests and
  rolls back on its own when the new version (web, worker or proxy) does not become healthy.
- **Releases** (ADR 0052): only a tag `vX.Y.Z` on `main` is a version; a merge to `main` only
  builds a test image. Every image carries its commit (`APP_COMMIT`), shown on `/admin/updates`.

## 5. Code structure

### Layers

```mermaid
flowchart TB
    main["app.main<br/>composition root"]

    subgraph entry [Entry points, never import each other]
        api["app.api<br/>public pages, health,<br/>agent API (sub-app)"]
        adminpkg["app.admin<br/>admin portal, RequirePermission"]
        jobs["app.jobs<br/>worker, runner, messages"]
        cli["app.cli<br/>seed-demo, checks, webhooks"]
    end

    web["app.web<br/>locale, templates, render(),<br/>navigation register, protection, error pages"]
    adapters["app.adapters<br/>db (SQL, unit of work, job queue, scope filter),<br/>smtp, oidc, clock"]
    domain["app.domain<br/>pure business rules, authorisation matrix, ports"]
    i18n["app.i18n<br/>negotiation, translator,<br/>catalogues, dates"]

    main --> entry
    api --> web
    adminpkg --> web
    jobs --> web
    entry --> adapters
    web --> adapters
    adapters --> domain
    entry --> domain
    web --> i18n
    jobs --> i18n

```

import-linter enforces these arrows in CI (ADR 0005):

- `app.domain` imports no framework and no other `app` package.
- `app.i18n` imports nothing from the rest of `app` (ADR 0004).
- The entry points (`api`, `admin`, `jobs`, `cli`) never import each other.

### Ports and adapters

```mermaid
flowchart LR
    subgraph domain [app.domain]
        service[BookingService · AdminService · ApiAccessService · UpdateService]
        ports{{"ports.py<br/>Clock · Transaction · UnitOfWork ·<br/>MessageSender · VideoProvider ·<br/>ContactCenterDispatcher · IdentityProvider ·<br/>ReleaseSource · LogDestinationSender ·<br/>AlertSender"}}
        service --> ports
    end

    clock[adapters.clock<br/>SystemClock]
    uow[adapters.db.uow<br/>SqlUnitOfWork]
    smtp[adapters.smtp<br/>SmtpMailSender]
    smsad[adapters.senders · SMS_GATEWAYS<br/>webex_connect → WebexConnectSmsSender]
    videoad[adapters.webex_meetings<br/>WebexMeetings]
    wxccad[adapters.wxcc<br/>WxccTasks · DESCRIPTOR · WXCC_INBOUND]
    ccreg[adapters.contact_centers<br/>DESCRIPTORS · INBOUND per kind]
    idpad[adapters.oidc<br/>OidcIdentityProvider]
    releasead[adapters.releases<br/>GitHubReleases]
    logad[adapters.log_senders<br/>Syslog · Splunk · Elastic · Http]
    alertad[adapters.alert_senders<br/>EmailAlertSender · WebexSpaceSender]

    clock -.implements.-> ports
    uow -.implements.-> ports
    smtp -.implements.-> ports
    smsad -.implements.-> ports
    videoad -.implements.-> ports
    wxccad -.implements.-> ports
    ccreg -.lists.-> wxccad
    idpad -.implements.-> ports
    releasead -.implements.-> ports
    logad -.implements.-> ports
    alertad -.implements.-> ports

```

A contact-center platform is data (ADR 0032): the domain names it as a `ContactCenterKind`, the
application holds one `ContactCenterDispatcher` per kind (`ContactCenterDispatchers`), and each
platform's adapter describes its routing attributes (`ProviderDescriptor`) and its inbound
webhooks (`InboundWebhook`). `adapters.contact_centers` is the one list of both; the webhook route
`/webhooks/contact-center/{kind}` and the group's routing read from it. Webex Contact Center is
the only platform today; `/webhooks/wxcc` is its older address. Where a routing or a task is
stored is decided in one place, `app/adapters/db/contact_center_rows.py`, by the expand step of
ADR 0116: for WxCC every write fills both the old `groups.wxcc_*` and `bookings.wxcc_task_id`
columns and the new `group_contact_center` table and `bookings.contact_center_*` columns, and
every read takes the old columns; the new places are read only for another kind. The next minor
switches the read order, the one after drops the old columns.

Tests replace every adapter with a fake from `tests/fakes/`. The in-memory unit of work has the
same commit and rollback behaviour as the SQL one.

### Module map

| Concern | Module |
|---|---|
| Staffing blocks (formerly opening hours, ADR 0027), groups | `app/domain/scheduling.py` |
| Slot calculation (time zones, daylight saving), the start-time grid of a run of blocks (`grid_on`) | `app/domain/availability.py` |
| Counted capacity pools: staffing as UTC segments, interval accounting (admission, start, earliest start, shortfalls; ADR 0122) | `app/domain/pool_staffing.py`, `app/domain/pool_accounting.py` |
| Persistence of a counted pool's staffing and of the pool on a slot, kept out of a service's own slot queries (ADR 0122 step 2) | `app/adapters/db/pool_staffing.py`, `app/adapters/db/legacy_slot.py` |
| The staffing screens of a counted pool: time zone, weekly blocks, exceptions, shortfalls ahead (ADR 0122 step 4; the week and exception views and inputs are shared with a service's staffing tab) | `app/domain/pool_planning.py`, `app/admin/pool_staffing_routes.py`, `app/admin/pool_staffing_views.py`, `app/admin/staffing_views.py` |
| Appointments of a flow on a counted pool: the pool's grid, admission inside the write lock, the pool slot; chosen per booking path by `Placements` (a new booking only while the rollback gate `ROLLBACK_SAFE` is open; an existing booking by its own slot); free starts computed once per scene (ADR 0122 step 5) | `app/domain/pool_booking.py`, `app/domain/pool_availability.py` |
| Bookings, contact validation | `app/domain/booking.py` |
| Book, cancel, reschedule (use cases) | `app/domain/services.py` |
| Emergency closure, bookings on hold (ADR 0024) | `app/domain/closure.py`, `app/domain/closure_service.py`, `app/admin/closure_routes.py`, `app/admin/closure_image_routes.py`, `app/web/closure_labels.py` |
| Closure scenarios (ADR 0037 §4) | `app/domain/scenarios.py`, `app/domain/scenario_service.py`, `app/admin/scenario_routes.py`, `app/adapters/db/scenarios.py` |
| Uploaded images: type from the bytes, metadata stripped, text alternative (ADR 0020, 0037 §3) | `app/domain/images.py`, `app/admin/uploads.py`, `app/adapters/db/images.py` |
| Alternative contact options (ADR 0037) | `app/domain/contacts.py`, `app/domain/contact_service.py`, `app/admin/contact_routes.py`, `app/web/contact_labels.py`, `app/web/templates/_contact_block.html` |
| Embedding on host websites: allowed origins, opt-in per group (ADR 0035) | `app/domain/embedding.py`, `app/domain/embedding_service.py`, `app/admin/embedding_routes.py` |
| Widget API `/api/v1/widget` with CORS for allowed origins (ADR 0035) | `app/api/widget_api.py`, `app/api/widget_schemas.py` |
| `<openplanner-booking>` Web Component, its script route and SRI hash, test host page (ADR 0035) | `widget/src/`, `app/api/widget_script.py`, `app/web/widget_bundle.py`, `e2e/host/` |
| Which jobs, when | `app/domain/job_plan.py` |
| Channels, reminder rules | `app/domain/channels.py` |
| Management tokens | `app/domain/tokens.py` |
| Error codes | `app/domain/errors.py` |
| Authorisation matrix, scopes (ADR 0014) | `app/domain/authorization.py` |
| Admin use cases, audit events | `app/domain/admin.py`, `app/domain/audit.py` |
| System events of the worker, exact per level, and their retention (ADR 0031) | `app/domain/system_log.py`, `app/jobs/runner.py`, `app/admin/audit_routes.py` |
| Groups, staffing blocks (add, change, split, remove), staffing exceptions, preview (admin) | `app/domain/planning.py` |
| Holiday calendars and their resolution per group (ADR 0025) | `app/domain/holidays.py`, `app/domain/holiday_service.py`, `app/admin/holiday_routes.py` |
| What leaves for Webex/WxCC, timeline, call status, join window | `app/domain/calls.py` |
| Contact-center platforms as data: kind, neutral routing, provider descriptor, task reference (ADR 0032) | `app/domain/contact_center.py`, `app/adapters/contact_centers.py`, `app/adapters/db/contact_center_rows.py` |
| Recording platform events, admin timeline and agenda | `app/domain/integration.py` |
| Creating meetings and work items (worker and direct calls) | `app/domain/call_service.py`, `app/jobs/calls.py` |
| Cap on open direct calls, place in line, usual wait (ADR 0026) | `app/domain/direct_queue.py` |
| Own queue: visible bookings, next up, claims, release, agent pseudonym (ADR 0043) | `app/domain/own_queue.py`, `app/domain/queue_service.py`, `app/admin/queue_routes.py`, `app/keys.py` |
| Skill enforcement: requirement of a booking, eligibility in the locked claim and at treatment start (ADR 0121 step 4a) | `app/domain/skills.py` (`eligibility`), `app/domain/service_flows.py` (`requirement_of`), `app/domain/work_eligibility.py` |
| Requests and work items: lifecycle, lease, start and completion in the own queue for a flow without video, the watchdog round and the deletion of the request-level record (ADR 0121 step 5) | `app/domain/service_requests.py`, `app/domain/request_work.py`, `app/domain/request_watch.py`, `app/adapters/db/service_requests.py` |
| The readiness checklist of a flow and what may be done with it (ADR 0121; its own module since step 6b) | `app/domain/flow_readiness.py` |
| Request work at the contact center: attempt, fence, reconciliation of an unknown outcome, adoption of a late task, platform events (ADR 0121 step 6b) | `app/domain/contact_center_attempts.py`, `app/domain/request_dispatch.py`, `app/jobs/calls.py`, `app/domain/integration.py` |
| Immediate intake and check-in on the pool of appointments: admission, the participant's request page, immediate work in the own queue (ADR 0121 step 7) | `app/domain/immediate_intake.py`, `app/domain/immediate_requests.py`, `app/domain/request_queue.py`, `app/api/immediate_pages.py`, `app/admin/request_queue_routes.py` |
| Updates from the admin portal: versions, requests, release check, banner, host updater (ADR 0029); live steps (ADR 0048); offline bundles (ADR 0116 point 11: the release index file `app/adapters/release_index.py`, the bundle builder `scripts/release_bundle.py`, the host side `scripts/bundle-lib.sh`) | `app/domain/updates.py`, `app/domain/update_service.py`, `app/adapters/releases.py`, `app/adapters/release_index.py`, `app/adapters/db/updates.py`, `app/adapters/db/backup.py`, `app/admin/update_routes.py`, `app/web/static/update-progress.js`, `app/cli.py`, `scripts/updater/` |
| Long data migrations in batches after a schema step, progress on the updates page, the guard of a contract migration (ADR 0116 point 8) | `app/domain/data_migrations.py`, `app/domain/data_migration_runner.py`, `app/adapters/db/updates.py`, `migrations/data_migration_guard.py`, `app/jobs/worker.py` |
| Installing and repairing a host: packages, settings files, pinned release, host updater (ADR 0050) | `scripts/install.sh`, `docs/install.md` |
| Maintenance mode: switch, cache, refusals in `RequirePermission`, disabled buttons, participant and machine-API rules, alert (ADR 0038) | `app/domain/maintenance.py`, `app/domain/maintenance_service.py`, `app/adapters/db/maintenance_state.py`, `app/admin/maintenance_routes.py`, `app/admin/frozen_forms.py`, `app/api/maintenance.py`, `app/cli.py`, `scripts/updater/` |
| Webex and WxCC adapters, encrypted tokens, webhooks (`/webhooks/webex`, `/webhooks/contact-center/{kind}`) | `app/adapters/webex_auth.py`, `webex_meetings.py`, `wxcc.py`, `webhooks.py`, `crypto.py`, `db/credentials.py`, `app/api/webhooks.py` |
| Operator commands: `register-webhooks`, `wxcc-check` probes, `wxcc-config-check` | `app/cli.py`, `app/adapters/webhook_registration.py`, `app/adapters/diagnostics.py`, `app/adapters/wxcc_config.py` |
| Operator commands: `webhooks-list`, `webhooks-reset`, `webhooks-health`; stored results | `app/cli.py`, `app/adapters/registrations.py`, `app/adapters/webhook_selftest.py`, `app/adapters/db/reports.py` |
| Verify button "Koppeling controleren" | `app/domain/checks.py`, `app/domain/integration_check.py`, `app/adapters/group_check.py`, `app/admin/check_routes.py`, `app/web/check_labels.py` |
| Simulator for platform events (not in production) | `app/domain/simulation.py`, `app/adapters/simulated_events.py`, `app/admin/simulator_routes.py` |
| Join page, direct call, webhook endpoints | `app/api/join_pages.py`, `direct_pages.py`, `webhooks.py` |
| The call page (ADR 0123): which service uses it, the guest token, the staff member's screen name, the chat beside the call, the trial call on the page | `app/domain/call_client.py`, `call_page.py`, `call_token_service.py`, `guest_access.py`, `screen_name.py`, `staff_screen_names.py`, `call_chat.py`, `call_chat_service.py`, `app/api/call_pages.py`, `call_chat_pages.py`, `app/adapters/wxcc_chat.py`, `app/web/security_policy.py`, `app/web/static/call-*.js`, `app/web/static/vendor/webex/` |
| Agenda per slot with agents and shortfalls, day and week view (ADR 0044) | `app/domain/agenda.py`, `app/domain/agenda_service.py`, `app/admin/agenda_routes.py`, `app/admin/shortfalls.py` |
| A planner's changes: move, cancel with a fixed reason, accept a shortfall (ADR 0044) | `app/domain/planner_service.py`, `app/admin/planner_routes.py` |
| Review the bookings of a wave by what they share, and cancel the chosen ones together (ADR 0160 step 2) | `app/domain/new_bookings.py`, `app/admin/new_booking_routes.py` |
| A participant's contact details on the booking page, on request and audited (ADR 0044 §2) | `app/domain/participant_contact.py`, `app/admin/call_routes.py` |
| A warning when one person does an audited thing unusually often within an hour: many changes, many requests for contact details (ADR 0044) | `app/domain/activity_alert.py` |
| Cancelling on the participant's behalf, shared by closure and planner; the planner's limits; asking to rebook and its lapse (ADR 0044) | `app/domain/booking_changes.py`, `app/jobs/runner.py` (`lapse_rebook`) |
| Rebooking assistant: which bookings of a short slot move and which slot each is proposed, same time on the nearest day first (ADR 0057) | `app/domain/rebooking.py` |
| Booking timeline, integrations page (last checks read-only) | `app/admin/call_routes.py`, `app/admin/routes.py`, `app/admin/integration_views.py` |
| OIDC login (ADR 0013) | `app/adapters/oidc.py` |
| Admin routes, permission dependency, session | `app/admin/routes.py`, `app/admin/authz.py`, `app/admin/session.py` |
| Where an admin comes back to after login, re-login or a "return to" form (`next`): the redirect guard and the allow-list of view parameters | `app/admin/return_to.py` |
| Machine API for bots: clients, credentials, tokens, scopes (ADR 0023) | `app/domain/api_clients.py`, `app/domain/api_access.py`, `app/adapters/db/api_clients.py` |
| Machine API over HTTP: token endpoint, `RequireScope`, routes, JSON errors, docs page | `app/api/agent/` |
| API clients and switches in the admin portal (superuser) | `app/admin/api_routes.py` |
| Group and planning screens, admin forms, shared page plumbing | `app/admin/group_routes.py`, `app/admin/group_staffing_routes.py` (with the pool's `pool_staffing_routes.py` on `app/admin/staffing_flows.py`), `app/admin/forms.py`, `app/admin/pages.py` |
| Admin design (fixed look, no JavaScript, ADR 0016) | `app/web/static/admin.css`, `app/admin/templates/admin/` |
| Manual and context-sensitive help (ADR 0033) | `docs/manual/`, `app/web/help.py`, `app/admin/help_routes.py`, `with_manual` in `app/admin/pages.py` |
| Generated matrix document | `app/web/authz_report.py`, `app/cli.py` (`authz-matrix`) |
| Admin structure: side navigation, top bar, object tabs (ADR 0047) | `app/web/navigation.py`, `page` and `group_page` in `app/admin/`, `docs/admin-map.md` via `app/cli.py` (`admin-map`) |
| Own overview layout: storage, rules, *Add widget* / *Edit overview* (ADR 0096) | `app/domain/overview_layout.py`, `app/adapters/db/overview_layouts.py`, `app/admin/overview_layout_routes.py`, `on_overview` in `app/web/widgets.py` |
| Readiness checklist of a group and an organisation (ADR 0047 §5) | `app/domain/readiness.py`, `app/admin/readiness_view.py`, `admin/_readiness.html` |
| List pattern: search and organisation filter shared by the admin lists (ADR 0047 §4) | `app/admin/list_search.py` |
| Tables, migrations | `app/adapters/db/models.py`, `migrations/versions/` |
| Transactions, write lock | `app/adapters/db/uow.py`, `app/adapters/db/engine.py` |
| Job queue | `app/adapters/db/jobs.py` |
| Participant pages | `app/api/booking_pages.py`, `app/api/participant.py`, `app/api/templates/` |
| Slot picker: month calendar and times (ADR 0020) | `app/api/slot_picker.py`, `app/web/static/calendar.js` |
| Organisations (superuser) | `app/domain/organisations.py`, `app/admin/organisation_routes.py` |
| Branding per organisation (O5, ADR 0041) | `app/domain/branding.py`, `app/domain/theme.py`, `app/domain/branding_service.py`, `app/web/branding.py`, `app/api/brand_assets.py`, `app/admin/branding_routes.py` |
| CSRF and rate limits | `app/web/protection.py` |
| Rendering and security headers | `app/web/templates.py`, `app/api/security_headers.py` |
| Translations and locale | `app/i18n/` |
| Messages and calendar files | `app/jobs/messages.py`, `app/jobs/calendar.py` |
| Channel settings per organisation (SMTP, SMS; ADR 0022) | `app/domain/channel_settings.py`, `app/domain/channel_service.py`, `app/admin/channel_routes.py` |
| Reminder rules and group texts (ADR 0022) | `app/domain/messaging_service.py`, `app/domain/message_texts.py`, `app/admin/message_routes.py` |
| Senders per organisation, SMS adapters per provider (ADR 0028) | `app/adapters/senders.py`, `app/adapters/sms.py`, `app/adapters/webex_connect_sms.py`, `app/adapters/smtp.py` |
| Sender domain check: SPF, DKIM, DMARC verdicts (ADR 0073) | `app/domain/mail_domain.py`, `app/domain/mail_domain_watch.py` (the worker's re-check), `app/adapters/mail_dns.py` |
| Job execution | `app/jobs/runner.py`, `app/jobs/worker.py` |
| Settings: registry, portal values with env lock, live reload, Advanced settings (ADR 0042) | `app/domain/settings_registry.py`, `app/domain/platform_settings.py`, `app/adapters/settings_report.py`, `app/adapters/live_settings.py`, `app/adapters/db/platform_settings.py`, `app/admin/settings_routes.py` |

## 6. Domain model

```mermaid
erDiagram
    ORGANISATION ||--o{ GROUP : owns
    HOLIDAY_CALENDAR ||--o{ HOLIDAY : "closes a date"
    ORGANISATION }o--o{ HOLIDAY_CALENDAR : "chooses for its groups"
    GROUP }o--o{ HOLIDAY_CALENDAR : "chooses itself (instead)"
    GROUP ||--o{ HOLIDAY_OPEN_DAY : "keeps a holiday open"
    GROUP ||--o{ SCHEDULE_RULE : "opens weekly"
    GROUP ||--o{ SCHEDULE_OVERRIDE : "changes a date"
    GROUP ||--o{ REMINDER_RULE : reminds
    GROUP ||--o{ SLOT : "has booked"
    SLOT ||--o{ BOOKING : holds
    BOOKING ||--o{ JOB : schedules
    GROUP ||--o{ CLOSURE : "closed in an emergency"
    CLOSURE |o--o{ BOOKING : "put on hold"
    BOOKING |o--o| BOOKING : "rescheduled from"
    GROUP ||--o| GROUP_CONTACT_CENTER : "routes to a contact center"
    ORGANISATION ||--o{ SKILL : "owns the catalogue (ADR 0121)"
    ORGANISATION ||--o{ CAPACITY_POOL : owns
    GROUP |o--o| CAPACITY_POOL : "legacy pool wraps its staffing"
    GROUP ||--o{ SERVICE_FLOW : "has (the service is the group)"
    SERVICE_FLOW ||--|{ FLOW_REVISION : "published as"
    FLOW_REVISION }o--o| CAPACITY_POOL : "draws on"
    FLOW_REVISION ||--o{ FLOW_REVISION_SKILL : requires
    FLOW_REVISION ||--o{ SUBJECT_FLOW : offers
    SUBJECT_FLOW ||--o{ SUBJECT_FLOW_SKILL : "requires extra"
    SKILL ||--o{ FLOW_REVISION_SKILL : ""
    SKILL ||--o{ SUBJECT_FLOW_SKILL : ""
    SKILL ||--o{ CAPACITY_POOL_SKILL : "guaranteed by"
    CAPACITY_POOL ||--o{ CAPACITY_POOL_SKILL : guarantees
    STAFF ||--o{ STAFF_SKILL : holds
    SKILL ||--o{ STAFF_SKILL : ""
    BOOKING }o--o| FLOW_REVISION : "made under (flow_id, flow_revision; NULL is the default flow)"

    ORGANISATION {
        int id
        string slug
        string default_locale
    }
    GROUP {
        int id
        string slug
        string timezone
        int slot_minutes
        int min_notice_minutes
        int horizon_days
        int dispatch_lead_minutes
        string dispatch_kind "contact_center | openplanner_queue"
        int participant_change_lead_minutes
        int queue_visible_from_minutes
        bool queue_free_pick_allowed
        int max_bookings_per_email
        string phone_mode
        string wxcc_routing_value "WxCC: still the source of truth"
        string wxcc_business_address "WxCC: still the source of truth"
        string wxcc_channel "WxCC: still the source of truth"
        string holiday_source "inherit | own"
    }
    GROUP_CONTACT_CENTER {
        int group_id
        string kind "webex_cc; written alongside, read only for another kind"
        string routing_value
        string attributes "JSON, keys from the ProviderDescriptor"
    }
    HOLIDAY_CALENDAR {
        string slug
        string name
    }
    HOLIDAY {
        date day
        string name
    }
    HOLIDAY_OPEN_DAY {
        date day
    }
    SCHEDULE_RULE {
        int weekday
        time opens
        time closes
        int capacity
        string label
        date valid_from
        date valid_to
    }
    SCHEDULE_OVERRIDE {
        date day
        time opens
        time closes
        int capacity
        string label
    }
    REMINDER_RULE {
        string channel
        int minutes_before
        bool enabled
    }
    SLOT {
        datetime start
        datetime end
        int capacity_snapshot
    }
    BOOKING {
        string status
        string name "PII"
        string email "PII"
        string phone "PII"
        string locale
        string management_token_salt
        string management_token_hash
        string guest_join_url "PII"
        string host_join_url "PII"
        string trial_join_url "PII"
        string wxcc_task_id "provider link, purged; WxCC: still the source of truth"
        string contact_center_task_id "provider link, purged; written alongside"
        string contact_center_kind
        datetime pii_purged_at
    }
    JOB {
        string type
        datetime run_at
        datetime pinned_start
        string channel
        string status
        int attempts
    }
    SKILL {
        string code "unique per organisation"
        string labels "JSON per locale"
        datetime archived_at
    }
    STAFF_SKILL {
        int staff_id
        int skill_id
        datetime granted_at
        int granted_by
    }
    CAPACITY_POOL {
        string name "unique among counted pools not archived"
        string code "counted only, unique per organisation, fixed"
        string mode "legacy_group | counted"
        int group_id "set only for legacy_group"
        datetime archived_at
    }
    SERVICE_FLOW {
        string code "unique per group"
        string state "draft | active | archived"
        bool default_appointment
        bool default_on_demand
        int current_revision "NULL until first published"
        int draft_revision "NULL when nobody is editing"
    }
    FLOW_REVISION {
        int revision
        string labels "JSON per locale"
        string intake_modes
        string interaction_kind
        int duration_minutes
        string dispatch
        string handling_action
        string completion
        bool legacy
        datetime published_at "immutable once set"
    }
```

Rules that matter for the rest of the system:

- **Capacity** is one number per opening window (a staffing block: the number of agents,
  0 to 1000, ADR 0027), because the WxCC queue assigns the agent (HANDOVER B5). A block with
  0 agents (lunch) offers no slots and no direct calls, like a gap. Touching blocks with
  agents form one *run*: the slot grid continues across their borders and a slot straddling
  a border gets the lowest agent count. A slot row is created by the first booking and
  snapshots that capacity. Later schedule edits change new slots only. When an edit moves
  the grid while bookings on the old grid lie ahead, those bookings take a place in every
  new slot they overlap, so no moment has more appointments than agents.
- **An override replaces every rule on its date.** A closed override blocks new bookings,
  even in slots that already exist.
- **Holidays come from reusable calendars** (ADR 0025): the superuser maintains them, an
  organisation chooses the ones its groups follow, a group inherits or picks its own (or
  none) and may keep single holidays open. On a date the group's own override wins, then a
  holiday closes the day, then the weekly rules apply (`app/domain/holidays.py`).
- **The dispatch lead** (`dispatch_lead_minutes`, default 5) sets when the WxCC task is
  created. The minimum notice can never be shorter than it. The participant can cancel until the
  start and move until `participant_change_lead_minutes` (default 60, ADR 0069).
- **Dispatch kind per group** (ADR 0043): `contact_center` (the WxCC task above) or
  `openplanner_queue`, where agents sign in and claim bookings in the group's own queue
  (`app/domain/own_queue.py`, `queue_service.py`). An own-queue group sends no task; both
  kinds share the participant's change rule (`Group.change_deadline`, `Group.cancel_deadline`).
- **All times are stored in UTC.** They are converted to the group's time zone only when
  rendering and parsing.

## 7. Runtime views

### Booking

```mermaid
sequenceDiagram
    autonumber
    actor C as Participant
    participant W as web (booking_pages)
    participant S as BookingService
    participant DB as SQLite
    participant K as worker (JobRunner)
    participant M as Mail provider

    C->>W: GET /g/demo
    W->>S: availability(week)
    S->>DB: read (deferred BEGIN, never blocked)
    W-->>C: slot picker
    C->>W: POST /g/demo/book (same-origin, rate-limited, honeypot)
    W->>S: book(start, contact, locale)
    S->>DB: BEGIN IMMEDIATE
    Note over S,DB: offered? capacity left? create slot,<br/>booking pending (salt + token hash), plan jobs
    S->>DB: COMMIT
    S-->>W: receipt (token, only in memory)
    W-->>C: 303 /g/demo/booked (no token, ADR 0056)
    K->>M: request to confirm + confirm link
    C->>W: GET /b/{token}/confirm: 303 to /b/m/{ref}/confirm (cookie set), then POST (same-origin)
    W->>S: confirm(token): before confirm_by? confirmed, plan jobs
    loop every poll interval
        K->>DB: claim due jobs (write lock)
        K->>DB: read booking (skip if stale)
        K->>M: confirmation + .ics + manage link
        K->>DB: done / retry (1, 5, 15 min) / failed
    end
```

### Admin login and an authorised request

```mermaid
sequenceDiagram
    autonumber
    actor A as Admin
    participant W as web (app.admin)
    participant P as Identity provider
    participant S as AdminService
    participant DB as SQLite

    A->>W: GET /admin/groups/demo (no session)
    W-->>A: 303 /admin/login?next=…
    W-->>A: page that moves on to the provider (state, nonce, PKCE S256)
    A->>P: sign in
    P-->>A: 302 /admin/callback?code&state
    A->>W: callback
    W->>P: token exchange (code + verifier)
    W->>W: verify ID token (JWKS, alg allow-list, iss/aud/nonce/exp)
    W->>S: record_login(principal)
    S->>DB: audit event per organisation/group + admin profile
    W-->>A: fresh session cookie, 303 next
    A->>W: GET /admin/groups/demo
    W->>S: authorize(principal, group.view, demo)
    S->>S: decide() on the matrix
    alt allowed
        W-->>A: page, menu and buttons from can()
    else denied
        S->>DB: audit event (denied, reason)
        W-->>A: 403 "Geen toegang" inside the portal
    end
```

### Login through an organisation's own identity provider (ADR 0083)

```mermaid
sequenceDiagram
    autonumber
    actor A as Admin
    participant W as web (app.admin)
    participant R as IdentityProviderService
    participant O as Organisation provider
    participant P as Platform provider

    A->>W: GET /admin/login
    W->>R: offers_choice() (host switch on, a provider with a routing domain)
    W-->>A: page "work e-mail address or user name"
    A->>W: POST /admin/login (address)
    W->>R: login_provider(address): reserved suffix? routing domain? longest wins
    alt domain of an organisation provider
        W-->>A: page that moves on to O (state, nonce, PKCE, login_hint)
        A->>O: sign in
        O-->>A: 302 /admin/callback?code&state&iss
        A->>W: callback (pending login bound to O)
        W->>O: token exchange (private_key_jwt or client secret)
        W->>W: iss (RFC 9207) and ID token iss = O's pinned issuer
        W->>R: identity_refusal(email, email_verified): on O's own verified domain?
        W->>W: resolve entitlements confined to O's organisation
    else platform suffix, unknown domain or a user name
        W-->>A: page that moves on to P (login_hint), the ordinary login
    end
    W-->>A: session recording its provider
    Note over W,R: every request: the session's provider still on and allowed, else the session ends
```

The worker re-checks the TXT record of every routing domain (`DomainWatch`); a lost record
keeps routing for the grace period and then lapses. A fresh login and the logout go to the
session's own provider.

Listings never ask "may I see this row?" one by one: the matrix turns the permission into a
`Scope`, and the SQL adapter filters with it. A test checks exhaustively that the scope and the
single decision never disagree.

Behind the filter sits a second lock (ADR 0138 point 6), independent of it. Every request and
job carries a tenant context (`app/domain/tenant_context.py`): unbound at the edge, narrowed to
the principal's organisations after an allowed decision, *platform* for the superuser and the
worker's housekeeping. Three SQLAlchemy events in `app/adapters/db/tenant_lock.py` check every
row a select returns, an update or delete touches and an insert or flush writes, through each
table's link to its organisation (derived from the metadata). A row of another organisation
stops the statement with `tenant_boundary`, answered as not found; the edge then writes the
security event `tenancy.boundary` (`record_breaches` in `app/domain/security_log.py`). Reads that cross
organisations by design (the process-wide caches, the configuration document, the reference
checks that refuse another organisation's skill or pool) declare themselves with
`platform_work()`.

A change (WP7b) adds two steps to the authorised request: the route needs a login of at most
60 minutes (ADR 0015), and `PlanningService` authorises again before it validates the whole
schedule, writes and audits in one locked transaction.

### What happens to one booking over time

```mermaid
flowchart LR
    pending(["booked, awaiting<br/>confirmation (ADR 0056)"]) --> ask["request to confirm now,<br/>reminders over the window"]
    ask --> answered{"confirmed before<br/>confirm_by?"}
    answered -->|yes| book
    answered -->|no| lapse["cancelled at confirm_by,<br/>lapse mail, purge + 24h"]
    book(["confirmed"]) --> confirm["create video room<br/>send confirmation<br/>now"]
    confirm --> remind["reminders<br/>per group rule<br/>e.g. T-24h"]
    remind --> lock["T-change lead<br/>moving closes, cancelling<br/>stays open (ADR 0069)"]
    lock --> kind{"dispatch kind<br/>(ADR 0043)"}
    kind -->|contact center| due{"T-dispatch lead:<br/>group in fallback?<br/>(ADR 0082)"}
    due -->|no| dispatch["WxCC task created"]
    due -->|"yes: job skips<br/>(reason fallback)"| claim
    dispatch -->|"fails for good after the retries,<br/>dispatch_fallback = own_queue"| claim
    kind -->|own queue| claim["visible in the queue,<br/>an agent claims it<br/>(fallback: flagged Terugval)"]
    dispatch --> meeting(["call from start to finish;<br/>no change from the start"])
    claim --> meeting
    meeting --> purge["slot end + 24h<br/>or the shorter period (ADR 0149)<br/>purge PII"]

    cancel(["cancelled"]) --> cend["mark WxCC task cancelled (v2)<br/>then End Task (v1), ADR 0021<br/>delete meeting"] --> cmail["cancellation mail"] --> cpurge["cancel + 24h<br/>or the shorter period (ADR 0149)<br/>purge PII"]

    hold(["suspended<br/>(emergency closure)"]) --> hmail["notice mail<br/>now"]
    hmail --> resolve{"moved, reinstated<br/>or cancelled?"}
    resolve -->|yes| book
    resolve -->|no| hpurge["earlier of closure end + 30 days<br/>and slot end + maximum (ADR 0102)<br/>purge PII"]

```

Every job that is tied to a start time stores that start (`pinned_start`). On run it does
nothing if the booking is no longer confirmed, its start changed, or its data was purged.
Cancelling or moving a booking replaces its pending jobs in the same transaction, including
deleting its meeting.

### A call: meeting, work item, agent and participant

```mermaid
sequenceDiagram
    autonumber
    actor C as Participant
    participant O as OpenPlanner
    participant W as Webex Meetings
    participant X as WxCC
    actor A as Agent

    O->>W: create meeting on behalf of the group's host (job, or at once for a direct call)
    W-->>O: meeting id, join link
    O-->>C: email with OpenPlanner join link
    O->>X: work item: reference, first name, start, meeting link (T-5, or now)
    X-->>O: task id
    X->>A: offer work item (flow routes on openplannerGroup)
    A->>X: accept
    X-->>O: webhook task:connected (signed)
    A->>W: open meeting link in the Webex app, cohost
    C->>O: GET /b/m/{ref}/join/go (participant cookie)
    O-->>C: 303 to the Webex link
    C->>W: join in the browser, waits in the lobby
    W-->>O: webhooks: started, host joined, guest joined (signed)
    A->>W: admit participant
    W-->>O: webhook: meeting ended
```

Every arrow back into OpenPlanner becomes a timeline event and updates the booking's call
status; the agenda in the admin portal shows it per day.

### A call in our own page (ADR 0123)

A service whose `join_client` is `embedded` keeps the participant on our page: the vendored
Webex Meetings SDK (`app/web/static/vendor/webex/`) runs in the browser on one route, under its
own content security policy and the only browser permissions for camera, microphone and screen
capture (`app/web/security_policy.py`). The meeting, the work item and the staff member's side
are those of the previous view; only the participant's way in changes.

```mermaid
sequenceDiagram
    autonumber
    actor C as Participant
    participant O as OpenPlanner
    participant W as Webex Meetings
    participant X as WxCC
    actor A as Staff member

    C->>O: GET /b/m/{ref}/call (participant cookie)
    O-->>C: call page, own CSP, SDK file from our host
    C->>C: device check in the browser (nothing sent)
    C->>O: POST /b/m/{ref}/call/token (same origin, join window, budget per booking)
    O->>W: mint a guest: pseudonymous subject, first name or the organisation's word
    W-->>O: guest token, accepted until
    O-->>C: token and the meeting's guest link (never stored)
    C->>W: SDK joins the meeting, waits in the lobby
    A->>W: admit participant
    W-->>C: picture and sound both ways (WebRTC)
    opt the service chose the chat (task kind conversation)
        C->>O: POST /b/m/{ref}/call/chat
        O->>X: append the message to the conversation task
        X-->>O: signed delivery: the staff member's message
        C->>O: GET /b/m/{ref}/call/chat?since=… (poll)
    end
    W-->>O: webhook: meeting ended
```

The Service App that mints the guest is the organisation's own when its Webex connection is
complete, the installation's otherwise; the same choice decides which check the gate of point 17
reads (`GuestChecks.of`). The chat's text is personal data: it is on the list of
`app/domain/privacy.py` and the booking's purge deletes it.

### Log destinations (ADR 0085)

```mermaid
flowchart LR
    line["log line (JSON, masked)<br/>structlog or stdlib"] --> tap{"line tap"}
    event["audit / system / security event<br/>after commit (EventSink)"] --> tap
    diag["diagnostic event<br/>(never to stdout)"] --> tap
    line --> stdout["stdout (always)<br/>json-file, rotated"]
    event --> stdout
    tap --> filter{"accepts(destination)?<br/>level · category · opt-ins"}
    filter --> queue["bounded queue per destination<br/>and process, drop oldest"]
    queue --> sender["sender task: batch, timeout,<br/>backoff, drop hopeless batch"]
    sender -->|"syslog TLS/TCP/UDP · Splunk HEC ·<br/>Elastic _bulk · HTTP NDJSON"| platform[(log platform)]
    sender --> status["counters and reason<br/>log_destination_status"]
    status --> screen["Platform → Log destinations"]
    kill["LOG_SHIPPING_ENABLED=false<br/>(host)"] -.stops.-> sender
```

Web and worker each run one shipper. It reads the enabled destinations (with their opened
credentials) every 15 seconds, so a change in the portal reaches both without a restart, and
reports its counters every 30 seconds. Delivery never runs in a request or a job.

### Health, alerts and the fallback (ADR 0082)

```mermaid
flowchart LR
    events[("system events<br/>audit_events")]
    req["integration.request<br/>(OpenPlanner's own calls)"] --> watch["IntegrationHealthWatch<br/>health per organisation<br/>and platform"]
    check["group check:<br/>probe work item"] -->|"failed: wxcc.probe.*"| watch
    recon["TaskReconciler:<br/>read_task on stale tasks"] -->|"integration.webhooks_missing"| events
    watch -->|"integration.health"| events
    watch -->|"WxCC down, or ok again"| fb["FallbackService.sweep<br/>(per group, dispatch_fallback)"]
    job["dispatch job failed for good"] --> fbq["FallbackService:<br/>booking to the own queue"]
    fb -->|"dispatch.fallback on, off"| events
    other["failed jobs, worker heartbeat,<br/>certificates, storage, ..."] --> events
    events --> rules{"ALERT_RULES and SIGNAL_RULES:<br/>open alerts"}
    rules --> portal["portal: banner, pop-ups,<br/>overview (ADR 0061)"]
    rules --> notifier["AlertNotifier (worker)<br/>once per streak, again after<br/>alert_repeat_hours; a signal only<br/>when it happened again"]
    notifier --> senders{{"AlertSenders: one AlertSender<br/>per target"}}
    senders -->|email| mail["EmailAlertSender<br/>organisation's mail channel"]
    senders -->|webex_space| bot["WebexSpaceSender<br/>bot token, POST /v1/messages"]
    notifier -.->|"delivery failed"| failed["alert.delivery_failed<br/>(never an alert itself)"]
    check["RecipientCheck: test alert with a link,<br/>asked again before the period ends (ADR 0162)"] --> senders
    check -.->|"link, then a button"| confirmed["/alerts/confirm/{token}<br/>alert.recipient_confirmed"]
    held["HeldChangeWatch: a heavy change waits,<br/>message with a stop link (ADR 0162)"] --> senders
    held -.->|"link, then a button"| stopped["/alerts/stop/{token}<br/>heavy_change.stopped"]
    fb --> poster["BotSpacePoster: team space<br/>group in fallback, queue link"]
    fbq --> poster2["BotSpacePoster: one line<br/>start time, first name, queue link<br/>(never the host join link)"]
```

A *heavy change* (ADR 0162 step 4) goes through one gate, `wait_for_approval` in
`app/admin/approval_gate.py`. When the installation chose who approves, the request is sealed in
`held_changes` and the page *Approvals* takes over. After the approval `replay` sends the same request
through the portal's own router once more, so the route decides again about rights, login and input.

A *signal* (ADR 0156) is an event without an end: many contact details by one person, a refused
read of another organisation's data, an attack burst, or a protection somebody weakened (ADR 0162,
`app/domain/protection_watch.py`; whoever may stop getting the alerts also gets a last message, `app/domain/alert_farewell.py`). It stays an open alert for
`signal_open_hours` after it last happened, and goes to the platform's targets when no target of
its organisation takes it or can deliver it. A wave of bookings (ADR 0160,
`app/domain/booking_wave.py`) is a lasting condition with an end of its own, and takes the same
way to the platform's targets.

The health is derived only from requests OpenPlanner made itself and from its own checks, never
from an inbound webhook, so a crafted webhook cannot start or end a fallback. An alert carries
codes, slugs, times, a count, the version and a portal link; the only participant field that
leaves is the first name in the team's own Webex space during a fallback (`docs/dataflow.md`).

### Maintenance mode (ADR 0038)

```mermaid
flowchart LR
    switch["maintenance_state row<br/>(portal, CLI, updater)"] --> status
    env["MAINTENANCE_MODE<br/>(environment, no DB read)"] --> status
    status{"on?<br/>cache ≤ 5 s"}
    status -->|admin GET| read["every page readable<br/>bar + disabled buttons"]
    status -->|admin POST| authz["RequirePermission:<br/>matrix, then<br/>decide_in_maintenance"]
    authz -->|"integrations, updates, switch,<br/>'Koppeling controleren'<br/>(superuser only)"| allowed["change"]
    authz -->|anything else| refused["503 'alleen lezen'<br/>audit maintenance.refused"]
    status -->|participant form or write| page["503 + Retry-After<br/>maintenance page, contact block"]
    status -->|machine-API write| api["503 {error: maintenance}"]
    status -.->|never asked| open["webhooks, join pages, health,<br/>worker jobs incl. purge_pii"]
```

The host updater switches maintenance on before its backup and off after a healthy result, a
rollback or a restore; a failed update leaves it on. The worker reports maintenance that is on
longer than `MAINTENANCE_ALERT_HOURS` as the system event `maintenance.overdue`.

### Booking status

```mermaid
stateDiagram-v2
    [*] --> pending_confirmation: book (ADR 0056)
    pending_confirmation --> confirmed: confirm by email link
    pending_confirmation --> cancelled: lapse at confirm_by, or "this was not me"
    confirmed --> cancelled: cancel (before the dispatch lead)
    confirmed --> cancelled: reschedule (old booking; a new one is confirmed)
    confirmed --> completed: after the call (WP6)
    confirmed --> no_show: task not picked up (O2)
    confirmed --> suspended: emergency closure (ADR 0024)
    suspended --> confirmed: reinstate (closure over, before the dispatch lead)
    suspended --> cancelled: cancel, or move (a new booking is confirmed)
    cancelled --> [*]
    completed --> [*]
    no_show --> [*]
```

### Job status

```mermaid
stateDiagram-v2
    [*] --> pending: planned in the booking transaction
    pending --> running: claimed (write lock)
    running --> done: executed or skipped as stale
    running --> pending: failure, retry after 1, 5, 15 min
    running --> failed: fourth failure
    running --> pending: claim older than 10 min (worker crashed)
    pending --> [*]: replaced by cancel or reschedule
```

## 8. Security architecture

```mermaid
flowchart LR
    subgraph internet [Internet, untrusted]
        browser([Browser])
        bot([Bot / attacker])
    end

    subgraph edge [Edge]
        proxy["Caddy proxy<br/>TLS, auto-renewal, body limit<br/>to web: http on one host,<br/>https with WEB_TLS_CERT_FILE"]
    end

    subgraph app [Application, trusted]
        mw[Security headers<br/>CSP, HSTS, COOP/COEP/CORP,<br/>Permissions-Policy]
        prot[require_same_origin<br/>rate limits, honeypot]
        pages[Booking pages]
        domain[Domain rules<br/>validation, error codes]
        db[(SQLite<br/>PII only in bookings)]
    end

    subgraph ext [Third parties]
        smtp[Mail provider]
        wxcc[WxCC]
        webex[Webex Meetings]
        logs[Log platform]
    end

    browser --> proxy --> mw --> prot --> pages --> domain --> db
    bot -. blocked .-> prot
    domain -. via worker .-> smtp
    domain -- first name + meeting link only --> wxcc
    domain -- group name + times only --> webex
    domain -- guest: pseudonym + first name --> webex
    domain -. masked lines only, TLS .-> logs
    wxcc -- signed webhooks --> pages
    webex -- signed webhooks --> pages

```

| Control | Where | Reference |
|---|---|---|
| Strict response headers: CSP without scripts, HSTS, frame denial, COOP/COEP/CORP, Permissions-Policy | `app/api/security_headers.py`, `app/web/templates.py` | threat model |
| CSRF through Fetch Metadata (`Sec-Fetch-Site`), with an Origin fallback, behind `SameSite=Lax` | `app/web/protection.py` | threat model, *Browser model* |
| Authentication paths (admin OIDC, bot `client_credentials`, participant link): strength, withdrawal, what lies with the IdP | `app/admin/`, `app/api/agent/` | `docs/authentication.md` |
| Rate limits (10 writes/hour, 60 reads/minute) and a honeypot field | `app/web/protection.py`, `booking_pages.py` | CLAUDE.md |
| Management tokens: 256 bits, HMAC-derived, only the salt and hash stored | `app/domain/tokens.py` | ADR 0011 |
| No PII in logs (masking processor and semgrep rule), errors, URLs or jobs | `app/logging.py`, `.semgrep/` | CLAUDE.md |
| Audit events shipped after commit as `log_type: audit` lines; security events deduplicated | `app/adapters/event_sink.py`, `app/domain/security_log.py` | ADR 0034 |
| One event schema (`openplanner.event/3`) for audit table and log lines; a trace id per request and job, set by the server only | `app/domain/event_schema.py`, `app/domain/event_context.py`, `app/api/trace.py` | ADR 0040 |
| Authorisation matrix: one `RequirePermission` per admin route, scoped SQL, audit of denials and logins | `app/domain/authorization.py`, `app/admin/authz.py` | ADR 0014 |
| OIDC with PKCE, nonce, asymmetric algorithms only; RP-initiated logout | `app/adapters/oidc.py` | ADR 0013 |
| Encrypted, write-only integration secrets | WP7 | ADR 0008 |
| Machine API: off by default (environment and superuser switch), OAuth client credentials, hashed secrets and 10-minute opaque tokens, one `RequireScope` per route, per-client grant and network allow-list, no personal data | `app/api/agent/`, `app/domain/api_access.py` | ADR 0023 |
| Signed images, SBOM, image and dependency scanning | CI | ADR 0006 |

Every key and algorithm, with where it lives, who can read it and how it is rotated and
destroyed, is in [`docs/cryptography.md`](cryptography.md) (ADR 0094).

### Shared trust boundaries

One installation serves one data controller (BP-4) and, inside it, any number of organisations.
These items are shared by all organisations of an installation; the separation between
organisations is application logic (scope in SQL), not physical:

```mermaid
flowchart LR
    subgraph shared [Shared by every organisation of one installation]
        su[Superuser]
        host[Host: Docker, volume, .env]
        keys[MANAGEMENT_TOKEN_KEY<br/>SETTINGS_ENCRYPTION_KEY]
        dbs[(One database)]
        cisco[One Webex Service App<br/>One WxCC org]
        smtpfb[SMTP fallback from env]
    end
    subgraph own [Per organisation, in the shared database]
        cfg[Settings, texts, branding, IdPs]
        sec[Own SMTP and SMS secrets]
        data[Groups, slots, bookings]
    end
    shared --> own
    ctrl[A second data controller] -. needs its own installation .-> shared
```

When an organisation needs an installation of its own is in `docs/threat-model.md`, section
*Shared trust boundaries*.

The STRIDE analysis per flow, with a test for every abuse case, is in
`docs/threat-model.md`.

### The call page before production (ADR 0123 point 18)

On a production installation the call page stays off in the code until the host sets
`EMBEDDED_CALL_PRODUCTION_ALLOWED` (class B, ADR 0123 step 2c). The host does that only once the
organisation holds the answers below in writing; `docs/runbook.md` says what to keep with the
change record. State on 2026-12-20:

| # | Condition | State | Who closes it |
|---|---|---|---|
| 1 | The supplier's licence for the published SDK package, and whether a page may leave the supplier's name out | licence settled (product owner, 2026-12-19; the exception in `docs/dependencies.md`); leaving the name out still open | the organisation, with the supplier's written answer |
| 2 | The licence and cost of guests | settled: guests under the organisation's host account are allowed (product owner, 2026-12-19) | done |
| 3 | The DPIA updated for what the SDK may send to the supplier (point 16) | open | the organisation's privacy officer, from `docs/dataflow.md` |
| 4 | The contact center's retention and deletion of chat transcripts, known and in the DPIA, before chat is used | open | the organisation, with the contact center's answer |
| 5 | The manual accessibility pass with screen readers (step 8b) in `docs/a11y-audit.md`, before a service hides the supplier's app | open | a tester on NVDA with Firefox and VoiceOver with Safari |
| 6 | A guest's token can do more than join: the supplier denies messaging to these guests and the lab shows it holds, or the organisation accepts the risk in writing | open | the supplier, or the organisation in writing |

A test installation is not held: it shows the switch with what production would refuse.

## 9. Privacy

- **Personal data:** name, email, phone, guest and host join URL. These live only in
  `bookings`; jobs, slots and logs hold IDs.
- **Purge:** the `purge_pii` job sets them to NULL at slot end + 24 h, or 24 h after a
  cancellation. An organisation may choose a shorter period (`personal_data_retention_hours`,
  1 to 24 h); the worker's deletion round (`app.domain.deletion_round`, every five minutes) then
  brings the job forward (ADR 0149). A booking on hold by an emergency closure keeps them until it is resolved, at
  most the earlier of 30 days after the closure ends and `closure_max_retention_days` after its original slot, also under an open closure (ADR 0024, 0102). The nightly sweep (`app.domain.retention_sweep`, run by worker housekeeping) purges what the job
  missed and alerts on a backlog older than 48 h.
- **What leaves the system:** mails carry the first name, date, team and the management link;
  the calendar file carries no personal data. WxCC will receive only the first name and the
  host link.
- **The management page** shows no contact details, so a forwarded link reveals only the
  appointment.
- The DPIA input is in `docs/dataflow.md`.

## 10. Quality assurance

```mermaid
flowchart LR
    pr([Pull request]) --> lint[ruff incl. docstrings<br/>mypy strict<br/>import-linter<br/>jscpd]
    pr --> tests["pytest: domain/i18n coverage ≥ 90%<br/>overall ≥ 75%; migrations up/down"]
    pr --> sec[bandit, semgrep,<br/>pip-audit, licenses,<br/>gitleaks]
    pr --> image[hadolint, trivy,<br/>schemathesis, SBOM + grype]
    pr --> a11y[Playwright keyboard flow,<br/>axe, Lighthouse ≥ 95]
    lint & tests & sec & image & a11y --> review{human review}
    review --> main([merge to main])
    main --> zap[OWASP ZAP baseline]
    main --> mut[mutmut: every critical<br/>module ≥ 90%]
    zap & mut --> publish[build, push to GHCR,<br/>cosign sign, SBOM attest]
```

A schema change of a release is proven against data an older image wrote (ADR 0116 point 7):
the upgrade fixture goes through `alembic upgrade head`, back and up again, with the invariants
of `app/adapters/db/upgrade_fixture.py`. For the services-and-flows train this runs in
`tests/test_upgrade_train.py` from revision 0108, and `tests/test_service_flows_compatibility.py`
keeps the compatibility matrix and the gate checklist true to the code.

Per work package the plan is reviewed (`/plan-eng-review`) and the diff is checked with the
repository's `pre-pr-review` skill before the PR (`docs/skills.md`).

## 11. Decisions

| ADR | Decision |
|---|---|
| 0001 | Record decisions as numbered ADRs |
| 0002 | Runtime layout: web migrates, worker heartbeat, health endpoints, deny-by-default headers |
| 0003 | certifi (MPL-2.0) as the only license exception |
| 0004 | Self-contained i18n module: Dutch default, browser detection, admin overrides |
| 0005 | Modularity and docstrings, enforced in CI |
| 0006 | Test tooling outside the runtime; images signed with cosign |
| 0007 | WxCC tasks through the Tasks API (no dedicated Webex Connect) |
| 0008 | Integration secrets in the admin UI, encrypted and write-only |
| 0009 | Channels as data, reminder rules, templates as text blocks |
| 0010 | Live meeting status for group admins (aggregates only) |
| 0011 | Management tokens derived from a per-booking salt and a server key |
| 0012 | Claude Code merges only on explicit instruction of the product owner, with green CI |
| 0013 | Admin login with OIDC (PingFederate; Keycloak in development), httpx + PyJWT |
| 0014 | The authorisation matrix as the single source of rights |
| 0015 | Admin changes need a recent login (60 minutes) |
| 0016 | Admin forms without JavaScript; HTMX only where it adds something |
| 0017 | Video calls through the Webex Meetings API (cohost for staff, lobby for guests) |
| 0018 | Dispatch to WxCC as work items (Create Task API v2) |
| 0019 | Direct video call ("now") per group |
| 0020 | Participant calendar as progressive enhancement; branding through tokens |
| 0021 | Ending the work item of a cancelled booking |
| 0022 | Message channels per organisation, SMS through Webex Connect, editable texts |
| 0023 | Machine API for contact-center bots: OAuth client credentials, off by default, no personal data |
| 0024 | Emergency closure: appointments on hold, participants informed, no deletion |
| 0025 | Reusable holiday calendars with overrides per organisation and group |
| 0026 | Cap on open direct calls per group; queue feedback from our own data |
| 0027 | Staffing blocks with an agent count, including zero, instead of opening hours |
| 0028 | Provider-neutral SMS gateway; Webex Connect as one adapter |
| 0029 | Updates started from the admin portal, carried out by a signed-image host updater with rollback |
| 0030 | HTTPS with free, automatically renewed certificates (Caddy, Let's Encrypt) |
| 0031 | Audit log exact per role level, with system events of the worker for troubleshooting |
| 0032 | Provider-neutral contact-center integration (proposed; renumbered from 0021) |
| 0033 | Context-sensitive help: one Markdown manual, shown on GitHub and in the portal, (i) per field |
| 0034 | Audit events also on the log stream for an external log platform such as Splunk |
| 0085 | Log destinations in the portal (syslog, Splunk, Elastic, HTTP), a trace level, a host kill switch |
| 0035 | Embedding as a Web Component with a CORS allow-list per organisation; no iframes |
| 0036 | Scaling envelope of one VM with SQLite, triggers and seams for the step beyond |
| 0037 | Closure page: prepared scenarios, structured alternative contact options, an image with alt text |
| 0038 | Maintenance mode for the whole installation: data frozen, integrations open for the superuser |
| 0039 | Adjustable roles within fixed bounds (superuser only), and a read-only auditor role |
| 0040 | Standard event schema, log levels, role tags, CSV export and storage limits (log rotation, SQLite space reclaim, disk watch) |
| 0041 | Extended branding: allow-listed tokens with contrast checks, own WOFF2 fonts, header styles, theme file; no free CSS |
| 0043 | Dispatch option per group: contact center or OpenPlanner's own queue (claim by agents, optional calendar invite to a group address) |
| 0044 | Planner: group agenda with shortfalls; move, ask to rebook, cancel or accept per booking (`bookings.manage`) |
| 0048 | Live progress of updates: the host updater reports each step, the updates page polls a fragment |
| 0050 | One host installer that installs, repairs and re-checks a host; one layout under `/home/<user>/openplanner` |
| 0056 | A participant confirms a new booking by email link; it holds its place until `confirm_by`, then lapses |
| 0057 | Rebooking assistant: propose a new time for the excess of a short slot, held until the participant confirms |
| 0042 | Settings layers: code default, admin portal, environment lock |
| 0045 | Dedicated Webex site and an enforced meeting policy |
| 0046 | Staff directory: just-in-time records from OIDC, optional SCIM 2.0 provisioning |
| 0047 | Admin information architecture: scope, object, tab, and one navigation register |
| 0049 | Role and scope paired in one claim value |
| 0051 | Dependency currency: every module tracked, deprecations fail the build |
| 0052 | Releases, version numbers and knowing what runs |
| 0053 | Security events for attacks on public entry points |
| 0054 | OpenPlanner is EUPL-1.2, contributions under a contributor licence agreement |
| 0055 | Configurable booking form fields with validation and a PII tag |
| 0058 | A fast lane on the pull request, the full lane in the merge queue |
| 0059 | Release candidates on every merge, and an update channel per installation |
| 0060 | Product logo: the open-slot mark |
| 0061 | Live overview with widgets |
| 0062 | Personal overview layout |
| 0063 | Showing personal data in the admin portal |
| 0064 | HTTPS by default: the certificate watched, shown, replaceable and tested end to end |
| 0065 | Webex's reason on the timeline and in the chain; the group check schedules a probe meeting |
| 0066 | Bookings per email address |
| 0067 | Version management in the portal: channel, chosen version, history |
| 0068 | Troubleshooting per booking: requests, versions, retries and the worker in the group check |
| 0069 | The participant cancels until the start and moves until a lead per group |
| 0070 | The certificate source of the bundled proxy, managed by the superuser in the portal |
| 0071 | A trial call on Webex ahead of the appointment |
| 0072 | Direct calls per staffing block, live status for participant and agent, visible failures |
| 0074 | Organisation text overrides: allow-listed participant-page and message texts per organisation and locale |
| 0073 | Email deliverability: sender domain check, system mail headers |
| 0075 | Browser-direct join link per group |
| 0076 | Participant journey: trial call events, the page sent to |
| 0077 | Terminology: participant, and organisation names for staff functions |
| 0078 | Build work merges on green; decisions and releases wait for the product owner; audit before a minor release |
| 0079 | The release is a workflow: release PR, audit and tag by dispatch |
| 0080 | Page width: two classes, declared in the register |
| 0081 | Subjects and routing attributes next to the group (accepted, not built) |
| 0082 | Contact-center verification, health, alerts and a fallback per group (built) |
| 0083 | Identity providers per organisation, chosen by email domain |
| 0084 | Everything an admin creates can be changed, archived or deleted |
| 0086 | The public address and the reverse proxy: visible, verified end to end |
| 0087 | The public website: static, built from the repository |
| 0088 | The decision gate judges the merge group too |
| 0089 | Configuration package (SQLite export and import; the import side is replaced by ADR 0099) |
| 0090 | A bundled identity provider (Keycloak) for test and lab installations |
| 0091 | Every hop that carries personal data is encrypted, or a recorded exception |
| 0092 | Uploads are validated by structure, not by a virus scanner |
| 0093 | The management link is exchanged for a participant cookie |
| 0094 | A cryptographic inventory, and key rotation without loss |
| 0095 | Staff and roles of the bundled identity provider, managed in the portal |
| 0096 | Overview widgets chosen by the admin (accepted, step 1 built) |
| 0097 | The OIDC issuer is pinned |
| 0098 | Admin sessions held on the server |
| 0099 | Configuration as a JSON document with plan and apply (domain, adapter, host commands, portal, API and installer are built; the SQLite import is removed in the next release) |
| 0100 | Admin login requires a second factor, shown by the identity provider |
| 0101 | Sub-tabs on a side-navigation entry; Advanced settings in three |
| 0102 | Retention: open closures, back-ups, and what remains after a purge |
| 0103 | Self-describing log lines and a register of actions |
| 0104 | The approval label counts only from an administrator |
| 0105 | A Participants tab on the organisation |
| 0106 | The bundled identity provider by default, user names under a platform suffix |
| 0107 | Release tags come only from the release app |
| 0108 | Public images for minor and major releases (built; every release since ADR 0116 step 6) |
| 0109 | The guardrails are watched against a baseline |
| 0110 | The website reads its releases live and lists no ADRs |
| 0111 | The website is served by GitHub Pages and published at minor releases |
| 0112 | An internal certificate authority for labs; the bundled identity provider behind the proxy |

What is built of each decision is not kept here: it is in `docs/adr-status.md` (checked against the code) and in the *Build status* of the ADR itself.

## 12. Status and roadmap

| Work package | Content | Status |
|---|---|---|
| WP1 | Skeleton, CI, containers, logging, health | done |
| i18n core | Language module, home page | done |
| WP2 | Domain, persistence, write lock | done |
| WP3 (slice 1) | Participant pages, mail, worker, demo | done |
| WP3b | Participant pages: month calendar grid, modern layout, branding (O5) | done |
| WP3c | Embeddable widget (Web Component, same tokens; ADR 0035, backlog EM-1 to EM-5) | done |
| WP4 | SMS reminders, message editors | done (ADR 0022) |
| WP5 | Webex Meetings, join page, live status (O1: Meetings API) | done |
| WP6 | WxCC work items, task events, direct call (O9) | done (O2 follow-up open) |
| WP6+ | Direct calls: cap per group, place in line and usual wait (ADR 0026); WxCC live queue statistics later | done (live statistics planned) |
| WP7a | Admin portal login, authorisation matrix, audit log | done |
| WP7b | Groups, opening hours, exceptions and capacity in the admin portal | done |
| WP7b+ | Organisations (create, rename, default language) for the superuser | done |
| ADR 0032 | Provider-neutral contact-center routing (migration off the `wxcc_*` columns; backlog CC-0 to CC-6) | planned |
| ADR 0029 | Updates from the admin portal: hourly release check, banner, host updater with rollback | done |
| ADR 0048 | Live update progress: steps reported by the host updater, shown live on the updates page | done |
| ADR 0052 | Releases and version numbers: rules, release PR plus tag, tag check in CI, commit in every image | done |
| ADR 0031 | Audit log per role level with system events (job outcomes), filters, 90-day retention | done |
| ADR 0033 | Manual and context-sensitive help: 36 topics in Dutch and English; five admin pages still without one (new group, group overview, a booking, move during a closure, organisation closure) | in progress |
| WP7b+ | Reusable holiday calendars (superuser), choice per organisation and group | done |
| WP7c–d | Texts and reminders, encrypted channel settings (ADR 0022); organisation-wide text overrides (ADR 0074); global overrides and `.po` import/export | partly done |
| WP8 | Purge sweep and alerting (sweep and backlog alert done), audit retention | partly done |
| WP9 | Hardening, pentest, accessibility audit (O10) | planned |
| ADR 0034 | Audit events to an external log platform (backlog AU-1 to AU-4) | done (AU-3, the client's security review, is open) |
| ADR 0036 | Scaling seams and measurements (backlog SC-1 to SC-5) | proposed; nothing built |
| ADR 0037 | Closure page with scenarios, contact options and image (backlog CB-1, CL-1 to CL-5) | done (CB-1, CL-1 to CL-5) |
| ADR 0038 | Maintenance mode (backlog MM-1 to MM-5) | done |
| ADR 0039 | Rights: (1) auditor role, reach, matrix page text; (2) retention overview; (3) custom roles within bounds | done |
| ADR 0040 | Logging and storage: step 1 rotation, reclaim and disk watch; steps 2–4 schema and levels, filters and CSV export, diagnostic mode and retention | done (parts 1–4) |
| O11 step 1 | Machine API for the WxCC AI Agent: clients, OAuth, scopes, free times, superuser page (ADR 0023) | done |
| O11 step 2 | Change requests by phone number, confirmed by the participant by email/SMS (ADR 0023) | planned |
| ADR 0121, 0122 | Services, named flows, skills and shared capacity pools: steps 0 to 8 built (step 8: the compatibility matrix and the upgrade and rollback proof, `docs/service-flows-compatibility.md`); every non-legacy flow stays shut behind the rollback gate `ROLLBACK_SAFE` until the items of `docs/service-flows-gate-checklist.md` that block it are done | partly done (gate shut) |
| ADR 0123 | The participant's call in our own page on the Webex Meetings SDK: the page, the guest token, the chat beside the call as a conversation task, the gates against the stand-in; off in production until the six conditions of point 18 are met | partly done (the real meeting, phones, the chat's chain check and the flow revision open) |

Every other decision since ADR 0035 (settings layers, own queue, planner, staff directory, installer, releases and release candidates, TLS, the overview, troubleshooting and more) has its state in `docs/adr-status.md`; this table keeps the work packages only.

The open decisions (O1–O10) are listed in `docs/HANDOVER.md` §11.
