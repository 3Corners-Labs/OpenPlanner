# 0138. A shared multi-tenant installation for SaaS, with BP-4 reversed under conditions

Status: accepted (2026-12-20), requested by the product owner, who decided every point below in
the conversation of 2026-12-20, each as recommended. Partly built: steps 0 and 1 (the switches
`TENANCY_MODE` and `HOSTING_COUNTRY`, the refusal of `shared` in production while a step is
open, the installer's option `--tenancy`, the threat model and the data flow) in the pull
request that adds this ADR (#1052); step 2 (the tenant context and the second lock, the
isolation sweeps in the merge queue) in #1113; the rest is planned (see *Build
status*). Reverses the threat model's BP-4 (one installation per data controller) for an
installation in shared mode. Amends ADR 0014 and ADR 0039 (the superuser holds no permission
that shows personal data in shared mode), ADR 0032 point 11 (no installation contact center in
shared mode), ADR 0131 point 4 (the installation's Service App is a platform service), ADR 0084
point 4 (a tenant's erasure deletes the identity provider's accounts), ADR 0099 (the
installation-wide `configuration:transfer` scope) and ADR 0116 point 12 (shared cells). Builds on
ADR 0137 (suspension and erasure of an organisation) and leaves hooks for a later ADR on plans
and billing. That ADR, 0146, was withdrawn on 2026-12-22: this repository builds no plans and
no billing, and the states of point 18 stand on their own.

## Context

On 2026-12-20 the product owner decided that OpenPlanner is offered in two commercial variants:

- **Enterprise:** one installation per data controller, on contract and invoice, as today.
- **SaaS:** one installation that we host serves organisations of different data controllers.

The second variant is what BP-4 (product owner, 2026-11-01, `docs/threat-model.md`, *Shared
trust boundaries*) forbids: "Organisations of different controllers never share an
installation." Its one exception (ADR 0137) is a demo installation, which stays one controller,
the operator, with guests on test data, and is refused in production. The section names what
one installation shares and accepts each item only within one controller:

- The superuser's scope matches every organisation and its matrix row holds every permission,
  including the booking views with personal data (`app/domain/authorization.py`, `MATRIX`,
  `REACH`). The threat model calls this "the main reason for BP-4". There is no local account
  and no break-glass login, and that stays (product owner, 2026-10-28).
- One SQLite database, one `SETTINGS_ENCRYPTION_KEY`, one `MANAGEMENT_TOKEN_KEY`. The threat
  model already argues that a key per organisation does not help, because the process holds the
  derived keys of all organisations in memory.
- The installation's integrations act for every organisation that has none of its own: the
  SMTP fallback (`fallback_mail`, `app/adapters/senders.py`), the Webex Service App
  (`MeetingsVia.INSTALLATION`, `app/domain/webex_connection.py`; kept as the platform's default
  by the product owner on 2026-12-20) and the installation's contact-center dispatchers
  (`Integrations.dispatchers`, `app/adapters/integrations.py`).
- Backup and restore cover the whole database (`python -m app.cli backup-db`); ADR 0116 point
  14 makes the database file the one full-data format. There is no export or restore per
  organisation.
- One log stream per installation (ADR 0034, 0085). Audit events do carry their organisation
  (`audit_events.organisation`), and an organisation admin already reads and exports them.
- The public rate limits count per caller (`app/web/protection.py`); outside the evaluation
  organisations of ADR 0137 nothing limits one organisation's use against another's.
- Some objects are the installation's: holiday calendars, custom roles (ADR 0039), log
  destinations (ADR 0085), and the machine API scope `configuration:transfer`, which acts on
  the whole installation (`API_SCOPES`).
- Updates and maintenance are per installation (ADR 0029, 0038). ADR 0116 point 12 already
  names "ring 3 shared cells" without deciding what a shared cell is.
- What exists for the separation is the `Scope` of each permission, applied in SQL by the
  adapter, with the matrix sweep and the concurrent isolation tests (WP-B1, WP-B2). One missed
  filter is, across controllers, a data breach.

The configuration document has an organisation scope already (ADR 0099 point 5), and ADR 0137
brings the suspension and erasure of a whole organisation, including its accounts at the
bundled identity provider.

## Decision

### Roles

1. **The tenant is the controller; the operator is the processor.** In shared mode every
   organisation is one tenant and one data controller (*verwerkingsverantwoordelijke*) of its
   participants' and staff data. The operator of the installation is the processor
   (*verwerker*) of every tenant, under one standard processing agreement and one list of
   sub-processors (hosting, Cisco for Webex, the platform's mail and SMS providers). The
   operator supplies a DPIA annex (the data flow of `docs/dataflow.md`, the measures of this
   ADR); each tenant carries out its own DPIA. The texts name the operator and live outside the
   repository; the installation links to them (`tenancy_processing_agreement_url`,
   `tenancy_subprocessors_url`). A controller with several organisations has several tenants,
   or an Enterprise installation.
2. **Enterprise stays as it is.** `TENANCY_MODE=single` (the default) is today's installation:
   one controller, BP-4 and its six criteria unchanged. The six criteria become the test of
   *SaaS or Enterprise*: a "yes" to points 2 to 6 of *When an organisation needs its own
   installation* means Enterprise.

### The switch

3. **`TENANCY_MODE` (class B), `single` or `shared`.** It changes the trust boundary of the
   whole installation, so it is the host's and never a portal setting. With `ENVIRONMENT=prod`
   and `shared`, the application refuses to start while any condition of this ADR is open
   (`Settings.production_problems`, one code per condition, ADR 0042 §11):
   - `tenancy_shared_unfinished` while a build step that shared mode needs has not landed
     (`app.domain.tenancy.OPEN_STEPS`, kept equal to the planned rows of *Build status* by a
     test; each step removes its number);
   - `tenancy_hosting_country` while `HOSTING_COUNTRY` is not a member state of the EU
     (point 21);
   - `tenancy_contact_center_installation` while the installation has a contact-center
     dispatcher of its own (point 9; step 4);
   - `tenancy_agreement_missing` while either URL of point 1 is empty (step 4);
   - `tenancy_evaluation_signup` while `EVALUATION_SIGNUP_ENABLED` is on (a demo installation
     is one controller, ADR 0137 point 1; step 4).
   A development or test installation shows the same codes on *System status*.
4. **The installer checks it first.** `scripts/install.sh --tenancy single|shared` writes
   `TENANCY_MODE` (and, for `shared`, `HOSTING_COUNTRY`, default `NL`) into a new `.env` and
   never switches an existing one: a different value there is reported for a person to change.
   In production it refuses `--tenancy shared`, and a `.env` with `TENANCY_MODE=shared`, before
   anything is written or started while a step is open; the last step replaces that refusal by
   the application's own conditions of point 3.
5. **No way back with more than one controller.** The installation records in its database
   that it has run in shared mode. Starting it as `single` afterwards is refused while more
   than one organisation exists (code `tenancy_single_with_tenants`, step 5); a shared
   installation that is down to one organisation may become single.

### Isolation

6. **The `Scope` stays the rule, and a second lock is added.** Every request and every job
   carries a tenant context: the organisation it acts for, or *platform* for the superuser's
   platform work. The SQL adapter checks every row it returns or writes against that context
   and fails closed (an error with a code, an audit event of kind security, no row) when a row
   of another organisation would pass. The lock is independent of the `Scope`: a missed filter
   is caught by the lock, a wrong context by the filter. In single mode the lock runs too, so
   it is tested on every installation.
7. **The isolation sweeps are required.** The matrix sweep (every role against every admin
   route, own and other organisation), the concurrent A/B isolation test and the export marker
   sweep (WP-B1, WP-B2) run in the merge queue for every pull request, not only with `ci:full`.
8. **One database and one set of keys.** No database and no encryption key per tenant: the
   threat model's reasoning on the shared keys holds, and a tenant's personal data at rest is
   bounded by the purge (`slot.end + 24h`). A shared installation grows by adding installations
   (*cells*, ADR 0116 point 12), each with its own keys, database and update window.

### Integrations

9. **The contact center is always the tenant's own.** Tasks go to the tenant's agents, so in
   shared mode there is no installation contact center: no installation dispatcher for any
   platform (ADR 0032 point 11 and ADR 0124 step 9 do not apply), each tenant connects its own
   contact center (ADR 0131, 0132). An organisation without one uses the own queue (ADR 0043).
10. **Platform services are allowed as the processor's.** The operator may offer, as a
    processor with its sub-processors on the list of point 1:
    - mail through the platform's SMTP and sender domain (ADR 0022, 0073), each tenant with its
      own sender name and Reply-To;
    - Webex Meetings through the installation's Service App (ADR 0131 point 4, kept by the
      product owner on 2026-12-20), with host accounts the operator assigns per tenant;
    - SMS through the operator's account;
    - staff accounts in the bundled identity provider (ADR 0106), whose realm the operator
      administers.
    A tenant may replace each of them by its own connection, which then wins, as today. The
    tenant's *Koppelingen* page names which ones are the platform's.

### The operator's access

11. **The superuser holds no permission that shows personal data of a tenant.** In shared mode
    the superuser keeps every platform permission and loses, for every organisation, the
    permissions of `PII_PERMISSIONS` (`bookings.view`, `bookings.manage`, `queue.work`,
    `reports.staff.view`) and any later one added to that set. The matrix stays the only source
    of rights (ADR 0014): the reduced row is the matrix's, chosen by the mode, and
    `docs/authorization.md` shows both.
12. **Support access, granted by the tenant.** An organisation admin of the tenant may grant
    the operator's support (named superusers, or all of them) access to its organisation for a
    period of at most `tenancy_support_access_max_hours`. During that period the grantee holds
    the organisation admin's rights in that organisation, and nothing more. The grant is ended
    early by the tenant, ends by itself, and every grant, use and end is an audit event of the
    tenant. There is no local account, no login bypass and no break-glass: the support person
    logs in with their own account and second factor (ADR 0100), and without a grant sees no
    personal data.

### Audit and logs

13. **The tenant reads its own audit, including the operator's actions.** The audit view and
    export of an organisation (ADR 0031, 0040) show every event on its organisation, and mark
    the events whose actor is the operator's (superuser, support access, system jobs started
    by the operator). The platform log (ADR 0034, 0085) stays the operator's, as processor; it
    holds metadata and no personal data. A log destination per tenant is a later step of its
    own, not a condition.

