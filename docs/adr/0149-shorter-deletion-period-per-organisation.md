# 0149. An organisation may have personal data deleted sooner than 24 hours

Status: accepted (2026-12-21), requested by the product owner; built in the PR that adds it.
Amends ADR 0102 and ADR 0121, which kept the 24 hours fixed on purpose; everything else in both
stands.

## Context

Personal data leaves an appointment 24 hours after its end or its cancellation. That period was a
constant. ADR 0102 and ADR 0121 list it as *fixed on purpose*: a privacy protection that nobody
can switch off or stretch.

A client requirement asks for deletion within an hour of the call. The constant is an upper limit
that suits every organisation, but it also stops an organisation from promising its participants
something better. Making it an ordinary number would open the other direction as well, and that is
what the earlier decisions guard against.

What constrains the answer:

- Unfinished work needs the data: a cancellation email carries a name and an address, and the
  removal of a meeting needs the link to it.
- A participant may join until 30 minutes after the end, and a failed job is retried after 1, 5
  and 15 minutes.
- A changed setting should hold for appointments that were booked before the change. Their
  deletion job is already planned.

## Decision

1. **A setting that only shortens.** `personal_data_retention_hours` (class D) runs from 1 to 24
   and is 24 by default, so nothing changes until an organisation chooses. It cannot be longer
   than 24 hours and has no value that switches the deletion off.
2. **It counts from the same events as before:** the end of the slot, the cancellation, the
   refusal, or the moment an unconfirmed or unrescheduled appointment lapses. A request without
   an appointment follows the same period, from its handling or its watchdog deadline.
3. **A booking on hold is not touched by it.** An emergency closure keeps its own rule (30 days
   after the closure ends, at most `closure_max_retention_days`; ADR 0024, ADR 0102).
4. **One deletion, brought forward.** Every plan keeps the `purge_pii` job at the longest period.
   A round in the worker (`app/domain/deletion_round.py`, every five minutes) moves a job to now
   once the appointment is past the period of its organisation, read at that moment. So a changed
   setting holds for existing appointments, and when the round fails the data still goes at 24
   hours. Only a job that is still planned and was never tried moves: one that waits for a retry
   keeps its count of attempts, so a deletion that keeps failing is still reported.
5. **Unfinished work goes first, up to 24 hours.** The round and the nightly sweep leave an
   appointment alone while the worker still has another job to do for it. Only job types this
   installation can run count. From the longest period plus the grace of an hour, nothing holds
   the deletion up any more, as before.
6. **The alarm does not move.** The sweep still raises an alarm when data is there 48 hours after
   the event of point 2, whatever the period is. The retention overview does follow the setting:
   an appointment is past its period an hour after the organisation's own moment.
7. **The participant reads the real period.** The booking form, the widget and the end of the
   call page name the organisation's number of hours. The installation's home page belongs to no organisation and says "at most 24
   hours".

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `personal_data_retention_hours` | D organisation | 24 | 1–24 | `settings.organisation.manage` | Only shortens; no off value |

**Fixed on purpose:**

- The bounds. 24 hours is the protection of ADR 0102 and stays the longest period. One hour is
  the shortest because it lies past the half hour in which a meeting may still be joined and past
  every retry of a job.
- The cadence of the round (five minutes): it only decides how soon after the period the
  deletion starts, and the longest period does not depend on it.
- The grace of an hour and the alarm at 48 hours, unchanged from ADR 0102.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #PRNUMBER | merged |
| 1 | The setting, the round, the sweep and the overview on the organisation's period, the texts | #PRNUMBER | merged |

## Consequences

- With a short period the deletion can overtake a call. The period counts from the *planned* end:
  a call that runs more than an hour over, or an item in the own queue that is handled later than
  that, loses the name, the contact details and the chat while staff may still need them. The
  links to the meeting and the contact-center task go too, so the end of such a call is no
  longer recorded. This was already so after 24 hours; with an hour it can happen during a
  call. The manual says so where the setting is explained.
- With an hour, staff can no longer look up who called the same afternoon. An organisation that
  works from the agenda afterwards should keep a longer period.
- The deletion also ends the participant's own link (ADR 0011), so after a cancellation or a call
  the page behind it is gone sooner as well.
- "Within an hour" is the setting's period plus the round: with 1 the deletion starts at most
  about five minutes after the hour, later when unfinished work goes first. A contract that names
  a period should allow for that.
- The setting does not reach what others keep: the contact center's own record of a chat, the
  video platform, sent emails and back-ups (ADR 0102) follow their own periods.
- No migration and no new permission. `closure_retention.py` is now `retention_limits.py`,
  because it holds both of the organisation's limits.
