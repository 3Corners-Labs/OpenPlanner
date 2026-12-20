# 0141. Genesys Cloud as the next contact center

Status: proposed (2026-12-20), requested by the product owner, who named the platform on
2026-12-19 (ADR 0032, CC-0) and on 2026-12-20 limited this ADR to the foundation because no
test tenant is available yet. Partly built: step 0 and step 1 in the pull request that adds
this ADR (ADR 0119); everything that talks to Genesys Cloud is planned and waits for a tenant
(see *Build status*). Extends ADR 0032 (the neutral model, step CC-6); ADR 0018, 0121, 0123 and
0124 are unchanged.

## Context

ADR 0032 made the contact center a kind with an adapter behind a port: a descriptor for what a
group needs, a dispatcher, a webhook handler, an organisation's connection. Its step CC-6, the
second platform, waited for the product owner to name one. On 2026-12-19 the product owner
answered: the first contact center after Webex Contact Center will be Genesys Cloud, possibly
followed by Webex Calling Customer Assist, each with an ADR of its own. This is the ADR of the
first.

There is no Genesys Cloud tenant, trial or otherwise, to build against, and the product owner
asked for no more than showing that the base is in place. That has two consequences. What this ADR
says about Genesys Cloud's API comes from the vendor's public documentation, not from a call
that was made, so every such statement is marked as *to be confirmed against a tenant*. And what
is built now is only what the neutral model needs to hold the platform, without anything that
could send a task to it.

What the vendor's documentation says, as far as it was read for this ADR (help centre articles
on work automation, on OAuth clients and on open messaging integrations):

- A **work item** is the closest thing to the work item of ADR 0018. It lives in a workbin, has
  a work type that defines its schema of custom attributes, and waits for an agent in a queue
  with standard, bullseye, preferred agent or direct routing. Creating one is a public API
  operation (the help centre says the interface offers no way to create one).
- The API is called with an OAuth **client credentials** grant of an OAuth client in the
  organisation, against the login host and the API host of that organisation's region. A client
  credentials grant works only against the API of the region of its organisation. There is no
  refresh token.
- A **conversation** with a participant is an open messaging integration: messages go to the
  platform through an API and come back through an outbound webhook. That webhook is signed with
  HMAC-SHA256 of the body under a secret chosen when the integration is made (header
  `X-Hub-Signature-256`); the documentation names no timestamp.
- Status changes of a work item do not arrive by a signed webhook in the sense of ADR 0032 point 6;
  Genesys Cloud offers a notification service and an event bridge. How OpenPlanner learns that a
  work item was taken or ended is not decided here.

## Decision

1. **The platform.** Genesys Cloud is `ContactCenterKind.GENESYS_CLOUD` (`genesys_cloud`), the
   second kind. Webex Calling Customer Assist, if it follows, is another kind with its own ADR; so
   is any Genesys Engage variant. Nothing in the domain names Genesys Cloud's API: the
   neutral model of ADR 0032 holds it through a descriptor.
2. **Foundation only, for now.** Step 1 adds the kind and `DESCRIPTOR` in
   `app/adapters/genesys_cloud.py`. The descriptor declares the work item (the form task kind,
   which a routing needs in order to be stored at all) and no interaction kind and no skills, so a
   flow on it is not ready and no task is built for it (ADR 0121 step 6). It is **not** in `contact_centers.DESCRIPTORS`, `INBOUND` or `MESSAGES`:
   no form offers the platform, no webhook route answers for it, no job dispatches to it. The
   connection form accepts only a kind that has a registered descriptor. Registering it is the
   last step, and it needs a tenant.
3. **A group's routing at Genesys Cloud** (to be confirmed against a tenant). Two required
   attributes: `worktype_id`, the work type a booking's work item is created with, and
   `workbin_id`, the workbin it is put in; both ids of at most 64 characters (Genesys Cloud ids are
   UUIDs). The routing value is what the queue's routing reads, carried in a custom attribute of the
   work item as `openplannerGroup` is for Webex Contact Center; empty, the service's web address,
   as in ADR 0032.