### Limits and fairness

14. **Quotas per tenant.** Every tenant has a set of limits: services, staff seats, bookings a
    day, e-mails a day, text messages a day and machine API requests a minute. Each has a
    platform default (class C); the superuser may set another value for one tenant within the
    same bounds. The tenant does not raise its own limit, so these are not class D settings.
    The plans of the later billing ADR are sets of these values.
15. **Public rate limits per tenant too.** The booking and availability limits of the common
    limiter (`app/web/protection.py`) get a second bucket per organisation next to the one per
    caller. `RATE_LIMIT_ENABLED` stays the off switch.
16. **A fair worker.** The worker takes due jobs round robin per organisation, so a burst of
    one tenant does not delay another's reminders. The order within one organisation is
    unchanged.

### Shared catalogues

17. **A catalogue may be shared; tenant data may not.** Holiday calendars, the operator's custom
    roles (ADR 0039; they stay the superuser's) and fonts are shared catalogues: they hold no
    data of a tenant. Log destinations stay the operator's. In shared mode the machine API
    scope `configuration:transfer` acts only within the organisation of its API client;
    the installation-wide document is the superuser's in the portal.

### Lifecycle

18. **Four states.** A tenant is `active`, `restricted` (no new bookings, the portal read-only,
    booked appointments go ahead), `suspended` (logins refused, participant pages 404, as ADR
    0137 point 20) or `terminated` (suspended, erased after the grace period). Each change is an
    audit event with its actor: the superuser, or the system on behalf of a later billing
    provider. An evaluation organisation (ADR 0137) is a kind of organisation that uses the
    same states.
19. **A tenant is created by the superuser.** After a contract or, later, the billing ADR's
    checkout. The form records the answers to points 2 to 6 of the six criteria (point 2); a
    "yes" refuses the tenant here and points to Enterprise. Self sign-up stays evaluation (ADR
    0137); an evaluation organisation never becomes a tenant in place, it moves with the
    configuration document.

### Exit and erasure

20. **Export, notice, erasure.** A tenant exports, at any time and on leaving, its
    configuration document in its organisation's scope (ADR 0099) and a CSV of its future
    appointments without join links. Notice makes it `terminated`: future appointments are
    cancelled with the participants' message, logins refused, pages 404. After
    `tenancy_termination_grace_days` a worker job erases the organisation by the cascades of
    ADR 0084, deletes the identity provider's accounts of its staff through `StaffDirectory`
    (as ADR 0137 point 21) and mails the tenant's last admins a confirmation; the audit event
    stays without personal data. Backups expire within their retention (ADR 0116 point 13); no
    key is destroyed for it.

### Hosting

21. **SaaS runs in the EU, by default in the Netherlands.** `HOSTING_COUNTRY` (class B, an ISO
    3166 code) states where the installation runs; shared mode needs a member state of the EU.
    *System status* and the list of sub-processors show it.

### Not in this ADR

- Plans, prices, payment and dunning: the billing ADR. This ADR leaves it the states of point
  18, the limits of point 14 and the creation of point 19, and no personal data in OpenPlanner
  for billing.
- A log destination per tenant, and a full-data export per tenant: each a later decision.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `TENANCY_MODE` | B deployment | `single` | `single`, `shared` | operator | Step 1. Changes the trust boundary of the installation; refused in production while a condition is open; never in the portal |
| `HOSTING_COUNTRY` | B deployment | empty | ISO 3166-1 alpha-2 | operator | Step 1. Tied to the host; shared mode needs an EU member state |
| `tenancy_processing_agreement_url` | C platform | empty | https | `settings.platform.manage` | Step 4; empty refuses shared mode in production |
| `tenancy_subprocessors_url` | C platform | empty | https | `settings.platform.manage` | Step 4; empty refuses shared mode in production |
| `tenancy_support_access_max_hours` | C platform | 24 | 1–72 | `settings.platform.manage` | Step 3; the longest grant a tenant may give |
| `tenancy_termination_grace_days` | C platform | 30 | 7–90 | `settings.platform.manage` | Step 8 |
| `tenant_services_max` | C platform | 10 | 1–500 | `settings.platform.manage` | Step 6; per tenant by the superuser within the bounds |
| `tenant_staff_seats_max` | C platform | 25 | 1–5000 | `settings.platform.manage` | Step 6; idem |
| `tenant_bookings_per_day` | C platform | 2000 | 10–100000 | `settings.platform.manage` | Step 6; idem |
| `tenant_emails_per_day` | C platform | 5000 | 10–200000 | `settings.platform.manage` | Step 6; idem |
| `tenant_sms_per_day` | C platform | 1000 | 0–100000 | `settings.platform.manage` | Step 6; idem |
| `tenant_api_requests_per_minute` | C platform | 600 | 10–6000 | `settings.platform.manage` | Step 6; idem |
| `rate_limit_bookings_per_org_hour` | C platform | 500 | 10–10000 | `settings.platform.manage` | Step 6; the bucket per organisation of point 15 |
| `rate_limit_availability_per_org_minute` | C platform | 1200 | 60–20000 | `settings.platform.manage` | Step 6; idem |

Each setting arrives with the step that reads it.

**Fixed on purpose:**

- the reduced superuser row of point 11 and the second lock of point 6, which are protections;
- the refusal of an installation contact center in shared mode (point 9);
- the EU as the hosting area of shared mode (point 21), a requirement of the variant;
- the round robin of point 16, which is an algorithm, not a tunable value;
- the four states of point 18, which are the contract with the billing ADR.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted, every point decided by the product owner | #1052 | merged |
| 1 | `app/domain/tenancy.py` (`TenancyMode`, `OPEN_STEPS`, the member states of the EU); `TENANCY_MODE` and `HOSTING_COUNTRY` (class B) in `app/config.py` and the settings registry; the refusal in production with `tenancy_shared_unfinished` and `tenancy_hosting_country` and their lines on *System status* (nl, en); `--tenancy` in the installer (point 4) and `docs/install.md`; `.env.example`; `docs/settings.md`; the shared-mode paragraph, criterion 1 and the abuse case in `docs/threat-model.md`; *Controller and processor* in `docs/dataflow.md`. In the same PR as this ADR | #1052 | merged |
| 2 | The tenant context and the second lock in the SQL adapter (point 6): `app/domain/tenant_context.py`, `app/adapters/db/tenant_lock.py`, `record_breaches` in `app/domain/security_log.py`, the context at every edge (request, job, worker round, admin and API authorisation), `tenant_boundary` answered as not found, the event `tenancy.boundary` (one per table, operation, context and actor per window; a failed write logs `security_log.failed`); the isolation sweeps in the merge queue for every PR (point 7), already so in `ci.yml` and now held by `tests/test_isolation_sweeps.py` (`tests/test_isolation_sweeps.py`). The lock checks subqueries and CTEs in the FROM, subqueries in the columns, WHERE and HAVING (per outer row when SQLAlchemy correlates them, on their own when not, so `EXISTS` over another organisation's rows is refused also when the outer select returns nothing), rows a flush deletes (also an autoflush inside `platform_work()`, against the request's own guard), a value bound by parameter or given at execute, an upsert's `SET`, and refuses under a guard text SQL (also `text().columns()` and `from_statement`), an insert from a select and a tenant column written as an SQL expression; a subquery in the FROM is checked on its own, without the outer filter, so a per-group subquery joined to an own-organisation query is refused (fail closed); what it does not see is a read answered from the session's identity map and a statement run on a raw connection, and the tables of `UNLINKED` (staff and memberships, credentials, layouts, closure images) rest on the `Scope` until step 3 (support access) and step 9 (the tenant's audit) decide them. Measured on 2,000 bookings of two organisations (one working day at the trigger of ADR 0036): a read of 1,000 bookings costs 1.14 times as long, a small read two statements more per request (the context resolved once, the shadow), a flush one lookup per parent row (memoised per flush), about 2 to 4 times a single small statement, on a heavily loaded development machine; the booking write path adds its shadow reads and those lookups, so the p95 trigger of 1 s is not near. A measurement on the test host follows with step 6 (quotas) | #1113 | merged |
| 3 | The reduced superuser row in shared mode and support access (points 11, 12): matrix, grant record and migration, the tenant's screen, audit, `docs/authorization.md`, the manual | | planned |
| 4 | Integrations (points 9, 10): the refusals `tenancy_contact_center_installation` and `tenancy_evaluation_signup`, the platform-service labels on *Koppelingen*, the agreement URLs and `tenancy_agreement_missing` | | planned |
| 5 | The four states on the organisation (point 18), migration and transitions, reusing ADR 0137's suspension; the recorded mode and `tenancy_single_with_tenants` (point 5) | | planned |
| 6 | Quotas per tenant, the buckets per organisation and the fair worker (points 14 to 16) | | planned |
| 7 | Shared catalogues and creation (points 17, 19): the organisation-bound `configuration:transfer`, the criteria on the creation form | | planned |
| 8 | Exit and erasure (point 20): the export, the notice, the erasure job with the identity provider's accounts, the confirmation | | planned |
| 9 | Audit (point 13): the operator's actions marked in the tenant's audit; the runbook, the manual topics; the installer's checks of point 3 in place of its blanket refusal; with this step `OPEN_STEPS` is empty and `tenancy_shared_unfinished` no longer fires | | planned |

## Consequences

- BP-4 becomes "one controller per installation in single mode; several, under this ADR's
  conditions, in shared mode". The shared-items table of the threat model gets a column for
  shared mode, and every abuse case of a new action has a test in the step that adds it.
- The superuser of a shared installation cannot read a tenant's participants without the
  tenant's grant. Support takes one more step; the operator can show each tenant who looked.
- An installation contact center is gone in shared mode; a SaaS tenant with a contact center
  brings its own connection from the start.
- The second lock costs a check per row in the adapter, in both modes; it is measured in step 2
  against the scaling envelope of ADR 0036.
- The billing ADR builds on the states, the limits and the creation path, and adds no personal
  data.
- SaaS and Enterprise are one edition and one build (ADR 0116 point 1); only the mode differs.
  Moving a tenant to Enterprise is its configuration document and its export; its booked
  appointments run out on the shared installation.
- ADR 0131 step 6 keeps the installation's Service App as the platform service of point 10;
  ADR 0137 point 15 is unaffected (a demo installation is never in shared mode, point 3).
