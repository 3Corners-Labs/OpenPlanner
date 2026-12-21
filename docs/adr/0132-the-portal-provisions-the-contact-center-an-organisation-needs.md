# 0132. The portal provisions the contact center an organisation needs

Status: accepted, partly built (2026-12-20), requested by the product owner. Steps 0 and 1
(*Plan*, read only), step 2 (*Apply*, behind the switch), step 3 (flows and entry points, a
group's own flow) and step 4 (*Remove*, behind the same switch) are built; step 3b (a new version
of OpenPlanner's flow) and the rest are planned (see *Build status*). The product owner
decided the four open questions on 2026-12-19 (points 1, 2, 6 and 7); step 5 moves to an ADR
of its own. Steps 3 and 4 are in release v0.7.0; step 5 (its own ADR) and step 6 (the scripts)
come later, after that release (product owner, 2026-12-20). Extends ADR
0032 (a contact-center connection per organisation), ADR 0018 (dispatch as work items), ADR
0121 (services and skills) and ADR 0123 (conversation tasks); ADR 0124 (the webhook gate) is
unchanged.

## Context

An organisation that dispatches to Webex Contact Center needs a chain of objects in its tenant
before the first booking arrives. The manual topic *Contactcenter inrichten* walks an
administrator through it by hand in Control Hub: skills, a team, queues, a channel, an asset
with an exact data schema, an entry point, a flow, and for a conversation (ADR 0123) a second
channel and asset with a webhook. A slip in any of them shows up only when a booking fails to
arrive. `wxcc-config-check` and the group's *Koppeling controleren* (`app/adapters/wxcc_config.py`,
`app/adapters/group_check.py`) read the chain afterwards and say where it breaks. Nothing builds it.

On 2026-12-17 and 2026-12-18 a description of a test environment and an executor were built
outside the application (`scripts/wxcc_tenant.py`, `scripts/wxcc_tenant_apply.py`,
`docs/wxcc-tenant.md`). Run against a test tenant, they made skills, skill profiles, a
multimedia profile, a site, a team, three queues (skills based and longest available on work
items, custom messaging), two custom channels and a work item asset through the configuration
API, and read every listing back. The tenant answered five times other than Cisco's reference;
the executor now follows the tenant (`skillType` in upper case, `manuallyAssignable` on a
multimedia profile, `checkAgentAvailability` and `maxActiveContacts` on telephony queues only,
`imiOrgType` on a custom messaging queue, display names without brackets or slashes).

The product owner, the same day: "ik neig er naar om toe werken naar een stukje 'auto
provisioning van de WxCC omgeving'", and "de provisioning dan niet via een los script, maar
gewoon via openplanner admin portal."

An earlier decision bounds the shape: a group (a calendar) is one team of agents with several
skills; the participant chooses a subject, and the contact center routes on its skills. A
calendar per skill is never the answer.

What constrains the answer:

- Writing to a contact center needs the scope `cjp:config_write`. Today OpenPlanner needs it
  only to register its own webhooks. A tenant holds the configuration of everything else the
  organisation runs on it.
- The tenant is shared. Other teams' objects live next to OpenPlanner's and must never be
  changed or removed.
- Flows are the one object whose content the configuration API cannot describe field by field:
  it imports and exports a whole flow document.

## Decision

1. **What should exist is derived from OpenPlanner's own data, not described by hand.** For an
   organisation with its own contact-center connection (ADR 0032 point 9) of a kind that
   supports provisioning (Webex Contact Center today), OpenPlanner computes the objects its
   groups need:

   | In OpenPlanner | In the contact center |
   |---|---|
   | a skill of the organisation's catalogue with a contact-center code (ADR 0121 step 4b) | a boolean skill named by the prefix and its code |
   | a group that dispatches to the contact center | one team; one queue for the group's task kind (ADR 0123 point 8): work item, or custom messaging for a conversation; skills based when a service of the group requires skills, else longest available (decided when *Apply* makes it) |
   | the task kinds the organisation's groups use | one custom channel per task kind; a group that names its channel keeps that channel |
   | a business address a group names | one asset per business address and channel, with the work item schema of ADR 0018 or, for a conversation, the webhook of ADR 0123 |
   | the organisation | one site and one multimedia profile for its teams |
   | an asset | one entry point, with the flow of point 6 |

   The model and the comparison are domain code (`app/domain/contact_center_provisioning.py`),
   tested without a platform. Which objects a platform needs for those groups, and how they are
   named, is its adapter's (`app/adapters/wxcc_provisioning.py`), pure and tested without a
   platform too: each platform has its own objects, as each describes its own routing
   attributes (ADR 0032 point 4). An object is matched on what makes it work: an asset on the
   group's channel with the group's business address, an entry point for that asset, other
   objects by name (case ignored). The script keeps its own syntax until step 6 puts it over
   this code (ADR 0005).

   Decided by the product owner (2026-12-19): one custom channel per task kind per
   organisation, and one asset per business address (on that channel, so per business
   address and channel, as the table says). Groups that name the same business address share
   its asset; the flow routes each task to its group's queue through `openplannerGroup`.
   Groups that name different addresses get an asset each, on the organisation's one channel
   for their task kind. Step 1's adapter already derives them so.
