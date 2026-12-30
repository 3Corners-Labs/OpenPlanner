# 0162. Weakening a protection is never silent, and who approves a heavy change

Status: accepted (2026-12-28), requested by the product owner in the conversation of 2026-12-28.
Built: steps 0 to 4. Extends ADR 0082 (alert targets), ADR 0085 (log
destinations) and ADR 0156 (signals). Supersedes decision B5 of ADR 0039 and point 9 of ADR 0100 (no
second approver, no step-up per action): step 3 builds the step-up, step 4 the approval, for an
installation that chooses it.

## Context

An installation has administrators with far-reaching rights. The product owner asked how a
dissatisfied administrator, or somebody with a stolen session, is noticed, who gets the alarm and
who approves. Two answers were given in the conversation:

- The alarm goes to the person who did the installation, and to at least a second person.
- The approver can turn out to be the same person, when an installation chooses that.

Three facts limit what software can do here:

- Whoever wants to act unseen first takes the witnesses away. Every such change was in the
  audit log, but a log that nobody reads at that moment warns nobody.
- The person who installed may be a contractor who leaves, or the one the alarm is about.
- Software sees two accounts, not two people. One person can hold both.

## Decision

1. **Taking a witness away is allowed and never silent, step 1.** Staff change and platforms move,
   so nothing is refused. The signal `protection.weakened` is raised when somebody
   - switches off or deletes a running log destination, or changes it so that its platform gets
     fewer lines or another platform gets them;
   - removes an alert target or limits it to outages, also by deleting its organisation;
   - replaces or removes the bot that posts the alerts in Webex spaces;
   - changes or removes the mail server that alerts travel by, the platform's or an
     organisation's own.

   One rule decides it (`app/domain/protection_watch.py`), for the portal's screens and for a
   configuration document (ADR 0099) from the portal, the machine API and the host. The signal
   goes to the targets of the organisation or the platform it is about, also one that takes
   outages only: this message is about the alerts themselves. An organisation's signal reaches
   the platform's targets when none of its own works, as every alert does (ADR 0082).
2. **Who loses the alerts hears it last and at once, step 1.** Whoever may stop getting the
   alerts gets a message straight from the change, whatever level they take: the removed target,
   the spaces of a replaced bot, the addresses behind a changed mail server. The route is taken
   before the change and used after it (`app/domain/alert_farewell.py`), so the message goes
   through the old bot or the old mail server, and a refused change tells nobody.
   Its words are the shipped ones: a changed text in the portal does not change them, otherwise an
   administrator could first reword the message into nothing. A message that
   fails never holds back the change; the failure is on record. Two
   cases have no last message: a change made on the host, where no channel is available, and
   an organisation that is deleted, whose alerts end with it. The signal is raised in both.
3. **Each change is a signal of its own, step 1.** It names which protection, how and when, so a
   harmless change never holds back the message about the next one for `alert_repeat_hours`. Many
   changes in one organisation do not push another's signal out of what the notifier reads: for
   this signal it reads far more events than for the others.
4. **Two confirmed recipients, step 2.** The first superuser to log in is proposed as the first
   recipient of the platform's alerts; a second is asked for. A recipient counts once they followed
   the link in a test message, and is asked again after a period. An installation with fewer than
   two confirmed recipients shows a finding on *System status*, and the go-live checklist asks for
   both. Nothing is blocked: an installation must stay operable when a person leaves.
   How it is built (`app/domain/alert_recipients.py`):
   - Every test alert holds the link, also to an organisation's recipient or a Webex space. The
     finding counts the platform's recipients only.
   - Opening the link shows a page with one button. Only the button confirms, because mail
     scanners open links in advance. The portal never shows the link.
   - A link works once, until a newer test replaces it, and for a tenth of the period. Only the
     hash of its token is stored. Its message keeps the shipped words, as the last message does.
   - The worker asks a confirmed recipient again in the last tenth of the period, and once more
     when it is over; a question that cannot be sent is tried again a day later. It never sends the
     first question by itself.
   - A confirmation came by one route. When the portal or a configuration document changes that
     bot or mail server, the confirmation ends and a new test alert is needed.
   - One address written with other capitals counts once. The proposal is the first superuser who
     still has that role and has a verified address.
