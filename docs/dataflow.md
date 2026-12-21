# Data flow

Input for the DPIA (HANDOVER §7). Status: work package 2. The schema can hold personal data;
no entry point collects it yet (booking endpoints arrive in WP3).

## Current state

```
operator ──HTTP──> web (/healthz, /readyz) ──SQL──> SQLite volume (no tables with data)
                   worker ──SQL──> SQLite volume (heartbeat only)
web, worker ──stdout──> container log (JSON, PII fields masked; trace id, organisation and
                         group slugs, service and installation name per line, ADR 0040)
visitor ──HTTP──> web (GET /, ?lang=) ──> HTML page in the negotiated language
web ──Set-Cookie: lang=<locale>──> visitor browser (functional preference, 1 year, no PII)
```

The `lang` cookie stores only a locale code after an explicit choice in the language switcher.
It identifies nobody and is strictly functional, so no consent banner is needed.

## Controller and processor (ADR 0138)

Who decides about the data of an installation depends on its tenancy (`TENANCY_MODE`, class B):

| Mode | Controller (*verwerkingsverantwoordelijke*) | Processor (*verwerker*) | Where it is written |
|---|---|---|---|
| `single` (Enterprise, the default) | the one organisation, or group of organisations, that runs the installation (BP-4, `docs/threat-model.md`) | its hosting party and the providers in the tables below, under that controller's own agreements | the controller's DPIA; this page is its input |
| `shared` (SaaS) | each organisation, one tenant and one controller of its participants' and staff data | the operator of the installation, for every tenant, under one standard processing agreement; the operator's sub-processors (hosting, the platform's mail and SMS providers, Cisco for Webex Meetings, the bundled identity provider) on one list | the processing agreement and the list of sub-processors (outside the repository, linked from the installation, ADR 0138 point 1); the operator's DPIA annex built from this page; each tenant's own DPIA |

In shared mode the contact center is always the tenant's own (ADR 0138 point 9), so its row
below names the tenant's provider as the tenant's processor, never the operator's. Production
refuses `shared` until every build step of ADR 0138 has landed (`tenancy_shared_unfinished`);
the column *Legal basis owner* of the tables below then reads "the tenant" for every
organisation of the installation.

## Billing provider (ADR 0146)

Only an installation in shared mode has a billing provider (Stripe first). The buyer of a
subscription (the tenant's billing contact, its address and VAT number, the payment method) is
the operator's own customer data: it is typed at the provider's hosted checkout and kept there,
never in OpenPlanner. An Enterprise installation, and a SaaS tenant on contract, have none of the
flows below: the operator's accounting invoices them from the usage statement.

```
OpenPlanner ──HTTPS, restricted key──> provider: opaque tenant reference, price reference, return addresses (checkout); customer reference (portal); subscription reference (read, change, cancel); a monthly count of text messages (meter)
provider ──HTTPS POST, signed──> /webhooks/billing/{provider}: event type and the reference it names; OpenPlanner then reads the subscription
buyer ──browser──> the provider's checkout, customer portal and invoices; OpenPlanner only redirects there
```

| Data item | Where | Who writes it | Retention | Personal data |
|---|---|---|---|---|
| Per tenant: the provider, its customer and subscription references, plan code, term, billing mode, normalised state, unpaid since, end of the period, ends at the period's end, last successful sync (step 3) | `billing_accounts` | the worker, from what it fetched from the provider; the superuser for the billing mode | until the organisation is erased (ADR 0138 point 20, same transaction) | no; the references find the billing contact again at the provider, so they go with the organisation |
| The plan table: code, name (nl, en), the six quotas, the price references (step 2) | `plans` | the superuser (`plans.manage`) | until removed; a plan with tenants is closed for new orders, not deleted | no; amounts live only at the provider |
| A pending order: organisation name, plan, term, the answers to ADR 0138's criteria, the first administrator's address, the hash of the confirmation token, the checkout reference (step 6) | its own table, on the list of `app/domain/privacy.py` | the order page | deleted at completion or `billing_order_pending_hours` after its last step | staff data, masked in logs |
| The buyer's name, address, VAT number, payment method, invoices | the provider | the buyer at the provider | the provider's retention and the operator's fiscal retention | yes, the operator's customer data; the provider is on the operator's list of sub-processors |
| Usage counts per organisation and month: services and staff seats (fact `tenant.size`), bookings, call minutes, tasks, e-mails and text messages (ADR 0117) (step 7) | the usage store | the worker | as ADR 0117 | no |

## Outgoing email (WP3, ADR 0022)

```
worker ──SMTP──> mail provider of the organisation (admin portal; else SMTP_HOST) ──> participant
   reads booking at send time: first name, email, date, time, team, management link
   request to confirm a new booking and its reminder (ADR 0056): email, date, time, team
   and the confirm link only; no name, join link or calendar file (the address is not
   verified yet); the lapse message links the group page instead of the booking
   refusal for the address limit (ADR 0066 step 8): email, date, time and team only;
   no name and no link of any kind
   closure mails also: the closure's notice and heading, its copy of the contact options
   (organisation data) and the link to the closure page (ADR 0037 §5); never the image
```

Jobs carry booking IDs only. Messages and calendar attachments contain no phone number and
no full name. In development Mailpit (`--profile dev`) catches all mail locally.
On the test cluster a Mailpit (ClusterIP, no ingress, at most 500 messages and a week) catches
the mail of the organisation `regressie` only, whose channel points at it, for the release
scenarios of ADR 0147; its participants are made up (`regressie.<run>@example.org`). Only the
OpenPlanner pods may send to it and only a scenario run may read it; the run keeps notes of
subjects and links with tokens blanked, never a message body (`docs/release-scenarios.md`).

## SMS reminders (ADR 0022, 0028)

```
worker ──HTTPS──> SMS API of the organisation's provider ──> mobile network ──> participant
   body: phone number (E.164), text with first name, date, time, team, management link
```

| Data item | Destination | When | Legal basis owner | Retention at the processor |
|---|---|---|---|---|
| Phone number | the organisation's SMS provider (today only Webex Connect, Cisco), mobile operators | per SMS reminder rule of the group, and on a planner's move, cancellation, request to rebook (ADR 0044) or proposed new time (ADR 0057), only for bookings with a phone number | organisation (controller) | per Cisco processor agreement; to be fixed contractually (HANDOVER §7, B6) |
| First name, date, time, team, management link | as above (message text) | as above | as above | as above |

A planner's move, cancellation or request to choose a new time, its one reminder and its lapse (ADR 0044) are sent by SMS as well, to bookings with a phone
number, with the same data items; a cancellation adds the planner's reason, a fixed text of the
organisation (never typed by the planner), and has no management link.

Only groups whose booking form asks for a phone number can have SMS reminders. The text is
built from the allow-listed placeholders only (ADR 0009); group admins cannot add other data.
OpenPlanner logs a random correlation ID per SMS, never the number or the text. Adding an SMS
provider (ADR 0028) adds a processor: add its row to the table above in the same PR.

## Channel settings and message texts (ADR 0022)

SMTP and SMS settings per organisation are organisation data; their password and SMS API key
are sealed with AES-256-GCM (ADR 0008). Group texts are text blocks without personal data. Organisation texts (ADR 0074, table `organisation_texts`) are the same kind of plain text, shown to every participant of the organisation's groups on pages and in messages; they never hold personal data and leave the system only inside those messages. The platform's own texts (ADR 0004 §7, table `global_texts`, edited by the superuser or uploaded as a `.po` file) are the same kind of plain text for every organisation and hold no personal data either. The languages the superuser adds (table `languages`: a code, the language's own name, on or off) are configuration without personal data.
Neither leaves the system except as part of the messages above.

```
web ──DNS (TXT)──> the host's resolver          sender domain check (ADR 0073)
   the domain of the sender address, _dmarc.<domain> and <selector>._domainkey.<domain>;
   organisation data only, on the superuser's request; the answers are judged, not stored
```

The platform's fallback mail server, the update check's read token and the Webex Service App
(client secret, refresh token) can also be set in the portal (ADR 0042 step 6). Their password and token are sealed the same way, under
`setting:<key>` in `integration_credentials`, and are never shown, logged or audited by value;
they leave the system only to the mail server and to GitHub respectively.

## Archived groups (ADR 0084)

```
org admin ──POST /admin/groups/{slug}/settings/archive (name typed back)──> web
web ──SQL──> groups.archived_at = now; audit group.delete, detail archived (slug, actor)
participant ──GET /g/{slug}──> web ──> 404 (same page as an unknown slug)
worker (daily) ──SQL──> groups archived ≥ group_erase_after_days ago with no booking,
                         closure, acceptance or API client ──> system event group.erased ──>
                         DELETE groups (cascade: staffing, exceptions, reminders, texts,
                         form fields, holidays, settings)
```

Archiving moves no personal data: the bookings of the group keep their own `purge_pii` jobs
and leave on their own schedule, and the row is erased only after the last of them is gone.
The audit log keeps the slug as text; nothing of a participant is in it.

**Deleting an organisation and an API client (ADR 0084).** The superuser can delete an
organisation that has no group (archived ones included) and no API client, and an API client
that was switched off. Neither holds personal data of participants: an organisation row holds
its name, language and identity-provider value, and its branding, channels (secrets sealed),
texts and settings go with it by the schema's cascades; a client row holds its name, networks
and the SHA-256 of its secret, and its access tokens and group links go with it. The audit
log keeps the organisation's slug and the client's id as text (`organisation.delete`,
`client.delete`) and nothing else; no booking can be affected, because bookings hang under
groups, and a group blocks the delete until the erase sweep above has removed it.

## Stored personal data (WP2 schema)

The fields below are the fixed list of `app/domain/privacy.py` (ADR 0063): personal data is
shown in the admin portal only on the booking detail page and the queue item (first name only
on the group's agenda and queue), never on overview, list, export or alert pages, and no list
filter matches on it. The booking detail page shows the answers, and the name, email address
and phone number only after *Show contact details*; each request is an audit event with the
actor, the group and the booking id, never the data (ADR 0044 §2, the product owner's choice of
2026-11-08). The list and the rule are constants, not settings.

| Data item | Table.column | Source | Retention | Leaves the system |
|---|---|---|---|---|
| First and last name | `bookings.first_name`, `bookings.last_name` (one `name` before ADR 0055) | booking form; corrected by the participant on `/b/m/{public_ref}/details` until the change deadline (ADR 0056 point 10) | until slot end + 24 h, or cancellation + 24 h (`purge_pii` job planned at booking), or sooner with the organisation's shorter period (ADR 0149); a booking refused for the address limit, attempt + 24 h (ADR 0066 step 8) | first name only, to WxCC (WP6). Shown to staff with `bookings.view` on the booking page on request, audited (ADR 0044 §2) |
| Email | `bookings.email` | booking form; shown, never changed, on the correction page (ADR 0056 point 10) | as above | mail provider (WP4). Shown to staff with `bookings.view` on the booking page on request, audited; its `mailto:` link hands it to the staff member's own mail program, to contact the participant (ADR 0044 §2) |
| Phone (optional per group) | `bookings.phone` (E.164 since ADR 0055) | booking form; correction page (ADR 0056 point 10) | as above | the organisation's SMS provider, for SMS reminders (ADR 0022, 0028). Shown to staff with `bookings.view` on the booking page on request, audited; its `tel:` link hands it to the staff member's own phone, to call the participant (ADR 0044 §2) |
| Answers to the group's custom fields | `bookings.form_answers` (JSON) | booking form, the group's own questions (ADR 0055); correction page, which shows the participant their own answers, all of them (`Purpose.PARTICIPANT_SELF`, ADR 0056 point 10) | as above: purged as a whole, whatever each field's tag | no. Shown on the booking page of the agenda (`bookings.view`); the queue, logs, audit and messages get only answers tagged *not personal data* |
| An organisation's own Webex connection (ADR 0131 point 1) | one sealed record `webex:{organisation id}` in `integration_credentials`: client id, optional API host, client secret and refresh token; its access tokens under `webex-tokens:{organisation id}` | the superuser on organisation → *Overview* → *Koppelingen*, card *Webex*; once at start-up from a `webex_cc` contact-center record (ADR 0131 point 3) | until removed, or the organisation is deleted (deleted in the same transaction) | no personal data; the secrets are write-only and never shown; the tokens go only to the connection's own Webex host. A `webex_cc` contact center signs in with it, and the organisation's meetings are made through it once it is complete (step 3). From step 4 the record also holds the secret of the organisation's webhook address `/webhooks/webex/{org}` (made by the server, never shown), the previous one during its overlap, and whether the address is paused; the video platform's events about the organisation's meetings arrive there (meeting id and event only, as at the installation's address) |
| An organisation's own contact-center connection (ADR 0032 point 9) | one sealed record `contact-center:{organisation id}` in `integration_credentials`: kind, API host, client id; client secret, refresh token, the generated webhook secret and, after a rotation, the secret before it (`previous_webhook_secret`, ADR 0124 point 8, removed when its overlap has ended) and what the last registration at the platform left (`registration`: a code, shown on the card until one succeeds; neither goes into a configuration package, which also empties `webhook_secret_sightings`) | the superuser on organisation → *Overview* → *Koppelingen*; the webhook secret is made by the server | until removed, or the organisation is deleted (deleted in the same transaction) | no personal data; the secrets are write-only and never shown. Dispatch through it follows in CC-4b |
| A group's contact-center routing (ADR 0032) | `group_contact_center` (`kind`, `routing_value`, `attributes`: codes from the platform's descriptor); for WxCC also, and still read, `groups.wxcc_routing_value`, `wxcc_business_address`, `wxcc_channel` | the group's settings | as long as the group | no personal data; the values go to the contact center in each task |
| Subject and routing attributes (ADR 0081) | `bookings.subject_code`, `bookings.routing_answers` (codes); the group's list and mapping in `groups.routing`; the codes a block offers in `schedule_rules.subjects`, `schedule_overrides.subjects` | booking form: the subject question and the switched-on routing questions, answered with one of a closed list of codes | not personal data, purged with the booking all the same (`privacy.ROUTING_FIELDS` in `PURGED_FIELDS`, ADR 0081); reporting by subject (ADR 0117) must copy the code into its fact before the purge | no. Shown in the agenda, on the booking page and in the own queue; the mapped codes leave the system only as routing variables in the contact-center task (`flowSettings`), next to the first name and the host join URL |
| Channel consents | `bookings.consents` | booking form (WhatsApp, roadmap) | as above | no |
| Video join URLs | `bookings.guest_join_url`, `host_join_url`, `trial_join_url` | video provider (WP5) | as above | guest URL to the participant, host URL to WxCC |
| Provider links | `bookings.video_room_id`, `trial_room_id`, `contact_center_task_id` (and the older `wxcc_task_id`, written alongside until it is dropped, ADR 0032/0116) | video provider, WxCC | as above (deleted by the purge, ADR 0102 point 11) | no. Each is the key to a meeting or work item at Cisco that holds the participant's name and email address |
| Management token | `bookings.management_token_hash` (SHA-256 only) | generated | replaced by a random value by the purge, so the link stops working; the salt stays and identifies nothing without the token | token itself only in the confirmation mail |

Jobs, slots, schedules, held proposals of a new time (`reschedule_proposals`: booking, slot,
times, deadline and outcome, ADR 0057) and audit events carry no personal data of participants. A failed meeting
job keeps Webex's own reason (`message`, ADR 0065): only from the meeting request, which carries
the group name and the host's address (masked), never a participant's data; the system event of the
automatic group check (ADR 0065 step 2) carries the same masked reason of the probe meeting,
which belongs to no booking. The probe work item of a group check (ADR 0082) leaves for WxCC
with a fixed first name ("Probe"), a reference that is no booking's and the probe meeting's
link: no participant data; its `task:new` and `task:ended` are kept as event kinds in
`integration_reports` (row `wxcc_probe`), replaced by the next check. A request event (`integration.request`, ADR 0068) records each
call to Webex and WxCC made for a booking as method, path without its query string, status,
duration, the platform's tracking id and the version: never a body, a query or a header, so
neither the host's address (a query parameter of `DELETE /meetings`, of the status reads and of
the reads after a refused probe meeting, as Webex's API takes it) nor a participant's first name
(the work item body) reaches it. Request events are kept `INTEGRATION_REQUEST_RETENTION_DAYS`
(default 30). The definitions of
custom fields (`group_form_fields`: keys, labels, options) are the organisation's questions,
not answers, and hold no personal data; the admin screen refuses questions about a SSN, an
identity document or special categories of personal data (ADR 0055).

**Shorter period (ADR 0149).** An organisation may set `personal_data_retention_hours` (class D,
default 24, 1 to 24) for its appointments and its requests without an appointment. It can only
shorten the period, never lengthen it or switch the deletion off. Unfinished work for an
appointment (a cancellation email, the removal of its meeting) goes first, up to the 24 hours.

**Exception: emergency closure (ADR 0024).** A booking suspended by an emergency closure keeps
the data above until it is moved, reinstated or cancelled (then the rules above apply again),
and at most until the earlier of 30 days after the closure ends and `closure_max_retention_days`
(class D, default 90, 30 to 180) after the end of the booking's original slot (`purge_pii`
planned at that moment; the maximum also applies while the closure is open-ended, ADR 0102).
The 30 days were decided by the product owner on 2026-10-25, the maximum on 2026-11-01; both to
be confirmed in the DPIA (O7). `closure_max_notice_days` before the maximum the worker records
the system event `closure.retention_notice` at the group (closure id, a count and a date, no
participant data), and the closure page and the participant's management page tell participants the date their
details are deleted by. The closure notice is admin text without personal data
(`closure_notices`); it goes to the participant by mail and on the public group page.

**Alternative contact options (ADR 0037).** Phone numbers, email addresses, links and addresses
of the organisation (`organisation_contacts`), entered by an organisation admin, or of one team
(`group_contacts`), entered by its group admin, and shown publicly on closure and maintenance
pages, on the page of a booking on hold (CL-2) and in the suspension and update mails (CL-5). A closure keeps a copy of the block that applied when it started (`closures.contacts`)
and an optional heading per locale (`closure_notices.heading`). Organisation data, not personal data of participants;
the admin page asks for general numbers and addresses only. No purge job; kept until changed.

**Embedded booking (ADR 0035).** With `<openplanner-booking>` on a host website, the participant's
browser calls `/api/v1/widget/{org}/{group}/` directly: first and last name, email, (optional) phone
and the answers to the group's custom fields go
from the browser to OpenPlanner over TLS, never through the host's servers. The host site
does see that a participant opened its page with the widget, and which group the tag names; it
cannot read what is typed into the shadow root's form through our API, and the answer to a
booking holds no personal data and no management token (the link goes by email only). The
same personal data rules apply as for the standalone page.

**Closure image (ADR 0037 §3, CL-3).** One image per closure (`closure_images`), uploaded by an
admin with a text alternative in nl and en. Metadata a photo can carry about people (EXIF and
XMP, such as a GPS position or the photographer's name; PNG text chunks; JPEG comments) is
stripped before the file is stored, so only the picture itself is kept. Served from our own
origin and only while its closure is visible; never mailed, never sent to a third party.
Organisation data; no purge job.

**Closure scenarios (ADR 0037 §4, CL-4).** Prepared closure content per organisation or team
(`closure_scenarios`): an admin-facing name, notices and headings, optionally a contact block
and an image (`closure_images`, stripped as above). Admin-only until a closure starts from it;
then the closure gets its own copy, so deleting or editing the scenario never changes what
participants were told. Organisation data; no personal data of participants; no purge job.

**Allowed origins for embedding (ADR 0035).** The websites on which an organisation's groups
may appear as a widget (`organisation_origins`, such as `https://www.acme.nl`), entered by
an organisation admin, and a switch per group (`groups.embedding_enabled`). Organisation data,
not personal data; no purge job; kept until changed. The audit event holds counts only.

## Admin login and audit (WP7a)

```
admin ──browser (https)──> proxy ──> web /admin/login ──redirect──> identity provider (the bundled one is served by the proxy under /idp on the same host, ADR 0112, its login only and without the portal's cookies, ADR 0126; PingFederate; Keycloak in dev; the bundled Keycloak, ADR 0090, on the host's loopback with its accounts in the volume idp-data, or in production in the PostgreSQL volume idp-db-data, ADR 0106 point 4)
identity provider ──ID token (sub, name, roles, organisations, groups)──> web /admin/callback
web ──signed session cookie op_admin (a random session reference and the admin's UI choices, no name or role; ADR 0098)──> admin browser
web ──SQL──> admin_sessions (sha256 of the reference, sub, provider, claims, login, last seen, end and reason; ADR 0098)
web ──SQL──> audit_events (sub, action, outcome, organisation, group)
worker ──SQL──> audit_events (source=system: job type, outcome, error code, booking id; ADR 0031)
web ──SQL──> staff, staff_memberships (sub, display name, roles, organisation and group slugs,
             first/last login, last seen, last logout; ADR 0046)
superuser ──form──> web ──guarded GET──> organisation provider /.well-known/openid-configuration
web ──SQL──> identity_providers (registration; client secret sealed), identity_provider_keys
             (public JWK; private key sealed; ADR 0083 step 2)
anyone ──GET /admin/jwks.json──> web (public keys of every organisation provider)
superuser ──form──> web ──SQL──> identity_provider_domains (domain, token, state; ADR 0083 step 3)
web, worker ──DNS TXT _openplanner-challenge.<domain>──> public DNS (the domain only; a test TLD
             outside production is not looked up)
admin ──POST /admin/login (work address or user name)──> web: only its domain picks the provider;
             not stored, not logged ──login_hint──> the chosen provider (ADR 0083 point 13)
organisation provider ──ID token (sub, name, email, email_verified, entitlements)──> web
             /admin/callback: email checked against the provider's domains, then dropped; the
             subject is stored as idp:<provider key>:<sub>
```

| Data item | Table.column / place | Source | Retention | Leaves the system |
|---|---|---|---|---|
| Admin subject identifier | `audit_events.actor`, `staff.subject`, `admin_sessions.subject`; `audit_events.detail` of the two volume warnings (`planner.changes_alert`, `booking.contact_reveals_alert`: `actor:<subject>,…`, ADR 0044) and of a changed or refused staff address (`directory.email_changed:<subject>`, `directory.email_link_sent:<subject>`: the person whose address it is, ADR 0095 step 6) | identity provider | admin actions: `AUDIT_RETENTION_DAYS` (default 2 years, product owner 2026-10-29); system 90 days, security 1 year, debug 7 days (ADR 0040) | no |
| Admin display name | `staff.display_name`, `admin_sessions.claims` | identity provider | replaced at every login; erased daily by the worker for people without a login for `staff_retention_days` (class C, 365 days, 90–1825; ADR 0046 step 2), or by the superuser for a suspended person; suspended first, when the organisation switched it on, after `staff_auto_suspend_after_days` (class D, 30–730; ADR 0046 point 9b); the session row follows the session clean-up | no |
| Staff screen name (ADR 0123 step 5c) | `staff.screen_name` | typed by someone with `staff.manage` on the staff page, or by the staff member themselves on *My profile* (`rights.view`, step 5d; the staff member's own choice of name for the participant's side) | kept until cleared, replaced or the record is erased (manual, or `staff_retention_days`: erasure empties it); shown to `staff.manage` in the form, to the person on *My profile* and, through `GET /b/m/{ref}/call/staff`, to the participant of a booking this staff member accepted; never in a log, audit event (the event says that it changed, not to what), job payload or URL | no |
| Admin email address (ADR 0117 step 10b) | `staff.email`, `staff.email_at` (not `admin_sessions.claims`) | identity provider claim `email`, kept only when `email_verified` is true | replaced or cleared at every login; removed with the display name at erasure (manual, or `staff_retention_days`); shown on the staff page to `staff.view`; read by the digest at send time, never in a log, audit event or job payload | no; mail to the person for the usage digest only |
| Staff accounts in the bundled identity provider (ADR 0095, 0106) | Keycloak realm `openplanner` (`idp-data`, or `idp-db-data` in production), written by the portal through the staff directory (`openplanner-directory`, `manage-users` and `view-realm` only): user name, e-mail address, first and last name, the entitlement claim (role key, `idp_key` of organisations and groups), enabled flag; the portal stores none of it besides the staff row that a login creates | the superuser or an organisation admin with `staff.manage`, in the portal | until the person is disabled or removed at the provider; the portal's copy follows `staff_retention_days` (row above) | no; the provider's own mail for the invitation, the password reset and the confirmation of a changed address only. Audit events `staff.directory.*` carry role names and places, never a name or an address (ADR 0095 point 3); participants are never in the directory (point 5) |
| Admin roles and memberships | `staff.roles`, `staff_memberships` (role key, organisation and group slugs: one row per grant, ADR 0049) | identity provider claims | replaced at every login; changes audited as `staff.membership_changed`; removed with the display name at erasure | no |
| Staff skills (ADR 0121) | `staff_skills` (staff id, skill id, when and by whom granted; who granted a skill is kept as a staff id and is emptied when that person is erased; so is `published_by` on a flow revision, the staff id of whoever published it); the skill catalogue `skills` holds codes and labels only | granted by an administrator with `skills.manage` | data about staff, not about participants; replaced as a set on every grant; deleted with the staff record at erasure (`erase_staff`); a skill that is archived stays on the grants that held it | no |
| Entitlement values (ADR 0049) | `admin_sessions.claims` (the recognised values), `staff_refused_entitlements` (value, reason code, organisation), `audit_events` (`auth.entitlement_refused`, `auth.entitlement_mismatch`, `auth.ambiguous_claims`) | identity provider claim `openplanner_entitlements` | session: until it ends and is cleaned up (ADR 0098); refusals: replaced at every login; events: as admin actions | no; the values hold the prefix, a role key and the IdP values of organisations and groups, linked to the employee's subject |
| Admin session (ADR 0098) | `admin_sessions` (`id_hash` = sha256 of 32 random bytes, subject, provider, login claims as JSON, `login_at`, `last_seen_at`, `ended_at`, `end_reason`); the cookie holds the reference only | the login; the requests | ends at logout, idle (`admin_idle_minutes`), absolute end (`admin_session_hours`), a newer login or the limit per person; rows are removed by the worker's clean-up (ADR 0098 step 2) | no; staff data, never the reference itself in a log, audit event or URL |
| Organisation provider registration (ADR 0083 step 2) | `identity_providers` (key, name, discovery URL, issuer, client id, method, scopes, claim and prefix, on/off; client secret sealed AES-256-GCM), `identity_provider_keys` (public JWK; private key sealed) | the superuser's form; the provider's discovery document | until the superuser removes the provider; a retired key stays published 24 h | public keys at `/admin/jwks.json`; the client assertion to the provider's token endpoint; no personal data in any of it |
| E-mail address typed on the login page (ADR 0083) | not stored; request body only | the admin | none: its domain chooses the provider, the address goes to that provider as `login_hint` | to the chosen identity provider only |
| E-mail address typed in the route check of the authentication page (ADR 0083) | not stored; request body only, not echoed | the admin (`identity_providers.view`) | none: only its domain is read and shown | to the admin who asked; nothing leaves the web process |
| `email` claim of an organisation provider | not stored; compared with the provider's verified domains at the callback | the organisation's identity provider | none | no |
| Login domains | `identity_provider_domains` (domain, verification token, state, times) | superuser | as the provider; removed with it | the domain in DNS lookups (no personal data) |
| IdP values of organisations and groups | `organisations.idp_key`, `groups.idp_key` | superuser and org admins in the portal | as the organisation or group; changes audited with old and new value | no (they are what PingFederate sends) |
| Admin activity times | `staff.first_seen_at`, `last_login_at`, `last_seen_at` (at most once per `STAFF_LAST_SEEN_INTERVAL_SECONDS`), `last_logout_at` | web | as the record | no |
| System events (job outcomes) | `audit_events` with `source = 'system'`: job type, outcome, error code, attempt, channel, booking id | worker | `SYSTEM_EVENT_RETENTION_DAYS` (default 90), pruned by the worker | no |
| Audit events on the log platform (ADR 0034) | one JSON line per audit, system and security event on stdout, shipped by the host to the organisation's log platform (SIEM) | web, worker | the organisation's log policy | no participant data; **admin subjects** (personal data of employees): the log platform is a recipient |
| Copies of the log on the destinations of the platform (ADR 0085) | the same masked JSON lines as stdout (and, only for a destination that opts in, diagnostic events and trace lines), delivered over syslog, Splunk HEC, Elastic or HTTP to the address the superuser typed | web, worker (memory queue, at most `LOG_SHIP_QUEUE_SIZE` lines per destination; nothing on disk) | the organisation's log policy on the platform; the token or key is sealed in `log_destinations` until the destination is deleted | no participant data; **admin subjects** and, in trace lines, route templates, hosts and durations; the log platform is a recipient |
| Caller pseudonym in security events (ADR 0053) | `audit_events.detail` as `client:<16 hex>`, and on the log platform | web (from the request's IP address; the address itself is never stored) | as the security event (`SECURITY_EVENT_RETENTION_DAYS`; the organisation's log policy on the platform) | pseudonymised personal data of the caller: HMAC-SHA256 under a key derived from `MANAGEMENT_TOKEN_KEY`, IPv6 by /64; only reversible by trying a known address on the host (`python -m app.cli client-pseudonym`) |
| Audit log export (ADR 0040) | CSV download of the audit log in the admin's scope: ids, codes, admin subjects | web → admin's browser | the organisation's policy; every export is an audit event | no participant data; admin subjects |
| Diagnostic mode (ADR 0040) | `diagnostic_modes`: organisation and group slug, end time, superuser's subject; debug events in `audit_events` (category `diagnostic`: job type, attempt, duration) | web (superuser), worker | mode: until it ends; debug events `DIAGNOSTIC_EVENT_RETENTION_DAYS` (7) | no |
| Event schema fields (ADR 0040) | `audit_events.event_id`, `level`, `category`, `trace_id`, `service`; the same trace id on stdout | web, worker | as the event they belong to | no: random ids and codes |
| Actor kind and role (ADR 0103) | `audit_events.actor_role`; `actor.type` and `actor.role` on every line and in the CSV export, also to log destinations | web (the role key of the grant that allowed the request) | as the event they belong to | no: a role key and a kind next to the subject that is already there; never a name |

System events hold no personal data: no names, addresses, message text or join links, only codes
and the booking id. Each admin sees them at their own level only (group admin: their groups;
organisation admin and auditor: their organisation and its groups; superuser: everything).
The auditor role (ADR 0039) is read-only and holds no permission that shows participants' data; it
does see admin names in the audit log, which is the accountability it exists for.

Custom roles (ADR 0039 step 3) live in `roles`: template, names, the role claim value and the
permission codes, no personal data. The admin session (`admin_sessions.claims`) keeps, next to the built-in roles, at
most 20 other role claim values (group or role names from the IdP, no personal data); the
custom roles they grant are looked up per request. Changes are audited as `role.*` events
with codes only and shown on the matrix page with the actor's display name.

The retention overview (`/admin/retention`, ADR 0039) reads `bookings` only to count, per group,
how many still hold personal data, how many are past their purge moment and how many purges
failed, and when the last purge ran. It selects no personal data column and no booking id, so it
is no new processing of participants' data; it is the control that the purge (CLAUDE.md privacy
rules) works.

Admin names are personal data of employees, processed for accountability (who did what in the
portal). They never appear in logs, exceptions or audit events; the audit log joins them in when
it is shown.

## Video meetings and WxCC work items (WP5/WP6)

```
worker/web ──HTTPS (Service App token)──> Webex Meetings API: title "Videogesprek <group>", start, end, time zone, host account
                (the organisation's own Service App and host once its Webex connection is complete, else the installation's; ADR 0131 step 3)
Webex ──meeting id, join link──> OpenPlanner (bookings.video_room_id, guest_join_url)
worker/web ──HTTPS──> WxCC Create Task v2: booking reference, first name, start (text), group name, meeting link, kind
WxCC ──task id──> OpenPlanner (bookings.contact_center_task_id, also wxcc_task_id until dropped)
WxCC ──task event (task id, origin = booking reference, channelType)──> OpenPlanner: when the create's answer was lost, the one task of that booking and kind (never retried, never a second; ADR 0123 point 8); a late task of a booking that is over is stored only to be ended
worker ──HTTPS──> WxCC Task Messages v2: booking reference, kind=cancelled; then End Task v1 (task id only); also for a contact-center attempt the request watchdog expired or cancelled (ADR 0121 step 27)
operator CLI <──HTTPS── WxCC configuration (wxcc-config-check): channel, asset, entry point, queue names and ids, schema keys, flow export; nothing stored, no personal data
web <──HTTPS── WxCC configuration (ADR 0132 page Inrichting, the organisation's own Service App): names, channel types, business addresses and ids of skills, profiles, sites, teams, queues, channels, assets, entry points; the names and ids of the flows, and the description of a flow named like OpenPlanner's (step 3); no users, nothing stored, no personal data
web ──HTTPS──> WxCC configuration (ADR 0132 step 2 Apply, the organisation's own Service App, only with CONTACT_CENTER_PROVISIONING_WRITE on): creates skills, a multimedia profile, a site, teams, queues, channels, assets, OpenPlanner's flow per task kind (imported and published: routing values, queue and channel names and ids, a fixed layout) and entry points, named with the organisation's prefix; a conversation's asset carries the organisation's message address and its secret (never logged, never shown); no personal data → contact_center_objects (kind, name, platform id per object made), contact_center_provisioning (the prefix)
web ──HTTPS──> WxCC configuration (ADR 0132 step 4 Remove, the organisation's own Service App, same switch, after the prefix is typed): exports each recorded flow, then DELETE per recorded object by its platform id, the last made first; no body, no personal data; the exported flow document goes to the administrator's browser in the answer (a download) and is not stored → contact_center_objects (the row dropped per object deleted or found gone)
operator CLI <──HTTPS── Webex webhooks (ownedBy=org), WxCC subscriptions (webhooks-list/-reset): ids, events, hostEmail filters, status, secret set or not, target without query → integration_reports
operator CLI ──DELETE──> Webex webhooks, WxCC subscriptions (webhooks-reset --yes): ids of stale registrations only
web ──HTTPS──> an organisation's own WxCC (ADR 0032 CC-4d, on saving its connection or a new secret): list subscriptions, delete those at its own address, create one with its address and secret; no personal data
operator CLI ──signed test events (unknown ids)──> WEBHOOK_BASE_URL/webhooks/* (webhooks-health) → outcome codes in integration_reports
participant ──GET /b/{token} (from the email)──> OpenPlanner ──Set-Cookie op_link (random value), 303──> participant ──GET /b/m/{public_ref}──> OpenPlanner (ADR 0093; the cookie names no person, the server keeps its SHA-256 and booking ids, no PII)
participant ──GET /b/m/{public_ref}/join/go (cookie)──> OpenPlanner ──303──> Webex web app (no data added to the link)
participant ──POST /b/m/{public_ref}/test (cookie)──> OpenPlanner ──meeting (group name, times)──> Webex ──id, link──> OpenPlanner (ADR 0071)
participant ──GET /b/m/{public_ref}/test/go (cookie)──> OpenPlanner ──303──> the trial meeting in the Webex web app
Webex, WxCC ──signed webhooks──> OpenPlanner: meeting/participant/task events → booking_events, call_status
                (Webex at /webhooks/webex; WxCC at /webhooks/contact-center/webex_cc or its alias /webhooks/wxcc, ADR 0032;
                 a task is looked up together with its platform)
web, worker ──HTTPS GET /meetings?max=1[&hostEmail=], /people?email=──> Webex (group check, only after Webex refused the probe meeting with 401 or 403): the group's host address out; statuses back and, with the optional scope spark-admin:people_read, the host's account, of which only the meeting sites (siteUrls) are read in memory → the finding's code and the site names; the rest of the account is never stored or logged
web, worker ──HTTPS GET /v2/channel, /v2/asset, /v2/entry-point, /v2/contact-service-queue, /team, /multimedia-profile, /v2/user, flow export, /v2/subscriptions; POST /search agentSession (a GraphQL read; nothing is created, changed or deleted)──> WxCC (group check of a service whose task is a conversation, ADR 0123 step 7d): no participant data out; back names, ids, channel types, the asset's webhook address and counts. Of the users listing only each staff member's team ids and profile id are read, in memory; no name, address or identifier of a staff member, no asset secret and no session's agent is kept, stored or logged → the findings' codes with names of channels, assets, entry points, queues and teams, and counts
web, worker ──signed test message (task-message:append-failed of a task no booking has)──> WEBHOOK_BASE_URL/webhooks/contact-center/webex_cc/{org}/messages (the same group check): signed with the message secret and once with a wrong one; recorded by the gate as a test → outcome codes
web ──HTTPS GET /meetings/{id}, /meetingParticipants?meetingId=──> Webex (ADR 0010, when an admin opens or polls the agenda and a status is older than MEETING_STATUS_REFRESH_SECONDS): meeting id and the group's host address out; state and participant list back, reduced in the adapter to state, count, host flag, first join and last leave → call_status. Participant names, addresses and IPs are processed in memory only, never stored or logged
```

| Data item | Where | Source | Retention | Leaves the system |
|---|---|---|---|---|
| Meeting join link | `bookings.guest_join_url`, `host_join_url` | Webex | purged with the contact (PII field) | in the participant's link (via OpenPlanner) and to WxCC (`meetingLink`) |
| Trial call link | `bookings.trial_join_url` (with `trial_room_id`, `trial_expires_at`, `trial_count`) | Webex, when the participant opens a trial call (ADR 0071) | link: purged with the contact (PII field); the meeting is deleted at Webex minutes after it closes | to the participant only (via OpenPlanner's redirect); no WxCC task |
| First name | `bookings.first_name` | booking form | as the contact | to WxCC (`firstName`, `origin.name`) |
| Meeting and task ids | `bookings.video_room_id`, `contact_center_task_id`, `wxcc_task_id` | Webex, WxCC | deleted by the purge with the contact (provider links, ADR 0102 point 11) | no |
| Which connection made the meetings | `bookings.video_connection`: an organisation's id, or empty for the installation (ADR 0131 point 5) | OpenPlanner, when it creates the meeting | kept after the purge: it names a connection, not a person, and the guest's rename after the purge goes through it | no |
| Timeline, call status | `booking_events`, `call_status` | Webex, WxCC | kept for statistics (no personal data; event messages emptied by the purge) | no |
| Participant names/emails in webhook payloads | processed in memory only; webhooks filtered on the groups' host accounts, so other meetings of the organisation are not delivered | Webex | not stored, not logged | no |
| Replay keys of inbound events (ADR 0124 point 7): one SHA-256 of the platform, the address's scope (an organisation's id or the installation) and the event's identity (Webex: resource, event, event id, join/leave time; WxCC: type, task id and CloudEvent id, ADR 0082; without an id of its own: the verified body). A digest only: no body, id or name is kept | `webhook_events` | OpenPlanner | 30 days, removed on a later event | no |
| Fallback per group (ADR 0082 points 11 and 12): the choice, the team's Webex room id and since when the group is in fallback; per booking the flag `fallback` | `groups.dispatch_fallback`, `groups.fallback_space_room_id`, `groups.fallback_active_since`, `call_status.fallback` | the group's settings; the worker from the health state | the settings until changed; the state until the fallback ends; the flag with the call status | **the first name** of a booking that lands in the queue during a fallback, with its start time and a link to the queue, leaves to the Webex Messaging API, only for a group that chose the fallback and set its own space (the organisation chooses this by switching it on); never the host join link. **Retention:** those messages stay in the Webex space after OpenPlanner purges the booking (`slot.end + 24h`): OpenPlanner cannot delete Webex messages, so they fall under the organisation's own Webex retention. The manual topic *Contactcenter inrichten* (step 10) tells the administrator so |
| Alert targets and deliveries (ADR 0082 point 9): an administrator's email address or a Webex room id, a minimum level; per target and alert the streak sent, when, counts and retry state; the bot token sealed in `integration_credentials` (`webex-bot:<organisation>`) | `alert_targets`, `alert_deliveries`, `integration_credentials` | the superuser on *Koppelingen* of the platform and of an organisation | until the target is removed (its deliveries go with it); the token until replaced or removed | no participant data; an administrator's address is staff data. The alert message (codes, slugs, times, a count, the version, a portal link) leaves to the organisation's mail server or the Webex Messaging API |
| Last inbound event per platform and connection health (ADR 0082): time, event type, outcome code; per organisation and platform the state, since when and the request counts | `integration_reports` (`inbound-webex`, `inbound-wxcc`, `integration-health`) | the webhooks; the worker from the `integration.request` events | replaced by the next event or evaluation | no; shown on **Koppelingen** and *System status* |
| When the application first saw each installation webhook secret (ADR 0124 point 8): a keyed fingerprint (HMAC-SHA256 under a purpose key of `MANAGEMENT_TOKEN_KEY`, not reversible) and a time, one row per platform | `webhook_secret_sightings` (platform, fingerprint, first seen; migration 0119) | the web process, when it first sees a secret from the environment | replaced when the secret changes; emptied by a configuration package; dropped by the downgrade | no secret and no previous secret; read only by the gate and System status |
| Service App tokens | `integration_credentials` (AES-256-GCM) | Webex | rotated automatically | sent only to Webex |
| Last webhook listing and delivery test (registration ids, events, host account filters, target URLs without query, statuses, outcome codes) | `integration_reports` | Webex, WxCC, the self-test | replaced by the next check | no; shown read-only on **Koppelingen** |

### A conversation task instead of a work item (ADR 0123 point 8, step 7a)

A group whose routing has the task kind `conversation` (default `form`, the work item above) sends a `customMessaging` task instead. Nothing sends one until the call page exists to show the chat: the choice is offered only while the platform switch `embedded_call_enabled` is on.

```
worker/web ──HTTPS──> WxCC Create Task v2 (channelType customMessaging): booking reference (the participant's identifier, one conversation per appointment), first name, the same flow variables as a work item (route, routing variables, skill codes, interaction kind), and as the first text message: the booking reference, first name, start (text), group name and, for a video task, the meeting link, composed from a fixed catalogue text in the organisation's language
WxCC ──task id──> OpenPlanner (bookings.contact_center_task_id, with the kind the task was made with in bookings.contact_center_task_kind)
web ──HTTPS──> WxCC Task Messages v2 (channelType customMessaging), for each message the participant sends in the call page's side bar: the message identifier (aliasId) and the text the participant wrote
```

| Data item | Where | Source | Retention | Leaves the system |
|---|---|---|---|---|
| The routing's task kind | `group_contact_center.task_kind` | the group's settings | until changed; no personal data | no |
| A video flow's own task kind, client and option (ADR 0123 step 12) | `flow_revisions.task_kind`, `.join_client`, `.embedded_call_webex_option` (empty: as the service) | the flow editor or a configuration document | with the revision; no personal data | no |
| The kind a task was created with | `bookings.contact_center_task_kind` | the dispatch | with the booking row; a kind is no personal data and is not purged | no |
| The first message | not stored: composed at dispatch from the catalogue and the allowed fields | the booking | not kept by OpenPlanner | to WxCC, as the conversation's first text (no other field of the booking: no surname, address, phone number, form answer or note) |
| A participant's later message (step 7c) | `call_messages.message_text`, stored when the page sends it (`POST /b/m/{ref}/call/chat`), before it is handed to WxCC | the participant | with the booking's purge (see the chat below) | to WxCC as the text of an appended message |
| The conversation's transcript | **at the contact center**: it keeps the transcript and the thread per participant identifier and business address, and masks card numbers | the contact center | the contact center's own; **OpenPlanner's purge does not reach it** (the follow-up ADR of step 7b states the retention; a question to the supplier, `docs/research/call-page-on-the-meetings-sdk.md`) | no |

### The chat beside the call: what comes in and where it is kept (ADR 0123 point 8, step 7b)

The contact center delivers the messages of a conversation task, and the platform's events about them, to two addresses of the organisation's own connection. Both pass the one gate of ADR 0124; neither is read by anything but the chat.

```
WxCC ──HTTPS POST, signed──> /webhooks/contact-center/webex_cc/{org}/messages   every message the flow or the staff member sends (a secret of its own, shown once in the portal)
WxCC ──HTTPS POST, signed──> /webhooks/contact-center/webex_cc/{org}            task-message:appended (confirms what we appended), task-message:append-failed (it was refused after the end)
web  ──verified, matched to the booking by the task id──> call_messages (message_text, author kind, time, state, the platform's message id)
```

| Data item | Where | Source | Retention | Leaves the system |
|---|---|---|---|---|
| A staff member's message | `call_messages.message_text` (author `staff`, state `delivered`, the platform's message id, the time) | the contact center's delivery | **deleted with the booking's purge** (`purge_personal_data`, after the organisation's period of at most 24 hours from the end of the appointment, or the booking's held moments); a row cannot outlive its booking | no |
| A participant's message and its state | `call_messages` (author `participant`, state `sent`, `delivered` or `refused`) | the participant, from the call page's side bar (step 7c); the platform's confirmation or refusal only changes the state | as above | to WxCC as the text of an appended message (step 7c) |
| The flow's own messages (the queue text) | not stored | the contact center | not kept by OpenPlanner | no |
| Who wrote a staff message | not stored: the delivery's staff identifier and the participant's name are never read; the name a participant sees is worked out when the thread is read (`embedded_call_staff_name`, step 7c) | | | no |
| The secret of the message address | the connection's sealed record (`message_secret`, the one before it for the overlap) | made on the server, shown once | until replaced or the connection is removed; never in a log, an event or a job | no |
| The words in a log, an event, a job or an address | never | | | no |

`message_text` is the one personal column of a third entity (`privacy.CHAT_FIELDS`, `CallMessage`) and is masked by the log processor wherever it is a key. The contact center keeps its own transcript of the same words, which our purge does not reach: the DPIA takes it (ADR 0123 point 18), and chat is not switched on for an organisation before the retention at the contact center is known.

### The guest of the call page (ADR 0123 points 6 and 7, step 4a)

For a participant who joins in the organisation's own call page, our server asks the video
platform for a guest token on the click that joins. Nothing is sent before the click, and the
endpoint exists only while the platform switch `embedded_call_enabled` is on and only for a
booking of a service that chose the page (`join_client = embedded`, step 6a), or made under a
video flow revision that chose it itself (step 12). For every other
service the participant's way to the video platform is the redirect `/join/go` of ADR 0075, and
for an embedded service that redirect stays closed (it leads back to the call page) unless the
service's `embedded_call_webex_option` is `on_failure` or `always` (its own value, else the
organisation's); the choice itself is a setting of the group and holds no personal data. "Closed"
hides the offer and the address; it is no barrier: the token's answer still carries the meeting's
guest address, because the page needs it to join. The group check mints the one fixed guest of the
checks (a constant subject, no participant) for a group that uses the page and only while the
switch is on.

```
participant ──POST /b/m/{public_ref}/call/token (cookie, same-origin)──> OpenPlanner
OpenPlanner ──HTTPS POST /guests/token (Service App token)──> Webex: subject (a keyed digest of the booking, not the id), display name (the first name, or the organisation's word for a participant)
Webex ──token, lifetime──> OpenPlanner ──JSON {token, expires_at, link}──> the participant's browser (Cache-Control: no-store)
purge ──> one rename_guest job ──HTTPS POST /guests/token──> Webex: the same subject, the neutral word "Participant"; the token that comes back is dropped
```

| Data item | Where | Source | Retention | Leaves the system |
|---|---|---|---|---|
| The guest's subject | not stored: worked out from the booking's id and the key derived from `MANAGEMENT_TOKEN_KEY` (`app/keys.py`) | the booking | none at our side; after a key rotation the purge uses the current and the previous key | to the video platform, where it names the guest; it says nothing outside our database |
| The guest's display name | not stored | the booking's first name, or the organisation's word (`embedded_call_display_name`, class D) | none at our side | to the video platform; staff see it in the meeting. **No other field of the booking** (no surname, address, phone number, form answer, booking reference or group) |
| The guest token | not stored, not logged, in no event, audit row or job; returned to the browser only | the video platform | a few hours at the platform, set by it; an earlier token is not withdrawn by a new one (`docs/threat-model.md`, named risk) | to the participant's browser, then to the platform's call hosts by the SDK |
| The meeting's guest link | `bookings.guest_join_url` (a PII field, purged with the contact) | the video platform | as the contact | to the participant's browser in the same answer; never the host's link |
| That a guest was minted | `bookings.guest_minted_at`, a timestamp | the endpoint, once per booking | kept with the booking row; no personal data and not a purged field (`app/domain/privacy.py`) | no |
| The rename job | `jobs`, type `rename_guest`: the booking's id and a time, nothing else | the purge, in its own transaction | until it ran or gave up | no |

What the platform keeps (ADR 0123 point 7): the purge does not wait for it. After the purge the
rename job mints once more for the same subject with the neutral word, so **the guest identity
that the platform keeps no longer carries the first name**; the lab tenant showed that a second
minting changes the name, also as seen with the earlier token, within seconds (research section 16).
That is all that is removed at the supplier. The platform's own record of the meeting (its
participant list and any recording or report) keeps the name the guest joined under, as it does
today for a name typed into the Webex app (ADR 0102), and a name it has already shown to staff
stays in what they saw. The rename is a job with retries and one system event when it gives up;
until it has run, the first name is still held at the platform.

### The call itself, from the click (ADR 0123 points 5 and 16, step 4c)

After the click that joins, the call page adds one script element, the vendored SDK file of the
video supplier, with its checksum as subresource integrity, from our own origin. From that moment
the SDK, not our server, talks to the supplier's hosts (the five of `CALL_HOSTS`): it registers this
browser (temporarily), joins the meeting with the guest token and sends the participant's picture
and sound. Nothing is sent before the click, and the page's own script makes no other request.
The SDK is told not to upload its logs after the call and to register the browser as temporary
(`autoUploadLogs` off, `device.ephemeral`).

| What the supplier receives | When | Can it be switched off |
|---|---|---|
| The SDK's registration of the browser, and its signalling and telemetry on the call's own hosts | from the SDK's initialisation, after the click | no |
| The guest identity (the keyed subject and the first name or the organisation's word) | at the token request of step 4a | no; renamed at the purge (step 4a) |
| The participant's picture and sound | during the call, encrypted in transit | the participant switches either off in the page |
| The SDK's logs | never: `autoUploadLogs` is off | it is the SDK's default and our choice to turn it off |

Nothing of this is stored by OpenPlanner: not the token, not the link beyond the booking's own
field, not the picture or the sound.

### In the call: devices, notices, the end (ADR 0123 points 10 and 13, step 5a)

Inside the call the page sends nothing of its own anywhere: no request, no storage. What it
does is told to the SDK and shown from the SDK's events.

| What happens | What leaves the browser | What comes in | Stored by us |
|---|---|---|---|
| The participant chooses another camera or microphone in the panel of devices | the new stream goes to the supplier's call hosts through the SDK, as the first one did; the old stream is stopped | nothing | no: the choice lives in the page's memory until the call ends |
| The participant chooses a speaker | nothing: the browser routes the other side's sound to that output | nothing | no |
| The meeting is recorded | nothing; the recording is made at the supplier's side by the meeting, not by this page | one event (the recording started or stopped); the page shows its own sentence and reads nothing the event carries | no |
| The connection is interrupted, restored or lost | the SDK's own reconnection traffic to the call hosts | events (restoring, back, lost); same | no |
| The call ends (the meeting is removed, the participant leaves, the connection is lost for good) | the SDK leaves the meeting and unregisters the browser; every stream is stopped | nothing | no; the personal data of the booking is deleted by the purge after the organisation's period (at most 24 hours from the end of the appointment), and the ended state names that period |

The recording itself, its place and its retention belong to the supplier's site settings and the
organisation's own rules; the page only tells the participant that it runs. That is input for the
DPIA, not something this page controls.

### Sharing a screen and closed captions (ADR 0123 points 10 and 12, step 5b)

Still no request of its own, no storage. The page asks the browser for a screen only when the
participant presses the share button; the browser's own picker is the second decision.

| What happens | What leaves the browser | What comes in | Stored by us |
|---|---|---|---|
| The participant shares a screen | the screen's picture, encrypted in transit, to the supplier's call hosts through the SDK; never to us | nothing | no |
| The participant stops sharing (the button, the browser's own control, the staff member, the end of the call) | the SDK takes the stream out of the meeting; the capture is stopped | one event at most | no |
| The staff member shares a screen | nothing | their screen's picture, shown in place of their picture | no |
| Captions are switched on | the SDK asks the meeting to start them and, at that press, for its real-time data link; the page's language is passed on; the call's sound reaches the platform as it did | text made by the platform from the sound of the call, with a speaker; the page shows the text and a word of its own for who spoke, and reads nothing else of the speaker | no: shown and not kept, not logged, not sent to us; gone when switched off or the call ends |

The speaker of a caption is named by the page, not by the platform: the participant's own lines "You", the other side's the name described under *The staff member's name* below, or the team's word for staff.

The real-time data link is asked for at the press, not at the join (`enableAutomaticLLM` stays off,
see step 4c); a participant who never switches captions on never opens it, if the SDK allows that
(a first real meeting shows it). The text of a caption is personal data of the call by nature; the
platform makes it at its side, and what it keeps is for the DPIA, not for this page to control.

| Open until a real meeting | What the page does | What is not known |
|---|---|---|
| Whose speech becomes text | The participant's press asks the meeting to start captions. It is probably meeting-wide: the platform turns the whole call's speech into text, the staff member's too, and a stop by the participant may end the captions for the staff member as well. | Who is affected, who sees the captions, and whether the platform keeps a transcript of the meeting (where, how long): asked of the supplier (`docs/research/call-page-on-the-meetings-sdk.md`, section 14, questions 10 and 11). The staff member is not told by this page. |
| The real-time link and the transcription are closed | Switching captions off stops the transcription; leaving, the end of the call and a failure stop it too, then the meeting is left. The page knows no call that closes the link itself (the prototype has none): the link stays open until the meeting is left. | Whether the SDK has such a call, and whether leaving the meeting closes the link. |
| A shared screen | The page asks the SDK for a display stream and gives no option for sound. Stopping it stops the track the browser gave; the stream is then taken out of the meeting. | That the SDK's display stream asks for no sound of the screen, and that stopping it ends the browser's capture on every browser. |


### The staff member's name (ADR 0123 point 10, step 5c)

Who the participant talks to is learnt from our own server and from nobody else. The video platform
is asked nothing and told nothing for this; the name on the picture is never the name the platform
reports for a member of the meeting.

    staff.screen_name (typed by a manager)          booking claim (pseudonym of who accepted)
                 │                                              │
                 └────────► StaffScreenNames ◄───────────────────┘
                                 │  by the organisation's embedded_call_staff_name:
                                 │  screen_name (default) · name · term
                                 ▼
          GET /b/m/{ref}/call/staff  (the participant's link session, no-store)
                                 ▼
                 {"name": "..."} or {}  ─►  the page's state  ─►  text on the picture and in the captions

| What happens | What leaves the browser | What comes in | Stored by us |
|---|---|---|---|
| The page asks who the participant talks to, on entering the lobby and the call and then every `embedded_call_chat_poll_seconds` while it is there | one `GET` to our own address, the participant's session cookie; no identifier of the staff member | a name (at most 40 characters) or nothing | no: the name lives in the page's state and is gone with the call; nothing in the browser's storage |
| The server resolves the claim | nothing | nothing | the pseudonym-to-row-id map in the web process's memory, rebuilt at most once a minute and only on a miss; it holds pseudonyms and row ids, never a name |

After the booking's purge the claim is gone and so is the name; erasing the staff record clears the
screen name and the account name, and the endpoint answers `{}` for it. The account's name is shown
only where the organisation chose `name`; with the default a staff member without a screen name is shown
by the organisation's word for staff alone.

### The chat beside the call: what the page sends and asks (ADR 0123 point 8, step 7c)

A booking whose task is a conversation (`has_chat`) has a side bar on its call page. Nothing of it
exists in the markup of any other booking, and the video platform is never involved: the chat runs
through our own server and the contact center's task.

```
participant's browser ──POST /b/m/{ref}/call/chat {id, text}──> web ──store (sent)──> call_messages
                                                                   └─HTTPS──> WxCC Task Messages v2 (aliasId = our id, text)
participant's browser ──GET /b/m/{ref}/call/chat?since=&waiting=──> web ──> new messages, states, the staff member's name, closed
```

| What happens | What leaves the browser | What comes in | Stored by us |
|---|---|---|---|
| The participant sends a message | one `POST` to our own address with the participant's session cookie: a random identifier made in the browser and the text | the stored message (identifier, author kind, text as kept, state, time worded in the group's zone) | `call_messages.message_text` and its state, until the booking's purge |
| The page asks what is new, in the turns of its one poll (`embedded_call_chat_poll_seconds`), in every state after the start until the chat is closed and read | one `GET` to our own address: the newest message id it holds and the ids of its own messages it still shows as waiting | only messages newer than that (at most 100 at a time, the page asks again at once), the new state of those waiting, the staff member's name for the participant (never an account name unless the organisation chose that) and whether the chat is closed | nothing new |
| The server hands a message to the contact center | the text and our identifier, to WxCC Task Messages v2 | 202; the confirmation comes later as an event (step 7b) | a message the platform definitely did not take is taken back: nothing stays that never left; one whose answer was lost after the request may have arrived stays `sent` until the confirmation or a refusal settles it |

The thread lives in the page only while it is open; nothing is written to the browser's storage.
The staff member's name for the participant is the one of the staff-name flow above (the screen name
by default). The contact center keeps its own transcript of the same words and our purge does not
reach it (DPIA, ADR 0123 point 18). The participant is asked, above the first message, not to
write identity numbers; there is no filter.

### Meetings without chat, the trial call on the page, the privacy link (ADR 0123 points 5, 8, 9 and 17, step 6b)

A meeting for a booking of a service that uses the call page is created with the platform's own
chat off (`enabledChat` and the two chat privileges); the request still carries only the group's
name and times. The trial call of such a service is, from ADR 0136, a test call in the call page
(`GET /b/m/{ref}/test/call`): no meeting is made, no token is asked and nothing is sent to the
video platform. Its echo test records the participant's microphone for a few seconds in the
browser and plays it back; the recording stays in the page's memory and is never sent, stored or
logged. A trial call of a service whose participants join through the platform's own page is
unchanged (ADR 0071). The group check adds one probe
meeting for such a group (title of the probe, no participant) that asks the site for closed
captions and reads back whether it kept them; it is deleted at once. The organisation's privacy
statement address (`privacy_statement_url`, class D) is an address the organisation chose; it is
rendered as a link on the call page only when it is an https address, and nothing is sent to it
by us (the participant's browser follows it in a new tab, without referrer).

| Data item | Where | Source | Retention | Leaves the system |
|---|---|---|---|---|
| The trial meeting's link (a service whose participants join through the platform's page) | `bookings.trial_join_url` (as before) | the video platform, when the trial call is opened | purged with the contact; the meeting is deleted minutes after it closes | to the participant's browser through the redirect of `/test/go`; never in a log, event or job |
| That the test call in the page was opened | `booking_events` (`trial_joined`, detail `own_page`) | the page | with the timeline; no personal data, no answer of the echo test | no |
| The organisation's instruction of the test call: video, captions, text, per language (ADR 0136 step 2) | `organisation_instruction` (bytes, type, digest) | the organisation's admin with `branding.manage`, uploaded in the portal | until replaced or removed; with the organisation; in the configuration package and the backups; no personal data | to the participant's browser from our own address (`/o/{slug}/instruction/{locale}/{kind}`), never to another host |
| The echo test's recording | the page's memory only | the participant's microphone, in their browser | until the page asks again or closes | no: never sent, stored or logged (ADR 0136 point 3) |
| The captions probe | nothing stored; the finding says ok, off, unknown or refused | the site's answer | replaced by the next check | probe meeting to the platform: the probe's title, the host, times |
| The privacy statement address | organisation setting `privacy_statement_url` | the organisation admin | until changed; no personal data | to the participant's browser as a link |


## Own queue (ADR 0043)

A group with dispatch kind `openplanner_queue` sends nothing to a contact center. Its agents
sign in to the admin portal (OIDC, role `agent`) and claim bookings.

```
admin portal (agent of the group) <── web: first name, booking reference, start, lobby state
agent ──claim──> web ──> bookings.claimed_at, claimed_by (HMAC pseudonym of the OIDC subject)
web ──> agent who claimed: the meeting link (only after the claim)
web ──> audit_events: queue.claimed / queue.released (actor subject, group, booking id)
```

| Data | Where | Source | Retention | Leaves OpenPlanner? |
|---|---|---|---|---|
| First name, meeting link | read from `bookings` | booking form, Webex | as the contact | shown to agents of the group only (link only after a claim) |
| Who claimed | `bookings.claimed_by` (pseudonym, not the subject) | the agent's login | removed by `purge_pii` with the contact; `claimed_at` stays for statistics | no |
| Team invite: first name, booking reference, group, start/end, queue link | built in memory by the worker | `bookings`, the group | not stored by OpenPlanner; **in the team's mailbox outside our purge** (DPIA) | by email to `groups.calendar_invite_address` (own queue only), withdrawn with `METHOD:CANCEL` on cancel, move or suspension; never the meeting link, email or phone |

## Requests and work items (ADR 0121 step 5)

A request of a flow on a counted pool (`service_requests`) and the attempts of staff to handle it
(`work_items`). The personal data of a request with an appointment stays on its booking; a
request without one keeps it in `request_personal_data` (decision D1), written by step 7
(on-demand intake) on. Since #826 the rollback gate
`ROLLBACK_SAFE` is open: a request is made only once an administrator activates an on-demand flow on the own queue of a service with an own queue (no flow activates by itself; contact-center flows stay refused). A rollback never drops this data outside its retention: the
previous image leaves the tables alone, and a downgrade past migration 0113 refuses while a
request-level record holds personal data (`docs/service-flows-compatibility.md`, section 2).

| Data | Where | Source | Retention | Leaves OpenPlanner? |
|---|---|---|---|---|
| Request states and times | `service_requests` (flow and revision, handling, `watchdog_at`, `resolved_at`, personal-data state) | the claim and the watchdog round | as the booking row (cascade), or as the service; no personal data | no |
| Who took the work | `work_items.assigned_to` (pseudonym, not the subject) | the agent's login | emptied by the booking's purge, or with the request-level record | no |
| Name, email, phone, answers of a request without an appointment | `request_personal_data` (the booking's column names, `privacy.REQUEST_DATA_FIELDS`) | intake without an appointment (step 7) | `min(resolved_at, watchdog_at)` plus the organisation's period, at most 24 h (ADR 0149); the row is deleted and the request marked `deleted` | no |
| Who holds the work, and a contact-center attempt (ADR 0121 step 6b) | `work_items.channel` and the attempt states; the task id on the booking (`wxcc_task_id`, as for every task) | the dispatch job and the platform's task events | as the work item; the task id is purged with the booking | the task (the outbound fields of the contact-center payload, plus `openplannerInteraction` for work without a meeting); an event's `origin` id (the booking reference) is read back, its name never |
| A request without an appointment and its access (ADR 0121 step 7) | `service_requests` (`pool_id`, `subject`, `arrived_at`, `public_ref`, `access_hash`, `intake_key_hash`; hashes only, no personal data) and `request_personal_data` | the participant's immediate form (`/g/{slug}/direct` of a pool flow); the browser keeps `op_req` (a random reference and value) | the record and the hashes go at `min(resolved_at, watchdog_at) + 24 h`; the page closes then | no |
| An appointment's arrival (ADR 0121 step 7) | `service_requests.arrived_at` | staff of the own queue (*Check in*) | as the request | no |
| The meeting of an appointment of a video flow (ADR 0121 row 36) | the booking's `video_room_id`, `guest_join_url` and `host_join_url`, as for every booking | the job `create_video_room`, only when the booking's flow is a video call and its service has a video host (`app/domain/booking_video.py`); a booking of a flow without video gets no meeting and no join link | purged with the booking (`PURGED_FIELDS`); the meeting is deleted on cancellation or a move | to Webex Meetings: the same meeting request as any booking (service name, start, end, time zone, host), no participant data |

## Branding and the calendar script (WP3b)

```
superuser ──POST name, colours, logo, fonts, theme file──> web ──SQL──> organisations,
                                                     organisation_logos, organisation_fonts,
                                                     organisation_instruction
visitor ──GET /o/{slug}/theme.css, /logo, /font/{role}──> web (organisation data, no PII)
visitor ──GET /o/{slug}/instruction/{locale}/{kind}──> web (the test call's video, captions, text)
visitor browser ──fetch same page (?day=)──> web   (calendar.js, same origin, no new data)
```

Branding is organisation data, not personal data. Fonts come from our own origin only
(`font-src 'self'`, ADR 0041), so no font or stylesheet request reaches a third party. The calendar script sends nothing the page
link does not already send, and stores nothing in the browser.

The claim that no page sends anything to a third party (ASVS V14.2.3) is proven by `e2e/tests/no-third-parties.spec.ts`: for every public page and
widget page in `e2e/pages.json`, in nl and en, it records every request and fails on any origin other than the app host (and the widget host page's own origin), and
checks that the page's CSP names no other source. The configured video link is the only exit and is followed only after a click, which the test never makes.

## Machine API for contact-center bots (ADR 0023)

```
superuser ──POST name, organisation, groups, scopes, networks──> web ──SQL──> api_clients (secret: SHA-256 only)
WxCC AI Agent ──POST /api/agent/v1/oauth/token (client id + secret)──> web ──> api_access_tokens (SHA-256 only)
WxCC AI Agent ──GET groups, availability (bearer token)──> web: group names, free times, places left
WxCC AI Agent ──POST change-requests: phone number, appointment code, action, start──> web
    web: phone number and code compared in memory with the group's bookings ──> change_requests (ids, times; no phone, no code)
    web ──> jobs: send_change_request (booking id only) ──> participant's own email / SMS ──> /b/m/{ref}/change
WxCC AI Agent <── 202 {id, action, start, status, expires_at}: the same answer with or without a match
```

| Data item | Where | Source | Retention | Leaves the system |
|---|---|---|---|---|
| Client name, organisation, groups, scopes, networks | `api_clients`, `api_client_groups` | superuser | until removed (configuration, no personal data) | no |
| Client secret | SHA-256 in `api_clients`; shown once on screen | OpenPlanner | until rotated | only to the superuser's screen, once |
| Access tokens | SHA-256 in `api_access_tokens` | OpenPlanner | 10 minutes; expired rows removed on the next issue | to the bot |
| Caller IP address | compared in memory, not stored | bot | not stored | no |
| Free times | computed | schedule | not stored | to the bot (no personal data) |
| Phone number and appointment code of a change request (step 2) | compared in memory with `bookings.phone` and the code derived from the booking's salt; never stored, logged or audited | the caller, through the bot | not stored | no |
| Change request | `change_requests`: public id, client id, group, requested start (none for a cancellation), matched booking id (or none), times | OpenPlanner | deleted `agent_change_request_retention_days` (default 30) after it expired, or with its group or booking; no personal data | id, action, start, status and expiry to the bot that asked |
| Appointment code | derived on demand (HMAC of the booking's salt under `MANAGEMENT_TOKEN_KEY`); not stored | OpenPlanner | matches nothing after the purge (no phone number, no longer confirmed) | to the participant: booking page and messages, only where the organisation switched change requests on |

No personal data flows to the bot. A change request carries the caller's phone number and
appointment code in; both are compared in memory and never stored outside `bookings`. On a
match the participant, not the bot, gets the message to confirm.

## Holiday calendars (ADR 0025)

```
superuser ──POST calendar name/slug, holiday date/name, year──> web ──SQL──> holiday_calendars, holidays
organisation admin ──POST ticked calendars──> web ──SQL──> organisation_holiday_calendars
group admin ──POST source, own calendars, kept-open date──> web ──SQL──> groups.holiday_source,
                                                                 group_holiday_calendars, group_holiday_open_days
participant ──GET /g/{slug}──> web (holidays are closed days: no times, no holiday data shown)
```

Holiday calendars are configuration, not personal data; nothing leaves the system. Changes are
audited with keys only (`<calendar>:holiday.add`, `calendars`, `holiday.open`).

## Updates from the admin portal (ADR 0029)

```
worker ──GET releases?per_page=100&page=N (≤ 10 pages, newest by version); the channel is
        applied in the domain (ADR 0059, 0067;
        no data sent; optional read-only token)──> api.github.com
        <── tag, release page, publication time, notes ── stored in release_checks and
            release_listing (notes as PR titles and numbers only; authors stripped, ADR 0067)
worker ──GET contents/support.json (ADR 0116; no data sent)──> api.github.com
        <── the support index: lines and their status ── stored in release_checks.support
superuser ──POST update / restore / cancel──> web ──SQL──> update_requests (versions, subject id)
superuser's browser ──GET /admin/updates/progress (every 5 s while open; ADR 0048)──> web
        <── steps and status of the request (no personal data) ──
host updater ──docker exec python -m app.cli (claim, progress, report)──> web ──SQL──>
             update_requests (status, step), audit_events
             ──backup-db──> data/backups/request-<id>.db (copy of the whole database: PII)
             ──pg_dump of idp-db | backup-idp──> data/backups/request-<id>.sql.gz (staff accounts
               and password hashes of the bundled provider, production only; ADR 0106 point 13)
cluster updater (Kubernetes, ADR 0114 point 12) ──kubectl exec python -m app.cli (the same
             commands)──> web; ──Kubernetes API──> the Deployment (image digest, replicas,
             annotations without data); a restore Job on the same volume puts the backup back
```

Nothing about participants leaves the system: the release lookup sends no data. The database
backups the updater takes before every change contain the PII of `bookings`; they stay in the
data volume with mode 600 and are deleted after 24 hours (`backup-db --prune` on every updater
run and, as a second safety net, by the worker's hourly housekeeping); where the bundled provider
runs on `idp-db` the same holds for its dump (`request-<id>.sql.gz`: accounts and password hashes). A backup that is put back is minutes old: purge jobs that ran after it are still pending
in it and run again on the next worker cycle.

## Maintenance mode (ADR 0038)

```
superuser ──POST /admin/maintenance/on|off (reason code, expected end)──> web ──SQL──> maintenance_state
host (CLI, updater) ──docker exec python -m app.cli maintenance──> web ──SQL──> maintenance_state, audit_events
operator ──MAINTENANCE_MODE (environment)──> web (no database read)
admin ──POST (any change) during maintenance──> web ──refused──> audit_events (permission, target slugs)
participant ──GET/POST /g/{slug}…, /b/m/{public_ref}/cancel|details|reschedule──> web ──503 maintenance page (no write)
bot ──non-GET /api/agent/v1/… (not the token)──> web ──503 {"error": "maintenance"} (no write)
```

The switch holds a subject identifier or a host actor, times and a reason code: no personal
data. A refused change is audited with its permission and target only, never the form content.

## HTTPS certificate (ADR 0030, ADR 0064, ADR 0070)

```
proxy ──ACME (https)──> Let's Encrypt: TLS_DOMAIN, ACME_EMAIL (operator), public key
Let's Encrypt ──HTTP-01 / TLS-ALPN-01──> proxy (ports 80/443): challenge token only
visitor ──https──> proxy ──http, edge network──> web (X-Forwarded-For set by the proxy)
   over IPv4 and IPv6 alike: Docker forwards both to the proxy with NAT (the dual-stack edge
   network), so X-Forwarded-For is the visitor's own address; web only compares it in memory
   (rate limits) and keeps nothing but its pseudonym (ADR 0053); the hop to web stays IPv4
   own proxy on another machine ──https (WEB_TLS_CERT_FILE/KEY_FILE)──> web (ADR 0091 point 3)
proxy ──proxy.log on proxy-status (JSON, rolled at 1 MiB)──> worker, web (read-only): the proxy's
   own lines, never a request (ADR 0129 step 3); of each only time, level, logger and message are
   read, the message with addresses as caller pseudonyms (ADR 0053) and no path or URL, then
   logged as proxy.line or proxy.security (stdout, log destinations) and shown on System status
   (the file itself is the proxy's raw runtime log, unmasked as `docker compose logs proxy` is:
   an error line of the reverse proxy can name a request's address and path; it stays on the
   host's volume, rolled at 1 MiB with two old files, and leaves it only masked); a WAF finding
   (ADR 0129 step 4) is reduced in the proxy by its own log encoder to rule, action, severity,
   attack class, phase, score, request part, path class and address, never the path, query,
   headers or body, and logged by the worker as proxy.waf.finding with the caller pseudonym;
   many findings of one caller become the security event waf.burst in audit_events
worker ──TLS handshake, no request──> proxy (public name, port 443): reads the public certificate
       ──> certificate_checks (issuer, names, validity, finding; no personal data; ADR 0064)
```

```
web ──> portal-certs volume (uid 10001, mode 600): private key + CSR made here (ADR 0070)
superuser ──https, admin session──> web: the CSR (public) out; the certificate chain in
   (a migration: chain + private key in, the key written to the volume only)
web ──> own_certificates: chain (public), public key, fingerprint, subject, issuer, names,
        validity; audit_events: fingerprint + expiry only
web ──portal-certs volume──> proxy: privkey.pem, fullchain.pem, serial
```

**The database holds certificates but no private keys** (DPIA input): the key of an own
certificate is made on the host or imported straight into the `portal-certs` volume, which the
database backup leaves out on purpose; it is never in a log, an audit event, an error message or
a page. It concerns the organisation's server identity, not a participant. The CA learns the domain name and the operator's e-mail address; no participant data
leaves through this flow. The proxy keeps no access log and logs an answer it makes itself below its level, so booking
paths with management tokens are not written in normal operation; an answer that breaks off
after its headers is the exception (threat model, proxy logs; ADR 0126). Certificates are logged publicly in Certificate Transparency logs (domain
name only).

## Outbound connections and the hop to web (ADR 0091)

Every connection that leaves the installation, or crosses a machine boundary, in one table
(ASVS V1.3.6, V13.1.1). **A PR that adds an outbound connection adds its row here.** *Class* is
who sets the destination (ADR 0042): A bootstrap and B deployment are the host's environment, C
is the superuser in the portal. Organisation-level addresses are entered by the superuser too, per
organisation (the permissions are locked to the superuser, ADR 0039). *Guard* says whether the destination goes
through the outbound guard (`app/adapters/outbound.py`: https only, public addresses only, no
redirects, size cap); where it does not, the destination is set by the host or the superuser only
and must be https (or the named secure transport) in production.

| Connection | From → to | Protocol | Encryption in production | Set by | Guard | Carries |
|---|---|---|---|---|---|---|
| Mail | worker → the organisation's SMTP server; else the `SMTP_HOST` fallback | SMTP, port 587 (STARTTLS) or 465 (implicit TLS) | Required: saving a server without TLS is refused and so is sending to one (ADR 0091 point 4); exception `SMTP_PLAINTEXT_RELAY_ALLOWED` (B) for a relay on a trusted network | The superuser per organisation (`integrations.manage`); fallback B | no | Participant name, email address, dates, join and management links |
| SMS | worker → the provider's API (today Webex Connect) | HTTPS | Required: https only, no credentials in the address | The superuser per organisation (`integrations.manage`; address, API key sealed, ADR 0008) | no | Phone number, first name, date, time, team, management link |
| Webex Meetings | web, worker → `webexapis.com/v1` (OAuth token from the same host) | HTTPS | Required | B (`WEBEX_API_BASE_URL`, default Webex; changed only for test doubles); credentials A/B or sealed | no | Group name and times; host, never participants. For the call page's guest (ADR 0123): a pseudonymous subject and the first name or the organisation's word, nothing else |
| Webex Messaging API | worker → `webexapis.com/v1/messages` with the bot token of the platform or the organisation (ADR 0082 points 9 and 12) | HTTPS | Required | The superuser on *Koppelingen* and per organisation on its *Koppelingen* (token sealed, write-only); the room id per alert target or per group (`fallback_space_room_id`, `group.edit`) | no | Alerts: codes, slugs, times, a count, the version, a portal link (no participant data). During a fallback: a booking's start time and first name and a link to the queue, never the host join link; kept in Webex after the purge |
| Webex Contact Center | web, worker → the WxCC API of the region: the organisation's own host and Service App when it has a connection (ADR 0032 point 9), else the installation's | HTTPS | Required: https only; internal hosts refused for an organisation's connection | C (`WXCC_API_BASE_URL`, superuser) or the organisation's sealed connection (superuser); service app sealed | no | First name, host join URL, routing variables (ADR 0081), contact-center codes of the required skills (ADR 0121 step 4b; catalogue codes, no personal data) |
| Identity provider, platform | web → `OIDC_DISCOVERY_URL`, token and key endpoints | HTTPS | Required: production refuses an http discovery URL, except the bundled provider's internal address with an https `OIDC_ISSUER` (row *Bundled identity provider, internal*, ADR 0125) | A (environment) | no | OIDC protocol: authorisation code, PKCE, client secret; no participant data |
| Identity providers, organisation | web → discovery, token and key endpoints of an organisation's IdP (ADR 0083) | HTTPS | Required | The superuser per organisation (`identity_providers.manage`; confined to its own domains) | yes | OIDC protocol only |
| Log destinations | web, worker → syslog, Splunk, Elastic or an HTTP collector (ADR 0085) | `syslog+tls` or `https`; `syslog+tcp`, `syslog+udp` and `http` only outside production | Required: production refuses clear-text transports when saving | C (superuser, portal; credentials sealed) | no | Masked log lines and audit, system and security events: no PII fields (ADR 0034, 0040) |
| ACME | proxy → the ACME CA (Let's Encrypt) and CA → proxy challenge on 80/443 | HTTPS (ACME); HTTP-01 on 80 | Required towards the CA | B (`ACME_CA`, `ACME_EMAIL` in `proxy.env`) | no | Domain name, operator email address, public key |
| Public website (hosted at TransIP, ADR 0113) release list | visitor's browser → `api.github.com` (`openplanner.nl`, ADR 0110) | HTTPS | Not required (a copy is built into the page) | Fixed in `site/static/site.js` and the page's CSP | no | The visitor's IP address reaches GitHub; nothing about participants, no cookie |
| Public website release notes (`/release-notes/`, ADR 0144) | visitor's browser → `api.github.com`, the same request; the page shows the release notes block of the releases published after its build, as text | HTTPS | Not required (the notes known at the build are in the page) | Fixed in `site/static/site.js` and the page's CSP | no | The visitor's IP address reaches GitHub; the text shown is public product text from the repository's own releases, nothing about participants or installations |
| Release channel | worker → `api.github.com` (release list, and `support.json` through the contents API, ADR 0116); host updater, or the cluster updater on Kubernetes (ADR 0114 point 12) → GHCR and GitHub (images, signatures; cosign verifies keyless against Sigstore) | HTTPS | Required | Repository: C (`UPDATE_REPOSITORY`); the hosts are fixed in the code and the updater | no | Nothing about participants; optional read-only token |
| Certificate probe | worker → the public address, port 443 | TLS handshake, no request | Is the TLS check itself | B (`PUBLIC_BASE_URL`) | no | Nothing; reads the public certificate (ADR 0064) |
| Public address round trip | worker, and `address-check` → `PUBLIC_BASE_URL` and, when set, `WEBHOOK_BASE_URL`: `GET /api/v1/instance?probe={nonce}` | HTTPS | Required: the address must be https in production; the certificate is verified against the host's CA bundle | B (`PUBLIC_BASE_URL`, `WEBHOOK_BASE_URL`); kill switch `PUBLIC_ADDRESS_CHECK_ENABLED` (B) | no | Nothing about participants: a random nonce out, the instance id (a random UUID), the scheme seen and whether the forwarded headers were honoured back; no address in the answer (ADR 0086) |
| DNS checks | worker → the host's resolver (`/etc/resolv.conf`): TXT lookups of the sender domains in use (SPF, DKIM, DMARC; ADR 0073, also on schedule from step 2, stored as verdicts only in `mail_domain_checks`) and, from ADR 0083 step 3, the organisation's domain claims | DNS (UDP/TCP 53) | Not encrypted by the application; the answers only fill a status, they gate nothing | Names: the superuser (sender domain, domain claims); resolver: the host | no | Domain names only, never personal data |
| Proxy to web, bundled | proxy → web at its fixed address `172.31.240.3:8000` on the `edge` network of one host (`WEB_UPSTREAM`) | HTTP | **Recorded exception** (ADR 0091 point 2): the hop is meant never to leave the host, and whoever reads the bridge already has the host and the TLS keys. The proxy reaches web at its address, never by the name `web`, so while web is not running (recreated on an update, stopped by the updater for a restore, restarting) the hop fails and nothing else receives it (ADR 0125 step 2), with `--idp own` too | B (`docker-compose.yml`, fixed addresses) | n/a | Everything the visitor sends |
| Bundled identity provider, internal | web, worker → the provider at its fixed address `172.31.240.4:8080` on the `edge` network of one host: the login's discovery, token and key endpoints (`http://172.31.240.4:8080/idp/realms/openplanner/...`) and the staff directory's admin API (`KEYCLOAK_ADMIN_URL`, ADR 0095) | HTTP | **Recorded exception** (ADR 0125, next to ADR 0091 point 2): the hop is meant never to leave the host, and whoever reads that network already has the host, the secrets files and the provider's database. Browsers reach the provider through the proxy over https; production accepts an http discovery URL only when it is exactly this address and `OIDC_ISSUER` is https. No name is resolved, so while the container is down the hop fails and nothing else receives it (ADR 0125 step 2, threat model) | A and B, written by `scripts/render-keycloak-realm.sh` into `secrets/keycloak-app.env` (`OIDC_DISCOVERY_URL` and `KEYCLOAK_ADMIN_URL` A, `OIDC_ISSUER` B); the address is fixed | n/a | Client secret, authorisation code, ID token (a staff member's name, e-mail address and roles); the directory's client secret and staff accounts (names, user names, e-mail addresses, roles) |
| Proxy to the bundled identity provider | proxy → the provider at `172.31.240.4:8080` on the `edge` network (`IDP_UPSTREAM`, the `/idp` route of ADR 0112, its login paths only, ADR 0126) | HTTP | **Recorded exception** (ADR 0125): the browser's leg to the proxy is https; the leg on one host is not. The route names the address, never `idp`, so while the container is down `/idp` answers 502 and nothing else receives it (ADR 0125 step 2, threat model) | B (`proxy.env`, written by the installer with `--idp bundled`, removed with `--idp own`) | n/a | What browsers send to `/idp/realms/openplanner/*` and `/idp/resources/*`: staff passwords, one-time codes and Keycloak's cookies. Not the portal's cookies: the proxy removes every `__Host-` cookie and `lang` before the request leaves it (ADR 0126 point 3) |
| Bundled identity provider to its database | `idp` → the database at its fixed address `172.31.240.18:5432` on the internal network `idp-store`, which only these two containers join and which has no way out (production, ADR 0106 point 4) | PostgreSQL, no TLS | **Recorded exception** (ADR 0125): the hop is meant never to leave the host; Keycloak reaches the database at its address (`KC_DB_URL_HOST`), never by the name `idp-db`, so while the database is not running the hop fails and nothing else receives it (ADR 0125 step 2) | A (`secrets/keycloak.env`, `secrets/idp-db.env`, written by `scripts/render-keycloak-realm.sh`) | n/a | Staff accounts with their password hashes, sessions, the database login |
| Proxy to web, own proxy | an own reverse proxy on another machine → `web:8000` | HTTP, or HTTPS when `WEB_TLS_CERT_FILE` and `WEB_TLS_KEY_FILE` are set | HTTPS expected: *System status* warns while `FORWARDED_ALLOW_IPS` names another address than the bundled proxy's and web serves no TLS (ADR 0091 point 3) | B | n/a | Everything the visitor sends |

Not outbound but listed so the picture is complete: webhooks from Webex and WxCC reach `web`
inbound and are verified by signature or token (`docs/webhooks.md`); the container logs leave
the host only if the host ships them (`docs/runbook.md`).

## The SQLite package is gone (ADR 0089, ADR 0099 step 5)

The package of ADR 0089 (a SQLite file with the secrets sealed under a passphrase) is neither
written nor read any more: no portal import form, no `PUT /api/agent/v1/configuration/package`,
no `config show|env|import`, no package in the installer. The configuration leaves and enters an
installation only as the JSON document of the next section.

Skills, capacity pools and flows with every revision are configuration and travel in a configuration document (ADR 0121 step 2b-ii): by natural key (a skill or a counted pool by code, a flow by its service and code, a revision by number), never by id, and without `published_by`. Which person holds which skill (`staff_skills`) is state like `staff` and is neither exported nor imported; a `replace` document archives a skill, pool or flow that something still refers to instead of deleting it, so no grant and no booking loses its reference. An import that removes a service or an organisation that nothing refers to removes their pools, flows and skills with it (the foreign keys cascade). A document holds no participant data: the state tables (`bookings` with every PII field,
`slots`, `jobs`, `booking_events`, `call_status`, `audit_events`, `staff`, …) are not configuration and no document carries them
(`app/domain/configuration_tables.py` classifies every table, and a test fails when one is in neither
set). A document holds every integration secret of the platform only sealed under its passphrase, or,
when the host allows it (ADR 0099 step 4a), in clear text on purpose; it is never kept anywhere by
the server beyond the review window of the portal.

## Configuration document (ADR 0099)

```
admin ──POST …/configuration/export (secrets? passphrase)──> web ──read configuration tree, keep what the admin may change, seal secrets under scrypt(passphrase)──> JSON document ──download──> admin
admin ──POST …/configuration/plan (document, passphrase)──> web ──parse, open sealed values, plan against the tree──> plan page (paths, field names, no values)
web ──keep the uploaded document (still sealed) in process memory, one per admin and scope, CONFIGURATION_REVIEW_MINUTES──> token in the apply form
admin ──POST …/configuration/apply (token, passphrase)──> web ──plan again in the write lock, write all or nothing, one audit event per change──> configuration tables
web ──guarded GET──> a new or moved identity provider's /.well-known/openid-configuration (issuer only, before the lock)
host ──python -m app.cli config export --format json|plan|apply──> the same service, actor system:cli
```

A document holds configuration only: no participant data, no state tables, no staff, and the
secrets sealed under the passphrase alone, so a document exported without secrets holds none.
It holds business addresses (a group's video host and invitation address, alert targets,
contact blocks). The uploaded document lives in the web process's memory until it is applied,
discarded or lapsed; it is written nowhere, and the passphrase is kept nowhere.

## Configuration document (ADR 0099)

```
admin ──POST …/configuration/export (secrets? passphrase)──> web ──read configuration tree, keep what the admin may change, seal secrets under scrypt(passphrase)──> JSON document ──download──> admin
admin ──POST …/configuration/plan (document, passphrase)──> web ──parse, open sealed values, plan against the tree──> plan page (paths, field names, no values)
web ──keep the uploaded document (still sealed) in process memory, one per admin and scope, CONFIGURATION_REVIEW_MINUTES──> token in the apply form
admin ──POST …/configuration/apply (token, passphrase)──> web ──plan again in the write lock, write all or nothing, one audit event per change──> configuration tables
web ──guarded GET──> a new or moved identity provider's /.well-known/openid-configuration (issuer only, before the lock)
host ──python -m app.cli config export --format json|plan|apply──> the same service, actor system:cli
```

A document holds configuration only: no participant data, no state tables, no staff, and the
secrets sealed under the passphrase alone, so a document exported without secrets holds none.
It holds business addresses (a group's video host and invitation address, alert targets,
contact blocks). The uploaded document lives in the web process's memory until it is applied,
discarded or lapsed; it is written nowhere, and the passphrase is kept nowhere.

## An external database (ADR 0143 step 2)

With `DATABASE_URL=postgresql+asyncpg:...` every personal field listed under *Stored personal data*
lives in a PostgreSQL database run by someone else, over the network. Nothing else changes in
what is stored or sent. What is new:

- **The database service is a processor.** It holds the tables, its write-ahead log, its backups,
  any read replica and any logical dump. The 24-hour purge deletes fields from the live tables; the
  copies in those places hold the old values until they expire, so the operator keeps the service's
  backup and recovery retention at or below the bound the portal states (ADR 0143 point 11, built
  in step 5), and a restore runs the purges again before the application serves.
- **Until step 5 production refuses a PostgreSQL URL** (`ENVIRONMENT=prod`), so no personal data
  of a real participant reaches an external database before that retention is in place.
- **The connection** carries the personal fields in both directions: TLS 1.2 or higher with the
  certificate and host name checked for any host but this machine, never switched off.
- **The URL and its password** are bootstrap secrets (class A): in the environment or a file, never
  in the database itself, the portal or a log line.

## Residual data after a purge (WP-A3, PI-08)

A purge sets the personal columns of a booking to NULL. SQLite would leave the old values in the
freed space of the page and in older frames of the write-ahead log (`-wal`), so two fixed rules
(constants, not settings; they are privacy rules like the list of personal fields) close that:

- `PRAGMA secure_delete=ON` on every connection (`app/adapters/db/engine.py`): content that is
  deleted or overwritten is zeroed in the page, not just marked free.
- `PRAGMA wal_checkpoint(TRUNCATE)` after a round of the worker that ran `purge_pii` jobs, after
  a retention sweep that purged something, and after `python -m app.cli purge-overdue`
  (`checkpoint_wal` in `app/adapters/db/maintenance.py`): the log is folded into the database
  file and emptied. A reader that holds the log open makes the checkpoint partial; the next one
  finishes it. A failing checkpoint is logged (type only) and never fails the purge.

The test `tests/adapters/db/test_secure_delete.py` books with a marker in every personal field,
purges, checkpoints and asserts that the marker is in neither the database file nor the `-wal`.

What remains is outside the application and is the hosting party's responsibility (O7):

- **Blocks on the volume.** `incremental_vacuum` returns freed pages to the file system; the
  file system and the storage underneath (SSD wear levelling, copy-on-write, journals) may keep
  the old blocks until they are reused. The mitigation is encryption of the data volume at rest
  with a key that is destroyed with the volume.
- **Snapshots and backups.** A volume snapshot, a hypervisor snapshot or a back-up copy taken
  before the purge still holds the data until it expires. The update back-up (24 h, ADR 0029)
  holds purge jobs that were still pending, and the purge runs again after a restore; a
  disaster-recovery copy is outside the application (WP-A4). The hosting checklist names the
  snapshot and back-up retention, which must not exceed the retention promised in the DPIA.
- **Memory and swap** of the running processes are not scrubbed.

## Retention matrix (ADR 0102 point 14, PI-01)

One row per table of `app/adapters/db/models.py` that holds personal columns or identifiers that
lead to a person. *Removed by* names who deletes it. *Restore* says what a restored back-up
does with it (ADR 0102 point 9): the procedure always runs `purge-overdue` before the system
goes back online, so booking data that was already deleted on the live system is deleted again.
**The word is "deleted", never "anonymised":** what the purge does is delete fields from the
appointment; the booking row stays, and its times and reference can identify a person together
with data held elsewhere. The row itself is deleted `booking_row_retention_days` after
`pii_purged_at` (ADR 0102 step 4, built): the worker first merges it into `booking_day_counts`.

| Table | Personal columns | Held for | Removed by | Restore |
|---|---|---|---|---|
| `bookings` | `first_name`, `last_name`, `email`, `phone`, `form_answers`, `guest_join_url`, `host_join_url`, `trial_join_url`; provider links `video_room_id`, `trial_room_id`, `contact_center_task_id`, `wxcc_task_id`; `claimed_by` (the list `privacy.PURGED_FIELDS`) | slot end + 24 h, cancellation + 24 h, or sooner with the organisation's `personal_data_retention_hours` (class D, 1 to 24, ADR 0149); a suspended booking at most until the earlier of closure end + 30 days and `closure_max_retention_days` after the slot end | the `purge_pii` job, else the daily retention sweep, else `python -m app.cli purge-overdue`; `management_token_hash` is replaced by a random value, `booking_events.message` emptied | `purge-overdue` runs before the system is back |
| `request_personal_data` (ADR 0121 D1) | `first_name`, `last_name`, `email`, `phone`, `form_answers` (`privacy.REQUEST_DATA_FIELDS`); and `work_items.assigned_to` | the request's end or its watchdog deadline, whichever is first, plus the organisation's period of at most 24 h (ADR 0149) | the row is deleted and the request marked `deleted` (the deletion of step 5b); the pseudonym of an appointment request goes with the booking's purge | as `bookings` |
| `bookings` (what stays after the purge) | `management_token_salt`, `public_ref` (random, names no one), `locale`, `consents`, times, `closure_id`, `change_reason`, status | until `booking_row_retention_days` (class C, default 730 days, 365 to 3650) after `pii_purged_at` | the worker's daily housekeeping (`booking_rows.rollup`): merges the row into a count per group, day and status, then deletes it with its events, call status and finished jobs; never a row that still holds personal data or has an open job | `purge-overdue` first; rows already merged stay merged |
| `booking_day_counts` | none: group, UTC day of the slot, final status, a count and the latest `pii_purged_at` among them | for good: statistics without a person or an identifier | deleted with the group (cascade) | as the live system |
| `usage_events` | none: fact kind, the UTC hour (never an exact time), organisation, group and the codes and numbers of `privacy.USAGE_FIELDS`; no booking id, reference or free text, so a row cannot be joined back to an appointment | the outbox of the rollup (ADR 0117, built from step 2): until the worker has rolled it up and `reporting_event_retention_days` (class C, default 35, 7 to 90) have passed | the worker's rollup (every `reporting_rollup_interval_minutes`, class C); no cascade, statistics outlive the group | as the live system |
| `data_migrations` (ADR 0116 point 8) | none: the name of a long data step, its state, rows done and in total, the type or code of its last failure, times | until the step is finished and its contract migration has run; then it stays as the record | dropped by the downgrade of its migration | host state, not carried by the configuration package (`STATE_TABLES`); a restored backup brings back the steps as they were, and a step that runs again is safe because a batch is idempotent |
| release bundle `openplanner-bundle-X.Y.Z.tar` (ADR 0116 point 11, a file, not a table) | none: the images, SBOMs, chart, release notes, the release index and signed checksums of one release; built from the repository by the release job | the operator removes the file; the host removes its unpacked copy after loading | not applicable | not part of a backup; the loaded images are the installation's own |
| backup copies by model (ADR 0116 point 13; a file, not a table) | all personal data of the database, as a whole | the updater's copy 24 hours in the data volume; a private installation's own copy and a hosted installation's nightly copy no longer than the longest hold of personal data plus 24 hours (the closure maximum, ADR 0102) | the owner of the regime: the customer (private), we (hosted); the hosting contract names them | **a restore from an older copy brings back deleted personal data**: `purge-overdue` before the application is open (runbook, *Restoring a copy by hand*), `move.db` of *Move an installation* deleted on both hosts |
| `usage_rollup_state`, `usage_backfill` | none: the watermark of the rollup, the time of its last run, the backfill cutoff; one booking id per booking already backfilled | `usage_backfill` with the booking row (cascade); the state row for good | cascade with the booking (`usage_backfill`) | as the live system |
| `usage_hour`, `usage_staff_hour` | none: counts and sums per hour, group, metric and cut (metric S2, the team's utilisation, is two such cells, agent-seconds on duty and seconds of scheduled calls, with no person in them); `usage_staff_hour` holds a team member's row id (`staff_id`) and exists for the team view, which is off by default (ADR 0117 point 9) | `reporting_retention_months` (class C, default 25, 13 to 60) | the worker's rollup run; a removed team member's rows, and the facts of theirs still waiting for the rollup, fold into one *former team members* row in the transaction that removes the person; facts about a team member (`usage_events.staff_id`) are written only while the organisation has `reporting_staff_view_enabled` on (class D, default off), and only for calls an agent claimed from the own queue | as the live system |
| `wallboard_links` | none about a participant: the screen's name, the hashes of the token and of the screen's session secret (never the secrets), the ACL and the pinned range of the screen's address (staff equipment: an IPv4 `/32` or an IPv6 `/64`), the subject of the admin who made it, moments | until the link is deleted with its group or organisation; an expired or revoked link stays on the list for the admin to see (ADR 0117 point 20, step 14) | the organisation admin makes and revokes it; the screen's requests only read, and write *last used* at most every ten minutes; the pinned range is shown to the organisation admin on the list and is in no log line and no audit event | as the live system |
| `report_subscriptions` | none: organisation, group, period, weekday, day of the month, and the row ids of staff members (a person is named by their staff record, never by address) and who made it | until an administrator deletes it; it goes with its organisation or group; a removed staff record stays in the list as a name that no longer resolves and is skipped | the administrator, or the cascade | as the live system |
| `report_digest_runs` | none: subscription id, due date, status and counts | with the subscription (cascade) | the cascade | as the live system |
| `booking_events` | `message` (provider reason, up to 300 characters, masked); kind, time and reason code carry no personal data | `message`: as the booking's purge; the rest with the booking row | the purge empties `message`; the row goes with the booking (cascade) | as `bookings` |
| `call_status` | none: states and times of the meeting and the work item, by booking id | with the booking row | cascade with the booking | as `bookings` |
| `jobs` | none: booking id, type, run time, status, last error as a reason code (no payload with personal data) | pending jobs until they run; the row with the booking | the purge job is the last job of every plan; cascade with the booking | restored jobs find their booking purged or stale and end silently |
| `participant_link_sessions`, `participant_link_bookings` | none: hash of a random cookie value, booking ids | cookie lifetime (ADR 0093); a purged booking leaves every session at once | the purge; the worker's clean-up of lapsed sessions | sessions of the copy are lapsed or hold only purged bookings |
| `staff` | `subject`, `display_name`, `roles`, first seen, last login, last seen, last logout, `status` (active, suspended, erased) and `status_at` | replaced at every login; after `staff_retention_days` without a login `display_name` and `roles` are emptied, the memberships and refused values deleted, `status` becomes `erased` (ADR 0046 step 2). The `subject` and the times stay as a pseudonym so `audit_events.actor` still resolves to "an erased person"; they go with the audit events (`AUDIT_RETENTION_DAYS`) | the worker's daily housekeeping (`StaffLifecycleService.erase_inactive`, idempotent); the superuser for a suspended person | an old copy holds the names again until the worker's next run erases them; the restore procedure ends all sessions |
| `staff_memberships` | role key, organisation and group slugs by staff id | replaced at every login; deleted at erasure | the erasure; cascade with `staff` | as `staff` |
| `staff_refused_entitlements` | `value` (prefix, role key, IdP values), reason code, organisation | replaced at every login; deleted at erasure | the erasure; cascade with `staff` | as `staff` |
| `audit_events` | `actor` (admin subject), `detail`, `message`; for security events `client:<16 hex>` (HMAC pseudonym of the caller's address, never the address) | admin actions `AUDIT_RETENTION_DAYS` (730); system 90 days; security 365 days; diagnostic 7 days (ADR 0040) | the worker's housekeeping by category | older rows return and are removed at the next housekeeping |
| `admin_sessions` | `subject`, `provider`, `claims` (the login claims as JSON, with the display name), times | until the session ends (logout, idle, absolute end, newer login) and the worker's clean-up (ADR 0098) | `AdminSessionService.clean`; `sessions end-all --reason restore` after a restore | all sessions are ended by the restore procedure |
| `diagnostic_modes` | `started_by` (admin subject) | until `until` (hours, `diagnostic_mode_hours`) | the mode ends by itself; the row is replaced by the next one | expires on its own |
| `organisation_contacts`, `group_contacts` | phone numbers, email addresses and links of the organisation or the team: general contact points, not participants | until changed | an admin edits or removes them; deleted with the organisation or group (cascade) | as the live system |
| `groups.video_host_email` | the address of the Webex host account of the group (a staff or functional address) | until changed | an admin; deleted with the group | as the live system |
| `webhook_events` | none: provider, a digest of scope and event identity, time | 30 days (`WEBHOOK_MEMORY`) | the next webhook handled forgets the old keys | expires on its own |
| `data/backups/*.db` and `*.sql.gz` (files, not a table) | a copy of the whole database, so every column above as it was at the update; next to it, in production with the bundled provider, the `pg_dump` of its database (staff accounts, password hashes; ADR 0106 point 13) | 24 hours (`BACKUP_LIFETIME`, fixed); the volume must be encrypted (ADR 0102 point 7) | the updater (`backup-db --prune`) and, as a second safety net, the worker's hourly housekeeping; *System status* shows the oldest age and warns past 24 h plus 2 h | a copy that is put back is minutes old; `purge-overdue` still runs before the system is back |
| Disaster-recovery copies of the host (outside the application) | the same, as of the moment of the copy | the maximum age in the hosting agreement, consistent with the DPIA (reference: PII term plus 7 days) | the hosting party, with a record of destruction (ADR 0102 point 8; open point O7) | older than the live data: `purge-overdue` is mandatory before the system is back (runbook, *Backup and restore*) |

Tables not listed hold no personal data: the organisation's own texts, colours, logo and font,
schedules, holidays, closure texts and images (stripped of metadata), settings, certificates
(public part), integration credentials (sealed, no participant data), identity-provider
registration, API clients, update and release records. A table that gets a personal column adds
its row here in the same PR.

## Shared by all organisations of an installation (TEN-06, BP-4)

For the DPIA: the processing of every organisation of one installation passes through the same
components, so these are common to all of them. One installation serves **one data controller**
(BP-4); organisations of different controllers get their own installation.

```mermaid
flowchart LR
    pA([Participants of org A]) --> web
    pB([Participants of org B]) --> web
    web --> db[(One database<br/>one volume, one backup)]
    worker --> db
    worker -- own SMTP of the organisation<br/>or the env fallback --> mail[Mail server]
    worker -- first name, host join URL,<br/>routing codes --> cisco[One Webex Service App<br/>One WxCC org]
    keys[Keys in .env:<br/>MANAGEMENT_TOKEN_KEY<br/>SETTINGS_ENCRYPTION_KEY] --> web
    keys --> worker
    web --> logs[One log platform<br/>ids, slugs, codes; no PII]
    su([Superuser and host team]) --> web
    su --> db
```

| Shared item | Personal data it can reach | Retention | Owner |
|---|---|---|---|
| Database and volume | Bookings of all organisations until the purge (`slot.end + 24h`), then overwritten | As the retention matrix; backups must not exceed the promised retention | Controller / hosting party |
| Keys in `.env` | None by themselves; with the database they open tokens and integration secrets | Until rotation (ADR 0094) | Host team |
| Cisco tenant | First name, join URL and routing codes of all organisations' calls | Cisco's own retention; see the processor questionnaire (WP-C1) | Controller (Cisco contract) |
| Platform SMTP (fallback) | Name, email address and message content of organisations without their own SMTP | Mail provider's retention | Controller / mail provider |
| Webex spaces of teams with a fallback (ADR 0082) | First name and start time of bookings that landed in the own queue during a fallback | The organisation's Webex retention; not deleted by the purge | Controller (Cisco contract) |
| Log platform | No personal data; ids, slugs, codes | Log platform's retention | Controller |
| Superuser and host team | Everything above, by role | While they hold the role; audited | Controller |

The reasoning and the criteria for an installation of its own are in `docs/threat-model.md`,
section *Shared trust boundaries*.

## Usage facts (ADR 0117, steps 2 and 3)

Every state change of a booking writes one small fact in the transaction that makes the change
(`app/domain/usage_recording.py` builds it, `Transaction.record_usage` stores it in a savepoint):

    booking placed / confirmed / cancelled / moved / lapsed / suspended / resumed
       ─► UsageFact (hour, organisation, group, kind, codes) ─► usage_events    (this step)
       ─► worker rollup ─► usage_hour ─► reports                                 (steps 4 and 5; the report pages read counts only, filtered by the reader's scope, and show no booking or person)

From step 4 the worker adds the facts to `usage_hour` (cells per hour, group, metric and cut, with the
watermark moved in the same transaction), deletes facts past their term and hourly rows past theirs, and
makes facts of the booking rows that existed before reporting (`usage-backfill`, from the columns the
purge leaves, never a purged one). *System status* shows the facts waiting and the time of the last run.

From step 3 the same holds for the call and what surrounds it, each fact written in the transaction of
the change it describes:

    call event (webhook, job, poll, a participant leaving a direct call)  ─► call.* / trial.*  (status change only)
    claim / release in the own queue                                      ─► queue.*
    message job sent / given up                                           ─► message.sent / message.failed (channel, purpose)
    planner asks / participant chooses / request lapses                   ─► rebook.*
    worker, two hours after a slot ended                                  ─► slot.closed, slot.shortfall, booking.outcome, call.not_picked_up

A failure reaches a fact as a code of a closed list, never as the provider's text; a participant, an agent
and a recipient are never in a fact. `completed` and `no_show` are derived from the call (`docs/reporting.md`).
The new columns hold no personal data: `call_status.peak_participants` and `guest_joined_at`,
`bookings.rebook_requested_at`, `usage_rollup_state.slots_closed_until`.

From step 8 a holder of `reports.export` downloads what a page shows, or the hourly cells, as CSV:

    API client (reports:read) ─► its groups ─► the same suppressed hourly rows as JSON, CSV or NDJSON (step 9)

    reports.export ─► the page's load (scope, threshold) ─► the suppressed tables or cells ─► CSV (counts, codes, slugs)
                                                           └► audit event reports.export (family, range, rows, SHA-256)

The file holds no personal data and no free text; nothing of it is stored, and the audit event holds
the checksum, not the content. A cell below the threshold is not written.

From step 10 a digest subscription (`report_subscriptions`: organisation, group, period, staff row ids, no address; the address is `staff.email` since step 10b) and its run records (`report_digest_runs`) drive one mail per due digest:

    worker poll ─► due subscription ─► recipients who still hold reports.view ─► address: `staff.email` of the last login, else the bundled directory (memory only)
                 ─► mail: suppressed figures + a link to the signed-in report, no attachment ─► the organisation's email channel

The address is never stored by the portal, and no address, name or figure is in a log line, a job or an audit event.

A fact holds the hour and the allow-listed codes and numbers only (`privacy.USAGE_FIELDS`): no
name, address, phone number, join link, booking id, reference, token or free text. A failing
insert is rolled back to its savepoint and dropped with a log line that names the kind and no
value, so reporting never fails a participant's action; `reporting_enabled` (class C) off writes
nothing. Nothing in this path reads a purged column.

With `reporting_usage_events_to_log` (class C, off by default) each committed non-team fact is also
written as one structured line after the commit:

    committed fact ─► usage.fact line (allow-listed codes, UTC hour, duration bucket) ─► stdout ─► log destinations (ADR 0085)

The line holds no personal data, so the masking processor has nothing to mask; the customer's
retention of it is theirs.

No small-cell threshold applies to these lines: they are the facts at the grain the customer chose to
receive them, and a group so small that an hour and a code point at one person is a risk the
superuser accepts by switching the setting on (ADR 0117 point 15; threat model).

## Planned flows

Purge sweep (retention): the worker's daily housekeeping reads the bookings that still hold
personal data past their purge moment (times and status only), sets the PII columns of each to NULL
in its own transaction, deletes its pending jobs and writes the system event `retention.sweep`
(counts only) and the log lines `retention.sweep` and `retention.backlog` (counts only). No personal
data leaves the database; the host command `python -m app.cli purge-overdue [--dry-run]` does the
same and prints counts per group.

Booking row rollup: the worker's daily housekeeping selects the booking rows whose `pii_purged_at` is
older than `booking_row_retention_days`, checks that no personal column is filled and no job is open,
adds one count per group, day and status to `booking_day_counts` and deletes the rows with their
events and call status in the same transaction (200 rows per transaction). It writes the system event
`booking_rows.rollup` (counts only) and the log line of the same name. The retention overview keeps
its *Last removed* from the merged counts.

Back-ups: the updater's rollback copy lives 24 hours and the hosting party's disaster-recovery
copies are outside the application (ADR 0102 points 7 to 10, step 3 not built); the restore
procedure and the retention matrix above say what a restored copy does. Each flow lists: data
items, source, destination, legal basis owner, retention.
