# 0004. Internationalisation as a self-contained module

Status: accepted (2026-10-23). Supersedes the `*_nl` / `*_en` columns in HANDOVER §3. Partly built, checked on 2026-12-21: the module, catalogues, negotiation, organisation overrides (ADR 0074), the global override layer and `.po` export and import for the shipped languages (step 4a) run; adding and enabling languages in the portal (step 4b) and the platform's texts and languages in the configuration package (step 4c) are built; the widget text endpoint of §5 is not (`docs/adr-status.md`).
Note (2026-11-01 review): the §4 lookup chain as built is ADR 0074 §4 (group text →
organisation override → catalogue); the global layer was built in step 4a (2026-12-20), so
the chain is now complete as written in §4. §9's revision counter is replaced by the
5-second re-read of ADR 0074 §5.

## Context

The public pages, widget, emails, SMS and admin UI are multilingual by design: Dutch by
default, English required, more languages possible later. Visitors pick a language or get one
detected from their browser. Organisations want to adjust texts themselves, preferably in the
admin UI, without a code release. `CLAUDE.md` already requires gettext with `nl` and `en`
entries for every string.

HANDOVER §3 models translatable group content as fixed columns (`title_nl`, `title_en`,
`email_intro_nl`, ...). That hard-codes two languages into the schema.

## Decision

### 1. One package, `app/i18n/`, with its own public interface

- **Core (framework-free):** locale negotiation, the lookup chain, placeholder validation and
  safe formatting. Pure Python, unit-tested like the domain.
- **Integrations:** the request locale dependency and the page renderer live in `app/web/`, a
  shared layer that both server-rendered entry points (`app/api` pages, `app/admin`) use. The
  widget catalogue endpoint will live in `app/api`.
- **Override storage:** the core defines an `OverrideSource` Protocol; the database adapter
  (`app/adapters/db/`) implements it.
- import-linter: `app.i18n` imports nothing from `app.api`, `app.admin`, `app.jobs` or
  `app.adapters`. The domain does not import `app.i18n`: domain errors carry codes
  (`slot_full`), and the edges map them to keys (`error.slot_full`).

### 2. Stable message keys, not source sentences

Messages are identified by dotted keys in English (`booking.form.email.label`), not by the
English sentence. This way admin overrides and added languages survive copy changes, and every
locale, English included, is an ordinary catalogue. Code stays English; no user-facing sentence
appears in code.

### 3. Shipped catalogues in gettext format

