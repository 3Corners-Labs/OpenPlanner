# 0146. Plans and billing through an external payment provider, and a usage statement for Enterprise

Status: withdrawn (2026-12-22) by the product owner, superseded by the decision that this
repository builds no plans and no billing. Not built: the domain rules of step 1 were removed
again in #PRNUM, and steps 2 to 8 will not be built here. The text below is kept as it was
decided, as every ADR is. ADR 0138 no longer has its points 14 and 19 amended by this ADR: a
tenant's quotas are the superuser's values, and a tenant is created by the superuser.

Originally: accepted (2026-12-20), requested by the product owner, who decided every point below
in the conversation of 2026-12-20, each as recommended except point 17 (self-service ordering,
chosen over creation by the superuser alone). Builds on ADR 0138 (the tenant's four states, its
quotas, its creation and its exit) and ADR 0137 (the double opt-in and the limits of a public
sign-up).

## Context

On 2026-12-20 the product owner decided that OpenPlanner is sold in two variants:

- **SaaS:** organisations of different controllers on one shared installation (ADR 0138,
  `TENANCY_MODE=shared`), paid through an external international payment provider.
- **Enterprise:** one installation per controller (`TENANCY_MODE=single`), on contract and
  invoice from the operator's accounting, which sends it over Peppol. No automatic suspension;
  the installation supplies a usage statement only.

The product owner also decided:

- billing goes to the payment provider as far as it can: hosted checkout, a customer portal,
  invoices that the billing contact downloads or receives by mail; iDEAL is welcome, a card is
  the easiest;
- payment is checked automatically: the provider's webhook sets the state, reminders follow,
  then automatic suspension; suspension comes after 21 days of non-payment;
- no personal data in OpenPlanner for billing;
- prices are tiers by number of services and staff seats. Bookings, call minutes and
  contact-center tasks are informational only, and SMS costs are passed through;
- yearly payment by default (about two months cheaper than twelve monthly payments), monthly as
  an option.

What exists:

- ADR 0138 leaves billing the four states of a tenant (`active`, `restricted`, `suspended`,
  `terminated`, point 18, fixed on purpose as "the contract with the billing ADR"), six quotas
  per tenant (point 14: services, staff seats, bookings a day, e-mails a day, text messages a
  day, machine API requests a minute; class C defaults, the superuser per tenant, never class
  D), the creation by the superuser after a contract or a checkout (point 19), and the exit and
  erasure (point 20). `organisations` has no state column yet (`app/adapters/db/models.py`,
  `OrganisationRow`); ADR 0138 step 5 adds it.
- A demo installation (ADR 0137) is refused in shared mode (ADR 0138 point 3). An evaluation
  organisation and a paid tenant are therefore always on different installations; the move is
  the configuration document of ADR 0099 in the organisation's scope.
- Every inbound webhook passes one gate (ADR 0124: address, source network, size, signature
  under the current or previous secret, freshness of 300 seconds, shape, limits, replay, the
  event answers what went out). Integration secrets are sealed and write-only (ADR 0008).
- The usage store of ADR 0117 holds no personal data and already counts bookings created (U1),
  call length (Q5), contact-center tasks (`call.created` by dispatch kind) and messages per
  channel kind, text messages included (M1). It does not count services or staff seats.
- The matrix (`app/domain/authorization.py`) has no billing permission. The organisation's
  *Overview* has the sub-tabs settings, embedding, skills and capacity, login, configuration,
  usage and integrations (`app/web/navigation.py`).
- `httpx` is the HTTP client (`docs/dependencies.md`); a provider's SDK would be a dependency
  of its own.

No open standard covers subscription billing. The standards that apply are at the edges: EU
VAT with reverse charge for business customers in another member state, VIES for VAT numbers,
and Peppol BIS Billing 3.0 for e-invoices, which the operator's accounting sends.

Providers compared for the first adapter:

| | Stripe | Paddle | Mollie |
|---|---|---|---|
| Hosted checkout, iDEAL and card | yes | yes | yes |
| Customer portal (invoices, payment method, cancel) | yes | yes | no |
| Dunning (retries, mails) | yes | yes | limited |
| VAT | Stripe Tax computes it, reverse charge with VAT number check; the operator is the seller | merchant of record: Paddle is the seller and invoices in its own name | the operator computes it |
| Entity | EU (Ireland) | UK | NL |
| Webhook | HMAC-SHA256 over timestamp and body | HMAC-SHA256 | an id to fetch |

## Decision

