# 0158. The platform acts by itself on a possible data leak, for people and API clients alike

Status: accepted (2026-12-27), requested by the product owner in the conversation of 2026-12-27.
Partly built: steps 0 to 2; steps 3 to 6 planned. Extends ADR 0156 and replaces its point 4
(step 3); amends ADR 0044 §2 (warn only), ADR 0098 (sessions) and ADR 0023 (machine API).

## Context

ADR 0156 tells a person that something is wrong. Until that person acts, at night for example, a
stolen session or a leaked API secret goes on. The product owner decided on 2026-12-27:

- above the limit for contact details a new login is forced; the request is not refused for good;
- every limit is a setting;
- the platform takes counter actions by itself;
- the API is protected as well as a person in the portal, or better.

Two facts shape the answer. A login through single sign-on asks nothing when the provider still
knows the browser (ADR 0015), so "log in again" proves nothing by itself. And an automatic action
is a weapon too: whoever can set it off can shut out staff or stop a working bot.

## Decision

1. **Rule for every counter action.** It undoes itself or takes one login or one new token to
   undo; it hits only the person or client concerned; a stranger without a valid session, secret
   or token cannot set it off; it is an audit event and a signal, so a person hears of it.
2. **Too many contact details, step 1.** One real login allows `contact_reveals_login_limit`
   requests within `contact_reveals_login_hours`. At the next one the platform ends *every*
   session of that person, on every device, and sends the browser to the person's own provider.
   - *Real* is checked: the provider is asked with `prompt=login` and `max_age=0`, and its
     `auth_time` must lie after the question (60 seconds of clock difference allowed). A provider
     that answers through single sign-on, or sends no `auth_time`, is refused.
     What is checked is the time that the provider reports, not which factor it used.
   - The proof belongs to that one session and starts a new count for it, from the moment of the
     question: the same answer sent twice does not start two. An ordinary re-login of the live
     session keeps the proof.
   - Another session of the same person without a proof, stolen or on another device, stops at the
     limit too, but does not end the session with the proof. So it cannot throw the person out
     again and again. Each time contact details showed since the last signal, a new one goes out.
   - An ordinary login still opens the rest of the portal; only contact details wait.
3. **A leaked API credential, step 2.** A valid secret or token from a network that the client
   does not allow is refused already. Now the platform also revokes every token of that client and
   raises a signal that names the client, both at most once per `api_misuse_alert_minutes`. The
   client stays on, and the revocation does not repeat with every attempt: the caller elsewhere
   gets nothing anyway, and whoever holds the secret could otherwise keep a working bot offline.
   A caller that used up its limit of refused calls first still sets this off with a leaked token.
4. **The API is no weaker than the portal.** Today it returns no personal data at all; that stays
   the first protection. Where a person is asked for a login, a client has no such step, so its
   side is stricter. Planned: a client without allowed networks cannot be registered for
   `configuration:transfer`, and shows as a finding for every other scope (step 3); an export of
   the configuration through the API, and many change requests that match nothing, raise a signal
   (step 4). An API route that would return personal data needs its own ADR, with a limit, an
   audit event per record and a stop, not a warning only.
5. **An attack burst, step 5.** The sender behind `waf.burst` is refused for a limited time at the
   proxy. It comes later because many people can share one address (an office, a mobile network):
   it needs an allow-list and a maximum duration first.
6. **A refused read of another organisation's data gets no counter action.** The lock has already
   refused it, and the cause is nearly always a fault of ours, not of the person: ending their
   session would punish the wrong one.
7. **A second counter action for a repeat, step 6:** a person who passes the limit several times
   in one period is suspended until an administrator looks. It needs the product owner's choice of
   the number, because it stops someone's work.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `contact_reveals_login_limit` | C platform | 50 | 10–1000 | `settings.platform.manage` | Requests one real login allows. |
| `contact_reveals_login_hours` | C platform | 24 | 1–168 | `settings.platform.manage` | The period they count over. |
| `api_misuse_alert_minutes` | C platform | 60 | 5–1440 | `settings.platform.manage` | At most one revocation and one signal per client in this time. |
| `alert_events_read` | C platform | 200 | 50–2000 | `settings.platform.manage` | Newest events per kind the alerts are worked out from (a constant until now). |

Class C and not D: a person works for several organisations with one session, so one count applies.

**Fixed on purpose:** that a counter action exists at all (switching a protection off is never a
portal setting; the bounds keep it reachable) and the 60 seconds of clock difference, the same as
for the token checks.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1271 | merged |
| 1 | Above the limit for contact details: end the sessions, force a real login | #1271 | merged |
| 2 | API credential from a wrong network: revoke the tokens, raise the signal | #1271 | merged |
| 3 | API clients without allowed networks: refused for `configuration:transfer`, a finding elsewhere | | planned |
| 4 | Signals for a configuration export through the API and for change requests that match nothing | | planned |
| 5 | The sender of an attack burst refused for a limited time | | planned |
| 6 | Suspension after several times over the limit | | planned |

## Consequences

- A staff member with bad intentions is slowed down and seen, not stopped: they can log in.
- A provider that sends no `auth_time` after `max_age=0` breaks the standard, and its staff cannot
  open contact details above the limit. Test this once per provider. Checked against Keycloak
  26.8.1 on 2026-12-27: single sign-on was refused, a real login accepted. Not yet checked:
  PingFederate and the organisations' own providers.
- A provider that logs a person in again without asking anything, such as an integrated desktop
  login, reports a fresh `auth_time` and passes. Check this in the same test per provider; if it
  does, that provider needs a second factor for the portal.
- Unsaved work on the person's other devices is lost when the sessions end.
- A client without allowed networks gives nothing to detect: a leaked secret works from anywhere
  until step 3.
- Migration 0135 adds `admin_sessions.proven_at` (nullable, reversible). No new dependency.
