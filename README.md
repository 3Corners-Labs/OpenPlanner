# OpenPlanner

[openplanner.nl](https://openplanner.nl)

**Video appointments that land in your contact center. Open source, privacy by default.**

OpenPlanner is an open-source scheduler for Webex video meetings. Participants pick a free
time on a branded booking page, confirm it by email, get a calendar invite, and join the call
from their browser: no account, no app, no login. Your team receives the meeting at the right
moment, in the tool they already work in, and personal data is gone within 24 hours of the call.

It is built for teams that serve many people by video: customer service, advisory desks,
helpdesks, intake and support teams. One installation serves several organisations, each with
its own groups, branding, texts and administrators.

## Why OpenPlanner

- **Booking without friction.** One page per team at `/g/{slug}`: a month calendar, the free
  times of a day, and a short form (first name, last name, email, optional phone, plus up to
  a few questions of the group's own from a closed catalogue). The participant confirms by
  email; move or cancel through a personal link, no account needed. Works without JavaScript,
  fully by keyboard, WCAG 2.2 AA.
- **Webex built in.** Every appointment gets its own Webex meeting, with a trial call
  beforehand. The participant joins from the browser; the team member joins as cohost.
- **Lands where your team works.** A few minutes before the start, the call goes as a work
  item to the team's Webex Contact Center queue, so the first available person picks it up.
  A team without a contact center uses OpenPlanner's own queue, optionally with a calendar
  invite to the team's mailbox. A team can also offer "talk now" when it is open, with a cap
  on how many people wait.
- **Privacy by design.** Personal data lives only on the booking and is purged at most
  24 hours after the appointment, or sooner if you choose. No personal data in logs, URLs, jobs or error messages.
- **Your brand, your words, your language.** Colours, logo and fonts per organisation; every
  text editable in the admin portal; Dutch and English out of the box, more locales possible.
  Embed the calendar on your own website as a Web Component, on the origins you allow.
- **Admin with real roles.** Single sign-on with a second factor, through the bundled
  Keycloak (staff managed in the portal) or each organisation's own identity provider (OIDC),
  chosen by email domain. One authorisation matrix for every screen and action, and an audit
  log of every change.
- **Light to run.** Two containers and one SQLite file. Signed images, SBOM, a strict CI
  pipeline, HTTPS with automatic certificates.

## What it does today

- Participants book, confirm by email, move and cancel appointments, try their camera and
  microphone in a trial call, or start a video call right away when the team is open.
- Confirmation, change, reminder and cancellation messages by email (with `.ics`) and SMS;
  the portal checks each sender domain's SPF, DKIM and DMARC.
- Each appointment gets a Webex meeting, handed to the team as a Webex Contact Center work
  item at T−5 (or at once for a direct call), or placed in OpenPlanner's own queue.
- Admins manage organisations, groups, staffing, holidays and exceptions, branding, texts,
  booking questions, integrations and staff, and follow every call in the agenda, the planner
  and a live overview with alerts. A booking's troubleshooting page shows what happened with
  every provider.
- The superuser connects log platforms (syslog, Splunk, Elastic, HTTP), picks the update
  channel and installs updates from the portal, and moves a whole configuration to a new
  installation as one encrypted package.
- Closing a group at short notice suspends bookings and asks participants to pick a new time;
  maintenance mode shows a notice instead of the booking page.
- A website can embed a group's calendar as a Web Component, styled through CSS tokens, on
  the origins its organisation allows (`docs/widget.md`, ADR 0035).
- A machine API lets a contact-center bot (such as the Webex AI Agent) offer free times and
  pass on a participant's change request by phone number and appointment code
  (`docs/agent-api.md`).
- Reports on use without personal data (volume, queue and calls, capacity, channels, team),
  with CSV export, an API, an email digest and a live wallboard.
- Subjects and routing attributes per group, contact-center health checks with alerts to
  email and Webex spaces, and a rebooking assistant that proposes new times.
- Each organisation can keep its own Webex connection, with its own webhook address, secret and
  checks, on its *Integrations* tab; its contact-center setup page compares what the groups
  need with the contact center and, when the host switches it on, creates or removes those
  objects.
- Services can offer named flows on OpenPlanner's own queue, with skills and shared capacity
  pools: the participant picks the kind of appointment, staff see what they may pick up and
  why, and each pool shows its utilisation.
- The bundled proxy carries a WAF (OWASP Coraza with the Core Rule Set, detect by default), reads
  the visitor's address behind a load balancer, and can give the webhooks a host of their own.
  The Helm chart runs under OpenShift's restricted-v2; an installation without a route to
  GitHub updates from a signed offline bundle.

On the roadmap: flows that hand work to the contact center (built, refused until the last check
of `docs/service-flows-gate-checklist.md` is done on a real tenant), the participant's call in our
own page (ADR 0123; built, off in production until the host allows it, and not yet run in a real
meeting), an external PostgreSQL database in production and integration secrets in an external
secret store (planned for 0.8), other contact-center platforms on the same adapter layer
(ADR 0032) and staff provisioning through SCIM (ADR 0046). What is built of every decision is
in `docs/adr-status.md`.

## Status

This README describes version 0.7.0. What is built of each decision is in `docs/adr-status.md`;
the release notes are in `CHANGELOG.md` and on the GitHub releases page.

## Editions and support

There is one edition: one codebase, one build, EUPL-1.2, free for everyone, patches included.
Nothing in the application is switched on by a licence. What can be bought is work and risk, not
features (ADR 0116):

| | Included, for everyone | Agreed per installation |
|---|---|---|
| Releases | every release, signed, with an SBOM; patches too | managed updates in a hosted model, a tested upgrade path for a named installation |
| Security fixes | the newest minor and the one before it (from 1.0.0); never behind a payment | an extended maintenance line: the same branch kept longer, with the backports |
| Updates | one click in the portal or by itself, inside a window you set; offline from a signed bundle | a service level, a migration service, a move between models |

The rules are in `SECURITY.md`; how an installation takes updates, the rings, backups per model and
moving an installation are in `docs/runbook.md`.

## Quick start (demo)

All you need is [Docker](https://docs.docker.com/get-docker/) (Docker Desktop on macOS and
Windows, Docker Engine on Linux). The script checks it, builds the images, starts everything,
waits until it is ready and loads the demo group; nothing is reachable from the network.

```sh
git clone https://github.com/3Corners-Labs/OpenPlanner && cd OpenPlanner
./scripts/try.sh
```

On Windows without WSL: `powershell -ExecutionPolicy Bypass -File scripts\try.ps1`. Stop with
`./scripts/try.sh down`, start over with empty data with `./scripts/try.sh reset`; the
guide for every system and for troubleshooting is `docs/try-it.md`. Without the script, the
same by hand:

```sh
cp .env.example .env
docker compose --profile dev up --build -d
docker compose exec web python -m app.cli seed-demo
```

Then open:

- http://127.0.0.1:8000/g/demo — book a video call as a participant (Dutch; English via the
  language switcher).
- http://127.0.0.1:8025 — Mailpit, which catches the confirmation, change, reminder and
  cancellation emails (with calendar attachment and the management link).
- http://127.0.0.1:8000/admin/ — the admin portal. Log in at the development Keycloak with one
  test user per role (`super`, `orgadmin`, `groupadmin`, `auditor`, `agent`, `outsider`, `norole`; see
  `dev/keycloak/README.md`) to walk the portal as each role.

The `dev` profile adds Mailpit and Keycloak (standing in for your own identity provider);
without it the shape is the production one (web + worker).

**Installing on a server** (production, test or lab): clone a release tag to
`/home/<user>/openplanner` and run `./scripts/install.sh --mode production`. It installs the
missing host packages, writes `.env` and `proxy.env`, pins the signed release, starts the stack
with HTTPS (Let's Encrypt by default, your own certificate with `--own-certificate`, or the
proxy's own certificate authority for a lab with `--internal-ca`; ADR 0030, 0064, 0112) and
installs the host updater (ADR 0029). Run it again to repair a host. A Keycloak for staff can be
bundled for test and lab installations (compose profile `idp`, ADR 0090, 0106). See
`docs/install.md` and `docs/runbook.md`.

Two containers share one SQLite volume: `web` (FastAPI, runs Alembic migrations on start) and
`worker` (job loop). Both run as non-root with a read-only filesystem.

Local development without Docker (requires [uv](https://docs.astral.sh/uv/)):

```sh
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:create_app --factory --reload
make check
```

## Endpoints

| Path | Purpose |
|---|---|
| `GET /` | Home page (nl/en, language switcher). |
| `GET /g/{slug}` | Booking page of a group: month calendar and the free times of a day. |
| `GET/POST /g/{slug}/book` | Contact form and booking. |
| `GET /b/{token}` | The link from an email: checks the token, sets a participant cookie and redirects to `/b/m/{ref}` (ADR 0093). |
| `GET /b/m/{ref}` | Management page: move until the group's change deadline (`participant_change_lead_minutes` before the start), cancel until the start (ADR 0069); read-only from the start. |
| `GET/POST /b/m/{ref}/confirm` | Confirm the booking (ADR 0056). |
| `GET/POST /b/m/{ref}/cancel`, `/b/m/{ref}/reschedule` | Cancel or move the appointment. |
| `GET/POST /b/m/{ref}/test` | Trial call on Webex before the appointment (ADR 0071). |
| `GET /b/m/{ref}/join` | Join page for the video call (opens 15 minutes before the start). |
| `GET/POST /g/{slug}/direct`, `GET /b/m/{ref}/wait` | Start a video call right away; waiting page. |
| `GET /o/{slug}/theme.css`, `GET /o/{slug}/logo` | Branding of an organisation (accent colour, logo). |
| `/api/v1/widget/{org}/{group}/…` | Embedded widget: group, availability, booking (allowed origins only). |
| `/api/agent/v1/…` | Machine API for contact-center bots (OAuth client credentials, `docs/agent-api.md`). |
| `GET /api/v1/instance` | The installation's public identity, for the round-trip check of the public address (ADR 0086). |
| `POST /webhooks/webex`, `POST /webhooks/wxcc` | Signed events from Webex and Webex Contact Center (only with a secret configured). |
| `GET /admin/` and below | Admin portal (OIDC login, every route bound to one permission of the matrix). |
| `GET /healthz` | Liveness: the process is up. |
| `GET /readyz` | Readiness: the database answers. `503` otherwise. |
| `GET /openapi.json` | OpenAPI spec (interactive docs are disabled). |

## Where to look next

- `docs/architecture.md` — architecture with diagrams: context, containers, layers, domain
  model, runtime flows, security, quality assurance.
- `docs/applicatie-architectuur.md` — the application architecture in Dutch, for architects who
  fit OpenPlanner into their landscape: positioning, building blocks, extension points,
  controls, questions to the environment (a stakeholder document, like `docs/HANDOVER.md`).
- `docs/manual/` — the admin manual, screen by screen (also shown in the portal).
- `docs/widget.md` — embedding the calendar on your website, and its styling tokens.
- `docs/logging.md` — log levels, the record, the trace points and where the lines go.
- `docs/agent-api.md` — connecting a contact-center bot to the machine API.
- `docs/authentication.md` — how admins, bots and participants prove who they are, and how that is withdrawn.
- `docs/install.md` — installing and repairing a host with `scripts/install.sh`.
- `site/` — the public website, openplanner.nl, built from the repository and published to TransIP at every minor or major release, or by hand from `main` (ADR 0087, ADR 0113, ADR 0154).
- `docs/runbook.md` — operating the service.
- `docs/release-scenarios.md` — the functional scenarios that run against the test cluster after an update, and how to set them up (ADR 0147).
- `docs/asvs.md` — for each requirement of the ASVS 5.0.0 level 2 audit that was not fully accepted: where the measure is now, and whether the gap is closed, accepted on purpose or open.
- `docs/assurance/` — checklists for the parties that must give evidence we cannot (identity provider, hosting, Cisco, data controller) and the scope for the penetration test.
- `docs/adr/` — decisions; `docs/adr-status.md` — what of each one is built.
- `CONTRIBUTING.md` — dev setup, tests, PR checklist.
- `CLAUDE.md` — working agreements, architecture rules, quality gates.
- `SECURITY.md` — reporting vulnerabilities.

## Disclaimer

OpenPlanner is provided as it is, without warranty of any kind and without liability of
3Corners or the contributors for damage from its use, as sections 7 and 8 of the EUPL-1.2 say.
Whoever installs and runs it is responsible for its configuration, hosting and use, and for
compliance with the law that applies to them (privacy, accessibility, retention, the rules of
their sector). The documentation, the website and the standards tables describe what the
software does; they are no legal or compliance advice and no guarantee that an installation
meets a standard. See also `SECURITY.md` for reporting vulnerabilities.

## Licence

Copyright © 2026 3Corners Internetworking Services BV ([3corners.nl](https://3corners.nl)) and the
OpenPlanner contributors.

OpenPlanner is licensed under the [European Union Public Licence v1.2](LICENSE) only
(`EUPL-1.2`, ADR 0054). You may use, change, host and sell it; whoever distributes or hosts a
modified version publishes its source under the same terms. `REUSE.toml` declares the licence
and copyright of every file.

Contributions are welcome under the [Contributor Licence Agreement](docs/cla.md); see
`CONTRIBUTING.md`.

"OpenPlanner" and "3Corners" are trademarks of 3Corners Internetworking Services BV. The
licence grants no right to use them: a fork carries another name.