### Provider and port

1. **A neutral port, Stripe first.** `BillingProvider` in `app/domain/ports.py` speaks in terms
   of plans, terms, subscriptions, checkout, customer portal, usage counts and normalised
   subscription states, never in a provider's objects. The first adapter is Stripe
   (`app/adapters/billing_stripe.py`), written on `httpx` without the provider's SDK: the
   adapter needs about eight calls, and the webhook check is the gate's. Another provider is a
   second adapter behind the same port.
2. **The operator is the seller.** Invoices are in the operator's name. The provider computes
   VAT (Stripe Tax): Dutch VAT for a Dutch customer, reverse charge for a business customer in
   another member state whose VAT number checks out, and the provider keeps the invoices for
   the operator's fiscal retention. Checkout asks for the billing address and, where there is
   one, the VAT number; OpenPlanner pre-fills nothing.
3. **One billing connection per installation, only in shared mode.** The superuser enters the
   provider's restricted API key and webhook signing secret on *Platform › Koppelingen*, sealed
   and write-only (ADR 0008), with the previous secret's overlap of ADR 0124 point 8. In single
   mode the card is not offered and a stored connection is not used: every organisation of an
   Enterprise installation is on contract (point 13).

### No personal data

4. **OpenPlanner keeps references and states, never the buyer.** Per tenant one record
   `billing_accounts`: provider, the provider's customer and subscription references, plan
   code, term (year or month), billing mode (point 13), the normalised state, since when it is
   unpaid, the end of the current period, whether it ends at that end, and the last successful
   sync. No name, e-mail address, postal address, VAT number, amount or payment method. The
   references find the billing contact again at the provider, so they are deleted with the
   organisation (ADR 0138 point 20). What goes to the provider from OpenPlanner is an opaque
   random reference of the order or tenant (never a slug or an address), the plan's price
   references and counts (point 21).
5. **Amounts live only at the provider.** A plan names the provider's price references for its
   yearly and its monthly term; the amounts, the currency and the yearly discount are set at
   the provider. The portal shows the plan and its limits; the price is shown on the checkout
   and in the customer portal.

### Plans

6. **A plan table, edited by the superuser.** `plans`: a stable code, a name in nl and en, the
   six quotas of ADR 0138 point 14 within that ADR's bounds, the price reference for the year
   and for the month, whether it can be ordered, and an order. A plan with tenants cannot be
   deleted, only closed for new orders (ADR 0084). A tenant's quota is the superuser's value
   for that tenant where one is set, otherwise its plan's value. The plan table and the
   per-tenant values need `plans.manage`, a locked permission (point 9).
7. **Fixed bundles.** Each plan is one combination of services and staff seats (for example
   2/10, 5/25, 15/100); above the largest is Enterprise or a contract. The other four quotas
   are fair-use limits of the plan, not prices.
8. **What counts.** A *service* is what ADR 0138's `tenant_services_max` counts. A *staff seat*
   is an active staff record (ADR 0046) with at least one grant in the tenant's organisation;
   suspended and erased records do not count, nor does the operator's support access (ADR 0138
   point 12). At its limit the portal refuses a new invitation or a new service with the reason
   and a link to *Abonnement*; what exists keeps working.

### Rights and screens

9. **Three permissions and one role.**
   - `billing.view` (organisation): read *Abonnement*, the plan, the state, the use against the
     limits and the usage statement. No personal data, so an auditor may hold it.
   - `billing.manage` (organisation): start the checkout, open the customer portal, change the
     plan or the term, cancel.
   - `plans.manage` (global, locked to the superuser, ADR 0039): the plan table, the per-tenant
     values, a tenant's billing mode, the billing connection.
   - A built-in role `billing_admin` (reach: organisations) holds `billing.view`,
     `billing.manage`, `organisation.view` and `reports.view`, and nothing that shows personal
     data. Entitlement value `openplanner:billing_admin:<org>` (ADR 0049). `org_admin` holds
     both billing permissions; the auditor holds `billing.view`.
10. **Where it lives (ADR 0047).** The tenant: organisation › *Overview* › *Abonnement*, a
    sub-tab next to *Gebruik*. The operator: a new entry *Plannen* in the *Platform* section,
    with the plan table and a list of tenants (plan, mode, state, unpaid since) that links to
    each organisation's *Abonnement*, and the monthly usage statements as CSV. The connection:
    a card on *Platform › Koppelingen*. The new entry is decided here.

### State from the provider

