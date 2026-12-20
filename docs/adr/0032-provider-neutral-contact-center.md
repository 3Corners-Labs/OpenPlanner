# 0032. Provider-neutral contact-center integration

Status: accepted for the organisation connection (2026-11-08, the product owner: "Contact center
per organisatie is inderdaad wat moet kunnen"; see *Amendment: the organisation connection*);
accepted for the next platform (2026-12-19, the product owner: the first contact center after
Webex Contact Center will be Genesys Cloud, possibly followed by Webex Calling Customer Assist;
each gets its own ADR, CC-6; Genesys Cloud: ADR 0141). Renumbered from 0021 on
2026-10-27: two ADRs were given number 0021 in parallel; ADR 0021 is "Ending the work item of a
cancelled booking". Extends ADR 0007 and ADR 0018; it replaces their per-group mapping (ADR 0018
point 1) with the model below. Partly built: steps CC-1 and CC-2 (domain, schema, port and
registry), CC-3 (webhook route per kind), CC-4a (the organisation's connection), CC-4b (dispatch
through it), CC-4c (the group form from the descriptor), CC-4d (registering its webhook address)
and CC-5 (docs) are merged, and CC-1b (from 0.7: the dispatch job is written under its new value
and the new places are read first) is merged, see *Build status* and `docs/adr-status.md`. Note (2026-11-01
review): point 8 (first name and host join URL only) contradicts point 5 and ADR 0018 §2, whose
payload is what is sent (`app/adapters/wxcc.py`: booking reference, first name, start label,
group name, meeting link, kind). Point 8 amended by ADR 0081 §6. ADR 0043 was built without this
ADR. ADR 0028 cites this ADR as ADR 0021 (its number before renumbering).

## Context

OpenPlanner is going to be offered alongside more than one contact-center platform. Today,
Webex Contact Center (WxCC) shows up well past its adapter:

- `Group` has the fields `wxcc_business_address`, `wxcc_channel` and `wxcc_routing_value`.
  The domain validates them and the group settings form shows them.
- `Booking.wxcc_task_id`, the job type `dispatch_wxcc_task`, the work item type `WorkItem`
  (with a business address and a channel) and the webhook route `/webhooks/wxcc`.
- User-facing texts named "Webex Contact Center" in general explanations. As of this ADR,
  those general texts say "contact center" ("contactcenter"). The product name now appears
  only where a WxCC connection is configured.

The port `ContactCenterDispatcher` is already neutral in name, but its contract is WxCC's.
Adding a second platform (for example Genesys Cloud, Amazon Connect or Five9) would therefore
touch the domain, the schema, the jobs and the admin UI. ADR 0005 calls for one home per
concern, and the current layout breaks that rule.

The notification channels (ADR 0009) already solve the same kind of problem: a domain enum, one
port and one adapter per kind.

## Decision

1. **A contact-center provider is data.** The domain defines `ContactCenterKind`
   (`webex_cc` now; new values per added platform). The domain knows the kinds but not their
   APIs.
2. **One connection per organisation.** An organisation has at most one active contact-center
   connection: its kind plus credentials. It is configured on the integrations page and stored
   encrypted, write-only and audited (ADR 0008). The connection belongs to the organisation,
   not the installation, because different clients run different platforms.
3. **Per group, neutral routing.** A group gets one `ContactCenterRouting`:
   - `routing_value`: what the platform's flow or routing rules use to choose the queue.
     The default is the group slug.
   - `attributes`: provider-specific key/value settings (for WxCC, business address and
     channel).

   The routing is stored in its own table, `group_contact_center` (group, kind, routing value,
   attributes as validated JSON). This replaces the `wxcc_*` columns on `groups`.
4. **Each provider describes its own attributes.** Each adapter registers a
   `ProviderDescriptor`: kind, attribute names, maximum lengths, required flags and the i18n
   keys of their labels and hints. The domain validates `attributes` generically against that
   descriptor. The admin form is rendered from it, with no `if kind == ...` in routes or
   templates. Labels such as "WxCC business address" therefore stay correct for WxCC without
   appearing for other platforms.
5. **One neutral task, one dispatcher per kind.** `WorkItem` becomes `ContactCenterTask`.
   It carries only what CLAUDE.md allows (booking reference, first name, start label, group
   name, meeting link, kind `scheduled`/`direct`) plus the group's `ContactCenterRouting`. The
   application holds `dict[ContactCenterKind, ContactCenterDispatcher]`, as `MessageSender`
   does per `ChannelKind`. Each adapter maps the task to its own API (WxCC: Create Task v2,
   `workItemData`, `flowSettings.openplannerGroup`, per ADR 0018).
6. **Neutral lifecycle.** Inbound events are translated by the adapter into the domain's
   existing `EventKind` values (`task_created`, `task_connected`, `task_ended`, `task_failed`).
   - Webhooks move to `/webhooks/contact-center/{kind}`, each verified by its adapter's
     mechanism within 300 s. `/webhooks/wxcc` stays as an alias until the WxCC subscriptions
     are re-registered (runbook).
   - `Booking.wxcc_task_id` becomes `contact_center_task_id`, together with the kind that
     created it.
   - The job type `dispatch_wxcc_task` becomes `dispatch_contact_center_task`, and pending job
     rows are renamed in the migration.
