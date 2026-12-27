# 0156. Protection against data leaks in layers: prevent, limit, detect, respond

Status: accepted (2026-12-27), requested by the product owner in the conversation of 2026-12-26.
Partly built: steps 0 to 2; step 3 superseded by ADR 0158; steps 4 to 7 planned. Extends ADR 0044
(contact details on request), ADR 0061 (alerts) and ADR 0082 (alerts outside the portal).

## Context

The product owner asked whether we can detect a data leak, and then for a strategy in several
layers that also prevents one. Checked against the code on 2026-12-26:

| Layer | What runs | What is missing |
|---|---|---|
| Prevent | One authorisation matrix, a second lock on every row (ADR 0138), contact details only on request, masked logs, a second factor for the bundled provider (ADR 0100) | A session that is hours old opens contact details without a new login; the participant fields and the backups are plain text for whoever copies the file |
| Limit | Personal data is deleted within 24 hours after the appointment (ADR 0102, 0149); no list or export carries contact details | No limit per day on viewing contact details |
| Detect | Events for many contact details by one person, a refused read of another organisation's data and an attack burst | None of the three reached a person: only lasting conditions are alerts, and these are events. A backup or restore leaves no audit event |
| Respond | *End all sessions* per staff member; maintenance mode | No procedure for a data breach, while the GDPR (article 33) normally gives the controller 72 hours |
| Outside the application | Guidance on volume encryption and outbound traffic | The application cannot see a copy made on the host, or a leak at a supplier |

No single layer is enough. The matrix does not stop someone who may see the data; an alert does
not bring data back; encryption does not help against someone who holds the key.

## Decision

1. **Every layer has a measure of its own, and each step names the attacker it stops.** A step
   that only repeats another layer for the same attacker is not built.
2. **Detect, step 1: a signal is an alert.** A *signal* is something that happened and has no
   end to report. `SIGNAL_RULES` in `app/domain/alerts.py` names three: many contact details by
   one person (`booking.contact_reveals_alert`), a refused read or write of another
   organisation's data (`tenancy.boundary`) and an attack burst (`waf.burst`).
   - A signal opens a *warning* and closes by itself, `signal_open_hours` after it last happened.
   - It is sent to the alert targets at once, and again only when it happened again, at most
     every `alert_repeat_hours`. A flood is one message per interval, with a count.
   - The same signal in one group is one alert, whoever caused it. The key of an alert is stored
     per delivery, so it names no staff member; the log does.
   - An organisation's signal goes to the platform's targets as well when no target of that
     organisation takes it, or when each one has used up its retries. A broken address must not
     swallow the warning. The message holds codes and slugs only, as ADR 0082 point 10 says.
   - A target added after a signal closed does not get it.
3. **Prevent, step 2: a recent login before contact details show**, as for changes (ADR 0015).
   Stops: a stolen or forgotten session. It does not stop the staff member.
4. **Limit, step 3: a second threshold, per day.** Above it, each further request asks for a
   new login and raises the signal; nothing is refused. This keeps the product owner's choice of
   2026-11-08 (ADR 0044 §2): a planner who calls many participants on a bad day is not stopped.
   Stops: a slow walk below the hourly threshold.
5. **Detect, step 4: a backup and a restore are audited.** Stops nothing; it makes a copy made
   through our own command visible. A file copied on the host stays invisible to us.
6. **Prevent, step 5: participant fields sealed in the database.** The fields of
   `privacy.DATA_FIELDS` are encrypted with a key that is not in the database. Stops: a stolen
   database file, backup or snapshot. It does not stop an administrator of the host, who can read
   the key as well, unless a key service holds it (ADR 0133). It needs an ADR of its own, because
   it touches the search on email address, the migration and the key rotation.
7. **Respond, step 6: a procedure for a data breach** in the runbook: who decides, how to end
   sessions, which logs to keep, who tells the controller and by when; practised once a year.
8. **Outside the application, step 7: what we ask of the host and the suppliers**, as controls in
   `docs/assurance/hosting.md`: monitoring of access to the data volume, a limit on outbound
   traffic, and the term within which a supplier reports a leak.
9. **No behaviour profiles.** Learning what is normal for a person is monitoring of staff, needs
   far more data than we keep, and gives false alarms on small teams.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `signal_open_hours` | C platform | 24 | 1–168 | `settings.platform.manage` | How long a signal stays an open alert after it last happened. It cannot be switched off. |

Used unchanged: `contact_reveals_alert_per_hour`, `waf_burst_findings`, `waf_burst_minutes`,
`alert_repeat_hours`. Steps 2 and 3 add their own settings in the PR that builds them.

**Fixed on purpose:** which events are signals and their level. Leaving one out would switch a
protection off, and that is never a portal setting (ADR 0042).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1261 | merged |
| 1 | Signals: three security events as alerts in the portal and at the alert targets | #1261 | merged |
| 2 | A recent login before contact details show. Stops a stolen session cookie; an unlocked computer only when the identity provider asks again, because a live single sign-on session answers by itself (ADR 0015) | #1263 | merged |
| 3 | A second threshold per day, with a new login above it | | superseded by ADR 0158 step 1 |
| 4 | Audit events for a backup and a restore | | planned |
| 5 | Participant fields sealed in the database (own ADR first) | | planned |
| 6 | The procedure for a data breach in the runbook, practised | | planned |
| 7 | Controls for the host and the suppliers in the assurance checklist | | planned |

## Consequences

- An installation without any alert target still sends nothing. The portal shows the signal; a
  target is what reaches a person outside it.
- An installation open to the internet sees scanners, so `waf.burst` will be the most frequent
  signal: at most one message per `alert_repeat_hours`. If it drowns the other two, raise
  `waf_burst_findings`.
- A second staff member in the same group who crosses the threshold within `alert_repeat_hours`
  is counted   is counted in the next message, not sent at once.
- A signal pops up in the portal once per UTC day, not per event; the *Alerts* widget shows the
  latest time.
- After an update, signals of the past day are sent once.
- `planner.changes_alert`, `webhook.refusal_alert` and `wallboard.refusal_alert` stay log events:
  they warn about changes and connections, not about data that leaves.
- Agenda and queue pages show first names, and the staff member who claims an appointment sees
  its details; neither is counted. That is the work itself, and counting it would raise the
  alarm every day.
- The portal reads the newest 200 events per action. One person who keeps crossing the threshold
  for hours can push an older signal of another group out of the portal before it closes; its
  message has gone out by then, unless it was waiting for the repeat interval or a retry.
- No migration and no new dependency.
