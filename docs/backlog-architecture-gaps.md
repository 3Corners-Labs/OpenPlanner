# Backlog: architecture gaps

Four gaps an architecture review of October 2026 found, each with its decision record and the
work items that close it. Sizes: S ≈ up to 2 days, M ≈ up to a week, L ≈ more than a week.
Each item is one PR with the usual gates (CLAUDE.md); "done" always includes tests, nl/en texts
where users see something, and the docs named in the item.

Suggested order: audit export (small, asked for by security teams), scaling seams (small,
answers the review question), contact-center neutrality (needed before a second platform),
embedding (largest).

Status on 2026-10-30: audit export (ADR 0034) and embedding (ADR 0035) are built and merged
into `main`, apart from the security team's review of AU-3. Contact-center neutrality
(ADR 0032) and scaling (ADR 0036) are still proposed and not started. The *Status* column
names the PRs.

## 1. Provider-neutral contact center — ADR 0032 (formerly 0021)

The design is complete in the proposed ADR; what remains is the decision and the build.

| ID | Item | Size | Done when | Status |
|---|---|---|---|---|
| CC-0 | Product owner accepts the ADR and names the first platform after WxCC (new open point) | S | ADR status `accepted`; open point in HANDOVER §11 | Not started (ADR 0032 proposed) |
| CC-1 | Domain and schema: `ContactCenterKind`, `ContactCenterRouting`, table `group_contact_center`; `wxcc_*` group columns, `Booking.wxcc_task_id` and job type `dispatch_wxcc_task` migrated to neutral names | M | Reversible migration tested up/down with data; no `wxcc` left in `app/domain/` except the `webex_cc` kind | Merged (#616) as the ADR 0116 expand step: migration 0098, old columns still written and the source of truth for WxCC, job value `dispatch_wxcc_task`; from 0.7 (CC-1b) the new job value is written and the new places are read first, and the minor after drops the old columns and value; persisted names (`end_wxcc_task`, settings keys, reason codes, legacy column and job value) keep `wxcc` in `app/domain/` until their own rename |
| CC-2 | Port and registry: `ContactCenterTask`, `dict[ContactCenterKind, ContactCenterDispatcher]`; WxCC adapter maps the neutral task to Create Task v2 | M | Recorded-payload test per adapter asserts first name and host link only | Merged (#616): `ContactCenterTask`, `ContactCenterDispatchers`, `ProviderDescriptor`; the payload test asserts the allow-list of CLAUDE.md (ADR 0081 §6 amends point 8) |
| CC-3 | Webhooks at `/webhooks/contact-center/{kind}`, verified by the adapter within 300 s; `/webhooks/wxcc` kept as alias | S | Signature and replay tests per kind; runbook step to re-register | Merged (#626): `InboundWebhook` per adapter in `contact_centers.INBOUND`, lookup by platform; the registration stays at `/webhooks/wxcc` until CC-4, so the runbook step comes with it |
| CC-4 | Admin: one contact-center connection per organisation (`integrations.manage`); group form rendered from the adapter's `ProviderDescriptor` | M | No `if kind ==` in routes or templates; authorisation-matrix tests unchanged and green | Not started (ADR 0032 proposed) |
| CC-5 | Docs: architecture, dataflow, webhooks, threat model, `scripts/diagrams/content.py` | S | Plates regenerated; data flow says "contact-center provider" | Merged (#627) for what CC-1 to CC-3 built; CC-4 updates the same places |
| CC-6 | Second platform adapter (for example Genesys Cloud), with its own ADR for API, auth and webhooks | L | Contract tests on recorded fixtures; no change outside its adapter and descriptor | Not started (ADR 0032 proposed) |

## 2. Audit events to an external log platform — ADR 0034

ADR 0040 part 2 replaced the field list of 0034 with `openplanner.event/1` before it was built.

| ID | Item | Size | Done when | Status |
|---|---|---|---|---|
| AU-1 | Post-commit emit of every audit event as `log_type: "audit"`, schema `openplanner.event/1` (ADR 0040), in the audit adapter | S | Tests: once after commit, never after rollback, only schema fields, PII masked | Built: #72 |
| AU-2 | Setting `INSTALLATION_NAME`; schema documented in `docs/audit-events.md` | S | Setting, `.env.example` and the schema document exist | Built: #70 |
| AU-3 | Runbook: shipping with Docker's `splunk` logging driver, Universal Forwarder or Fluent Bit; `docs/dataflow.md` names the log platform as recipient of admin subjects | S | Written and reviewed by the client's security team | Built: #70, #72; review by the client's security team open |
| AU-4 | Webhook rejections and Webex token-refresh failures as deduplicated global system events (left open by ADR 0031) | M | Category `security`, one event per kind per `SECURITY_EVENT_WINDOW_MINUTES`; flood test | Built: #72 |

## 3. Embedding on a host website — ADR 0035 (WP3c)

| ID | Item | Size | Done when | Status |
|---|---|---|---|---|
| EM-1 | Allowed origins per organisation: table, migration, admin card (`integrations.manage`), audited changes | M | Exact-origin validation tests; matrix and generated `docs/authorization.md` updated | Built: #83 |
| EM-2 | Widget API `/api/v1/widget/{org}/{group}/`: month availability, day times, create booking; CORS for allowed origins only; `require_allowed_origin`; same rate limits and honeypot | M | OpenAPI diff reviewed; schemathesis green; abuse-case tests (foreign origin, slot exhaustion, no token or PII in responses) | Built: #85 |
| EM-3 | Web Component `<openplanner-booking>` under `widget/`, esbuild in CI, tokens and `::part()`, i18n, ARIA inside the shadow root; versioned script with SRI hash | L | Works without host CSS; keyboard-only flow; no inline styles, no `!important` | Built: #86 |
| EM-4 | Test host page in `e2e/pages.json` for every widget state | M | axe zero violations, Lighthouse ≥ 95, keyboard flow, nl and en | Built: #86 |
| EM-5 | Docs: `docs/widget.md` (attributes, tokens, parts, host CSP, origin registration), threat model flow, dataflow | S | A host developer can embed from the doc alone | Built: #87 |

## 4. Scaling beyond one VM — ADR 0036

| ID | Item | Size | Done when | Status |
|---|---|---|---|---|
| SC-1 | Rate-limit storage as a setting (`RATE_LIMIT_STORAGE_URI`, default `memory://`) | S | Test with two limiter instances on one shared storage | Built (ADR 0036 build PR) |
| SC-2 | Contract test for the write lock: concurrent bookings of the last place never both succeed, against the SQL unit of work and the fake | S | Test names the guarantee, not SQLite | Built (ADR 0036 build PR) |
| SC-3 | Backup and restore behind one interface in `app/adapters/db/backup.py` | S | Updater (ADR 0029) unchanged in behaviour; its tests green | Built (ADR 0036 build PR) |
| SC-4 | Measurements: write transaction duration, lock wait, busy-timeout count, hourly in the database and shown on System status (no PII) | M | Visible on System status for web and worker together | Built (ADR 0036 build PR) |
| SC-5 | Runbook: the triggers of ADR 0036 and where to read the measurements | S | Operations team knows when to raise the scaling ADR | Built (ADR 0036 build PR) |
| SC-6 | ADR for an external database and multiple `web` replicas, then the adapter work (the product owner expects an external database, 2026-12-19) | L | Separate decision, its own ADR; merges with its first build step (ADR 0119) | ADR 0141 proposed; step 1 (portable schema) built, steps 2 to 6 planned |