7. **Texts.** General UI text, emails and docs say "contact center". A product name appears
   only in the descriptor-driven labels and on the connection's own configuration card.
8. **Privacy rule generalised.** CLAUDE.md's rule on outbound payloads now covers every
   contact-center provider, not only WxCC: payloads hold the first name and the host join URL
   only. Every adapter gets a test that asserts this on its recorded payload.

## Amendment: the organisation connection (2026-11-08)

The product owner decided point 2 and the two questions it left open: "Contact center per
organisatie is inderdaad wat moet kunnen".

9. **Everything of the connection belongs to the organisation.** An organisation's connection
   may be another tenant of the platform than the installation's or another organisation's. Per
   organisation it holds:
   - the kind and the platform's API host (https only);
   - the client id of the Service App it signs in with. The client secret and the refresh
     token are no longer kept here: from ADR 0131 step 6 a `webex_cc` connection signs in with
     the organisation's complete Webex connection (ADR 0007, 0018);
   - a webhook secret that the server generates and rotates with a button, never typed and
     never shown (ADR 0042 §6, the inventory's "generated and rotated").

   The whole connection is one record, sealed with AES-256-GCM, write-only and audited (ADR
   0008), in `integration_credentials` under the name `contact-center:{organisation id}`; no
   table is added. The connection is edited under `integrations.manage` for that organisation,
   which ADR 0039 keeps for the superuser, on the organisation's own page (ADR 0047:
   organisation → *Deelnemers* → *Kanalen*, next to its mail, SMS and alert bot), never on a
   platform page that asks "which organisation?".
10. **One webhook address per organisation.** The platform calls
    `/webhooks/contact-center/{kind}/{organisation}`. The address names the organisation by its
    slug, so its own secret verifies the event; a task is then looked up within that
    organisation's bookings only. A slug without a connection, or a kind it does not use,
    answers `404`.
11. **The installation's connection is the fallback for one minor** (ADR 0116). An organisation
    without a connection of its own keeps dispatching through the installation-wide settings
    (`WEBEX_CLIENT_*`, `WXCC_API_BASE_URL`, `WXCC_WEBHOOK_SECRET`) and its events keep arriving
    at `/webhooks/contact-center/{kind}` and `/webhooks/wxcc`. The minor after that drops the
    fallback, the installation-wide WxCC settings and the address without an organisation.
12. **Internal hosts are refused** (decided in CC-4b). Before the dispatcher sends an
    organisation's tokens to its API host, `localhost` and names under it, and IP literals that
    are loopback, private, link-local, reserved or unspecified, are refused as API host
    (credential redirection). A host name that resolves to such an address is not checked: the
    platforms' hosts are public names and only the superuser sets the host.
13. **An organisation's tasks never go to another tenant.** An organisation with its own
    connection dispatches, ends and reconciles its tasks only through it. While that connection
    lacks a secret, a dispatch fails with the retryable `connection_incomplete`: the job retries
    (ADR 0068) and a final failure hands the booking to the fallback of ADR 0082. Only an
    organisation without a connection uses the installation's (point 11). Its access tokens are
    kept sealed under `contact-center-tokens:{organisation id}` and deleted with the connection
    and with the organisation. Accepted limit: a task is ended and reconciled through the
    connection the organisation has *now*, so a task created before it connected (or before it
    removed its connection) is ended at the wrong tenant, which answers 404; the booking's
    timeline shows `end_not_possible`. Connect or disconnect an organisation when none of its
    tasks is open; the manual says so.

