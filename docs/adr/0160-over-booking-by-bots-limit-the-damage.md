# 0160. Over-booking by bots: notice it and limit the damage

Status: accepted (2026-12-27), requested by the product owner in the conversation of 2026-12-27.
Partly built: steps 0 to 2; steps 3 to 6 planned. Extends ADR 0056 (confirmation by email), ADR
0061 and 0082 (alerts) and ADR 0066 (bookings per email address).

## Context

A group of bots can book a service full. Participants then find no free time, and staff wait for
people who do not exist. What runs today looks at the sender: 10 bookings per IP address per
hour, a hidden field, at most `max_bookings_per_email` per address, and a booking that nobody
confirms by email lapses after `booking_confirm_window_hours`.

Each of these fails against an attacker who takes some trouble:

- Many IP addresses can be rented, so a limit per address counts to ten for each of them.
- Email addresses can be made without end on a domain of one's own, and a script can open the
  mail and confirm. A confirmation proves that a mailbox exists, not that a person does.
- A captcha is solved by software, and an AI can use the browser of a real person. It would keep
  out participants with a disability before it keeps out the bot (WCAG 2.2, 3.3.8).
- The participants are unknown before they book, so a personal link or a customer number cannot
  be asked for.

So we cannot tell a careful bot from a person, and full prevention is not possible. What an
attacker cannot hide is the number of bookings, and what we decide ourselves is how much they
can take.

## Decision

1. **We limit the damage and do not promise prevention.** A measure must still work when the bot
   has a new IP address, a new email address and a real browser for every booking.
2. **Alert on a wave of bookings, step 1.** The worker compares the new bookings of each service
   in the last 24 hours with a usual day.
   - *Usual* is the median of the 28 days before, counted from the first day with a booking but
     always over at least a week. An attack of some days hardly moves it.
   - It is a wave above `booking_wave_factor` times the usual number, and never at or under
     `booking_wave_minimum`. The alert ends by itself halfway between usual and
     that limit, and when the service is archived.
   - Counted is each appointment made that held a place, whatever became of it. A move and a
     refused booking do not count.
   - It is a warning for whoever may change the bookings of the service, with a link to its
     agenda. When no alert target of the organisation takes it, it goes to the platform's.
   - It only warns: a campaign or a letter to many participants raises it too.
3. **Clean up in one go, step 2.** One screen lists the bookings of a wave with what they share
   (made in the same minutes, never confirmed, the same mail domain) and cancels the chosen ones
   together, with the usual message to each participant. A person chooses; nothing is cancelled
   automatically, because a real participant can be among them.
4. **Never everything online at once, step 3.** A service sets which part of each day can be
   booked online (for example 60%); the rest opens a day or two before, or stays for people who
   call. A bot can then never take the whole day in advance.
5. **Booking by phone, step 4.** A staff member books for a participant who calls. Without this
   the places that are kept back in step 3 cannot be used, and a participant without email has
   no way in. Today staff can only move, confirm or cancel.
6. **Guarded mode, step 5.** During a wave a service can ask for a code by SMS before a booking
   holds a place, with a limit per phone number, a maximum of messages per hour and a list of
   allowed countries. A number costs an attacker money, an email address does not. It is not the
   normal way of booking: it costs money per booking, and it stops people without a mobile
   phone, for whom step 4 is the way in.
   The maximum per hour is there because bots also use such forms to earn money on messages to
   expensive numbers.
7. **Variants of one address count as one, step 6.** `name+1@` and `name+2@` are the same
   mailbox at most providers. This amends ADR 0066, which left them apart. It is a small brake
   and stops nobody with a domain of their own.
8. **What we do not build:** a captcha or Cloudflare Turnstile, a computing task in the browser,
   recognition of devices, and a score per visitor. The first three do not stop an AI in a real
   browser, and the last two need more data about participants than we want to keep. Our documents
   named Turnstile as an option behind a switch. That switch was never built, and the text is
   corrected with step 1.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `booking_wave_minimum` | D organisation | 20 | 5–200 | `settings.organisation.manage` | New bookings per service in 24 hours that never raise the alert. |
| `booking_wave_factor` | D organisation | 3 | 2–10 | `settings.organisation.manage` | Times the usual number of a day. |

Class D: an organisation knows how busy its services are. The bounds keep the alert reachable; it
has no off switch. Steps 3, 5 and 6 bring their own settings.

**Fixed on purpose:** the 24 hours, the 28 days and the week that always counts (they say what *usual* means, and whole weeks
count each weekday as often), ending halfway, and counting every five minutes (a
cadence of the worker, like its other rounds).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1278 | merged |
| 1 | Alert on a wave of bookings per service; the text about Turnstile corrected | #1278 | merged |
| 2 | A screen to review the bookings of a wave and cancel them together | #1292 | merged |
| 3 | A part of each day online, the rest later or for people who call | | planned |
| 4 | A staff member books for a participant who calls | | planned |
| 5 | Guarded mode: a code by SMS during a wave | | planned |
| 6 | Variants of one email address count as one | | planned |

Step 4 must be live before a service keeps places back for callers in step 3.

## Consequences

- An attack that stays under the limit is not noticed: a service with 10 bookings a day gets no
  alert for 20 false ones spread over a day. A lower factor finds more and warns more often for
  nothing.
- A service that has many bookings a day but few places left can be full before the limit is
  reached. Only step 3 helps there.
- An attack that goes on for more than two weeks becomes usual, and the alert ends. For a new
  service, or one that had no bookings for weeks, that happens after about four days. A busy new
  service gives a false alert for as long.
- A service that gets its bookings on one day a week has a usual number of 0, so every such day
  above the minimum gives an alert. Raise the minimum there.
- The portal does not show when a booking was made. Until step 2 a planner has to judge a wave by
  names, days that are full at once and bookings that nobody confirmed.
- The defaults are an estimate. Compare them with real numbers of new bookings per day per
  service, and simulate an attack on a test installation, before relying on them.
- The count reads the bookings of the last 29 days without an index of its own. Measured on
  400,000 bookings: under half a second, every five minutes. A much larger installation needs an
  index on the moment of booking, which is a migration.
- Only numbers and the service's short name are in the event, never who booked. No migration and
  no new dependency.
