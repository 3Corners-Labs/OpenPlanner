# Contributing

## Setup

- [uv](https://docs.astral.sh/uv/) 0.13+, which installs Python 3.12 for you.
- Node.js, the LTS version in `NODE_VERSION` of `.github/workflows/ci.yml` (jscpd, e2e tooling,
  Renovate config check).
- Docker (for `docker compose up` and the container checks).

```sh
make setup         # uv sync --locked, e2e npm ci, .env from .env.example, pre-push hook
```

`make setup` points git at `.githooks/`; its `pre-push` hook runs the pin check of ADR 0051, so
a version Renovate cannot update is caught before CI. Every tool `make check` needs is pinned
and tracked by Renovate (shellcheck comes from PyPI through `uvx`, no Docker needed).

## Running

```sh
uv run alembic upgrade head
uv run uvicorn app.main:create_app --factory --reload   # web
uv run python -m app.jobs.worker                         # worker
```

## Checks

CI has two lanes (ADR 0058). The **fast lane** runs on every push to a pull request and answers
in a few minutes. The **full lane** adds the authorisation matrix sweep, the container checks
and Playwright; it runs in the merge queue, on `main`, and on a pull request with the label
`ci:full`. Nothing reaches `main` without both. Add `ci:full` when a change touches
authorisation, navigation, templates or the widget, so those failures show up before the queue.

`make fast` is the fast lane on your machine, in about two minutes: ruff (format + lint),
shellcheck, mypy `--strict`, import-linter, pytest with coverage (≥ 90% on `app/domain/` and
`app/i18n/`, ≥ 75% overall) and bandit. Use it while trying an idea.

`make check` runs what every PR must pass locally: `make fast`, the authorisation matrix sweep
(`make matrix`, `pytest -m matrix`), pip-audit, `uv lock --check`, `make pins` and jscpd. Run
it before asking for review.

The tests run on every core (`pytest -n auto`, pytest-xdist). A single test or file still runs
on its own: `uv run pytest tests/domain/test_booking.py`. A test must not depend on another
test or on a shared path: use `tmp_path` and its own database (`tests/support/database.py`).

`make check` also runs the copy-paste detector (`make duplication`, jscpd; needs Node) and
shellcheck on `scripts/` and `.githooks/` (`make shellcheck`; the pinned `shellcheck-py` through `uvx`).
The host updater script is tested by `tests/scripts/test_updater.py` against fake `docker`,
`cosign`, `curl` and `flock` executables (`tests/fakes/updater_host.py`).

`make check` also runs `make pins` (ADR 0051): every action is pinned as `<sha> # vX.Y.Z`,
and any other version in a workflow, the Makefile, a shell script (the host installer and updater
among them) or a git hook has a `# renovate: datasource=… depName=…` line above it, or, for a
minimum version that must not follow the latest release, `# not a pin: <reason>`, so Renovate keeps it current. CI additionally fails on any deprecation warning.

Further targets: `make migrations` (Alembic up/down/up on a fresh database), `make licenses`
(runtime dependency licenses against the allow-list), `make semgrep` (repo rules self-test
plus scan), `make mutation` (mutmut on the critical modules of `scripts/mutation_floors.json`, each ≥ 90%; `make mutation-overview` runs the whole domain, ADR 0152), `make e2e` (Playwright,
axe-core and Lighthouse against a running app; pages listed in `e2e/pages.json`; the public website's pages (ADR 0087 step 2, and the release notes of ADR 0144; `e2e/site.ts`) need a build first, `python -m scripts.build_site --out site/dist --releases e2e/site-releases.json --commit local`, otherwise their specs skip and Lighthouse leaves them out; the closure
pages need `docker compose exec web python -m app.cli seed-closures > e2e/fixtures.json` first,
which writes the link of the example booking on hold and the bookings of the participant's
journey, and the demonstration of ADR 0121 on `demo` (also on its own: `seed-demonstration`);
that journey spec also needs `SIMULATOR_ENABLED=true` and the two webhook secrets in
`.env`, as CI sets them; the call page of `e2e/pages.json` answers 404 on a stack without
`EMBEDDED_CALL_ENABLED=true`, which CI sets; `tests/call-page-joining.spec.ts` also needs the test
double of the video SDK: CI mounts `e2e/vendor/webex/meetings.min.js` and `manifest.json`
read-only over `/srv/app/web/static/vendor/webex/` of the container and sets
`EMBEDDED_CALL_CONNECT_SECONDS=10`, and a local stack does the same with two `-v` options and the
variable; without them the spec skips itself, and the stand-in is never part of an image). Where the
Playwright browser download is blocked, use an installed Chrome:
`PLAYWRIGHT_CHROMIUM_CHANNEL=chrome npx playwright test --project=chromium` and
`CHROME_PATH=/path/to/chrome npm run lighthouse`. The first login to the bundled identity provider
(ADR 0090) is not part of `make e2e`: it needs the realm an installation gets, rendered from
`deploy/keycloak/realm.template.json`. Locally:
`work="$(scripts/run-bundled-idp-stack.sh up <app image>)"`, then in `e2e/`
`BUNDLED_IDP_E2E_DIR="$work" npm run bundled-idp`, then `scripts/run-bundled-idp-stack.sh down`
(it uses the ports 18000 and 18081 and its own container names, so a development stack can keep
running). CI additionally runs gitleaks, hadolint, trivy, schemathesis, SBOM + grype, and on
`main` an OWASP ZAP baseline scan. See `.github/workflows/`.

## Layout

```
app/
  domain/      pure Python: entities, services, ports (Protocols). No framework imports.
  adapters/    implementations of the ports; adapters/db/ is the only place for SQL.
  api/         FastAPI routers and middleware.
  jobs/        worker loop and job handlers.
migrations/    Alembic.
tests/         mirrors app/; fakes live in tests/fakes/, shared constants, builders and
               harnesses in tests/support/, shared fixtures in the nearest conftest.py.
               Nothing under tests/ imports a test module or a conftest.py
               (tests/test_test_imports.py).
```

## Writing code

- Every module, class and public function gets a Google-style docstring (enforced by ruff
  `D`). The module docstring says what the module is responsible for. Reference docs can be
  generated from it with pdoc, mkdocstrings or Sphinx.
- One home per concern: before adding a helper, look for an existing one; extract shared code
  at its second use (ADR 0005).
- Start with a failing test. Domain first, adapter second, HTTP last.
- New migration: `uv run alembic revision --autogenerate -m "..."`, then review it. Every
  migration must have a working `downgrade()`. Never edit a merged migration. The upgrade
  matrix (ADR 0116 point 7) runs it on the fixtures of released versions; to try one fixture
  locally: `scripts/upgrade-matrix.sh one upgrade-fixture-X.Y.Z.sqlite` (from the release's
  assets), or write your own with `python -m app.cli seed --upgrade-fixture` on an empty,
  migrated database.
- New user-facing text gets a dotted key (`area.thing.detail`) in both
  `app/i18n/locales/nl.po` and `en.po`, and is used as `_("key")` in templates or
  `locale.gettext("key")` in code. Placeholders are `{name}`. `tests/i18n/test_catalogues.py`
  catches missing, unused and inconsistent keys.
- A new language: add `app/i18n/locales/<code>.po` (start from `nl.po`). Untranslated keys fall
  back to Dutch; the switcher picks it up automatically. Add the locale to `e2e/pages.json`.
- Every HTML page is rendered through `app.web.templates.render`, which applies the locale,
  the language switcher, CSP and caching headers. Do not build HTML responses elsewhere.
- Never put PII (any name in `PII_FIELDS` of `app/logging.py`) in logs, errors, URLs or job
  payloads. The semgrep rules in `.semgrep/` and the masking test catch the obvious cases, not
  all of them.
- A new or changed admin screen comes with its manual topic in `docs/manual/nl` and
  `docs/manual/en` (ADR 0033, how-to in `docs/manual/README.md`). Participant pages explain
  themselves in the page, through `_()`, and never link to the manual.
- A new dependency needs a reason in the PR, an active maintainer and a license in
  {MIT, BSD, Apache-2.0, PSF}. Anything else needs an ADR.

## Pull requests

Contributions are licensed under EUPL-1.2 and made under the
[Contributor Licence Agreement](docs/cla.md) (ADR 0054): you keep your copyright, 3Corners may
relicense, and every contribution stays available as open source. Tick its box in the pull
request description; CI fails a pull request without it unless its author can write to this
repository (organisation members, also with a private membership, and collaborators). After
ticking the box, re-run the job *licence and contributor agreement*; it reads the description
again. Code
copied from elsewhere gets its own entry in `REUSE.toml` with its copyright and licence;
CI runs `reuse lint`.

Short-lived branch, Conventional Commit title, squash merge on green CI through the merge queue.
Build work merges as soon as every check is green (enable auto-merge when you open the PR); a
decision (an ADR, CLAUDE.md, the authorisation matrix, the workflows, a release PR) shows a red
*decision gate* until the product owner sets the label `po:approved` (ADR 0078). The gate runs
on the pull request as the early signal and again in the merge queue, where it judges every pull
request in the group by its own commit and reads the labels through the API (ADR 0088); a
decision cannot reach `main` through the queue without the label, also when it is stacked on an
ADR branch that was closed. The label counts only when an administrator of the repository set
it last, and a push by anyone else takes it off again (ADR 0104). A pull request from a fork is
always a decision, whatever it changes (ADR 0150): nobody with write access pushed its commits,
so the product owner reads it, approves exactly its head commit in a review and then sets the
label, and again after every push you make: an approval of an earlier commit does not count.
Its workflows also wait for a maintainer's approval before they run. Expect a red *decision gate*
until then; it says nothing about the quality of your change. A gate run without a job that
ended in `startup_failure` was refused by GitHub before it started, mostly by the
`pull_request_target` policy (ADR 0120); it cannot be re-run, and a new event on the pull request
starts a new one (runbook, *The decision gate did not start*). The PR template lists the review questions; answer all of them.
New ADRs start from `docs/adr/template.md`, including its *Settings* section (ADR 0042). A new ADR also gets its *Build status* table and its row in `docs/adr-status.md`; the PR that builds a step of an ADR updates both (ADR 0059).
Every open row of a *Build status* table has an issue `ADR NNNN step S: …` (label `adr:NNNN`, kept by `scripts/adr_issues.py`); a build PR sets its row to `in PR #N` and closes the issue with `Closes #N` in its description, and a weekly report issue `ADR drift <date>` lists what no longer agrees (ADR 0078).
Run the `pre-pr-review` skill (`.claude/skills/pre-pr-review/`, see `docs/skills.md`) before
opening the PR. `tests/test_terminology.py` reads tracked files only: stage new files before you
run it.

`main` merges through a merge queue (squash): the queue builds `main` with the queued pull
requests on top and merges only when that build is green, so two pull requests that pass on
their own (two Alembic heads, two ADRs with one number) cannot both land. The queue also runs
the full lane, so a pull request that was green on the fast lane can still be sent back from
there.

## Release notes

A pull request that changes what an installation does (title `feat`, `fix`, `security` or
`perf`) adds one file `docs/release-notes/unreleased/<name>.toml` with a note in Dutch and
English for the person who runs or uses an installation; `docs/release-notes/README.md` says
how to write one. A change nobody outside the repository notices says
`Release note: none (reason)` in the description instead. CI checks it
(`python -m scripts.release_notes check`). The notes appear per release candidate on
`openplanner.nl/release-notes/` and in the portal under *Help → Release notes*; the release
pull request gathers them into the release's file and writes `CHANGELOG.md` from them
(ADR 0144). Do not edit `CHANGELOG.md` by hand.

## Releases

A merge to `main` is no release. Releases follow ADR 0052 and run as the `release` workflow
(ADR 0079): the dispatch `release-pr` opens the `chore(release): vX.Y.Z` PR (number from
`scripts/release_plan.py` unless given), the `audit` job puts the independent review of a
minor or major release into it (ADR 0078; the product owner changes `Verdict: open` to
`Verdict: pass` after reading), the label `po:approved` lets it merge, and the dispatch `tag`
sets the tag that publishes it; CI refuses a `vX.Y.0` tag without a passing audit. The steps and
the laptop fallback are in `docs/runbook.md`, *Releasing a version*.
The list to tick for any version is `docs/release-checklist.md`.
`docs/skills.md` lists which Claude Code skills to use in each work package.