2. **Everything OpenPlanner makes carries the organisation's prefix and is recorded.** The
   prefix starts every name. It is part of the organisation's connection (ADR 0032 point 9:
   integration data, edited on its card under `integrations.manage`), built with *Apply* in
   step 2; until then it is the organisation's slug in upper case.

   Decided by the product owner (2026-12-19): the prefix's default is the organisation's
   slug in upper case (`demo` gives `DEMO`). The administrator may edit it on the
   contact-center card until *Apply* has created an object; from then on it is fixed, since
   the recorded objects carry it. A prefix holds only upper-case letters `A-Z`, digits and
   `_`, never `-`, so that one organisation's prefix never carries another's names. A slug's
   `-` is left out of the default (`acme-demo` gives `ACMEDEMO`). When that default equals or
   overlaps another organisation's prefix (`acme-demo` next to `acmedemo`), step 2 refuses it
   and the administrator chooses another on the card before *Apply*. Until step 2 the *Plan*
   page shows the default of step 1.

   Each object OpenPlanner creates is recorded with its
   kind, name and the platform's id, per organisation. Only a recorded object is ever removed,
   and only when its name still carries the prefix. An object OpenPlanner did not make is read,
   compared and never changed, also when its name happens to carry the prefix.
3. **Three actions, in this order, each its own button.**
   - *Plan* reads the tenant (`cjp:config_read`) and shows per object: exists, missing, made
     by OpenPlanner, or in the way (a name that exists with another kind or type). Read only.
   - *Apply* creates what the plan shows as missing, in dependency order. It never changes or
     deletes an object that exists. It runs only on the plan just shown: when the tenant
     changed since, it stops and plans again.
   - *Remove* deletes the recorded objects in reverse order, after the administrator types the
     prefix. A flow is exported before it is deleted and offered as a download.
4. **Writing is opt-in, twice.** Apply and Remove need the deployment switch of *Settings* and a
   Service App with `cjp:config_write`. Without either, the page plans and says what is
   missing. Dispatch never needs the write scope, and Plan never writes.
5. **The groups keep their fields as the link.** A group's channel, business address and
   routing value stay what binds it to the chain. A group whose fields name an object that
   exists uses that object, whoever made it. When OpenPlanner makes the object, it fills the
   group's empty fields with the names it used, and never overwrites a field that is set.
6. **Flows: the organisation's own, or OpenPlanner's.** Per group the administrator chooses:
   - *own flow* (bring your own flow): the entry point points at a flow the organisation
     names. OpenPlanner checks it with the rules of `wxcc-config-check` and never imports,
     publishes or deletes it;
   - *OpenPlanner's flow*: OpenPlanner imports and publishes its flow for the task kind, a fixed
     layout shipped with the release (a Case on `openplannerGroup` to Queue Contact, the Screen
     Pop of `meetingLink`, the `probe` branch of ADR 0082; a conversation queues at once).
     Administrators do not edit it, as they do not edit message templates (ADR 0009); a new
     release brings a new version, and *Apply* offers it.

   Decided by the product owner (2026-12-19): a new group starts on *OpenPlanner's flow*; the
   administrator may switch it to *own flow*.
7. **Agents are a separate, later decision.** Users are never created or deleted. Assigning
   staff to the team and to skill profiles would send staff email addresses to the platform
   and needs its own entry in `docs/dataflow.md` and the DPIA. Until that step is decided, the
   page lists which skills the team's agents need, and assigning them stays in Control Hub.

   Decided by the product owner (2026-12-19): assigning agents comes later, in an ADR of its
   own together with the DPIA and an entry in `docs/dataflow.md`. Until then assigning stays
   in Control Hub, and this ADR's step 5 is not built here.
8. **Its home: the organisation's contact-center connection.** A page *Inrichting* under
   organisation → *Overzicht* → *Koppelingen*, card *Contactcenter*
   (`/admin/organisations/{org}/integrations/contact-center/provisioning`), registered in
   `app/web/navigation.py` as a page of that screen, not as a tab. It declares
   `integrations.manage`, the permission of the connection itself (ADR 0032 point 9), which ADR
   0039 keeps for the superuser; no permission is added. Width `wide` (an overview of objects).
   The card links to it once the organisation has a connection of its own.
