# 0145. Webex Calling Customer Assist as a contact center for an audio call

Status: proposed (2026-12-20), requested by the product owner, who named the platform on
2026-12-19 as a possible second platform after Genesys Cloud (ADR 0032, CC-0) and on 2026-12-20
asked for a feasibility check first, then for this ADR. Partly built: step 0 and step 1 in the
pull request that adds this ADR (ADR 0119); everything that talks to Webex Calling is planned and
waits for a tenant (see *Build status*). Extends ADR 0032 (the neutral model, step CC-6); ADR
0018, 0121, 0123, 0124 and 0141 are unchanged.

## Context

ADR 0032 made the contact center a kind with an adapter behind a port. Webex Calling Customer
Assist (the new name of Webex Customer Experience Essentials; the API still uses the old name in
places) is a queue and auto attendant product of Webex Calling, not a task platform like Webex
Contact Center. Its WebRTC option is **browser click-to-call**: a visitor without a Webex account
calls a Customer Assist call queue from the browser, and the organisation's staff answer in the
Webex app or on a phone.

There is no Webex Calling tenant with the Customer Assist licence to build against. What this ADR
says about the platform comes from the vendor's public documentation, read for this ADR on
2026-12-20: the Web Calling SDK page *Click to Call*, the help centre article on browser based
click-to-call, the reference of the call-token endpoint and the readme of the vendor's demo
repository. Statements that rest on search results only are marked as such. Every statement is
*to be confirmed against a tenant*, and the platform's click-to-call API is labelled *beta* in
the vendor's reference.

What the documentation says:

- A **Service App** of the organisation (approved by an organisation admin in Control Hub)
  creates a guest and a guest token (scopes `guest-issuer:read` and `guest-issuer:write`) and then
  a **call token**: `POST /telephony/click2call/callToken` with `calledNumber` (required) and
  `guestName`, which needs the scope `spark:webrtc_calling`. The answer is a JWE token.
- The page loads the Web Calling SDK (`@webex/calling`), registers a line with
  `serviceData.indicator` set to `guestcalling` and the token, and calls `makeCall()` without an
  argument and `dial()` with a microphone stream.
- In Control Hub, click-to-call is switched on for the organisation. The only destinations are the
  main number of a Customer Assist call queue or auto attendant; a PSTN number cannot be the
  caller. An option hides the connected staff member's name and number from the guest.
- The call is audio only (video was announced, not confirmed). The guest cannot be called back,
  cannot hold, resume or transfer; the staff member can.
- The `telephony_calls` webhooks (created, updated, deleted) exist, but according to community
  answers found by search they fire only for Webex Calling users, are not available at
  organisation level, and carry no documented queue or guest data. Their signature is not
  established. Not read at the source.

## Decision

1. **The platform.** Webex Calling Customer Assist is
   `ContactCenterKind.WEBEX_CALLING_CUSTOMER_ASSIST` (`webex_calling_customer_assist`), the third
   kind, in `app/adapters/webex_calling.py`. It is not Webex Contact Center under another name:
   a different product, API, licence and connection.
2. **Foundation only, for now.** Step 1 adds the kind and `DESCRIPTOR`. The descriptor declares
   the form task kind, which a routing needs to be stored at all and which here stands for the
   call itself, and no interaction kind and no skills, so a flow on it is not ready and nothing is
   built for it (ADR 0121 step 6). It is **not** in `contact_centers.DESCRIPTORS`, `INBOUND` or
   `MESSAGES`: no form offers it, no webhook route answers for it, nothing issues a token for it.
   Registering it is the last step and needs a tenant.
3. **A group's routing** (to be confirmed against a tenant) is one required attribute,
   `destination_number`: the main number of the Customer Assist call queue that the participant's
   browser calls, as enabled for click-to-call in Control Hub. One queue per service, subject or
   skill is the only routing there is. The neutral model's routing value has no meaning for this
   platform; step 3 decides whether a descriptor may leave it out (a change to ADR 0032's
   descriptor, not guessed here), and a form must not show it meanwhile.
4. **The shape differs from ADR 0032's dispatch.** The platform takes no task: a call exists only
   when the participant opens the call page and the browser dials. So there is no dispatch job
   (ADR 0018) and nothing planned at T-5 (ADR 0032): OpenPlanner issues the guest and call tokens
   when the page is opened, and the port that does so is a different one from
   `ContactCenterDispatcher`. Step 3 names it; ADR 0005 applies. Tokens are never logged, stored or
   put in a job payload or a URL (CLAUDE.md), and their lifetime is confirmed against a tenant.
