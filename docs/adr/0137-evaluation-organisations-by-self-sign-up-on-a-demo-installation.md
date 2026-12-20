# 0137. Evaluation organisations by self sign-up on a demo installation

Status: accepted, partly built (2026-12-20), requested by the product owner. Step 0 and step 1
(the switch, its refusal in production, the role `evaluation_admin` and the threat model) are
built; the rest is planned (see *Build status*). Amends the threat model's BP-4 (one
installation per data controller) for a demo installation and ADR 0131 point 4 (the
installation's Service App stays as the shared evaluation connection). Extends ADR 0014 and
0039 (a built-in role), ADR 0095 and 0106 (staff of the bundled identity provider), ADR 0084
(erasing an organisation), ADR 0089 (a configuration document as the template) and ADR 0042
(settings).

## Context

The product owner wants people outside the operator's own team to try OpenPlanner on the demo
installation (the test cluster that runs the rc channel, ADR 0114) without a person setting
anything up for them. They sign up with a unique e-mail address and an organisation name of
their own choice, get an organisation of their own, and start at once with a service that can
be booked, a video call through a Webex Meetings organisation set up in advance, and the own
queue (ADR 0043). They see only their own organisation.

What exists:

- Creating an organisation needs `organisation.manage`, which is global and locked to the
  superuser (ADR 0039); `app/domain/organisations.py` checks the slug against
  `RESERVED_SLUGS` (`new` only).
- Staff of the bundled Keycloak are created by the portal through `StaffDirectory` (ADR 0095),
  with the user name `<name>@<idp_key>.<suffix>` (ADR 0106) and one entitlement per role and
  target (ADR 0049). `staff_directory.exceeds_own_rights` keeps anyone from granting more than
  they hold. Every admin login needs a second factor (ADR 0100).
- The isolation between organisations is the `Scope` of each permission, filtered in the SQL
  adapter, and the matrix sweep checks every role against every admin route, own and other
  organisation (`tests/admin/test_authorization_matrix.py`).
- The threat model's BP-4 (product owner, 2026-11-01) allows organisations of one data
  controller on one installation and never of two. External evaluators are, on their own,
  different parties.
- ADR 0131 decided on 2026-12-19 that the installation's Webex Service App is the fallback for
  one minor and is then dropped (O1, step 6). A shared, predefined Webex organisation for
  evaluators is exactly that fallback.
- A meeting's title is `Videogesprek {group name}` and its host is the group's
  `video_host_email` (`app/domain/calls.py`).
- The word *trial* is taken (the trial call of ADR 0072, the test login of ADR 0083); this ADR
  says *evaluation*, and the interface says *proefomgeving*.

## Decision

The product owner decided every point below on 2026-12-19 and 2026-12-20, each as recommended.

### Where it runs

1. **A demo installation is one data controller.** On an installation with sign-up switched on,
   the operator of the installation is the controller of every organisation on it. Evaluators
   are guests under terms of use: test data only, no real participants, no production use. The
   threat model records this as the one exception to BP-4; an installation with real
   participants never has sign-up on.
2. **Switched on by the host, never in production.** `EVALUATION_SIGNUP_ENABLED` (class B, off
   by default) opens the sign-up; with `ENVIRONMENT=prod` the application refuses to start
   (`Settings.production_problems`, code `evaluation_signup_enabled`), and a development or
   test installation shows it on *System status* like the other problems (ADR 0042 §11). It
   is not a portal setting: it opens a door to the internet, and no superuser opens it from
   the portal.

### Sign-up

3. **A public page `/aanmelden`** (server-rendered, works without JavaScript, nl and en) asks
   first name, last name, e-mail address and organisation name, and an agreement with the
   terms of use and the privacy statement of the demo (links from settings, point 23). A
   honeypot field as on the booking form (ADR 0053); no CAPTCHA puzzle (WCAG 3.3.8).
4. **Double opt-in first.** The page stores a pending sign-up and mails a confirmation link,
   as ADR 0056 does for bookings. Nothing else exists yet: no organisation, group or account.
   The pending sign-up is deleted at confirmation or after `evaluation_signup_expiry_hours`.
   The page always answers the same ("check your mail"), whether or not the address or the name
   is known.
5. **Any domain, except disposable mail.** Every e-mail domain may sign up, except the domains
   on `evaluation_disposable_domains`. One e-mail address has at most one evaluation
   organisation at a time.
6. **The slug comes from the name.** Lower case, diacritics removed, characters outside
   `[a-z0-9-]` dropped, at most 40 characters, a valid DNS label (it is also the organisation's
   `idp_key`, ADR 0049); `-2`, `-3` … on a collision, as ADR 0106 does for user names. The slug
   never changes afterwards. Refused: the reserved words (fixed: `new`, `admin`, `api`, `idp`,
   `g`, `webhooks`, `static`, `www`, `openplanner`, `support`) and anything on
   `evaluation_name_blocklist`. The blocklist is a setting, not a constant: names of companies
   and brands never enter the repository (ADR 0115).
7. **Rate limits through the common limiter** (`app/web/protection.py`): per address
   (`evaluation_signup_per_ip_hour`), per e-mail domain (`evaluation_signup_per_domain_day`) and
   for the whole installation (`evaluation_signup_per_day`). `RATE_LIMIT_ENABLED` stays the off
   switch.
8. **Confirming creates everything in one go.** The organisation (its default locale nl and
   time zone Europe/Amsterdam), the template of point 14, and through `StaffDirectory` the first
   staff member with the entitlement `<prefix>:evaluation_admin:<idp_key>`. Keycloak then sends
   its set-password mail with *configure OTP* (ADR 0095, 0100). The organisation records
   `evaluation_until`.

### Rights

9. **A built-in role `evaluation_admin`.** Reach: organisations. It holds what `org_admin`
   holds, except:
   - `idp_mapping.view` and `idp_mapping.manage`: of no use with the bundled provider, and a
     changed IdP value locks the organisation's own staff out;
   - `identity_providers.view`: there is nothing to see;
   - `software.view`: the components of the whole installation;
   - `reports.wallboard.link.manage`: a link that opens a screen without a login, on a public
     installation.

   The matrix stays the only source of rights (ADR 0014): there is no evaluation flag that
   refuses actions. The role is not a template for custom roles (ADR 0039).
10. **Isolation is the existing scope.** Nothing new filters by organisation. The matrix sweep
    has an `evaluation_admin (demo)` column, and a second sweep checks that an evaluation admin
    of another organisation gets exactly what an organisation admin of another organisation
    gets on every route.
11. **A second factor stays required** (ADR 0100), as for every admin.
12. **Colleagues by invitation, capped.** The evaluation admin invites through the Staff screen
    (ADR 0095), only with roles inside their own rights (`exceeds_own_rights`), so never an
    `org_admin`. The same check refuses a role that holds a permission for administrators only
    (`software.view`) that the inviting admin lacks, so an evaluation admin invites evaluation
    admins and agents, not group admins. At most `evaluation_staff_max` accounts per evaluation
    organisation and `evaluation_invitations_per_day` invitations and password resets a day,
    since each one makes the identity provider mail an address. Class C caps: the evaluator does
    not raise their own limit.
13. **The widget may be embedded** (ADR 0035) on at most `evaluation_embedding_origins_max`
    host websites.

### Ready to use

14. **A template, applied as a configuration document.** At confirmation the configuration
    document service (ADR 0089, `apply_document`, confined to the new organisation) applies a
    template kept in code: one service with the own queue, appointments of 30 minutes with
    capacity 1 on weekdays 09:00–17:00, the direct call (ADR 0072), e-mail through the
    platform's sender and the catalogue texts in nl and en. The person who signed up is both
    evaluation admin and agent. No SMS, no contact center (`integrations.manage` stays the
    superuser's). One path creates groups; there is no second.
15. **The installation's Service App is the shared evaluation connection.** This amends ADR
    0131 point 4: the installation's Webex connection stays after the fallback for ordinary
    organisations ends, but only evaluation organisations use it, and only while
    `EVALUATION_SIGNUP_ENABLED` is on. An ordinary organisation still needs its own connection.
    The booking's connection column (ADR 0131 point 5) already says `installation`. ADR 0131
    step 6 must not drop the connection before step 4 of this ADR has landed.
16. **A pool of hosts.** Each new evaluation group gets the next address of
    `evaluation_webex_hosts` (licensed host accounts in the shared Webex organisation) as its
    `video_host_email`, in turn. The host accounts carry a neutral display name; recordings are
    off on the Webex site (a runbook check; the meeting policy of ADR 0045 is not built).
17. **E-mail only to the organisation's own staff.** A booking in an evaluation organisation
    must use the verified e-mail address of one of that organisation's staff accounts. Nothing
    is mailed to anyone else. This closes the main abuse: a booking with someone else's address
    and the evaluator's own text, mailed from the platform's domain.
18. **Limits per evaluation organisation** (class C, set by the superuser): groups
    (`evaluation_groups_max`), bookings a day (`evaluation_bookings_per_day`), future bookings
    (`evaluation_open_bookings_max`), e-mails a day (`evaluation_emails_per_day`) and the
    longest appointment (`evaluation_slot_max_minutes`).

### Lifecycle and privacy

19. **A period, with reminders.** An evaluation organisation runs `evaluation_period_days` from
    its confirmation. Reminders go to its own staff `evaluation_reminder_days` before the end.
    A button *Meer tijd vragen* alerts the superuser (ADR 0040 alerts), who extends by hand or
    not.
20. **Suspended at the end.** Logins of the organisation's staff are refused with the reason
    `evaluation_ended` through the existing suspension (ADR 0046, which ends the sessions in the
    same transaction). The participant pages answer 404. Future bookings are cancelled without
    a message (their participants are the organisation's own staff) and their meetings are
    deleted through the existing cancel path. The superuser can reinstate during the grace
    period.
21. **Erased after the grace period.** `evaluation_grace_days` after the end, a worker job with
    the system actor archives the groups, waits for the purge, erases groups and organisation
    by the cascades of ADR 0084, **deletes the Keycloak accounts** through `StaffDirectory` and
    erases the staff records. This adds to ADR 0084 point 4, which leaves the provider's
    accounts alone, for evaluation organisations only. The audit events stay, with the slug as
    text and without personal data, for the retention of ADR 0040.
22. **The pending sign-up is staff data, not participant data.** Its fields (name, e-mail
    address, organisation name) live in their own table, are on the list of
    `app/domain/privacy.py` with their own deletion (point 4), are masked in logs by the
    existing processor, and never reach a URL, a job payload or an audit event. Participant
    data of evaluation organisations follows the purge unchanged.
23. **Terms and privacy statement outside the repository.** The sign-up page links to
    `evaluation_terms_url` and `evaluation_privacy_url`; without both, the page stays closed.
    The texts name the operator, so they live on the public site, not in the repository.
24. **Platform counts only after erasure.** Per day: sign-ups, confirmed, first login, first
    booking, ended, erased. No names, slugs or addresses; a superuser report.

### Operation of the demo installation

25. **Open to the internet.** The portal host of the demo installation drops its source-address
    allowlist (`deploy/kubernetes/transip-test/`, middleware `portal-sources`); the protection
    is the second factor, the rate limits and the ZAP scans. The webhook host stays as it is.
26. **Updates in a window.** The demo installation stays on the rc channel and applies updates
    only in `update_window` (ADR 0116), with the maintenance banner (ADR 0038).
27. **Its own sender.** A sender subdomain for the demo installation, apart from any production
    domain, with SPF, DKIM and DMARC passing the check of ADR 0073; the Keycloak realm sends
    from it too. `evaluation_support_address` is shown in the portal's footer for evaluation
    organisations.
28. **No silent reset.** While evaluation organisations are active, the database of the demo
    installation is reset only after a mail to all their staff (runbook); a restore is
    preferred over a reset.

### Not in this ADR

- Paid plans and billing, and organisations of several paying customers on one installation:
  each a decision of its own. An evaluation organisation never becomes a paid one in place; it
  moves with the configuration package (ADR 0089) to where the customer will run.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `EVALUATION_SIGNUP_ENABLED` | B deployment | off | on/off | operator | Step 1. Opens a door to the internet; refused with `ENVIRONMENT=prod`; never in the portal |
| `evaluation_signup_per_ip_hour` | C platform | 3 | 1–20 | `settings.platform.manage` | Step 2 |
| `evaluation_signup_per_domain_day` | C platform | 5 | 1–50 | `settings.platform.manage` | Step 2 |
| `evaluation_signup_per_day` | C platform | 50 | 1–500 | `settings.platform.manage` | Step 2; the ceiling against a wave |
| `evaluation_signup_expiry_hours` | C platform | 24 | 1–72 | `settings.platform.manage` | Step 2; the pending sign-up and its link |
| `evaluation_disposable_domains` | C platform | a starting list | at most 5,000 domains | `settings.platform.manage` | Step 2 |
| `evaluation_name_blocklist` | C platform | empty | at most 1,000 entries | `settings.platform.manage` | Step 3 |
| `evaluation_terms_url`, `evaluation_privacy_url` | C platform | empty | https | `settings.platform.manage` | Step 2; empty keeps the page closed |
| `evaluation_staff_max` | C platform | 5 | 1–25 | `settings.platform.manage` | Step 5 |
| `evaluation_invitations_per_day` | C platform | 10 | 1–50 | `settings.platform.manage` | Step 5; invitations and password resets of one evaluation organisation |
| `evaluation_embedding_origins_max` | C platform | 2 | 0–5 | `settings.platform.manage` | Step 5 |
| `evaluation_webex_hosts` | C platform | empty | e-mail addresses, at most 50 | `settings.platform.manage` | Step 4 |
| `evaluation_groups_max` | C platform | 3 | 1–10 | `settings.platform.manage` | Step 5 |
| `evaluation_bookings_per_day` | C platform | 20 | 1–200 | `settings.platform.manage` | Step 5 |
| `evaluation_open_bookings_max` | C platform | 50 | 1–500 | `settings.platform.manage` | Step 5 |
| `evaluation_emails_per_day` | C platform | 50 | 1–500 | `settings.platform.manage` | Step 5 |
| `evaluation_slot_max_minutes` | C platform | 60 | 15–120 | `settings.platform.manage` | Step 5 |
| `evaluation_period_days` | C platform | 30 | 7–90 | `settings.platform.manage` | Step 6 |
| `evaluation_reminder_days` | C platform | 7, 1 | 1–30 each | `settings.platform.manage` | Step 6 |
| `evaluation_grace_days` | C platform | 14 | 1–60 | `settings.platform.manage` | Step 6 |
| `evaluation_support_address` | C platform | empty | an e-mail address | `settings.platform.manage` | Step 7 |

Each setting arrives with the step that reads it.

**Fixed on purpose:**

- the reserved slugs and the slug grammar of point 6, which are paths and DNS rules;
- the rule of point 17 (e-mail only to the organisation's own staff), a protection;
- the second factor (ADR 0100), a protection;
- what `evaluation_admin` holds, which is the matrix.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted, every point decided by the product owner | #1016 | merged |
| 1 | `EVALUATION_SIGNUP_ENABLED` (class B) with its refusal in production and its line on *System status*; the built-in role `evaluation_admin` in `app/domain/authorization.py` (labels nl/en, default overview, grantable on the Staff screen) and the refusal to hand out a permission for administrators only that the inviting admin lacks (`staff_directory.exceeds_own_rights`); the switch in `.env.example` and the installer's production check; the `evaluation_admin (demo)` column of the matrix sweep and the sweep of an evaluation admin of another organisation; `docs/authorization.md`, `docs/settings.md`, the manual topic `rights-matrix`; the BP-4 exception and the abuse cases in `docs/threat-model.md`. In the same PR as this ADR | #1016 | merged |
| 2 | The page `/aanmelden`, the pending sign-up (table, migration, `privacy.py`), the confirmation mail, the rate limits, the honeypot, the disposable domains, the terms links; `docs/dataflow.md`; the page in `e2e/pages.json` | | planned |
| 3 | Confirmation: the slug (point 6), the organisation with `evaluation_until`, the template through `apply_document`, the first staff member through `StaffDirectory` | | planned |
| 4 | The shared evaluation connection (point 15) and the pool of hosts (point 16); before ADR 0131 step 6 | | planned |
| 5 | The limits (points 12, 13, 17, 18) | | planned |
| 6 | Reminders, *Meer tijd vragen*, suspension, erasure after the grace period including the Keycloak accounts, the platform counts and their report | | planned |
| 7 | The demo installation: the allowlist, the update window, the sender, the support address, the runbook (reset notice, recordings off), the manual topics | | planned |

## Consequences

- The threat model gets the BP-4 exception and an abuse case per new public action, each with
  the step that adds its test.
- The matrix has a sixth built-in role. The sweep grows by two columns' worth of cases; the
  full lane (ADR 0058) carries them.
- ADR 0131 step 6 waits for step 4 here; when it lands it keeps the installation's connection
  for evaluation organisations.
- `docs/dataflow.md` gains the sign-up flow in step 2; the privacy statement of the demo lives
  on the public site.
- The role `evaluation_admin` exists on every installation, as any built-in role does (point
  9: no evaluation flag): it is a column of the rights matrix, an entitlement the IdP mapping
  lists and a role the Staff screen offers. It holds less than an organisation admin, so it
  grants nothing new; only a demo installation gives it to anyone by itself. Everything else of
  this ADR stays closed while the switch is off, which it is on every production installation.