9. **Every write is audited and nothing personal leaves.** Each created or deleted object is an
   audit event with its kind, name, id and the outcome. A refusal shows the platform's reason
   with the asset's webhook values removed. Bodies carry names, codes, counts and ids, never
   participant data. A staff address appears only after point 7 is decided. The asset's webhook
   secret is read from the connection's sealed record, never shown.
10. **The scripts stay a development tool over the same code.** Once step 3 is built,
    `scripts/wxcc_tenant_apply.py` becomes a thin command line over the domain and adapter of
    this ADR, for test tenants that have no OpenPlanner. The JSON description stays for that
    use only.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `CONTACT_CENTER_PROVISIONING_WRITE` | B deployment | `false` | – | – | Whether this installation may create and delete objects in an organisation's contact center at all. B: a host decides whether its OpenPlanner writes into other systems; off is the safe side, and the portal can only plan. |
| `contact_center_queue_service_level_seconds` | D organisation | 60 | 1–3,600 | `settings.organisation.manage` | The queue's service level threshold (step 2). |
| `contact_center_queue_max_wait_seconds` | D organisation | 3,600 | 60–86,400 | `settings.organisation.manage` | The queue's maximum time in queue (step 2). |
| `contact_center_agent_capacity_form` | D organisation | 1 | 1–5 | `settings.organisation.manage` | How many work items an agent handles at once (multimedia profile, step 2). |
| `contact_center_agent_capacity_conversation` | D organisation | 1 | 1–5 | `settings.organisation.manage` | How many conversations an agent handles at once (step 2). |

Step 1 adds no setting: it only reads, and each press of *Compare* (a POST; opening the page asks nothing, ASVS V3.5.3) reads the tenant again. The settings above
come with *Apply* (step 2). The **prefix** is no setting either: it is integration data of the
connection (point 2), 2 to 20 characters of `A-Z`, `0-9` and `-`, edited on the card under
`integrations.manage` from step 2; until then it is the organisation's slug in upper case.
Decided by the product owner (2026-12-19): `A-Z`, `0-9` and `_`, never `-`; editable until
*Apply* has created an object, then fixed (point 2).