11. **An event is a hint; the state is fetched.** The provider's webhooks come in at one
    installation address, `/webhooks/billing/{provider}`, through the gate of ADR 0124
    (signature, 300 seconds, size, replay ledger, limits). Accepted events: checkout completed,
    subscription created, changed or deleted, invoice paid, invoice payment failed; any other
    is answered 204 and counted as unknown. On an accepted event the adapter fetches the
    subscription (or the checkout) from the provider and the domain derives the state from what
    was fetched. Applying the same state twice changes nothing, so the order of events, a
    replay or a forged body that passed the signature changes nothing either.
12. **Reconciliation, and never punish for an outage.** A worker job fetches every subscription
    every `billing_reconcile_interval_hours` and corrects what an event missed, including a
    paid order whose tenant was not created (point 18). A tenant whose last successful sync is
    older than `billing_sync_stale_hours` gets no automatic state change, and the superuser
    gets an alert (ADR 0040).

### Billing modes and dunning

13. **Billing mode per tenant: `psp` or `contract`.** `psp` follows the provider and the
    timeline of point 14. `contract` has no automatic state change: the operator's accounting
    invoices it over Peppol from the usage statement (point 20), as for Enterprise. Only the
    superuser changes the mode. A tenant created by the superuser takes either mode; a
    self-service order always `psp`. Every organisation of a single-mode installation is
    `contract`.
14. **The timeline, from the first failed payment (day 0).**
    - Day 0: the provider retries and mails its billing contact. *Abonnement* and a banner for
      holders of `billing.view` show the failed payment.
    - On each of `billing_reminder_days` (7 and 14): a reminder from the provider, and a mail
      from OpenPlanner to the tenant's staff with `billing.manage` (their staff address, ADR
      0117 step 10b) with the date of the restriction.
    - Day `billing_restrict_after_days` (21): `restricted`: no new bookings, the portal
      read-only except *Abonnement*, booked appointments go ahead.
    - Day `billing_suspend_after_days` (51): `suspended`: logins refused, participant pages 404
      (ADR 0138 point 18). Payment then goes through the provider's own mails and hosted
      invoice page; OpenPlanner makes no exception to the refused login.
    - Never automatically `terminated`.
    A payment that the provider confirms sets the tenant `active` again at once, from
    `restricted` or `suspended`, unless the superuser restricted or suspended it by hand (ADR
    0138 point 18): a payment never makes a tenant less restricted than the superuser did. That state is
    stored apart from the derived one, with its actor (ADR 0138 step 5); billing never writes
    it, and every derivation takes it. Each
    change is an audit event of the tenant with the system as
    actor on behalf of the provider. The provider is set to leave an unpaid subscription open,
    not to cancel it (runbook).
15. **Changes to a plan.** An upgrade applies at once; the provider prorates it. A downgrade and
    a change from year to month apply at the end of the current period, without refund, and
    only while the use fits the new plan, checked when it is asked and at the switch; over a
    limit at the switch, nothing new can be added (point 8) until it fits. The provider's
    customer portal is set up without plan switching, so every change passes these rules; and
    the tenant's plan is always the one whose price reference the fetched subscription runs on,
    so a change made at the provider all the same is read back, not trusted. A price that
    matches no plan keeps the stored plan, changes no state and alerts the superuser; it never
    falls back to another plan. A new price for a
    plan applies to an existing tenant from its first renewal at least
    `billing_price_notice_days` after the superuser set it; *Abonnement* shows it and the
    staff with `billing.manage` get one mail.
16. **Cancellation.** `billing.manage` cancels in the customer portal or on *Abonnement*; the
    subscription runs to the end of the paid period. Then the tenant becomes `terminated` and
    follows ADR 0138 point 20 (export, future appointments cancelled with the participants'
    message, erasure after `tenancy_termination_grace_days`).

### Ordering

17. **A self-service order page in shared mode.** `/bestellen` (server-rendered, works without
    JavaScript, nl and en) exists only with `billing_self_order_enabled`, `TENANCY_MODE=shared`,
    a complete billing connection and `billing_terms_url` set; otherwise 404. It asks the
    organisation's name, the plan and the term (year preselected), the answers to points 2 to 6
    of ADR 0138's criteria (a "yes" ends the order and points to `billing_enterprise_contact_url`)
    and the e-mail address of the first administrator. This amends ADR 0138 point 19.
