# 0164. Trial calls on an account of their own, one participant per meeting

Status: accepted (2026-12-29), requested by the product owner in the conversation of 2026-12-29.
Partly built: step 0 and step 1 in the pull request that adds this ADR; steps 2 to 6 planned.
Amends ADR 0071 (the trial call on Webex) and uses the instruction video of ADR 0136 step 2.
Answers ADR 0075 finding 5 (the site that keeps the lobby on a trial call). Settings per ADR 0042.

## Context

A trial call (ADR 0071) is entered without anyone from the team, so its site must let
participants in before the host. An appointment must not: there the lobby holds the participant
until a staff member admits them. Webex has the rule in two places, the site and the meeting, and a
site that keeps the lobby ignores what the meeting asks (ADR 0075 finding 5). An installation
that wants the lobby on its appointments therefore had no working trial call.

The product owner has a second account, on another meeting site where entry before the host is
allowed, and set the two conditions: the regular flow keeps its lobby, and participants from
outside must never end up in one meeting together.

What the platform offers, read in its documentation on 2026-12-29:

- **One host account.** Every trial call already is a meeting of its own with its own link, made
  for one booking. Two participants meet only when a link is passed on. Webex documents that a
  host licence covers one running meeting at a time (help articles WBX72012 and WBX54546); reports
  of what happens to a second one differ. That limits how many trial calls run at once, not who
  can enter them.
- **Automatic lock.** A meeting may lock itself 0, 5, 10, 15 or 20 minutes after it starts (help
  article ne8ce2f; `enableAutomaticLock`, `automaticLockMinutes`). Who comes after that waits in
  the lobby, or is refused, as the site has it. Without a host nobody is admitted from the lobby.
- **Breakout rooms.** The API prepares them only before the meeting starts, for invited people, and
  a host or cohost must open them. All participants share the main meeting first.
- **Guest-to-Guest.** A Service App with the scope `guest-meeting:rw` on a site of its own makes
  meetings without a user as host, licensed per simultaneous meeting. The platform's terms do not
  allow meetings of guests only on an ordinary host account without a licensed sponsor, so this is
  the form meant for what a trial call is.
- **A video inside the meeting** needs a program that joins each meeting as a participant and
  shares the video. **A video in the lobby** is a function of the platform itself (help article
  7r8vcg): the host uploads it in the account's own settings.

## Decision

1. **An organisation may name a trial account.** Two settings: the host account that holds the
   trial calls, and the meeting site they are held on. The site may stay empty: then it is the
   account's preferred site. A site without an account does nothing. Without the account ADR 0071
   stands unchanged. Appointments never use the trial account, and their meetings keep the lobby.
2. **No way back to the group's host.** A trial call the trial account cannot hold is refused and
   the participant reads "not possible now". Falling back would put them in front of the lobby
   the account was meant to avoid, on the wrong site.
3. **One participant per meeting, in three layers.** (a) One meeting per booking, never a shared
   room. (b) On the trial account the meeting locks at its start, which is the moment the
   participant enters; who follows a passed-on link later does not get in. (c) Step 2: when the
   platform nevertheless reports a second participant, the meeting is ended.
4. **No lock, no trial call.** The platform's answer to the request says what it stored. When it
   names another lock or another site than was asked, the meeting is deleted at once and the
   trial call is refused with the code `trial_not_isolated` and the stored values on the booking's
   timeline. An answer that leaves a value out is not a refusal: the group check then warns
   `webex.trial_isolation_unknown`, and a person tries it.
5. **Who drops out opens a new one.** The lock also keeps the participant's own second attempt
   out. So the page of an open trial call on the trial account offers *Open a new trial call*. It
   replaces the open meeting, deletes it, and counts towards the limit per appointment.
6. **The booking remembers the account.** The meeting is deleted under the account that made it,
   also when the setting has changed since. It is an account of the organisation, not personal
   data of the participant, and it is never shown to them. A change of the setting is audited with
   its value, as every class D setting is.
7. **The group check probes the trial account**: its host, site and lock, with a warning
   (`webex.trial_not_isolated`) naming the values the site kept instead. The trial account's
   webhooks are registered and checked with the groups' hosts, because `trial_entered` tells the
   staff whether the participant got in (ADR 0076).
8. **The instruction video on the trial page.** The organisation's video of ADR 0136 step 2, with
   captions and text, is shown on the trial page before the meeting is opened. It is our own page,
   so it works in every browser, before any permission question, and nothing is loaded elsewhere.
9. **Rejected.** Breakout rooms: participants would first share one meeting, and someone would
   have to open the rooms, which is the opposite of point 3. A video streamed into the meeting: a
   program per trial call, with the load and the failures of one, for what point 8 gives. A video
   in the lobby of the appointment needs nothing from us: the host uploads it at the platform,
   and the runbook says how.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `trial_call_host_email` | D organisation | empty | an email address, up to 254 characters | `settings.organisation.manage` | Empty: each group's own host (ADR 0071) |
| `trial_call_site` | D organisation | empty | a host name under `webex.com`, lower case, without `https://` | `settings.organisation.manage` | Empty: the account's preferred site |

**Fixed on purpose:** the lock at 0 minutes on the trial account. It is the protection of point 3,
and a protection is not switched off from the portal. `webex.com` as the ending of a site: the
platform's meeting sites have no other.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR | #PRNUM | merged |
| 1 | Points 1, 2, 3a, 3b and 4 to 8: the two settings, the account on the booking (migration 0137), site and lock on the meeting, the refusal, the new trial call, the group check and the webhooks of the trial account, the video on the trial page | #PRNUM | merged |
| 2 | Point 3c: end the trial meeting when a second participant is reported | | planned |
| 3 | The lock on every trial call, also on the group's own host, once a person has seen it work on a real site | | planned |
| 4 | A Guest-to-Guest Service App of its own as the trial account, for production | | planned |
| 5 | The instruction video in the waiting room of the call page | | planned |
| 6 | A check by a person on a real site: enter without a host, a second visitor on the same link stays out, a new trial call after dropping out | | planned |

## Consequences

- The Service App that makes the trial calls is the organisation's own or the installation's
  (ADR 0131). It must be authorised for the Webex organisation of the trial site and have the
  trial account in its reach. An account in another Webex organisation needs step 4, or a Service
  App authorised there.
- Not proven by the tests: that a real site keeps the lock at 0 minutes without a host, and what
  the platform does with `siteUrl` for this account. *Check integration* shows what the site
  answers; step 6 is the proof.
- One host account may hold one running meeting at a time. Several participants who test at the
  same moment can get in each other's way until step 4.
- The lock starts when the meeting does. Two people who open a passed-on link in the same second
  may both get in; step 2 closes that.
- A new trial call deletes the one it replaces at once. When that fails, the old meeting stays
  until its planned end; only the same participant has its link.
- Migration 0137 adds one nullable column and is reversible. After going back to an older
  version, a trial meeting still open on the trial account is not deleted by us and ends at its
  planned time.
- The trial page may load a video of our own address (`media-src 'self'`) when it shows one, and
  only then.
- Docs: runbook, manual, threat model, data flow and webhooks. No dependency.
