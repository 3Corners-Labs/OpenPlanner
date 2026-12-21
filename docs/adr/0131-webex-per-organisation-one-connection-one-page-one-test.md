# 0131. Webex per organisation: one connection, one page, one test

Status: accepted (2026-12-19), requested by the product owner in the conversation of
2026-12-19, who also decided open point O1 as recommended (point 4); on 2026-12-20 the product
owner relaxed that: the installation's Service App stays as a default (point 4, O1). Partly built: steps 0 and 1
in the pull request that adds this ADR (ADR 0119), step 2 (the Webex connection) in #944,
step 3 (Meetings per organisation) in #950, step 4 (webhooks per organisation) in #1010,
step 5 (the overview on platform *Koppelingen*) in #1075; open point O2 (an organisation admin
reads *Koppelingen*, decided 2026-12-20) in the decision pull request that adds `integrations.view`;
step 6 is planned for minor 0.8 (it waits for v0.7.0 and does not block it); see *Build status*.

This ADR extends:
- ADR 0032, the organisation's contact-center connection (points 9 to 13);
- ADR 0124: its point 14 leaves an address per organisation for the video platform's webhooks
  as a follow-up, and this is that follow-up;
- ADR 0082, the checks on *Koppelingen*;
- ADR 0047, where an organisation's connections live.

## Context

An organisation reaches three Webex services through OpenPlanner:

- **Meetings** (ADR 0017, 0045, 0071): the video link of a booking, the trial call and the
  embedded call (ADR 0123).
- **Contact Center** (ADR 0018, 0032): the task an agent picks up.
- **Messaging**: the SMS reminders through Webex Connect (ADR 0022, 0028) and the alert bot that
  posts to a Webex space (ADR 0082 point 9).

How far each one belongs to the organisation differs today:

| Service | Whose credentials | Webhooks | Where an admin sets it | How it is tested |
|---|---|---|---|---|
| Meetings | the installation's Service App (`WEBEX_CLIENT_*`, env) | `/webhooks/webex`, one for the installation | environment, shown on platform *Koppelingen* | platform *Koppelingen* (Service App, registrations, delivery) and the group check |
| Contact Center | the organisation's own record `contact-center:{org}` with its own OAuth fields, or the installation's as a fallback for one minor (ADR 0032 point 11) | `/webhooks/contact-center/{kind}/{org}` | organisation → *Deelnemers* → *Kanalen* | the group check only; the delivery test of *Koppelingen* covers the installation's address, not the organisation's |
| Messaging | per organisation (`webex-bot:{org}`, the SMS gateway's key) | none | organisation → *Deelnemers* → *Kanalen* | a test message on *Kanalen* |

That causes four problems:

1. **Meetings cannot belong to an organisation.** An organisation on a Webex organisation of
   its own (ADR 0045 asks for a dedicated site) cannot schedule its meetings there: every host
   account must sit in the installation's Webex organisation.
2. **A Service App would be entered twice.** The organisation's Service App credentials live
   in the contact-center record. An organisation that wants its own meetings but dispatches by
   calendar invite (no contact center) has nowhere to put them. Two records holding the same
   Service App would each refresh its token, and each refresh can invalidate the other's.
3. **No single place.** The setup is spread over platform *Koppelingen*, the organisation's
   *Kanalen* under *Deelnemers*, and each group's settings. *Kanalen* sits under *Deelnemers*
   because email and SMS reach participants, but the contact-center connection there does not.
4. **Testing is uneven.** The checks on *Koppelingen* (ADR 0082 point 3, and the registration
   check and delivery test of PR #929) test the installation's addresses only. Nothing tests an
   organisation's own contact-center address: the group check sends its test events to the
   installation's addresses too.

## Decision

### The connection

1. **One Webex connection per organisation.** A sealed record `webex:{organisation id}` holds:
   - the Service App's client id;
   - write-only, the client secret and the refresh token that the organisation's Webex
     administrator received on authorising it (ADR 0007);
   - optionally, the Webex API host. The default is the public one. It must be https, and an
     internal host is refused as in ADR 0032 point 12.

   Its access tokens are kept sealed under `webex-tokens:{organisation id}`. Both records are
   deleted with the connection and with the organisation. It is integration data (ADR 0008):
   write-only, audited, never shown, and not a setting.
2. **The services use the connection; they do not copy it.**
   - **Meetings** for the organisation's groups go through the organisation's connection.
   - **A contact-center connection of kind `webex_cc`** takes its tokens from the same
     connection. Its own record keeps the kind, the API host and the webhook secrets, and no
     longer its own OAuth fields.
   - **Messaging** is unchanged: the alert bot's token and the SMS gateway's key are their own
     credentials.

   An organisation with a contact center of another kind keeps that kind's OAuth fields in its
   own record. ADR 0032 point 9 still holds for it.
3. **Moving the OAuth fields (expand and contract, ADR 0116).**
   - **Minor N:** reads a `webex_cc` connection's OAuth fields from `webex:{org}` first, then
     from `contact-center:{org}`. At start-up, the web process copies the fields of every
     `webex_cc` record that has no Webex connection into a new `webex:{org}`, once, audited as
     `integration.moved`. The contact-center record keeps its copy.
   - **Minor N+1:** stops reading the copy and deletes it.
4. **The installation's Service App stays the default for Meetings.** An organisation without
   a Webex connection meets through the installation's Service App and its address
   `/webhooks/webex`, and an organisation with its own connection overrides it for its own
   groups. The product owner decided this on 2026-12-20 ("relax it for the Service App too"); it
   replaces the decision of 2026-12-19 (O1) that the fallback ends after one minor. The default
   is not temporary: an installation with one organisation, or one that wants one Webex
   organisation for all, enters the Service App once, in the environment. The contact center
   keeps its own rule (ADR 0032 point 11): its installation fallback ends after one minor; a
   platform-wide contact-center default that an organisation overrides is a separate decision
   (the product owner allowed it on 2026-12-19 for Webex Contact Center, when configured).
5. **A meeting is changed through the connection that created it.** The booking records which
   connection made its meeting: `installation`, or the organisation's id. Moving, cancelling
   and the trial call use that connection, so a meeting created before an organisation
   connected is still moved and deleted at the right Webex organisation. This is a nullable
   column; a missing value means `installation`. ADR 0032 point 13 accepted a known limit for
   tasks; meetings live longer, so they get this column instead.
6. **Connecting or disconnecting does not move anything.** The page names how many upcoming
   meetings and open tasks of the organisation still go through the other connection. Saving
   goes ahead; the next new meeting uses the new connection.

### Webhooks

7. **One address per organisation for Meetings.**
   - **The address:** Webex calls `/webhooks/webex/{organisation}`. It passes the one gate of
     ADR 0124: source networks, limits, replays per organisation, pause, and refusals with a
     reason.
   - **The secret:** generated by the server, never typed and never shown, and rotated with a
     button. The previous secret keeps verifying for `webhook_secret_overlap_minutes`
     (ADR 0124 point 8).
   - **The lookup:** an event is looked up only within the organisation's bookings, by the
     meeting the organisation's connection created (ADR 0124 point 12).
   - **The installation's address:** `/webhooks/webex` stays for the default of point 4.
8. **Registering from the portal, per organisation.** A button *Webhooks registreren* on the
   organisation's page registers or updates the organisation's own registrations:
   - one Webex webhook set per host account of its groups, at its own address;
   - for a `webex_cc` connection, its subscription.

   It never deletes and never touches a registration at another address, so it cannot affect
   another organisation or the installation. Cleaning up stays on the command line, now
   scoped: `webhooks-reset --organisation {slug}`. Registering the installation's own
   webhooks stays on the command line (`register-webhooks`).

### One page

9. **Organisation → Overview → *Koppelingen*.** Every connection of the organisation to an
   outside platform gets one home:
   - email (SMTP);
   - SMS (Webex Connect);
   - the alert bot;
   - the Webex connection, with its Meetings and its Contact Center.

   The tab *Kanalen* moves from *Deelnemers* to the organisation's *Overzicht* and is renamed
   *Koppelingen*. Its old address redirects there with a `308`, under the same permission, as
   the other moved screens do (`docs/threat-model.md`, *Moved screens*). This adds
   a seventh sub-tab to *Overzicht*; ADR 0047 asks for an ADR for that, and this is it.
   *Deelnemers* keeps the participant-facing tabs (branding, texts). The participant texts of
   email and SMS stay under *Teksten*.
10. **Every card has the same four parts.** Each service shows:
    - **its state:** *eigen verbinding*, *via de installatie (standaard)*, *onvolledig* or
      *niet gebruikt*. The label is always written, not only shown by colour;
    - **what uses it:** the groups, with links to their settings;
    - **its form:** write-only secrets;
    - **its test.**
11. **The page starts with the order of testing**, as platform *Koppelingen* does since
    PR #929. For the organisation it is:
    1. check the connection: the probes of `wxcc-check` with the organisation's tokens;
    2. check the registrations;
    3. test delivery to the organisation's addresses, Meetings and Contact Center;
    4. send a test message, by email, SMS or the alert bot;
    5. check each group: "Koppeling controleren", with links.

    Steps 1 to 3 run the code of `app/adapters/webhook_checks.py` with the organisation's
    `WebhookTargets`, as the installation's checks do. They are limited by the same `checks`
    rate limit and audited with the organisation.

    The delivery test reaches an organisation's address through the gate of ADR 0124, unlike
    the installation's. Two rules keep it honest there:
    - **A test does not raise the alarm.** A test event carries an id with the self-test prefix
      and is signed with the address's own secret. Only after the signature verifies does the
      gate recognise it, answer `204` and record it in the ledger as a test. It is never counted
      as unknown work for the alert of ADR 0124 points 10 and 12. An unsigned event with that
      prefix is an ordinary refusal.
    - **A list of networks is reported, not bypassed.** The source check runs first and stays
      as it is. When the connection has a list, this server's own address is not on it, so the
      test reports the refusal for the network. The page explains that the list holds the
      platform's ranges.

    Until step 4 the page lists only the steps that exist: the forms, the test email, the
    sender-domain check, the test alert and each group's check.
12. **Platform *Koppelingen* is the installation and an overview.** It keeps the installation's
    Service App, its checks and the default for organisations without their own connection. Per organisation it shows a list row: the state
    of each service and a link to that organisation's *Koppelingen*. It never shows an edit
    form for an organisation (ADR 0047).
13. **The group check uses the group's organisation.** Its probe meeting, its probe task, its
    registrations and its delivery test go through the connection and the addresses of the
    group's organisation.

### Rights and data

14. **Rights stay where they are.**
    - **Editing and testing:** need `integrations.manage` for the organisation. That right is
      locked to the superuser (ADR 0039), as the product owner decided for the contact-center
      connection on 2026-11-09 (issue #684: an organisation admin later).
    - **Reading the tab:** the organisation's admin reads it, read only, with the new right
      `integrations.view` (organisation level, point O2). It shows, for each service, its state
      and what uses it, and nothing else: no form, no test, no address, no secret, nothing of
      the installation or of another organisation. Where the organisation uses the
      installation's default, the row says *Via de installatie*, in the words of point 10, and never what that
      default is. The page is the same address as the forms: the server shows the forms only to
      whoever also holds `integrations.manage`, and every other route of the page keeps that
      right. The auditor does not hold `integrations.view` (it is for administrators only, like
      the installed components), and a custom role copied from the auditor cannot get it.
15. **No new personal data and no new outbound field.** Meetings carry what they carry today
    (CLAUDE.md, *Privacy rules*). The connection holds no participant data. The booking's new
    column of point 5 names a connection, not a person, and is not purged. Every change to a
    connection is audited without a value.

### Decided and open for the product owner

- **O1. Does the installation's Service App stay?** Decided on 2026-12-19 as "dropped after one
  minor", and relaxed on 2026-12-20: it stays as the platform-wide default that an
  organisation's own connection overrides (point 4). Meetings and the contact center then have
  different rules for a while; the contact center's is decided separately.
- **O2. May an organisation's admin read *Koppelingen*?** Decided on 2026-12-20 by the product
  owner: yes, but only the connections the organisation has set up itself and nothing
  platform-wide. At most a neutral label (*Via de installatie*, point 10) shows where the
  organisation uses the installation's default (for example the Service App); never
  platform-wide detail, secrets or other organisations. Built as `integrations.view` at the
  organisation level (point 14): a decision pull request, because it changes the matrix.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| – | – | – | – | – | None added. |

**Reused:**
- `webhook_secret_overlap_minutes` (C), for the secret rotation of point 7;
- the `checks` rate limit (C), for the tests of point 11.

**Not a setting:**
- the connection itself, which is integration data (ADR 0008);
- the default of point 4, which is a setting of the environment and not a migration window.

**Fixed on purpose:**
- the webhook secret's 32 random bytes (a crypto parameter);
- the field shapes, which follow ADR 0032: an https host with at most a port; a client id of
  `[A-Za-z0-9_.:-]{1,200}`; secrets of at most 4,096 printable characters without spaces;
- the refusal of internal API hosts (a protection, never switched off from the portal).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted, O1 decided | #936 | merged |
| 1 | Organisation → *Overview* → *Koppelingen*: *Kanalen* moves from *Participants* and is renamed; its old address redirects (308); the order of testing at the top of the page, one macro `admin/_test_steps.html` shared with platform *Koppelingen*; the manual topic `organisation-integrations`. In the same PR as this ADR | #936 | merged |
| 2 | The Webex connection: record, form, Service App check with the organisation's tokens; `webex_cc` reads its OAuth fields from it (expand, point 3). The card's *what uses it* names the contact center; the groups follow with Meetings in step 3 | #944 | merged |
| 3 | Meetings per organisation: the video provider per organisation, the booking's connection column (migration), the group check per organisation. The card names the groups whose meetings use the connection and counts the upcoming meetings the other connection made (point 6; tasks have no such column, point 5). Until step 4 the group check tells a group on its organisation's own connection that its own webhook addresses are not checked yet | #950 | merged |
| 4 | Webhooks per organisation: `/webhooks/webex/{organisation}` through the gate, its secret and rotation, *Webhooks registreren* per organisation, the registration check and the delivery test per organisation with the gate's rules for a test (point 11), `webhooks-reset --organisation`. Also the address's pause (point 7, as for the contact center) and the group check of the organisation's own addresses (point 13). As built, *Webhooks registreren* never deletes a Webex webhook, but it renews a `webex_cc` subscription as *Opslaan* does (ADR 0124 point 8): WxCC keeps a subscription's secret, so the new one is made at the organisation's own address before the old one there is removed; nothing at another address is touched | #1010 | merged |
| O2 | `integrations.view` (organisation level) for the organisation admin and the evaluation admin, read only: the page shows each service's state and what uses it (`app/domain/integrations_summary.py`, `app/admin/integrations_summary_view.py`), the forms only with `integrations.manage` | #1097 | merged |
| 5 | Platform *Koppelingen*: the overview row per organisation; runbook. As built, the row has five columns (the Webex connection, the contact center, email, SMS, the alert bot) in the words of point 10. *Via de installatie (standaard)* is a lasting default: the installation's Service App (point 4 as decided on 2026-12-20) or its mail server; only the contact center's fallback, which ends after one minor (ADR 0032 point 11), reads *via de installatie (tijdelijk)*. It replaces the card *Berichtkanalen*, which showed email and SMS only. The organisation's cards of email, SMS and the contact center now say their state in the same words, from the same functions (point 10); the alert card keeps its token chip, as it is shared with the platform's own bot | #1075 | merged |
| 6 | Contract in minor N+1: the contact-center record stops carrying OAuth fields. The installation's Service App stays as the default (O1, 2026-12-20); nothing ends for Meetings. Waits for v0.7.0: the move of step 2 shipped in v0.7.0-rc.42, so the contract is minor 0.8 (ADR 0116); deliberately later, it does not block v0.7.0 (product owner, 2026-12-20) | | planned |

## Consequences

- **Easier:**
  - An organisation can run on its own Webex organisation and site (ADR 0045), and its
    meetings, tasks and webhooks stay inside it.
  - Setting up and testing happen on one page, in one order, with the same checks as the
    installation's.
- **Harder:**
  - Two connections can be in use at once, both for a booking (point 5) and in the default
    (point 4). The page states which one is used, so nobody has to guess.
- **Docs:**
  - *Threat model:* credential redirection by the API host (already in ADR 0032); a webhook
    for one organisation delivered at another's address (point 7, gate point 12); a
    registration button that could touch another organisation's registrations (point 8:
    create and update only, at its own address).
  - *Data flow:* the video platform per organisation.
  - *Runbook:* setting up an organisation's Service App, and `webhooks-reset --organisation`.
  - `docs/webhooks.md`: the new address.
  - The manual moves its topic from *Kanalen* to *Koppelingen* (`organisation-integrations`). The
    redirect keeps the old page address working, and the help links on the page follow the
    page's path. A bookmark of the old help topic (`/admin/help/channels`) answers `404`.
- **Migration:** one nullable column on `bookings` (step 3), expand only. Nothing is dropped
  before minor N+1.
- **Relation to ADR 0129 step 5** (a public base URL per organisation): the addresses here are
  built from `WEBHOOK_BASE_URL` and the organisation's slug (ADR 0124 point 12). A base per
  organisation would change only `WebhookTargets`.
