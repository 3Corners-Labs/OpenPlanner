# Dependencies

Every runtime dependency must be **actively maintained** and the **de-facto standard** in its
field, with a license in {MIT, BSD, Apache-2.0, PSF} (exceptions by ADR). This table is the
review record; update it in the PR that adds, removes or re-evaluates a package.

Checked on 2026-10-23 against PyPI release history and GitHub activity (tzdata: 2026-10-25).

## Runtime (Python)

| Package | Purpose | License | Maintenance | Note |
|---|---|---|---|---|
| fastapi | Web framework | MIT | very active | Stack (CLAUDE.md) |
| starlette | ASGI toolkit under FastAPI (sessions, static files) | BSD-3 | very active | via FastAPI |
| uvicorn | ASGI server | BSD-3 | active | |
| sqlalchemy | ORM, SQL | MIT | very active | Stack |
| aiosqlite | Async SQLite driver | MIT | active (release 2025-12) | |
| asyncpg | Async PostgreSQL driver, for the external database (ADR 0143) | Apache-2.0 | active (release 0.32.0) | The driver SQLAlchemy's asyncio PostgreSQL dialect uses; step 2. Reviewed 2026-12-20. |
| alembic | Migrations | MIT | very active | Stack |
| pydantic, pydantic-settings | Validation, settings | MIT | very active | Stack |
| structlog | JSON logging | MIT / Apache-2.0 | active | Stack |
| httpx | HTTP client (OIDC; Webex later) | BSD-3 | **watch**: no commits since April 2026 | De facto standard. Pydantic's successor `httpx2` is emerging; revisit with the Webex adapters (WP5/WP6) |
| babel | Catalogues, date formatting | BSD-3 | active | |
| jinja2 | Templates | BSD-3 | maintained (Pallets), feature-complete | De facto standard |
| python-multipart | Form parsing for Starlette | Apache-2.0 | active | Required by Starlette forms |
| slowapi (+ limits) | Rate limiting | MIT | active | Named in CLAUDE.md; `limits` is well maintained |
| pyjwt[crypto] | ID-token verification (OIDC) | MIT | very active | De facto JWT library (ADR 0013) |
| cryptography | AES-256-GCM for integration secrets at rest (ADR 0008); also used by PyJWT | Apache-2.0/BSD-3 | very active (PyCA) | De facto Python crypto library; direct dependency since WP5/6 |
| itsdangerous | Signed session cookie (Starlette `SessionMiddleware`) | BSD-3 | maintained (Pallets), feature-complete | Starlette's own choice |
| tzdata | IANA time-zone database for `zoneinfo` (summer/winter time rules) | Apache-2.0 | active (CPython core devs, follows every IANA release) | PEP 615's official fallback; pinned in `uv.lock` and the only source in the image (`PYTHONTZPATH=""`), so DST rules change only through a reviewed Renovate PR |
| dnspython | TXT lookups for the sender domain check (SPF, DKIM, DMARC; ADR 0073) | ISC (**exception by ADR 0073**; functionally BSD-2-Clause) | very active (release 2026-10) | De facto Python DNS library; the standard library has no TXT lookup. Listed in `scripts/check-licenses.sh` `IGNORED` |
| markdown-it-py (+ mdurl) | Renders the manual in the portal, raw HTML off (ADR 0033) | MIT | active (executablebooks; release 2026) | De facto CommonMark parser for Python; already in the lock through development tools |
| phonenumbers | Parses and validates phone numbers, stores them as E.164 (ADR 0055) | Apache-2.0 | very active (follows every libphonenumber release, several a month) | Python port of Google's libphonenumber, the de-facto standard; pure Python, ships type stubs. Checked 2026-10-29 |
| certifi | CA bundle (via httpx) | MPL-2.0 | active | Exception: ADR 0003 |

Rejected: **authlib** (its httpx integration is deprecated and cannot be imported under
`filterwarnings = error`) and **joserfc** (well maintained, but not a de-facto standard). See
ADR 0013.

## Development (Python)

pytest, pytest-asyncio, pytest-cov, pytest-xdist (+ execnet), ruff, mypy, import-linter,
bandit, pip-audit, pip-licenses, mutmut: all active and standard in their field. They are never
shipped in the image.

pytest-xdist (MIT, pytest-dev; 3.8.0, 2025; execnet MIT, also pytest-dev) runs the test suite
on every core (`make test` passes `-n auto`): one process per core, the coverage of all workers
combined by pytest-cov. It is the pytest project's own plugin for this; there is no
alternative in common use.

## Documentation tooling (local only)

