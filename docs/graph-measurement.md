# What the code graph saves: method and first numbers

Written for ADR 0127 (points 1 and 6). The Graphify MCP is worth using only where it saves
something a session would otherwise spend. This page says how to find out and holds what has been
measured, so a claim about the graph can be checked against a number.

## Method

Pick a fixed question about a symbol, answer it twice in a fresh session, and write down the size
of what each route put in front of the model.

| Route | What to record |
|---|---|
| Text | The output of the `grep` or file reads a session would run: lines, bytes, files |
| Graph | The size of the tool answer (`graphify_impact`, `graphify_callers`, `graphify_tests_for`), whether it was truncated, and the age in its `freshness` |

Bytes are a proxy for tokens (roughly four bytes to one). Also write down whether the answer
was enough: could the change be made from it, or did the session still open files? A smaller
answer that sends the session to read the files anyway saves nothing.

## First measurement (2026-11-15, index of commit `e983aa1`)

Question: what does a change to `Settings` (`app/config.py`) touch, and which tests cover it?

| Route | Size | Complete? |
|---|---|---|
| `grep -rn '\bSettings\b' app tests` | 960 lines, 86,867 bytes, 166 files | Yes, but every comment and docstring that says the word is in it |
| `graphify_impact` with `include_risk=true` | about 25,000 bytes, 60 nodes in 28 files plus 50 tests | No: the answer says `truncated: true` |

Reading: for a symbol this widely used the graph answer is about a third of the text answer and
names the functions, not the lines, but it stops at 60 nodes. Narrow questions (one function's
callers) are where the graph should win clearly; widely used symbols are where it truncates.
These are the first numbers, one question, one session. Add rows here when another is measured.

## The sweep of unused routines (ADR 0127 point 4)

At each minor release, and when a session works in an area, the 60% candidates of vulture
(`uvx --from vulture==X vulture app --min-confidence 60`, with `VULTURE_VERSION` of the `Makefile`
for X) are checked one by one: callers in
`graphify_callers`, then a text search over `app/` (templates included), `migrations/`,
`scripts/` and `tests/` for the name as a word. Vulture matches by name, so a candidate is only a
candidate; and a name written as a string annotation (`source: "OneTarget"`) is invisible to it.

What stays, and why, so the next sweep need not judge it again:

| Kind | Why it stays |
|---|---|
| Routes (`@router.get`, `@router.post`, with or without `@limiter.limit`) | FastAPI calls them by their path |
| Pydantic validators (`@field_validator`, `@model_validator`) and settings hooks (`settings_customise_sources`, `get_field_value`) | Pydantic calls them by name |
| SQLAlchemy `TypeDecorator` hooks (`process_bind_param`, `process_result_value`), `Enum._missing_`, `__call__` | the library calls them |
| Columns of the models, fields of `BaseSettings`, `BaseModel` and dataclasses, members of a `StrEnum` | persisted, serialised (`dataclasses.asdict` of the seed and gated records), or read in a template by attribute |
| Attributes set for a library (`isolation_level`, `check_hostname`, `verify_mode`, slowapi's `_storage` and `_limiter`) and a reference that keeps a task alive (`app.state.certificate_sync`) | read by the library or the event loop, not by our code |
| `create_app` | the entry point of uvicorn |
| Lists a test holds other code to (`PUBLIC_ADMIN_PATHS`, `OPEN_ROUTES`, `CONFIGURATION_TABLES`, `STATE_TABLES`, `MAX_SECTIONS`, `MAX_TABS`, `ALERT_PARAMS`, `TERM_PLACEHOLDERS`, `CLOSING_COLUMNS`, `FACT_FIELD_NAMES`, `CATALOGUE_KEYS`, `REASONS`, `all_events`, `topic_home`, `is_webhook_gate` (named by `GATE_MARKER`)) | they are the rule; the test is what reads them |
| Used outside `app/` (`enable_incremental_vacuum` by `migrations/env.py`, `changelog.with_notes` by `scripts/release_pr.py`) | a caller the vulture run on `app/` does not see |
| Building blocks of a step still open (`read_references`, `suggested_references`, `secret_record_name`, `VALUE_ATTRIBUTE` of ADR 0134 and 0140; `contact_of`, `stored_flow` of ADR 0121; `StartCheck.may_start` of ADR 0122) | the step that calls them is not built yet; the next sweep checks them again |
| `booking_totals` on the `Transaction` port | the two rollup tests observe through it; replacing it means reading the table in both tests, a change of its own |
| `LiveSettings.organisation_combination_problem` | not dead but not wired: `SettingsService` has the hook `organisation_combination` for it, and without it a class D value is checked against the environment's class C values instead of the live ones; wiring it is a fix of its own |

### First sweep (2026-12-20, ADR 0127 step 2)

613 candidates: 312 routes and validators, 217 class attributes (columns, fields, enum members), 84
others. Deleted, with their tests where they had one: `stale_count` and the `count_stale` it left
without a caller, `grants_of`, `roles_with`, `check_oidc` (the tests call `inspect_oidc`),
`Closure.is_visible`, `activation_revision`, `privacy.is_pii` and `privacy.fields_of` (the tests
read `PII_FIELDS` and `DATA_FIELDS`), `nonce_matches` (the probe takes the nonce by its hash in one
`UPDATE`), `SettingSpec.manual_topic` with its two topic constants, `bucket_label`, `fragment_path`
(the tests read `Widget.path`), `GroupRouting.asks_subject`, `ManageView.can_reset` (and the two
parameters of `manage_view` it left unread), the update history's `_history`, `RequestView` and
`ACTION_LABELS` with their two catalogue keys, the constants `ADD_PATH`, `INVITE_URL`,
`PROGRESS_URL`, `MAX_CLAIM_LENGTH`, `PLATFORM_VIEW`, `STAFF_METRICS` and the four audit event names
of `staff_directory` (the directory audits through `record_change` with the permission). Three
deletions were put to `graphify_callers` and it agreed; the text search decided the rest. A vulture
run at 60% after the deletions is the check for what they leave behind (`count_stale`). Two near
misses for the next sweep: `BUCKET_LABELS` looked unused behind a search cut short, and `OneTarget`
is used only as a string annotation, which vulture does not see.

## Where the graph does not help

- Anything edited after the index commit: read the file.
- Strings, settings keys, templates and i18n keys: search the text.
- Whether the code is right: the graph's pull request review says "tests were not run" itself.
