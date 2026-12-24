# 0154. The website can be published from main by hand

Status: accepted (2026-12-24), decided by the product owner in the conversation of
2026-12-24. Partly built: steps 0 and 1 in the PR that adds it; step 2 is configuration in
GitHub by a repository administrator. Amends ADR 0113 point 3 (patch releases and merges do
not deploy) and point 5 (the environment `website` accepts release tags only); every other
point of ADR 0113 stays, the deploy at every `vX.Y.0` included.

## Context

Under ADR 0113 openplanner.nl changes only at a minor or major release. That ties the
website to the product's version: a new design, logo or text on `main` waits until the next
`vX.Y.0`, and a patch release cannot carry it, because the website's own changes are `feat`
commits that make the next release a minor (ADR 0052 point 2), and because a patch does not
deploy. In December 2026 the redesigned website, the chosen logo, the trust page and the
phone layout were on `main` while v0.8.0 was planned with other content, and the live site
still showed the old design.

The website is not part of the product an operator runs: the application never reads from
it, and it never calls the application (ADR 0087). Its release list is read live (ADR 0110).
Publishing it between releases therefore changes nothing for an installation.

## Decision

1. **A hand-started workflow publishes `main`.** `.github/workflows/site.yml` (*Actions →
   publish website → Run workflow*) builds the site from the commit at the head of `main` and
   deploys it with `scripts/deploy-site.sh`, as the job `deploy-site` of `main.yml` does. One
   publish runs at a time. A person starts it; no merge, schedule or other workflow does.
2. **Only `main` can publish.** Both jobs of `site.yml` refuse any other branch, and the
   environment `website` accepts the branch `main` and the tags `v*.*.*` only. `main` takes
   only reviewed, merged commits (the ruleset `main` and the merge queue), so a hand publish
   can never push code that is not on `main`. A pull request, a fork or another branch still
   never deploys.
3. **One build recipe.** `scripts/site-ci-build.sh` fetches the releases for the page,
   downloads the newest recorded walkthrough and builds the site. The job `site` of
   `main.yml` and `site.yml` both call it, so a hand publish and a release publish build the
   same page from the same commit.
4. **The release keeps publishing.** `deploy-site` still runs at every `vX.Y.0`, so a minor
   or major release always puts its own site live (ADR 0113 points 2 and 7). A hand publish
   between two releases is replaced by the next release's.
5. **The guardrail baseline says so.** `.github/guardrails.json` lists `website` with
   `branch:main` and `tag:v*.*.*`, so the hourly audit (ADR 0109) reports any other change to
   the environment.

## Settings

None in the application. The workflow uses the variables and the secret of the environment
`website` that ADR 0113 lists; they are the forge's, not the application's, so no class A–D.

**Fixed on purpose:** the branch `main` as the only branch that can publish, and the start by
hand (no automatic deploy on merge: every merge would then hold the deploy key).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR | #1243 | merged |
| 1 | `site.yml`, `scripts/site-ci-build.sh` used by `main.yml` and `site.yml`, `branch:main` in the guardrail baseline, tests, runbook and threat model | #1243 | merged |
| 2 | The branch `main` added to the deployment branches of the environment `website` (an administrator), then the first hand publish | | planned |

## Consequences

- The site can follow `main` without a release. The deploy key is now reachable from a
  workflow started on `main`, not only from a release tag; the threat model says so.
- The runbook describes the hand publish next to the release publish.
- Until step 2 the environment refuses the deploy job of `site.yml`, so its run is red and the
  live site does not change.