| Package | Purpose | License | Maintenance | Note |
|---|---|---|---|---|
| python-docx | Word version of the architecture plates (`make diagrams`, `scripts/diagrams/`) | MIT | active (1.2.0, 2025) | De facto library for .docx. Added per run with `uv run --with`; not in `uv.lock`, never in CI or the image |
| docx (npm) | Word version of the role manuals (`.claude/skills/role-manuals/scripts/build.mjs`) | MIT | active (9.15.3) | De facto library for writing .docx from JavaScript. Pinned in `.claude/skills/role-manuals/package.json` with its lockfile, installed with `npm ci --ignore-scripts`, tracked by Renovate; never in CI or the image |
| marked (npm) | Markdown parser of the role manuals' build (`build.mjs`) | MIT | active (15.0.12) | The most used Markdown parser for JavaScript. Pinned and installed like docx. CI's `npm audit` covers `e2e/` and `widget/` only; for this lockfile Renovate's OSV vulnerability alerts are the watch, as for every manifest it tracks |

`make diagrams` also calls the draw.io desktop app (Apache-2.0) and Chrome on the developer's
machine; neither is a dependency of the project.

The `role-manuals` skill captures, compares and prints to PDF with the Playwright of `e2e/` and
an installed Google Chrome, and runs its check in the project's own environment (`uv run`); it
adds no Python package.

## CI tooling

All kept current by Renovate (ADR 0051): GitHub Actions pinned by SHA, tool versions with a
`# renovate:` line. renovate (AGPL-3.0) runs only as `renovate-config-validator` through `npx`
in `make pins` and as the hosted Renovate app; it is never installed in the project or the
image. jscpd (MIT), vulture (MIT, run through `uvx` from `make deadcode`, never installed; ADR 0127), shellcheck (GPL-3.0, run as a separate binary through `shellcheck-py` (MIT) and
`uvx`, never linked),
gitleaks (MIT), semgrep (LGPL-2.1, CI container) likewise. publiccode-parser
(`publiccodeyml/libpubliccode`, EUPL-1.2, CI container) validates `publiccode.yml` (ADR 0054); it
is the standard's reference parser (`italia/publiccode-parser-go`, actively maintained by
Developers Italia) and is never part of the project or the image.

## Browser tests (npm, CI only)

@playwright/test, @axe-core/playwright (MPL-2.0, required by CLAUDE.md), lighthouse,
chrome-launcher: all active (ADR 0006).

| Package | Purpose | License | Maintenance | Note |
|---|---|---|---|---|
| allure-playwright 3.16.0 | Playwright reporter that writes Allure results for the release scenarios (`e2e/release/`, ADR 0147): labels, steps and the scenarios' own masked attachments | Apache-2.0 (checked in the package and its `allure-js-commons` 3.16.0, 2026-12-20) | very active (`allure-framework/allure-js`, Qameta Software; releases every few weeks, 3.16.0 checked 2026-12-20) | The de facto standard report format for test runs. Runs with `npm run release` only, never in CI's gates or the image. `detail: false`: Playwright's own steps, which name addresses, stay out |
| allure 3.34.1 | Allure Report 3: builds the report site with history from those results (`npm run release:report`) | Apache-2.0 (checked 2026-12-20; its `@allurereport/*` packages likewise) | very active (`allure-framework/allure3`, Qameta Software; releases weekly, 3.34.1 checked 2026-12-20) | Node only, no Java. Its pages load Google Tag Manager unasked: `release/scrub.mjs --trackers` takes the tag out and fails when one is left. Its update check is off under npm (`NO_UPDATE_NOTIFIER` in the Job) |

The two add transitive packages under MIT, ISC, BSD-2-Clause, BSD-3-Clause, BlueOak-1.0.0,
PSF-2.0 and `(MPL-2.0 OR Apache-2.0)` to `e2e/package-lock.json`, all on the allowed list or an
allowed choice; `npm audit` covers them with the rest of `e2e/`.