18. **Double opt-in, then checkout, then the tenant.** The page stores a pending order and mails
    a confirmation link (as ADR 0137 point 4). The click opens the provider's hosted checkout
    with the order's opaque reference. The return addresses of a checkout and of the customer
    portal are built from `PUBLIC_BASE_URL`, never from the request; the redirect goes only to
    an `https` address on the provider's own host. After the provider confirms the payment (point 11),
    OpenPlanner creates in one go the tenant, its plan and billing account and its first
    administrator (`org_admin`) in the bundled identity provider, who logs in with a second
    factor (ADR 0100); idempotent on the checkout reference. The pending order holds staff data
    (name of the organisation, the address): its own table, on the list of
    `app/domain/privacy.py`, masked in logs, deleted at completion or
    `billing_order_pending_hours` after its last step.
19. **Limits and no enumeration.** The order page goes through the common limiter
    (`app/web/protection.py`): per caller per hour, per e-mail domain per day, for the
    installation per day; and refuses the disposable domains of ADR 0137 point 5. When the
    domain already belongs to a tenant (a verified domain, ADR 0083), the page answers as
    always and only the mail says that the organisation has an account and to ask its
    administrator. The superuser keeps creating tenants by hand (ADR 0138 point 19); a tenant
    in mode `psp` created that way shows its first administrator a checkout button on
    *Abonnement*, and without payment the timeline of point 14 runs from its creation.

### Usage

20. **A usage statement per organisation and month.** Priced: the highest and the last count of
    services and of staff seats. Informational: bookings created (U1), call minutes (Q5),
    contact-center tasks, e-mails and text messages sent (M1). A daily fact `tenant.size` with
    the two counts per organisation joins the usage store of ADR 0117 (two counts, no personal
    data, added to `USAGE_FIELDS`). The statement is a printable page on *Abonnement* and a CSV
    with fixed column codes, one organisation or, on *Platform › Plannen*, all of them. The
    superuser downloads it; nothing is sent home, so it works offline (ADR 0116). OpenPlanner
    makes no UBL: the accounting makes the Peppol invoice.
21. **Text messages through the operator, metered.** For a tenant in mode `psp` that sends
    through the operator's SMS account (ADR 0138 point 10), a monthly job reports the month's
    count of sent text messages to the provider as metered usage, which the next invoice
    charges. A tenant with its own SMS provider has no meter; a tenant in mode `contract` has
    the count on its statement.

### Not in this ADR

- Prices, the yearly discount and the terms of sale: set at the provider and in texts outside
  the repository.
- A second provider, a provider as merchant of record, and UBL from OpenPlanner: each a later
  decision.
- Billing for an evaluation organisation: there is none (ADR 0137).

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `billing_reminder_days` | C platform | 7, 14 | each 1–30, ascending, below `billing_restrict_after_days` | `plans.manage` | Step 5 |
| `billing_restrict_after_days` | C platform | 21 | 14–45 | `plans.manage` | Step 5; decided by the product owner |
| `billing_suspend_after_days` | C platform | 51 | `billing_restrict_after_days` + 7 to 120 | `plans.manage` | Step 5 |
| `billing_reconcile_interval_hours` | C platform | 24 | 1–24 | `plans.manage` | Step 3 |
| `billing_sync_stale_hours` | C platform | 48 | 24–168 | `plans.manage` | Step 5; no automatic change beyond it |
| `billing_price_notice_days` | C platform | 30 | 30–90 | `plans.manage` | Step 8 |
| `billing_self_order_enabled` | C platform | off | on, off | `plans.manage` | Step 6; works only in shared mode with a connection and terms |
| `billing_terms_url` | C platform | empty | https | `plans.manage` | Step 6; empty keeps the order page off |
| `billing_enterprise_contact_url` | C platform | empty | https or mailto | `plans.manage` | Step 6 |
| `billing_order_pending_hours` | C platform | 24 | 1–72 | `plans.manage` | Step 6 |
| `rate_limit_order_per_ip_hour` | C platform | 5 | 1–30 | `settings.platform.manage` | Step 6; the common limiter |
| `rate_limit_order_per_domain_day` | C platform | 3 | 1–20 | `settings.platform.manage` | Step 6 |
| `rate_limit_order_per_day` | C platform | 50 | 1–1000 | `settings.platform.manage` | Step 6 |

The provider's API key and webhook secret are integration secrets (ADR 0008), not settings. The
plan quotas are rows of the plan table within the bounds of ADR 0138's quota settings. Each
setting arrives with the step that reads it.

**Fixed on purpose:**

