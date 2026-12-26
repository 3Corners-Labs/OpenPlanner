# 0151. The organisation chooses what its contact center receives

Status: proposed (2026-12-21), requested by the product owner, planned for release 0.8.0 (product
owner, 2026-12-21); not built. Amends the privacy rule
on outbound payloads of `CLAUDE.md` as ADR 0081 point 6 left it, and ADR 0055 point 7 (the purpose
`dispatch`); extends ADR 0018, ADR 0123 point 8 and ADR 0132 (the asset's data schema).

## Context

A task for the contact center carries a fixed set of fields: the booking reference, the first
name, the start, the service's name, the host join link, the kind of call, the routing codes of
ADR 0081 and the skill codes of ADR 0121. `CLAUDE.md` lists them, `app/adapters/wxcc.py` is the one
place that builds the body, and nothing else of the booking leaves.

The first end-to-end test on the test installation (2026-12-21) raised two needs from the
product owner:

- staff in the contact center want to see *what the conversation is about* when the task is
  offered: the subject the participant chose (ADR 0081), and perhaps a further answer of the
  booking form (ADR 0055); today only the subject's *code* leaves, and only when the
  administrator maps it to a routing variable;
- some organisations want to build a *journey* across contacts in their contact center
  (Webex Contact Center's journey data, a CRM lookup in the flow or the agent desktop), which
  needs an identifier of the participant: an email address or a telephone number.

The product owner's principle (2026-12-21): privacy by design shows in the *controls* the
product gives over what is asked, stored, sent on and deleted. The organisation that uses
OpenPlanner is the controller and decides; OpenPlanner makes the safe choice the default, makes
every wider choice explicit, visible and audited, and says what it can and cannot delete.

OpenPlanner already has three of the four controls:

| Control | Where |
|---|---|
| What is asked | the form's fields and their PII tag (ADR 0055), the phone mode, subjects (ADR 0081) |
| What is stored, and how long | the PII fields of `app/domain/privacy.py`; the retention period, 1 to 24 hours (ADR 0149) |
| What is deleted | the purge (`purge_pii`) and its holds (ADR 0024, 0044, 0056, 0102) |
| What is sent on | fixed in code, the same for every organisation |

This ADR gives the fourth the same form.

## Decision

1. **A closed catalogue of what a task may carry.** OpenPlanner defines, in code, every field a
   contact-center task can carry, each with a stable key, a category and the rule that fills
   it. There is no free mapping: an administrator chooses fields from the catalogue, never a
   booking column, an expression or a template. The categories:

   | Category | Fields | Personal data |
   |---|---|---|
   | *Always* | booking reference, start, service name, kind of call, host join link (video), routing codes (ADR 0081), skill codes (ADR 0121) | no (the link finds the meeting, not the person) |
   | *Context* | subject label, routing attribute labels, answers of form fields that are not tagged PII | no |
   | *Pseudonymous* | journey key (point 4) | pseudonymous |
   | *Personal* | first name, last name, email address, telephone number, answers of form fields tagged PII | yes |

   The first name, sent today, becomes a field of the category *Personal* that is chosen by
   default, so every existing service sends exactly what it sends today.

2. **The choice is per service.** A service (group) has a list of chosen fields, edited with
   its other contact-center settings: *Diensten → dienst → Instellingen → Koppelingen: video en
   contactcenter* (ADR 0047; no new tab or section), with the permission of the service's other
   contact-center routing fields. The default is today's set. A flow of ADR 0121 uses its
   service's list. The list applies to both task kinds (ADR 0123 point 8): the work item's data
   and the first message of a conversation.

3. **Personal data is allowed by the installation first.** Fields of the category *Personal*
   other than the first name can be chosen only when the host allows it
   (`CONTACT_CENTER_PERSONAL_DATA_ALLOWED`, class B, off). Switched off, they are not offered,
   and a service that chose them sends none of them (the choice is kept and shown as not in
   force). Switching a protection off is never C or D (`CLAUDE.md`); the organisation then
   chooses, field by field, within what the installation allows.

4. **The journey key.** For an organisation that wants to recognise a returning participant
   without sending who it is, OpenPlanner sends `journeyKey`: an HMAC-SHA256 of the normalised
   email address under a key of its own per organisation, stored encrypted like the other
   integration secrets (ADR 0008), never shown, rotatable (a new key starts new journeys). The
   provider can link contacts of the same participant; it cannot learn the address, and another
   organisation's key gives another value. It is pseudonymous personal data: a field of its own
   category, chosen explicitly, not behind the host switch, and listed in the data flow.

5. **Transparency to the participant.** When a service sends a field of the category *Personal*
   or the journey key, its booking page says so in a text block from the catalogue (nl and en,
   overridable by the organisation as any text, ADR 0004): which data goes to the contact center
   and that the organisation keeps it there under its own terms. The page never names a
   supplier (ADR 0123).

6. **What OpenPlanner cannot delete is said, not hidden.** The purge deletes the fields at
   OpenPlanner; it cannot delete what the contact center keeps. The screen that offers a
   *Personal* field or the journey key says so next to the choice, the manual names the
   organisation's responsibility (retention at the provider, its own processing register), and
   `docs/dataflow.md` shows each category as a flow of its own.

7. **One place builds the payload, from the list.** The contact-center adapter still builds the
   body in one place per platform; it receives the chosen fields as a neutral mapping
   (`ContactCenterTask`), filled in the domain from the booking through the catalogue's rules,
   and form answers only through `Answers.visible(Purpose.DISPATCH)`, whose rule becomes: the
   answers the service chose, of the categories the installation allows. A field not chosen is
   absent, not empty. A test asserts for every combination of categories that the body holds
   nothing outside the list, and that with the default list it is byte for byte today's body
   (`tests/adapters/wxcc_task_bodies.json`).

8. **The schema follows the choice.** For Webex Contact Center the work item's data schema on the
   asset must define every key that is sent. *Apply* (ADR 0132) makes the asset with the schema
   of the fields the services on it chose; a service that chooses more shows the asset as
   outdated in the plan. The group check (ADR 0082) warns when the service sends a key that
   the asset's schema lacks (the agent desktop does not show it then).

9. **Every change is audited.** A change of a service's list, of the host switch as seen by the
   portal, and the rotation of the journey key are audit events with the keys of the fields,
   never their values.

10. **Later, not now.** Writing to a provider's journey or customer store from OpenPlanner
    (Webex Contact Center's journey data API, a CRM) is not part of this ADR; the flow or the
    organisation's own integration does that with what the task carries. A further ADR may add
    it, with its own deletion story.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `CONTACT_CENTER_PERSONAL_DATA_ALLOWED` | B deployment | `false` | on / off | host | Whether services may send *Personal* fields other than the first name (point 3). A protection, so never C or D. |
| `contact_center.shared_fields` | D organisation (per service; per flow through its service) | today's set: the *Always* fields and the first name | keys of the catalogue; *Personal* keys only with the host switch on | as the service's other contact-center routing fields | The fields its tasks carry (points 1, 2). |
| Journey key of the organisation | D organisation (secret, ADR 0008) | none; made when a service first chooses `journeyKey` | 32 random bytes | the organisation's contact-center connection | Write-only, rotatable, audited (point 4). |

**Fixed on purpose:** the catalogue itself (keys, categories, the rule per field), the *Always*
fields, the HMAC algorithm of the journey key, and the normalisation of the email address
(trimmed, lower case). They are rules of the product, not tunable values.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | | planned |
| 1 | The catalogue, the per-service list with today's set as default, the *Context* fields (subject label, attribute labels, non-PII answers), payload, asset schema, check, manual, data flow; `CLAUDE.md`'s rule refers to the catalogue | | planned |
| 2 | The journey key: per-organisation secret, rotation, the booking page's text | | planned |
| 3 | The *Personal* fields behind `CONTACT_CENTER_PERSONAL_DATA_ALLOWED`, the warning next to the choice, threat model | | planned |
| 4 | Genesys Cloud (ADR 0141) maps the same list when its adapter sends tasks | | follow-up |

## Consequences

- `CLAUDE.md`'s privacy rule on outbound payloads changes from a list of fields to "the fields of
  the catalogue that the service chose, within what the installation allows"; that change is a
  decision and waits for the product owner's label (ADR 0078).
- `docs/dataflow.md`, `docs/threat-model.md` (a new abuse case: an administrator widening what
  leaves; covered by the host switch, the audit and the participant's notice) and the DPIA input
  change in step 1 and again in step 3.
- The default sends what is sent today, so no existing organisation sends more without acting.
- An organisation that chooses more must update its asset's schema (or let *Apply* do it) and
  its own processing register; the manual says so.
- The machine API (ADR 0023) is not affected: what it returns is decided there.
