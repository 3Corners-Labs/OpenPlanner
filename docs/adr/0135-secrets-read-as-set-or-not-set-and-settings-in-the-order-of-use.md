# 0135. Secrets read as set or not set, and settings in the order of use

Status: accepted (2026-12-19), worked out at the product owner's request after the inventory of
ADR 0042: an empty field next to the word "set" is confusing, and the order of the configuration
screens is not intuitive. The product owner decided the open points on 2026-12-19 (points 1 to 3 below).
Built: steps 0 and 1 in the pull request that adds this ADR (ADR 0119), steps 2, 3 and 4 each in
their own; see *Build status*.

This ADR refines how ADR 0042 and ADR 0008 show what they decided; it changes no rule of
either:
- a secret stays write-only and is never shown (ADR 0008, ADR 0042 §1);
- every change needs a fresh login and is audited (ADR 0042 §5);
- classes, bounds and the env lock stay as ADR 0042 decided them.

## Context

A write-only secret was drawn as an empty password input with a hint underneath ("set. Leave
empty to keep the current value; it is never shown."). Someone who opens the page sees an empty
box and has to read the hint to learn that a secret exists. Two places drew it, each in its own
words: the settings row (`_setting_form.html`) and the card forms of *Koppelingen*
(`secret_field`), and two more screens (identity provider, log destination) repeat the pattern
with another text.

Around the secret the screens show the design instead of the task:

- every setting row carries the variable's name, its source, its bounds and its buttons, next
  to what the person came to do: read a value and change it;
- the platform *Settings* page lists its fifteen topics in the order of the registry
  (operations, retention, storage, rate limits, …), not in the order an installation is taken
  into use (log in, send mail, connect video, the rest);
- nothing says which of the settings a feature needs are still missing.

## Decision

### 1. A secret has a state in words, and the input only where it is needed

One macro, `secret_control` in `admin/_fields.html` (with `secret_state` for the state alone, which a
locked row also shows), draws every write-only input. A card form declares it as a field of
`kind="secret"` with `secret_set`:

- **Set:** a chip *Ingesteld* / *Set* and the words *Wordt nooit getoond* / *Never shown*. The
  input waits behind a native `<details>` named *Vervangen* / *Replace*. It needs no script
  (ADR 0118: every task works without JavaScript) and opens by keyboard like any disclosure.
  A refused save opens it again, with the error beside the input.
- **Not set:** a chip *Niet ingesteld* / *Not set* and the input open.
- **Required:** a secret that a feature needs is `required` only while none is stored; a blank
  input still keeps a stored one, as before. The server-side rule does not change.
- Never a value, never a masked placeholder, never a length: the state is a boolean. The
  screen does not show when or by whom a secret was last replaced; the audit event of the
  change says so (decided by the product owner, 2026-12-19).

Every write-only input uses the macro: the settings rows of class C, the mail, SMS, contact
center and Webex cards of *Koppelingen*. The screens of the identity provider, the log
destination and the alert bot follow in step 2, because they need their stored state passed to
the form (the alert bot draws its own state and input today).

### 2. What the screen says first, and what is for the operator

A settings row reads: label and the variable's name (support searches on it), the value or
input, and one line of explanation. The source (default, portal, environment, file) and the
bounds go behind a disclosure *Technische gegevens* / *Technical details*. Three things stay
visible, because they ask for action or explain why a field cannot be edited: the lock
(*locked by the server operator* with the variable), a value outside the portal bounds, and a
value the portal ignores. Decided by the product owner on 2026-12-19.

### 3. Topics in the order of use, and what is still missing

- The topics of platform *Settings* follow the order in which an installation is taken into use:
  login, mail, video and contact center, updates, display, then operations, retention, storage,
  rate limits and sessions. The order is declared once, in the register of
  `app/web/navigation.py` (ADR 0047), and the page and the manual follow it.
- The page opens with a short list of what is still *not set* among the settings a configured
  feature needs, as the product owner decided on 2026-12-19 (the mail fallback, the Webex Service App while an organisation relies on it).
  It is a read-only view of existing state, in the manner of the readiness list of a group
  (ADR 0047); it grants nothing and links to the topic.

### 4. One home per function

Mail and Webex per organisation live on the organisation's *Koppelingen* (ADR 0131). The
platform page shows the installation's fallback until ADR 0131 step 6 removes it; this ADR adds
no second home. When the fallback goes, its topics leave the platform page with it.

## Settings

None. Nothing here is a threshold, limit, period or address; it changes how existing settings
are drawn.

**Fixed on purpose:** the rule that a secret is never shown, not even as a length or a masked
value (ADR 0008).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted | #986 | merged |
| 1 | `secret_control` and `Field.secret_set`: the settings rows, and the mail, SMS, contact center and Webex cards; manual topics `advanced-settings` and `organisation-integrations` (nl, en); `tests/admin/test_settings_routes.py`, `tests/admin/test_channel_routes.py`. In the same PR as this ADR | #986 | merged |
| 2 | The same for the identity provider's client secret, the log destination's token and the alert bot's token (their stored state goes to the form; the bot's own chip and keys go); manual topics `organisation-login`, `logging` and `organisation-integrations` (nl, en); `tests/admin/test_idp_routes.py`, `tests/admin/test_logging_routes.py`, `tests/admin/test_alert_target_routes.py` | #1087 | merged |
| 3 | *Technical details* disclosure (source and bounds) on a settings row (point 2): `SettingRow.bounds`, `numeric_bounds` and `rate_period` in `app/domain/settings_registry.py`, `_setting_form.html`, keys `admin.settings.bounds.*`; manual topics `advanced-settings` and `organisation-settings` (nl, en); `tests/admin/test_settings_routes.py` | #1108 | merged |
| 4 | Topics in the order of use and the list of what is still not set (point 3): `PLATFORM_TOPICS` in `app/web/navigation.py`, `app/domain/settings_readiness.py` (the fallback mail server and the installation's Webex Service App count as configured once one of their values is set), the block *Nog niet ingesteld* on *Settings*, `docs/admin-map.md`; manual topic `advanced-settings` (nl, en); `tests/domain/test_settings_readiness.py`, `tests/admin/test_settings_routes.py` | #PRNUM | merged |

## Consequences

- **Easier:** one look tells whether a secret exists; the operator's facts are one click away
  instead of on every row; a new secret input needs no hint text about leaving it empty.
- **Harder:** nothing in the rules. The disclosure is a native element, so keyboard and screen
  readers get it for free; the E2E pages with a secret get a keyboard run through *Replace*.
- Manual topics `advanced-settings` and `organisation-integrations` say it in nl and en. The
  hints `admin.channels.secret_hint_set` and `admin.settings.secret_hint` are removed: the
  state says what they said.
- No migration, no dependency, no new permission, no change to the threat model: the same
  inputs post the same names to the same routes.