**Settings.** The amendment adds no setting. The connection is integration data, sealed per
organisation (ADR 0008), not a class D setting: its secrets are write-only and the webhook
secret is generated. Fixed on purpose: the webhook secret's 32 random bytes (a crypto
parameter) and the field shapes (an https host with at most a port; client id
`[A-Za-z0-9_.:-]{1,200}`; secrets up to 4,096 printable characters without spaces).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| CC-0 | The product owner accepts the ADR and names the first platform after WxCC (new open point) | – | built (decided 2026-12-19: Genesys Cloud first, possibly Webex Calling Customer Assist after it; each needs its own ADR, CC-6) |
| CC-1 | Domain and schema: `ContactCenterKind`, `ContactCenterRouting`, table `group_contact_center`, `bookings.contact_center_task_id`/`contact_center_kind`, job member `DISPATCH_CONTACT_CENTER_TASK`. Built as the expand step of ADR 0116, not as the single renaming migration of the *Consequences* below (ADR 0116 is the newer rule; its §5 keeps the previous image working on the new schema): migration 0098 copies the `wxcc_*` values forward; the application writes both the new and the old places, and for Webex Contact Center the old columns stay the source of truth on read. The stored job value stays `dispatch_wxcc_task` in this minor (`dispatch_contact_center_task` already reads); the next minor writes the new value, and the minor after that drops the old columns and the old job value | #616 | merged |
| CC-1b | The second step of ADR 0116 §5, for the 0.7 line: the dispatch job is written as `dispatch_contact_center_task` (`JobType.DISPATCH_CONTACT_CENTER_TASK`; `PREVIOUS_JOB_TYPES` reads `dispatch_wxcc_task`, and every query by type matches both through `stored_job_values`), and the new places are read first (`group_contact_center`, `bookings.contact_center_task_id`) with the old columns as fallback only for WxCC; the old columns are still written, so the previous image works on this schema. The system event and audit action are now `job.dispatch_contact_center_task` (labels read both). No migration. A 0.6 image parses the new value but its queries match only the old one, so after a rollback a pending dispatch job waits until 0.7 runs again (`docs/runbook.md`, Rollback). The minor after drops `groups.wxcc_*`, `bookings.wxcc_task_id`, `PREVIOUS_JOB_TYPES`' entry and the fallbacks, and keeps the two labels of the old audit names, which stored events still carry | #988 | merged |
| CC-2 | Port and registry: `ContactCenterTask`, `ContactCenterDispatchers` (one dispatcher per kind), `ProviderDescriptor` per adapter with generic validation in the domain; the WxCC adapter maps the neutral task to Create Task v2 unchanged; recorded-payload test on the allow-list of CLAUDE.md (point 8 as amended by ADR 0081 §6) | #616 | merged |
| CC-3 | Webhooks at `/webhooks/contact-center/{kind}`, verified by the adapter within 300 s; `/webhooks/wxcc` kept as alias. Each adapter defines its `InboundWebhook` (check, parsing, secret), listed in `contact_centers.INBOUND`; a task is looked up with its platform. OpenPlanner still registers the WxCC subscription at `/webhooks/wxcc`; moving the registration comes with the organisation connection (CC-4) | #626 | merged |
| CC-4a | The organisation's connection (points 9–11): one sealed record under `contact-center:{id}` (no migration), the card on organisation → *Kanalen* (`integrations.manage`, audited, write-only), the generated and rotatable webhook secret (ADR 0042 step 6b-2 for the organisation), and `/webhooks/contact-center/{kind}/{organisation}` verified with it | #630 | merged |
| CC-4b | Dispatch, end and reconcile with the organisation's own credentials and API host, the installation's as fallback (points 12–13): `DispatcherChoice`, `OrganisationWxcc`, tokens under `contact-center-tokens:{id}`, internal hosts refused | #631 | merged |
| CC-4d | Register the organisation's WxCC subscription at its own address with its own credentials on save, and again on rotating the secret: `ConnectionRegistrar`, `replace_wxcc` (the subscriptions at that address are replaced, so a new secret takes effect); the outcome is audited and shown | #633 | merged |
| CC-4c | The group form rendered from the adapter's `ProviderDescriptor`: the routing inputs, their order, labels and hints (the routing value's label and hint now in the descriptor too) come from it, with no `if kind` in routes or templates; a new routing is for the only platform with an adapter until CC-6 | #634 | merged |
| CC-5 | Docs: architecture, dataflow, webhooks, threat model, `scripts/diagrams/content.py`. Describes what CC-1 to CC-3 built (webhooks and threat model largely came with CC-3, #626); the organisation connection of CC-4 updates the same places when it lands | #627 | merged |
| CC-6 | Second platform adapter: Genesys Cloud first (CC-0), then perhaps Webex Calling Customer Assist. Genesys Cloud has its own ADR, 0141, whose step 1 adds the kind and its descriptor without registering it; Webex Calling Customer Assist needs one too. Deliberately later (2026-12-20, the product owner): this step, like dropping the old `wxcc_*` columns a minor after 0.7, does not block v0.7.0 | ADR 0141 | follow-up |

## Consequences

- One Alembic migration, reversible:
  - Upgrade: create `group_contact_center`, copy the `wxcc_*` values of every group into it
    with kind `webex_cc`, then rename the booking and job columns and values.
  - Downgrade: copy the values back.
- Once the generic `group_contact_center` table exists, adding a platform needs only its
  adapter, its descriptor, recorded contract fixtures and an ADR for that platform's API,
  authentication and webhook details. Domain, jobs and admin templates stay unchanged.
- The authorisation matrix is unchanged:
  - The organisation connection uses `integrations.manage`.
  - The group routing uses `group.edit`, as today.
- `docs/architecture.md`, `docs/dataflow.md`, `docs/webhooks.md` and `docs/threat-model.md`
  are updated in the same PR as the migration. The data-flow diagram then shows "contact-center
  provider", with WxCC as the current instance.
- Open point O6 (WxCC licence scope) stays specific to WxCC. A new open point is needed: which
  platforms are positioned first, and who owns each platform's flow configuration.
- Not in scope: making video meetings (ADR 0017, Webex) provider-neutral. The same pattern
  applies to them and gets its own ADR when a second video platform is needed.