- no personal data for billing in OpenPlanner (point 4): a privacy rule;
- the state derived from what is fetched, never from an event's body (point 11), and no
  automatic change on a stale sync (point 12): protections;
- the accepted event types (point 11): the contract with the adapter;
- never automatically `terminated` (point 14), and the refused login while `suspended`;
- what counts as a staff seat (point 8): a definition of the price, the same for every tenant;
- the 300 seconds and the size limit of ADR 0124.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted, every point decided by the product owner | #1117 | merged |
| 1 | The domain: `app/domain/billing.py` (`Plan` and `PlanLimits` as a limit set, `Use` and `fits`, `BillingSubscription` with the normalised `SubscriptionStatus` and its `unpaid_since` checked against the status, `tenant_state`: the timeline of point 14 as a pure function from what was fetched, the periods and the superuser's own state (a required argument) to one of ADR 0138's states, `DunningPeriods`, `plan_change` with the rules of point 15, `BillingMode`, `Term`); `TenantState` (ADR 0138 point 18) with its order of strictness in `app/domain/tenancy.py`; the error codes `plan_change_same` and `plan_change_does_not_fit` (nl, en); the flow *Billing provider* with its abuse cases in `docs/threat-model.md`; *Billing provider* in `docs/dataflow.md`; `tests/domain/test_billing.py`. In the same PR as this ADR | #1117, #PRNUM | superseded (merged in #1117, removed again in #PRNUM) |
| 2 | The plan table and its migration, *Platform › Plannen*, `plans.manage`, a tenant's quota from its plan (with ADR 0138 steps 5 and 6); the staff seat of point 8 as one count in the adapter, refused at the limit | | superseded (withdrawn 2026-12-22, not built here) |
| 3 | `BillingProvider` in `app/domain/ports.py` with the checkout results, the closed list of accepted events and the fake in `tests/fakes/billing.py`; the Stripe adapter on `httpx`, the connection card, `/webhooks/billing/stripe` through the gate, `billing_accounts`, the fetch after every event, the reconciliation job; a price that matches no plan alerts; the provider's settings in `docs/runbook.md` (customer portal without plan switching, an unpaid subscription left open) | | superseded (withdrawn 2026-12-22, not built here) |
| 4 | *Abonnement*: `billing.view`, `billing.manage`, the role `billing_admin`, checkout for a tenant created by the superuser, the customer portal, plan changes and cancellation; `docs/authorization.md`; the manual topics | | superseded (withdrawn 2026-12-22, not built here) |
| 5 | The timeline on the tenant's state: its settings with their combined rules in `Settings.cross_field_problem` (reminders ascending and before the restriction, the suspension at least a week after it) and `Settings.dunning_periods()`; banners, reminder mails with the date of the restriction, `restricted` and `suspended`, back to `active` on payment, the stale-sync guard and its alert | | superseded (withdrawn 2026-12-22, not built here) |
| 6 | The order page with double opt-in, its limits, the pending order on the privacy list, the tenant created after payment | | superseded (withdrawn 2026-12-22, not built here) |
| 7 | The usage statement: the fact `tenant.size`, the page and the CSV per organisation and for all, the text-message meter | | superseded (withdrawn 2026-12-22, not built here) |
| 8 | Price changes with notice: the renewal arithmetic of point 15 and its mail | | superseded (withdrawn 2026-12-22, not built here) |

## Consequences

- SaaS pays through the provider and Enterprise through the operator's accounting; one edition
  and one build (ADR 0116 point 1), the mode and the billing mode decide.
- The buyer's data stays at the provider; OpenPlanner's data flow gains the provider as a
  recipient of references and counts only, and the provider is on the operator's list of
  sub-processors (ADR 0138 point 1) for the billing contact's data, which is the operator's
  own customer data.
- A forged or replayed webhook can at most make OpenPlanner fetch; a leaked webhook secret
  cannot set a state. A provider outage cannot restrict a tenant.
- The threat model gets the flow of the provider's webhook, the checkout, the customer portal
  and the order page, with abuse cases: forged and replayed events, a checkout for another
  organisation, slot exhaustion of the order page by bots, enumeration of customers through
  the order page, the API key leaking, a downgrade to escape a limit.
- The matrix gets three permissions and one built-in role; `docs/authorization.md`, the manual
  (*Abonnement*, *Plannen*) and `docs/admin-map.md` change with steps 2 and 4.
- Depends on ADR 0138: steps 2 and 5 need its states and quotas (its steps 5 and 6).
- No dependency is added: the adapter is `httpx`.