**Fixed on purpose:** what the platform itself fixes, found on a test tenant: the object kinds and
their order, the upper-case skill type, `manuallyAssignable` at zero (every task comes through
a queue), `imiOrgType` `MIXED_MODE`, the work item schema of ADR 0018 and its display names. The
prefix rule (a name equals the prefix or continues it with `_`, `-` or a space) is a safety
rule, not a preference.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #933 | merged |
| 1 | *Plan*: the model and comparison of point 1 (`app/domain/contact_center_provisioning.py`, `contact_center_provisioning_service.py`), the WxCC adapter that derives the wanted objects and reads the tenant (`app/adapters/wxcc_provisioning.py`, through `OrganisationWxcc`), the page of point 8 read only with its link on the card, the manual (*Koppelingen*, `organisation-integrations.md`, nl and en), the threat model and data flow | #933 | merged |
| 2 | *Apply* without flows: the record of point 2, the write adapter with the corrections found on the test tenant, the switch, the audit events, filling a group's empty fields; the prefix of point 2 as decided on 2026-12-19 (on the card, fixed after the first created object, `A-Z`, `0-9` and `_` only; `default_prefix` and the prefix check in `app/domain/contact_center_provisioning.py` follow that rule, and a prefix that equals another organisation's, continues it with `_`, or is continued by it with `_`, is refused, with a test for each direction); one channel per task kind per organisation and one asset per business address (point 1); a token refresh after a 401 from the platform. Built: the prefix is stored in a table of its own (`contact_center_provisioning`, unique over all organisations, so the overlap check is one query) rather than in the sealed record; entry points wait for step 3 | #1015 | merged |
| 3 | Flows: OpenPlanner's flow per task kind, import and publish, entry points; *own flow* per group, *OpenPlanner's flow* the default of a new group (point 6, decided 2026-12-19). Built: the kind `flow` and the state *out of date* in the domain (`Wanted.foreign` for a group's own flow, never made; `Wanted.family` for the version OpenPlanner made); OpenPlanner's flow is the layout of `wxcc_sample_flow` (a conversation without the probe and the Screen Pop) with a branch per group of its kind, its version and a digest of its branches in the description, imported into the organisation's Flow Designer project and published, an ambiguous refusal when only the publish fails; an entry point per asset with its asset, channel and flow, in the way when the groups of one asset choose different flows; the group field *WxCC flow of its own* (optional, empty is OpenPlanner's flow); the flows listing read, and of a flow named like OpenPlanner's its exported description. The first import on a test tenant (2026-12-21) was refused: the Flow API takes its own document format, which *Apply* sends since #PRNUM (`docs/wxcc-tenant.md`, *Not yet seen*) | #1091 | merged |
| 3b | A new version of OpenPlanner's flow offered by *Apply* (point 6): a flow of an earlier release or for fewer groups shows as *out of date*, and until this step *Apply* neither replaces it nor makes an entry point onto it; waits for the platform's call for a new version of an existing flow, seen on a test tenant | | planned |
| 4 | *Remove*: recorded objects in reverse order, typed prefix, flow export. Built: `removals` in the domain (the record by kind backwards and the last made first, each object found by the platform's id, deleted only while its name still carries the prefix; renamed: left, gone: forgotten, an unread kind stops it), `ContactCenterProvisioningService.remove` under `CONTACT_CENTER_PROVISIONING_WRITE` (typed prefix, export before delete, a refusal stops the rest, a delete with an unknown outcome counts once the tenant read again no longer holds it, each object audited as `contact_center.provisioning.delete` and its record dropped in its own locked transaction), `ProvisioningWriter.export_flow` and `.delete` in `WxccWriter` at the teardown's paths (the id one escaped segment; a 404 is settled by the tenant read again, like a timeout), the card *Verwijderen* on the page *Inrichting* with each exported flow as a `data:` download in the answer (not stored); no new setting, no migration | #1154 | merged |
| 5 | Agents (point 7): its own decision first | | follow-up: moved to a later ADR of its own with the DPIA and `docs/dataflow.md` (product owner, 2026-12-19); assigning stays in Control Hub; later, not in v0.7.0 (product owner, 2026-12-20) |
| 6 | The scripts as a thin command line over steps 1–4 (point 10) | | planned, later: after release v0.7.0 (product owner, 2026-12-20) |

## Consequences

- **Threat model.** A new flow: OpenPlanner writes into a system it does not own. An attacker
  with `integrations.manage` could create objects or remove what OpenPlanner made, never what
  others made (points 2 and 3). With the switch off (the default), a stolen session can only
  plan. `docs/threat-model.md` gets the flow and its abuse cases: removing another team's
  queue, a prefix that matches another team's names, a flow import that replaces a flow.
- **Data flow.** Without step 5, no personal data goes to the contact center through this
  feature. `docs/dataflow.md` records the configuration flow as such.
- **Manual.** *Contactcenter inrichten* gets two ways: automatic from the new page, or by hand
  as today. The by-hand steps stay, for an organisation that keeps the write scope away from
  OpenPlanner.
- **Service App.** An organisation that wants *Apply* grants `cjp:config_write`, which
  `register-webhooks` already asks for. *Service App controleren* says whether it is there.
- **The test tenant's lessons carry over.** The five differences from Cisco's reference are kept
  in `docs/wxcc-tenant.md`. The adapter of step 2 is tested against the fake of
  `tests/fakes/wxcc_config_api.py`, which already refuses what the tenant refused. The plan of
  step 1 reads every listing through `wxcc_config.read_either_version`, the one reader of the
  configuration API's listings; a listing it cannot read whole makes its kind (and a kind
  matched through it) unknown, so *Apply* never takes an unread object for a missing one.
- **To settle before step 2:** a prefix may contain `-`, which also joins a prefix to the rest of
  a name, so `DEMO` "carries" the names of `DEMO-X`. Step 1 uses the rule only for a hint; before
  it guards a removal, step 2 refuses a prefix that another organisation's prefix extends (or
  drops `-` from the joins).
  Settled by the product owner (2026-12-19): a prefix never contains `-` (point 2). `_` stays
  allowed in a prefix and is also a join, so `DEMO` would still carry the names of `DEMO_X`;
  step 2 therefore keeps the refusal for that case, in both directions (a prefix that equals
  another organisation's, continues it with `_`, or is continued by it with `_`), and only
  with that refusal does the prefix rule guard a removal.
- **Open for the product owner:** the prefix's default (the slug in upper case for now); whether *OpenPlanner's flow* or *own
  flow* is a group's default (point 6); whether a channel and asset are made per organisation
  or per group when groups name different business addresses (point 1); and step 5.
  Decided by the product owner (2026-12-19), nothing left open: the prefix's default is the
  slug in upper case, editable until the first created object (point 2); a new group starts on
  *OpenPlanner's flow* (point 6); one channel per task kind per organisation and one asset per
  business address (point 1); step 5 moves to an ADR of its own (point 7).