`e2e/package.json` overrides `glob` (14.0.3) and `minimatch` (11.0.3) since 2026-10-31. `npm audit`
(CI job *lockfile, audit, licenses*) began to fail on two moderate advisories,
GHSA-3g3m-2fjr-6pw4 (glob) and GHSA-g3hv-75wg-m249 (minimatch), reached through
lighthouse 13.6.0, @sentry/node and @sentry/bundler-plugins; only the patched majors fix them, and
`npm audit fix` would downgrade lighthouse. Both packages are by the same maintainer and
BlueOak-1.0.0/ISC, like before; the new transitive `@isaacs/nonrecursive-glob-match` and
`path-scurry` 3 are BlueOak-1.0.0 too. They run in CI only, and only to upload source maps in a
code path lighthouse does not use here. Remove the overrides when lighthouse ships with patched
dependencies (Renovate's weekly lock file maintenance will show it).

## Widget build (npm, CI and image build only)

| Package | Purpose | License | Maintenance | Note |
|---|---|---|---|---|
| esbuild | Bundles `widget/src/` (and its CSS as text) into one ES module, `widget/dist/openplanner-booking.js` (ADR 0035) | MIT | very active (releases monthly, 0.25.12 checked 2026-10-28) | De facto standard bundler; the stack names it (CLAUDE.md). Runs in the `widget` stage of the Dockerfile and in CI; never in the runtime image. `npm audit` in CI. The image build uses `node:22.20.0-bookworm-slim` (MIT) for that stage only |

The widget itself has no runtime dependencies: vanilla JavaScript, no framework.

## Vendored front-end file (the call page, ADR 0123)

| File | Purpose | License | Maintenance | Note |
|---|---|---|---|---|
| `app/web/static/vendor/webex/meetings.min.js` from the npm package `webex@3.13.0` (`umd/meetings.min.js`) | The browser SDK that runs the participant's call in the call page (ADR 0123) | `LicenseRef-Cisco-EULA`: the published package's LICENSE says "All contents are licensed under the Cisco EULA" (the npm metadata says "Cisco's General Terms", the source repository MIT). Not on the allowed list: an exception by ADR 0123, on the product owner's decision of 2026-12-19 that the SDK may be used and published in this repository and its images (point 18). `REUSE.toml` annotates the file with that licence, its text is `LICENSES/LicenseRef-Cisco-EULA.txt` | Cisco supports only the latest version and says an older one may stop working after about eighteen months; an upgrade at least once a year is part of running the product (ADR 0123, *Consequences*). Renovate reads the version through a custom manager in `renovate.json` and `make pins` checks that it does; the weekly `freshness` workflow fails when the package has a known advisory at the pinned version (`scripts/vendor_advisories.py`, the OSV database); the libraries bundled inside the file are in no scan of their own, so an advisory of one is seen only through the package `webex` | The first front-end library and an exception to the allowed list (ADR 0118 point 6). Committed and shipped in the image since ADR 0123 step 2b, unchanged from the package. Its version and its checksum (the version it was taken of and the SHA-256) are in `app/web/static/vendor/webex/manifest.json`, and `scripts/vendor.py` is the one reader. Gates in `tests/web/test_vendor.py`: at most 1.2 MB gzipped (3,660,209 bytes, 915,047 gzipped for 3.13.0) and a checksum of the pinned version that equals the file's, so a Renovate update of the version alone fails until the file and its checksum are replaced in the same change. Exempt from the 30 KB and 100 KB budgets of ADR 0118 point 7, from `jscpd` and from `semgrep` by its own path, so anything else in the vendor folder is still scanned (a supplier's code, not ours; `tests/web/test_vendor.py`). It carries about thirty dependencies of its own that a scan of our packages does not see; `scripts/vendor_sbom.py` adds it to the CycloneDX SBOM (npm package URL, version, checksum) in CI and in the publish action, so `grype` judges that version. The page loads it only after the participant's click (ADR 0123 point 5) |

## Containers (production)

| Image | Purpose | License | Maintenance | Note |
|---|---|---|---|---|
| registry.k8s.io/kubectl (official image) | The cluster updater's `kubectl` (ADR 0114 point 12), mounted read-only as an image volume; the binary only, nothing of it runs in the application | Apache-2.0 | very active (Kubernetes SIG Release, a patch release every month) | Pinned by tag and digest in `deploy/helm/openplanner/values.yaml` (`updater.kubectl`), kept at the cluster's minor; Renovate's helm-values manager tracks it. Checked 2026-12-18 |
| ghcr.io/sigstore/cosign/cosign (official image) | The cluster updater's signature check (ADR 0006, ADR 0114 point 12), mounted read-only as an image volume | Apache-2.0 | very active (OpenSSF) | Same as the host package below, here as the project's own image; pinned by tag and digest (`updater.cosign`), tracked by Renovate's helm-values manager. Checked 2026-12-18 |
| caddy, caddy builder (official images) | TLS proxy with automatic ACME certificates and renewal (`--profile tls`) | Apache-2.0 | very active (release every few months, Go stdlib TLS) | ADR 0030; checked 2026-10-26. Own image in `deploy/proxy/` (Caddy rebuilt with current Go, see the Dockerfile), built, scanned, signed and attested in CI as `ghcr.io/<owner>/<repo>-proxy` (ADR 0064 step 2); hosts pull it, never build it |
| coraza-caddy, Coraza, coraza-coreruleset (OWASP Core Rule Set) | The proxy's WAF (ADR 0129 step 4): the Caddy module, the engine and the rules, compiled into the proxy image by xcaddy; pinned in `deploy/proxy/waflog/go.mod` (Renovate `gomod`) | Apache-2.0 | very active (OWASP projects; CRS releases monthly, Coraza several a year) | checked 2026-12-20. Transitive: libinjection-go (BSD-3-Clause), mergefs (Apache-2.0), aho-corasick, gjson, match, pretty (MIT), ocsf-schema-golang (Apache-2.0), binaryregexp (BSD-3-Clause); through coraza-caddy also go-json, jsonschema, go-i18n (MIT), go-urlpattern, messageformat, makeplural (BSD), whatwg-url and mage (Apache-2.0). Only in the proxy image, never in `web` or `worker`; the own module `deploy/proxy/waflog` (the log encoder) is EUPL-1.2 like the rest of the repository |

## Host packages (installed by `scripts/install.sh`)

Programs on the host that the installer and the host updater run; nothing of them is linked into
or shipped with the image. Kept at their newest version on every installer run, except the
engine (`docs/install.md`). Checked 2026-10-29.

| Package | Purpose | Source | License | Maintenance |
|---|---|---|---|---|
| Docker Engine (`docker-ce`, or Ubuntu's `docker.io`) | runs the containers | Docker's apt repository (key pinned by fingerprint), or Ubuntu | Apache-2.0 | very active |
| Docker Compose plugin (`docker-compose-plugin` / `docker-compose-v2`) | the stack; 2.24+ for `env_file` with `required` | same as the engine | Apache-2.0 | very active |
| cosign | verifies release images before they run (ADR 0006, 0029) | `sigstore/cosign` GitHub releases, `.deb` checked against `cosign_checksums.txt` | Apache-2.0 | very active (OpenSSF) |
| curl, ca-certificates | release checks, health checks, downloads | Ubuntu | curl (MIT-style), MPL-2.0 | very active |
| util-linux (`flock`), gnupg | one updater run at a time; checking Docker's release key | Ubuntu | GPL-2.0+, GPL-3.0+ | very active; OS tools run as separate programs, not linked |

## Containers (development only)

| Image | Purpose | License |
|---|---|---|
| axllent/mailpit | Catch outgoing mail; on the test cluster also the mailbox of the release scenarios (`manifests/mailpit.yaml`, ADR 0147), the same version, pinned by digest | MIT |
| quay.io/keycloak/keycloak | OIDC provider standing in for PingFederate | Apache-2.0 |
| ghcr.io/openbao/openbao | A secret store of our own for tests: KV version 2 and the Transit engine (ADR 0134 step 2b, ADR 0133 step 2b) | MPL-2.0 |
| mcr.microsoft.com/playwright | The release scenarios' Job on the test cluster (ADR 0147): Playwright's browsers in the version of `e2e/package.json`, pinned by digest, moved by Renovate with `@playwright/test` | Apache-2.0 |

**OpenBao** (`ghcr.io/openbao/openbao`, MPL-2.0) is the open-source fork of HashiCorp Vault (from its
last MPL-licensed release), developed under the Linux Foundation (OpenSSF). It is here because the
Vault KV v2 adapter and the resolver of ADR 0134 and the Transit adapter of ADR 0133 must be
tested against a real store of the shape customers run: Vault or OpenBao. **Why a separate service
and not a dependency:** it is a server, run in its own container under the compose profile
`secret-store` (`deploy/secret-store/`) and on the test cluster
(`deploy/kubernetes/transip-test/secret-store/`); no Python package, no client library (the adapters
speak its HTTP API through `httpx`, ADR 0134 point 13), no line of it in the application image, and
nothing of it in the production shape, so `scripts/check-licenses.sh` and the licence list of
CLAUDE.md are untouched. MPL-2.0 is file-level copyleft and we neither modify nor link it; the
image is used as published. **Maintenance
check, 2026-12-20:** the registry lists 2.7.4 as the newest 2.x release, in a line of minor
releases (2.6.x to 2.7.x) that continues; it speaks the Vault KV v2 and Transit API that the
adapters need. Pinned by tag and digest in `docker-compose.yml` and in the cluster manifest, and
moved together by Renovate (one group, `renovate.json`). The static seal and the one-node raft storage are
test choices: a production store is the customer's own, and this image is never offered as one.