5. **What the staff member sees** is only the guest name of the call token (to be confirmed
   against a tenant, with its length): the participant's first name and the booking reference,
   both on the list of what CLAUDE.md allows an outbound payload to carry. There is no host join
   URL, no routing variable (ADR 0081) and no skill code (ADR 0121 step 4b): the platform has
   nowhere to put them. A flow that needs them does not run on this platform.
6. **The connection** (to be confirmed against a tenant) is the organisation's, as in ADR 0032
   point 9: the Service App's client id and client secret and its refresh token after an admin
   approved it, sealed and write-only, with the Webex region as for Webex Contact Center. Unlike
   Genesys Cloud (ADR 0141 point 5) there is a refresh token; the record of ADR 0032 is checked
   against that in step 2.
7. **Inbound events are not decided.** ADR 0032 point 6 and CLAUDE.md require every inbound
   webhook to be verified and to reject a timestamp more than 300 s off. The `telephony_calls`
   webhooks, as far as found, are user-owned, bound to Webex Calling users and of unknown
   signature. The options are those webhooks with a user of the queue, call detail records or queue
   statistics read through the existing reconcile, or the call page's own SDK events as a hint,
   never as the source of truth. Until one is chosen against a tenant, step 4 does not start and
   `INBOUND` has no entry for the kind; whether a call was taken or missed is not known to
   OpenPlanner until then.
8. **The call page needs a second SDK.** The call page (ADR 0123) loads the vendored Webex
   Meetings SDK and nothing else, and CLAUDE.md says so. The Web Calling SDK is a different
   package, with its own size, its own hosts for the content security policy and its own browser
   permissions. Loading it is a decision PR that amends ADR 0123 and CLAUDE.md before step 3;
   it is not made here. The same decision PR amends the sentence of CLAUDE.md that names
   `app/adapters/wxcc.py` as the one place that builds an outbound payload, because a second
   adapter will build the guest name. Until then the platform has no page to run on.
9. **Audio only.** The descriptor never declares video. A conversation task (ADR 0123) does not
   exist on this platform. A flow that needs either is not ready on it.
10. **Nothing is claimed to work.** Until step 3 is verified against a tenant, the status of this
    ADR says *proposed*, the docs and the manual do not list the platform as supported, and
    `docs/adr-status.md` says what runs. The licence (Webex Calling Customer Assist), the beta
    status of click-to-call and the supported browsers (Chrome and Edge 117, Firefox 118,
    Safari 17; on mobile Chrome 117 and Safari 16) belong in the runbook with step 6.

## Settings

None. The attribute name, its limit and the platform's scopes are the platform's, fixed, and so
constants, not settings (ADR 0042). The region and the credentials belong to the organisation's
connection (ADR 0032 point 9, class D) and are listed by step 2; the lifetime of a token is the
platform's, read from its answer.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #PRNUM | merged |
| 1 | The kind `webex_calling_customer_assist` and its descriptor in `app/adapters/webex_calling.py`; one required attribute, no interaction kind, no skills; not registered, so no form, route or job reaches it | #PRNUM | merged |
| 2 | The connection: the Service App's credentials and refresh token, the check; needs a tenant | | planned |
| 3 | Decision PR: the Web Calling SDK on the call page and the payload sentence of CLAUDE.md (point 8); then the issuer of the guest and call tokens, the participant's call, whether a descriptor may leave the routing value out (point 3; the descriptor is not registered before that is settled, or the group form would show an input the platform ignores), what the purge does for call records at Webex Calling (data flow), registration of the descriptor; needs a tenant | | planned |
| 4 | How a call taken or missed reaches OpenPlanner (point 7); needs a tenant | | planned |
| 5 | Checking the guest name, the token lifetime and the click-to-call API's beta status (points 5 and 10); needs a tenant | | planned |
| 6 | Docs: architecture, data flow, threat model, runbook (licence, Control Hub, browsers), manual topic | | planned |

## Consequences

- ADR 0032's step CC-6 stays a series of steps, one ADR per platform; its row points here and to
  ADR 0141.
- Step 1 sends nothing to anyone, so the data flow (`docs/dataflow.md`) and the threat model are
  unchanged by it; step 3 updates both, because it adds an outbound call with a guest name and a
  page that dials.
- The platform shows that the neutral model's *task* is not the only shape of a contact center:
  here the unit is a call placed by the participant. The model holds it through a descriptor
  now; the port and the dispatch job do not fit it, which step 3 resolves.
- The kind exists in the code before it can be used, which a test pins: it is not offered, not
  answered for and not issued for.
- The kind, the descriptor and four texts exist before anything in `app/` uses them: a deliberate
  exception to ADR 0127's rule against unused code, asked for by the product owner (show that the
  base is in place) and ended by step 3, as for ADR 0141.
- A Webex Calling organisation with the Customer Assist licence is the dependency of everything
  after step 1.
