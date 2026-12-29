# Security policy

## Reporting a vulnerability

Please do not open a public issue. [Report a vulnerability privately through
GitHub](https://github.com/3Corners-Labs/OpenPlanner/security/advisories/new) (the repository's
*Security* tab, *Report a vulnerability*; ADR 0150); only the maintainers see the report. Or
report it to the security contact of the operating organisation (to be published in
`/.well-known/security.txt` before go-live; see open point O10 in `docs/HANDOVER.md`). Include
steps to reproduce and the affected version.
We acknowledge within 5 working days.

## Supported versions

Until the first production release (1.0.0) only the latest released version receives security
fixes. From 1.0.0 the newest minor and the one before it do (ADR 0116); a longer window is an
extended maintenance line, agreed per installation. Security fixes are never behind a payment:
they are on `main` and on every supported line, and free for everyone.
Security fixes are released on the day they are merged (ADR 0052); `/admin/updates` shows the
running version and commit, and `git tag --contains <commit>` tells which releases hold a fix.

## Evidence for an audit

Where each measure behind the ASVS 5.0.0 level 2 audit of 1 November 2026 sits, and what is still open, is in `docs/asvs.md`. The checklists for what only the client's identity provider, host, Cisco or data controller can show are in `docs/assurance/`. Neither is a certificate.

## What CI checks

Every pull request: ruff (incl. bandit rules), mypy `--strict`, import-linter, bandit,
semgrep (`p/python`, `p/owasp-top-ten`, `p/secrets` and repo rules), pip-audit,
license allow-list, gitleaks, shellcheck (host scripts), Alembic up/down, copy-paste
detection (jscpd) and `npm audit` on the test tooling.

Before every merge, in the merge queue (ADR 0058; on a pull request only with the label
`ci:full` or into a maintenance line `release/X.Y`): hadolint, trivy (image CVEs and misconfiguration), schemathesis against the
OpenAPI spec, CycloneDX SBOM scanned with grype, the authorisation matrix sweeps, and
Playwright with axe-core (the WCAG 2.2 A and AA rules) and Lighthouse on every public page.

On merge to `main`: OWASP ZAP baseline scan, mutation testing of the modules that
guard rights, personal data, capacity and deadlines (each ≥ 90%, ADR 0152), image
pushed to GHCR, signed keyless with cosign and SBOM attested (`docs/runbook.md` shows how to
verify). Every release (`vX.Y.Z`, patches included) is also pushed to public packages
(`ghcr.io/<owner>/<repo>-public` and `-proxy-public`), so anyone can verify it without an
account (ADR 0108, 0116 point 10); release candidates stay private.

A pull request from a fork never merges on green: the product owner reads it and approves
exactly its head commit first, and again after every push to it; its workflows wait for a
maintainer before they run (ADR 0150). GitHub refuses a workflow run that uses an action not pinned to a full commit SHA.

Weekly: Renovate dependency updates. A fix that Renovate knows for a vulnerability in a Python
package, or in an npm or Go package we use directly, is proposed at any time, without waiting for
the weekly round. Indirect npm packages follow with the weekly update of the lock file. Base images,
and tools pinned by image tag or GitHub release, have no such feed and come weekly; the daily scan
below finds what is known about the published app and proxy images meanwhile. Every pinned
version is tracked by Renovate (`make pins`), deprecation warnings fail CI, and a weekly
`freshness` workflow fails when Renovate stops running (ADR 0051). OpenSSF Scorecard measures how
the repository is set up (pinned actions, workflow permissions, branch rules, signed releases);
the maintainers read its findings in the Security tab. It is a measurement, not an audit.

Weekly as well: the register of attacks (`docs/attacks/`) is compared with the lists of MITRE and
OWASP it is counted against, and names the attacks somebody has to try again (ADR 0163).

Daily: the published images are scanned again, without the CI filters that pass a vulnerability
with no fixed release, and every finding is ranked by CISA's Known Exploited Vulnerabilities
catalogue, its EPSS score, its severity and whether a fix exists (ADR 0155). We aim to answer a
known-exploited vulnerability the same day, a likely or unfixable severe one within 7 days and
another high one within 30 days. An exception is recorded with its reason and end date; today that
is two findings in the search module of SQLite, which OpenPlanner does not use (ADR 0157).

The image runs as a non-root user (uid 10001) with a read-only root filesystem; only the data
volume is writable.