5. **A real login before a heavy change, step 3.** For the rights of a superuser, identity
   providers, log destinations, alert targets and the export of the configuration, the provider is
   asked to log the person in anew (`prompt=login`, `max_age=0`, as ADR 0158 does), because a live
   single sign-on session otherwise answers by itself.
   How it is built (`Proof` in `app/admin/authz.py`):
   - The provider's `auth_time` must lie after the question, with the 60 seconds for clocks that
     differ that every token check has. The login then counts for these changes
     for `admin_reauth_minutes`, in that session only. An ordinary login in between extends nothing, and
     changing that limit asks a real login itself.
   - Every way to the same result asks it too: reading in a configuration document, deleting an
     organisation (its alert targets and providers go with it), the login mapping that says who is a
     superuser, the bot of the alerts, and giving an API client access (switching the API on
     included), because a client can export the configuration. Switching access off never waits.
   - For staff, a *superuser* is asked at every change of a person's account or rights. An
     organisation's administrator is not: they can never touch a superuser.
   - The page asks before the form is filled in. A change that comes too early is not made, and the
     page says so after the login.
   - Who may not make the change is refused as before, and not sent to log in.
6. **Two modes of approval, step 4.** An installation chooses one, and the log always says which:
   - *Two people:* the change waits for another superuser. The same account is refused, and so is
     another account with the same email address. That two accounts are two people is a promise of
     the organisation; its identity provider and the contract carry it.
   - *One administrator:* the change waits for a period, every recipient is told and can stop it.
     It is recorded as approved without a second person, and is never called four eyes.

   Going from *two people* to *one administrator* needs the approval of the second person.
   An emergency closure never waits: there a delay does more harm than a mistake.
   How it is built (`app/domain/held_changes.py`, `app/admin/approval_gate.py`):
   - The change is kept as it was sent, sealed, in `held_changes`. Nothing happens by itself: after
     the approval the person who proposed it carries it out. The portal then takes the same route
     again, so rights, proven login and every check count at that moment. A refused change stays.
   - The approver sees what is saved, not what was posted, with the values of now. When that is no
     longer the same at the end, such as another address of the person, the change is refused.
     Of a person it says whether they confirmed their address: an account can be taken over before it
     is proposed as superuser, and then nobody confirmed the address that is shown. So an address
     that is changed also asks the person a new password; until now a confirmation was enough.
     The provider confirms the address when the person goes on from the link, and then asks the
     password.
   - It covers the changes of point 5 and the platform's mail server, by which the messages travel
     (also the first one, which can follow one that was removed), except what closes access off, an extra recipient, a test and
     a plan. Those never wait. A test holds every route of point 5 to waiting or to a stated reason.
   - A document waits for what it does. The approver sees the values of its heavy changes. When it would do something else at the end, it is refused.
     Once an installation chose, a document through the machine API that does something heavy is
     refused with `approval_required`: a program cannot wait.
     On the host nothing waits.
   - The waiting time runs from the first message that reached a recipient of the platform. Every
     recipient gets the link, whatever level they take and in the shipped words, also for *two
     people*. Opening the link stops nothing; its button does, also after the approval.
     One person can propose 20 changes a day, so nobody buries a message under others. That number is
     fixed: it holds back exactly who could raise it.
   - An installation starts with nothing chosen: no change waits, and *System status* says so. The
     portal cannot go back to that. *Two people* can be chosen when a second active superuser with
     another address exists, *one administrator* when one recipient of the platform confirmed.
   - Making it weaker (from two people to one administrator, or a shorter wait) waits itself, and
     raises `protection.weakened`. So does a change of it on the host. `SettingsService` refuses it
     without an approval, whatever a route did.
   - A change that is being made has a state of its own. When the process stops at that moment, the
     change says *interrupted*: whether it was made is for a person to look up.
   - After a change to *two people*, what still waited under one administrator is over.

## Settings

None in step 1. The signal cannot be switched off, as with every signal of ADR 0156. Step 2:

| Key | Class | Default | Bounds | Permission | Meaning |
|---|---|---|---|---|---|
| `alert_recipient_confirm_days` | C platform | 180 | 30–365 | `settings.platform.manage` | How many days a recipient's confirmation counts before it is asked again. |

Step 3:

| Key | Class | Default | Bounds | Permission | Meaning |
|---|---|---|---|---|---|
| `ADMIN_PROVEN_LOGIN_REQUIRED` | B deployment | `true` | bool | environment | Ask a real login before a heavy change. Class B because it switches a protection off, and because it is the way out for a provider that sends no `auth_time`: its administrators could not make these changes at all. |