4. **The task** (to be confirmed against a tenant) is a work item created through the public API,
   in the one adapter file, as the Webex adapter does: `app/adapters/genesys_cloud.py` will be the one place that builds the
   payload. Its custom attributes carry only what CLAUDE.md allows an outbound payload: the
   booking reference, first name, start label, group name, host join URL, the kind of call, the
   routing variables of ADR 0081 and the contact-center skill codes of ADR 0121 step 4b. The work
   type's schema must define exactly these keys, which the runbook and the manual say.
5. **The connection** (to be confirmed against a tenant) is the organisation's, as in ADR 0032
   point 9: the API host of the
   organisation's region, an OAuth client id and secret, sealed and write-only. Genesys Cloud has no
   refresh token, so the connection record must allow a connection without one; that is a change to
   ADR 0032's record, made in step 2 and not guessed here.
6. **Inbound events are not decided.** ADR 0032 point 6 and CLAUDE.md require every inbound
   webhook to be verified and to reject a timestamp more than 300 s off. As documented, the
   signature of an open messaging webhook comes with no timestamp, and the documentation names
   no signed webhook for a work item's status (both to be confirmed against a tenant). The
   options are the notification service, the event bridge, or polling through the existing
   reconcile (ADR 0032). A replay guard that does not depend on a timestamp would weaken that
   rule and needs a decision PR amending CLAUDE.md and ADR 0032 point 6 first. Until one is
   chosen against a tenant, step 4 does not start and `INBOUND` has no entry for the kind.
7. **A conversation task** (ADR 0123) would be an open messaging integration (to be confirmed
   against a tenant). It is a later step, and
   the descriptor does not declare it until it is built and verified.
8. **Skills.** Genesys Cloud routes on skills of its own (to be confirmed against a tenant); mapping the organisation's skill
   catalogue (ADR 0121 step 4b) to them is a step that needs a tenant to confirm what an
   unmapped skill does.
9. **Nothing is claimed to work.** Until step 3 is verified against a tenant, the status of this
   ADR says *proposed*, the docs and the manual do not list Genesys Cloud as a supported
   platform, and `docs/adr-status.md` says what runs.

## Settings

None. The attribute names and the length limits of the descriptor are the platform's, fixed, and
so constants, not settings (ADR 0042). A setting for a Genesys Cloud region or host belongs to the
organisation's connection (ADR 0032 point 9, class D, as for Webex Contact Center) and is listed
by step 2.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | PRNUM | merged |
| 1 | The kind `genesys_cloud` and its descriptor in `app/adapters/genesys_cloud.py`; no interaction kind and no skills declared; not registered, so no form, route or job reaches it; the connection form accepts only a registered kind | PRNUM | merged |
| 2 | The connection: client credentials against the region's login and API host, no refresh token, the check; needs a tenant | | planned |
| 3 | Dispatch and end of a work item through the public API, recorded-payload test, registration of the descriptor; `ContactCenterDispatch.available` asks once whether an organisation has a connection instead of looping over every kind (it would otherwise evict a Webex dispatcher from the cache when it reaches this kind first); needs a tenant | | planned |
| 4 | How a work item's status reaches OpenPlanner (point 6); needs a tenant | | planned |
| 5 | Skills mapping and the conversation task (points 7 and 8); needs a tenant | | planned |
| 6 | Docs: architecture, data flow, threat model, runbook (the work type's schema), manual topic | | planned |

## Consequences

- ADR 0032's step CC-6 becomes a series of steps in this ADR; its row points here.
- Step 1 sends nothing to anyone, so the data flow (`docs/dataflow.md`) and the threat model are
  unchanged by it; steps 3 and 4 update both, because they add an outbound payload and an inbound
  route.
- The group form and the connection card stay as they are; `FORM_KIND` of the group form
  (`app/admin/routing_inputs.py`) is the one place that picks a platform for the group form, and
  step 3 turns it into the organisation's connection kind (ADR 0032 CC-4c).
- The kind exists in the code and in the language of the domain before it can be used, which a
  test pins: it is not offered, not answered for and not dispatched to.
- The kind, the descriptor and five texts exist before anything in `app/` uses them: a deliberate
  exception to ADR 0127's rule against unused code, asked for by the product owner (show that the
  base is in place) and ended by step 3.
- A Genesys Cloud tenant (a trial or a customer's test organisation) is the dependency of
  everything after step 1.