`app/i18n/locales/<locale>.po`, read with [Babel](https://babel.pocoo.org/) (BSD-3-Clause) at
startup. No compile step and no writable filesystem are needed. Translators can use any gettext
tool (Poedit, Weblate). Fuzzy and empty entries fall back to Dutch. Babel will also provide
plural rules and locale-aware date/time formatting. Plural entries are rejected until plural
support is built (with the first message that needs it). Accept-Language parsing is a small
pure function of our own, because it must also reject malformed tags.
`tests/i18n/test_catalogues.py` fails when a key is missing from `nl` or `en`, a key in code
is not in the catalogues, a catalogue key is unused, or placeholders differ between locales.

### 4. Lookup chain (first hit wins)

1. Organisation override (database)
2. Global override (database, superuser)
3. Shipped catalogue for the requested locale
4. Shipped catalogue for `nl`
5. The key itself; `i18n.missing_key` is logged once per key and locale (key only)

### 5. Locale negotiation (pure function, first match wins)

Standalone pages and admin UI:
1. `?lang=xx` (from the language switcher). This also sets the `lang` cookie: a functional
   preference cookie (1 year, `Secure`, `SameSite=Lax`) that needs no consent.
2. The `lang` cookie.
3. `Accept-Language`, weighted by `q`, falling back from region to language (`en-GB` → `en`).
4. The organisation's default locale.
5. `nl`.

Only enabled locales can win. Widget: `lang` attribute → choice made inside the widget
(in memory, no storage) → host page `<html lang>` → `navigator.languages` → `nl`. The widget
gets its strings from `GET /api/v1/i18n/{locale}?ns=widget` (public, cacheable, ETag = revision).

A booking stores its locale. Emails, SMS, reminders and the `locale` field sent to Webex
Connect use it.

### 6. Accessibility

`<html lang>` follows the resolved locale (WCAG 3.1.1). Every page has a language switcher. Each
option is labelled in its own language (`Nederlands`, `English`) and carries its own `lang`
attribute (3.1.2). Switching language keeps entered form data (3.3.7).

### 7. Editing in the admin UI (work package 7)

- **Superuser:** enable or disable locales; add a locale (untranslated keys fall back to `nl`,
  completeness shown in percent); edit global overrides; export and import `.po` files for
  professional translators.
- **org_admin:** overrides for their own organisation, scoped by `require_scope`.
- **Group content** (page title, intro, email intro/outro, duration label) moves from fixed
  columns to a locale-keyed table `group_text(group_id, field, locale, text)`. Same fallback:
  requested locale → `nl`.

### 8. Security

- Override and group texts are plain text. They are always escaped on output (Jinja2
  autoescape, `textContent` in the widget, plain-text mail part). Markup lives in templates,
  never in translations.
- Placeholders are `{name}` only. An override must use exactly the placeholders of the shipped
  string. Formatting uses a restricted formatter without attribute or index access, which
  rules out format-string injection such as `{x.__class__}`.
- Length limit per text (2000 characters). Every change writes an audit event (actor, key,
  locale).

### 9. Caching

Each process caches catalogues and overrides. A revision counter in the database is bumped on
every change and checked at most every 5 seconds, so web and worker converge within 5 seconds
without a restart.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 1 | Core, `nl`/`en` catalogues, negotiation, switcher (§1–§6) | #1, #19, #85 | built |
| 2 | Group texts (`group_texts`, §7 last bullet) | #29 | built |
| 3 | Organisation overrides: store, cached source, editor (§4 step 1, §7 org_admin, §9) | #168 | merged |
| 4a | Global (superuser) overrides and `.po` export and import for the shipped languages (§4 step 2, §7); migration 0128; also the open step 2 of ADR 0074 (product owner, 2026-12-19); the revision counter is replaced by the 5 s re-read of ADR 0074 §5 | #1017 | merged |
| 4b | Add and enable languages in the portal: table `languages` (migration 0132), a dynamic list of served languages, the switcher label from the language's own name (§7 first bullet) | #1088 | merged |
| 4c | The platform's texts and languages in the configuration package (ADR 0099): the kinds `platform_language` and `platform_text` under `platform`, so `global_texts` and `languages` are configuration tables and a document carries them | #1173 | merged |

## Built in step 4a

- **Where:** Platform › Advanced settings › Texts (`/admin/settings/texts`, ADR 0047, ADR 0101), a
  sub-tab of the existing screen; no new top-level entry. Permission `texts.global.manage`,
  locked to the superuser (ADR 0014); a change needs a recent login.
- **Store:** table `global_texts(locale, key, text)`, migration 0128, expand only. A text equal
  to the shipped text counts as "no override" and is deleted.
- **Rules per text** (the rules of §8, enforced by `GlobalTextService`): plain text, at most
  2000 characters, no control characters, a line break only where the Dutch text has one,
  exactly the placeholders of the Dutch text. A save or an import is whole or nothing.
- **Editor:** because the catalogue holds about 5000 keys per language, the screen shows
  sections (first segment of the key, two for `admin.*`), a search and 25 texts per page. A
  `.po` file is the way to change many texts at once.
- **`.po` file:** export writes every key with the text in effect and the Dutch source as a
  comment; import takes the translated lines of one language, refuses plural entries, a file
  that is no gettext file and any invalid line, and names the first key that failed. The audit
  event of a save names the keys and the one of an import the counts, never a text.
- **Limits of this step:** the languages are the shipped `nl` and `en`; adding one is step 4b, and the configuration package carries the texts since step 4c.
  The widget's `lang` attribute and the contact-language fields stay `nl` or `en` and fall
  back for any other language; the endpoint `/api/v1/i18n/{locale}` of §5 does not exist
  (the widget bundles its texts).

## Built in step 4b

- **Where:** the same screen, Platform › Advanced settings › Texts (`/admin/settings/texts`):
  the list of languages gets a status (always on, on, off), switch and delete buttons for the
  added ones and a form to add one. No new tab, no new permission: `texts.global.manage`
  (superuser, recent login), as for the texts themselves.
- **Store:** table `languages(code, autonym, enabled)`, migration 0132, expand only. `nl` and `en`
  are not rows: they have a shipped catalogue, are always on and cannot be changed. The table
  was named `languages`, not `locales` as the step said, because a row is a language the visitor
  recognises by its own name, not a bare code.
- **A language has no catalogue.** Its texts are the global texts of step 4a, so a language
  is useful from the first text and every key it lacks shows the Dutch text (§4 step 4). It is
  added **off**; the superuser writes or imports its texts, then switches it on. A language that
  is off is on the list of the text editor, so it can be prepared, and not on any list a visitor
  or an organisation sees.
- **Rules:** a code is two or three letters with an optional region of two to five (`de`, `pt-br`,
  at most 8 characters), lower case; it must be one Babel has data for, because dates, month and
  weekday names of every page come from it (otherwise a page would fail on the first date). The
  name in the language switcher is one line of plain text, 1 to 64 characters, without braces; left
  empty it is the language's own name from the same data. A language is deleted only while it is
  off, and takes its global texts with it; a language that is an organisation's default stays on
  and cannot be deleted until that organisation chooses another (it would leave the default on a
  language no page offers, and fail that organisation's configuration export); organisation texts in that language stay stored and
  are shown nowhere. Audit details name the code and counts, never a name or a text
  (`language.add:de`, `language.enable:de`, `language.remove:de,texts:12`).
- **Served at once:** the translator reads the enabled languages with the texts (the 5 s re-read
  of §9), so web and worker converge; `Translator.locales` is the list that negotiation, the
  switcher, the organisation default and the text editors use, and the services that were built
  with a fixed list now hold a live one (`LiveLocales`). The configuration document accepts
  an organisation default that is a served language.
- **Limits of this step:** the fixed `nl`/`en` fields stay (the contact details labels, the closure
  notices, the image alternative texts, the form-field and routing labels, the widget's `lang`
  attribute, ADR 0055, 0081, 0084): for any other language they show Dutch. The languages
  themselves are in the configuration package since step 4c. A participant's `lang` cookie for a language that is later
  switched off is ignored and Dutch is served. Switching off reaches the worker and other
  replicas within the 5 s re-read of §9, and a booking that already stores that language still
  gets its global texts in the mail the worker builds. An added language is not in the
  role-name collision rule of the organisation role names (that rule compares with the shipped
  names and reads the list as it was at start); only the organisation's own role names are
  compared. Nothing sets `dir` for a right-to-left language, so adding one is an accessibility
  gap the superuser must judge; a region code such as `en-gb` is its own language and falls back
  to Dutch, not to `en`.

## Built in step 4c

- **Where:** the `platform` object of the configuration document (ADR 0099 point 3) gets two
  collections: `languages` (an array of objects with `code`, `autonym` and `enabled`) and `texts`
  (a map from language to key to text, like an organisation's own texts). Both are changed with
  `texts.global.manage` (superuser, recent login, as the Texts screen), so an organisation
  document, which has no `platform`, never carries them. No migration, no new setting and
  no new screen: the tables `global_texts` and `languages` moved from the state tables to
  the configuration tables of `app/domain/configuration_tables.py`.
- **Rules are the screen's own.** A text keeps exactly the placeholders of the Dutch text of its
  key and is held to the rules of §8 (`clean_global_text` in `message_texts.py`, the function `GlobalTextService`
  uses); a key off the Dutch catalogue is refused. A language is refused for a code the
  platform has no data for, for `nl` or `en` (shipped, never a row) and for a name that is not
  one plain line; the number of languages is held to `languages_max` when a document adds one.
- **A document may add a language and write its texts in one go**: a text's language is
  checked against the served ones and the languages the document leaves, so no second
  apply is needed. An organisation's default language, in contrast, must already be served when
  the document names it (the rule of the organisation kind, unchanged).
- **Switching off or removing** a language an organisation has as its default is refused
  (`in_use`, as the screen). A language is removed only once it is off (`enabled`, as the screen's
  delete): a document switches it off in one apply and removes it in the next; a removed language
  takes its texts along.
- **Export and apply** read and write the same rows as the Texts screen: an exported
  installation applies to an empty one and exports the same (`tests/adapters/db/test_configuration_document.py`).
  The rules get the Dutch catalogue and the language data through `RuleContext`
  (`source_texts`, `language_name`), filled by `rule_context`; the host commands know the
  same catalogue. A change of texts by document reaches the other processes within the 5 s
  re-read of §9.
- **Limits of this step:** the document carries a text only as the text itself; a text equal to
  the shipped one is stored as written and not folded away as the screen does on save. The
  host commands, which run without the portal's languages, treat an added language as served
  only when the installation or the document holds it. The texts of a removed language leave
  with it, also when a document in *merge* mode still lists them unchanged; the plan shows the
  removal of the language, not of each text.

## Settings

| Key | Class | Default | Bounds | Permission |
|---|---|---|---|---|
| `text_import_max_mb` | C | 4 | 1–16 | `settings.platform.manage` |
| `languages_max` | C | 10 | 1–30 | `settings.platform.manage` |

Fixed, with reason: the 64 characters of a language's name and the 8 of its code (column widths), the 2000 characters per text and the 25 texts per page (display and
storage shape, not tunable policy), and the 16 MiB ceiling of the proxy for the import path
(the upper bound of the setting, ADR 0042 §7).

## Consequences

- Work package 2 models group texts as `group_text` instead of `*_nl` / `*_en` columns.
- Built ahead of work package 3 (2026-10-23): the core, the `nl`/`en` catalogues,
  negotiation, the switcher and the home page `/`. Work package 3 adds the widget endpoint.
- The i18n core is held to the same bar as the domain: coverage ≥ 90% and mutation testing. Work package 4 uses the booking locale for mail and SMS. Work package 7 adds
  the admin editor.
- Adding a language needs no code change; making it complete in the shipped catalogues is a
  normal PR.