How long the login counts is the setting there was, `admin_reauth_minutes` (class C, 60, 5–60).

Step 4:

| Key | Class | Default | Bounds | Permission | Meaning |
|---|---|---|---|---|---|
| `heavy_change_approval` | C platform | `none` | `none`, `two_people`, `one_administrator` | `settings.platform.manage` | Who approves a heavy change. The portal can choose, and never go back to `none`: switching a protection off is for the host. |
| `heavy_change_wait_hours` | C platform | 24 | 4–168 | `settings.platform.manage` | How long a change of one administrator waits. |
| `heavy_change_open_days` | C platform | 7 | 1–30 | `settings.platform.manage` | How long a change stays open for its approval, and after that to be carried out. A closed row is deleted after the same time. |

A configuration document does not carry these three: it would be a way around the approval.

**Fixed on purpose:** which changes are heavy; which changes raise the signal, that who loses the alerts is told, and how many of these events are read at least. Leaving one
out would switch a protection off, and that is never a portal setting (ADR 0042). Also fixed: that
two confirmed recipients are needed, and that a question is open for a tenth of the period, which
follows the setting.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted | #1299 | merged |
| 1 | The signal `protection.weakened` for log destinations, alert targets, the alerts' bot and mail server; a last message to who loses the alerts | #1299 | merged |
| 2 | Two confirmed recipients, asked again after a period, and the finding on *System status* | #1308 | merged |
| 3 | A real login before a heavy change | #1311 | merged |
| 4 | Two modes of approval: two people, or one administrator with a waiting period | #1314 | merged |

## Consequences

- An administrator with bad intentions is seen, not stopped. The message is only worth something
  when it reaches a person who is not that administrator, which is why step 2 follows.
- A confirmation proves that somebody opened a message at that address and pressed the button. It
  does not prove that two addresses are two people: one administrator can confirm two mailboxes.
  The card says so. Who the two are belongs in the go-live record.
- Every recipient there was before step 2 starts unconfirmed, so an existing installation shows the
  finding after the update until two of them confirm.
- An installation without any alert target sends nothing; the portal and the log still show it.
- When mail itself does not work, only a Webex space, the log and the log destinations tell it.
  Step 2 brings the check that a recipient can still be reached: who does not answer the question
  shows as lapsed.
- Somebody with access to the host is outside the reach of this decision.
- A form that changes several fields of the platform's mail server raises a signal per field and
  sends one last message. An admin waits at most 15 seconds for a mail server that is dead.
- An ordinary change of a running destination, such as a new token, raises the signal too. That is
  one message for a rare change, and the price of having no gap.
- The waiting period helps against a stolen account, because its owner can stop the change. It does
  not help against the only administrator; there only a log outside their reach does.
- Step 3 stops a stolen session and an unlocked laptop, not an administrator with bad intentions:
  they simply log in. It also does not stop somebody who takes over the session within
  `admin_reauth_minutes` after that login.
- A provider that sends a new `auth_time` without asking anything defeats it. The go-live check in
  the runbook looks at this once per provider.
- Not asked: an ordinary setting, a custom role (it can never hold a superuser's rights) and, for
  the login of step 3, the mail server of the alerts, where the signal and the last message of step 1
  apply.
- Step 4 protects nothing until an installation chooses. It is not on by default, because an
  installation with one superuser and no confirmed recipient could then change nothing.
- With two people one of them can be away. The way out is the host: `settings set
  heavy_change_approval` there works at once and tells the recipients (runbook).
- One person with two logins and two addresses approves their own change. Nobody sees that but the
  organisation.
- Rights as superuser that are given at an external identity provider never pass this portal, so
  they do not wait. The log shows the login.
- Some mistakes show only at the end, when the change is carried out: it stays, and is stopped and
  proposed again.
- An export or a new secret comes at the moment of carrying out, so the approver never sees it.
- The previous release does not know the table: after a rollback a heavy change goes ahead at once.
  So an installation chooses once the update has proven itself (runbook).
- With one administrator and no message that arrives, repairing the mail server waits too. A recipient
  on another channel does not wait, and the host repairs it at once (runbook).
- Step 4 adds the table `held_changes` (migration 0138). No new dependency.
- Step 2 adds three nullable columns to `alert_targets` (migration 0137). They are state: a
  configuration document does not carry them, so an address it adds must confirm. No new dependency.
