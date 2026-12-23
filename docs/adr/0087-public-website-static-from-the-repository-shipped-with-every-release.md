# 0087. The public website: static, built from the repository, shipped with every release

Status: accepted (2026-10-31, `po:approved` on #271 and #285), requested by the product owner. Partly built: steps 1, 2, 3, 3a and 5 are on `main` (#285, #289, #313, the trust page of point 12 in #1241, and step 2 in the PR named in *Build status*); the site is live on TransIP and deployed by the release (ADR 0113). What is left of step 4 is host work by an administrator: the removal of the unused GitHub Pages settings (HSTS is sent since the deploy of `v0.7.0`); see *Build status*.
Points 4 and 9 superseded, points 3 and 5 amended, by ADR 0110 (2026-11-02): the release list is also read live from GitHub, the roadmap lists no ADRs, a missing deploy configuration fails. Points 5 and 6 were superseded by ADR 0111 (GitHub Pages) the same day, which ADR 0113 partly withdraws: TransIP stays, deployed by the git push of points 5 and 6 at minor and major releases only.
Step 3a is merged (#313). Note (2026-11-01 review): the *Settings* section's reference to
"point 9" for the accessibility targets means point 11.

## Context

OpenPlanner has a README, a handover document and eighty-odd ADRs, and no place that tells a
visitor in two minutes what it is, what it does, which Webex products it connects to and how to
get it. The product owner wants a modern public website at `openplanner.nl`: the story, the
functions, the key features, enterprise readiness, the open-source licence and the community,
with dynamic interaction, a moving impression of the user interface, and the current release
on it. It is hosted on a TransIP web hosting package, apart from the application, which deploys
what is pushed to its git repository (`openplannernl@openps.ssh.transip.me:auto.git`). It is driven
from Git: the repository is the source, GitHub Actions builds and publishes it, and a release
updates it.

Constraints that shaped the answer: the site may set **no cookies** and may send nothing about
the visitor to a third party; it must meet the same accessibility target as the product
(WCAG 2.2 AA, keyboard, reduced motion); and it must not grow a second stack next to the one
of CLAUDE.md. The repository already has Jinja2, Python and a release workflow; the product
already has a design language (ADR 0060 mark, ADR 0020 tokens, NL Design System defaults).

## Decision

1. **One source, in this repository.** The website lives in `site/`: `site/content/{nl,en}.json`
   (every visible text and list, Dutch default and English, keyed like the product's
   catalogues), `site/templates/` (Jinja2, one layout), `site/static/` (one stylesheet, one
   script, images). No framework, no bundler, no package manager: HTML5, CSS with custom
   properties and `light-dark()`, and vanilla JavaScript as progressive enhancement. The page
   works without JavaScript; JavaScript adds the interactive booking demo, the animated tour,
   scroll reveals and nothing else.
2. **A tested build script renders it.** `scripts/build_site.py` renders every locale into
   `site/dist/` (`/` is Dutch, `/en/` is English, linked with `hreflang`), copies the static
   files and the brand mark from `app/web/static/brand/` (one source for the logo, ADR 0060),
   and bakes the release data in. `make site` runs it; `tests/scripts/test_build_site.py` builds
   it and checks the rules below. The output is plain files that any web server serves.
3. **The language is the URL, not a cookie.** `/` and `/en/` are two trees; the switch is a
   link. No cookie, no `localStorage`, no analytics, no fonts or scripts from another origin,
   no embedded players. The page carries a `Content-Security-Policy` meta tag of
   `default-src 'self'` with `img-src 'self' data:` and `media-src 'self'`. The test fails on an
   external `src`, on `document.cookie` or on web storage in the site's script. The server
   keeps its own access log; that is the host's concern, not the site's.
4. **Release data is baked at build time, never fetched by the visitor's browser.** The
   workflow reads the newest hundred releases and, separately, `releases/latest` (so the last
   stable release is found however many candidates came after it) with `gh api` and hands the
   JSON to the build; the site shows the latest release, the latest release candidate and the
   last five entries with their dates and links to GitHub. On a merge to `main` the job waits
   for the candidate job, so the candidate that merge made is on the page. A call to `api.github.com` from the visitor's browser would hand
   their IP address to GitHub, which point 3 forbids. Without release data (a local build) the
   section links to the releases page.
5. **The release train publishes it.** `main.yml` gets a job `site`: on every merge to `main`
   (after the candidate job) and on every release tag (after `publish`) it builds the site,
   attaches `site-<version>.tar.gz` to the release the tag made (so every release carries the
   website that described it), and deploys by a `git push` to the web host's repository:
   clone, replace the site files with the build, commit `site: <ref> <commit>`, push. The
   host's repository holds every deployed version, so a rollback is a revert. Without the
   remote and the key the job only builds and uploads the artifact, so a fork and a pull
   request never deploy. The candidate job itself does not deploy.
6. **The deployment target lives in the forge, not in the application.** The remote, the
   host's key lines and the optional folder and branch are variables, the private key a
   secret, all in a GitHub environment `website` so only this job on `main` reads them. The
   key is a deploy-only key on the TransIP package; `docs/runbook.md` says how to rotate it
   and lists the host key fingerprints to check.
7. **The moving impression comes from the product itself.** Step 1 ships an animated tour as
   an HTML and CSS scene in the product's design language: the participant picks a time, the
   Webex meeting is made, the work item lands in the contact center queue, the agent joins.
   Step 3 adds a recorded walkthrough of the real interface: at every release tag a Playwright
   spec plays one story against the release's own code with the seeded demo (the participant
   books, confirms, moves, tries the video and joins; the team signs in, sees groups and
   staffing, sets the own queue, follows the agenda and picks the call up). The simulator stands
   in for Webex and the contact center in a context that is not recorded; the recording hides
   the test-environment bar and nothing else. The release carries `tour.webm`, a poster and
   captions in nl and en (`<track kind="captions">`), and a still of each main chapter
   (`tour-<chapter>.jpg`); the site shows the newest recording with its version and date and,
   under it, the stills as a gallery of the real screens captioned with the chapter's text, and
   says so plainly while there is none. The animation never plays
   when `prefers-reduced-motion: reduce` is set and the video never autoplays; both have a
   visible play and pause control, and the static poster is the fallback (WCAG 2.2.2, 2.3.1).
8. **The integrations are named, with Webex Meetings as the heart.** The site has an
   integrations section that draws the product in the middle and the systems around it:
   Webex Meetings (every appointment is a meeting; the participant joins from the browser),
   Webex Contact Center (the call becomes a work item in the team's queue, ADR 0018; "talk
   now", ADR 0019), Webex Messaging (alerts to administrators through a bot, ADR 0082),
   the organisation's identity provider (OIDC, ADR 0013 and 0083), email and SMS (ADR 0022),
   and the machine API for contact-center bots (ADR 0023). Every claim links to the ADR or the
   document that backs it; the site states what is built, not what is planned, unless marked
   "on the roadmap" (the Build status tables are the source).
9. **The roadmap is the open ADR steps on GitHub.** Every open row of a *Build status* table
   is an issue labelled `adr:NNNN` (ADR 0078). The build groups the open issues by decision,
   takes each title from `docs/adr/`, and links to the decision and to its open issues. No
   hand-written roadmap: closing an issue by merging the step takes it off the site at the
   next build.
10. **A standard is named only with its evidence and its state.** The section *Quality and
    standards* lists each standard with what it means, a state (`tested in CI`, `built in`,
    `partly`, `planned`) and a link into the repository. What is not done says so: the manual
    screen-reader audit, the penetration test, the listing on developer.overheid.nl, the TLS
    check of ADR 0086.
    A test fails when a repository link on the site points at a file that does not exist.
11. **Same bar as the product.** The site is checked for keyboard operation, `axe-core` with
   zero violations and Lighthouse accessibility ≥ 95 in both locales, added to the Playwright
   lane as step 2; `e2e/pages.json` gains the site's pages served from `site/dist/` by a static
   server. Until then the structural test of point 2 guards `lang`, `alt`, headings, labels
   and the CSP.

12. **A trust page gathers the evidence per topic (step 5, amends point 10).** Point 10's
    table on the main page became, with the redesign of 2026-12-23, a short section *Wat er
    gebouwd is, en hoe het getest wordt*. A page of its own, `/vertrouwen/` and `/en/trust/`,
    holds the detail for whoever has to judge OpenPlanner against their own framework: per
    topic (accessibility, personal data, sign-in, audit and logging, supply chain, reporting a
    vulnerability, penetration test, hosting) **what is built**, **how it is tested** (the
    test, pipeline or document that shows it, linked into the repository) and **what is not
    done yet** (for example the manual screen-reader passes of `docs/a11y-audit.md`, the
    external penetration test, a `security.txt` on the installation), with the sources:
    `docs/dataflow.md`, `docs/threat-model.md`, `SECURITY.md`, `docs/asvs.md`, the checklists
    of `docs/assurance/` and the SBOMs on the release page. Rules for the page:
    - **No claim of conformity.** The page names no norm as something OpenPlanner meets,
      follows or is certified for (WCAG, AVG/GDPR, BIO, NCSC, ISO, ASVS). A norm is named only
      where it describes the tool or the evidence (the axe-core rules a test runs, the ASVS
      IDs a document maps), and the page says once, at its top, that it describes facts and
      that the reader judges the fit with their own framework. A test fails on the phrases
      that claim conformity ("voldoet aan", "conform", "compliant", "certified" and their
      kin) in the page's texts.
    - **Every topic has all three parts.** A topic without a "not done yet" says so in words
      ("nothing open that we know of"), never by leaving the list out; a test fails on a topic
      without evidence links or without that list.
    - **Every repository link exists** (the test of point 10 reads the page's texts too).
    - It is a page of the same site: the same layout, CSP, no cookie, no script of its own
      (the page needs none), the same accessibility checks of step 2 in `e2e/site.ts`, and a
      place in the sitemap, in `llms.txt` and in the footer; the main page's section links to
      it.

## Settings

None in the application: the website is outside it (point 6).

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `SITE_DEPLOY_REMOTE`, `SITE_DEPLOY_KNOWN_HOSTS`, `SITE_DEPLOY_DIR`, `SITE_DEPLOY_BRANCH` | B deployment (forge variables) | unset (build only); dir empty; branch `main` for an empty repository | dir relative, no `..` | repository admin | Environment `website` |
| `SITE_DEPLOY_KEY` | B deployment (forge secret) | unset (build only) | – | repository admin | Deploy-only key on the TransIP package |

**Fixed on purpose:** no cookies, no third-party requests, the CSP of point 3 (privacy by
design, not a tunable), the two locales `nl` and `en` (a third is a content PR), and the
accessibility targets of point 9.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #271, #285 | merged |
| 1 | `site/` (content nl/en, templates, stylesheet, script, animated tour in two tracks of six scenes, interactive demo, integrations, standards, roadmap from the ADR issues), `scripts/build_site.py`, `make site`, structural test, the `site` job with artifact and a git-push deploy to TransIP | #271, #285 | merged |
| 2 | The site's pages in the Playwright lane: `e2e/tests/site.spec.ts` (axe at rest, with the live release list and with the demo finished, keyboard walk of the skip link, the demo and the tour, reduced motion, 320 px reflow, no cookie or storage and no third origin, in nl and en, in all three browsers), `e2e/host/serve-site.mjs` serving `site/dist`, `e2e/site.ts`, the site's two pages in `e2e/scripts/lighthouse.mjs` (score ≥ 95), the build step and mounts in the `e2e-browser` job of `ci.yml`. The pages sit in `e2e/site.ts`, not in `e2e/pages.json`: they are on another origin and their language is the path, not `?lang=` (point 3). It found three defects, fixed with it: the demo's day buttons did not contain their visible text in their name (WCAG 2.5.3), the tour's play button stayed visible under reduced motion (`.btn` overrode `hidden`), and the heading `.sub`, white for the dark band, was white on the light releases section too (ADR 0116 step 9; the scan runs in light and dark colours) | #968 | merged |
| 3 | Recorded walkthrough of the real interface at release time (`e2e/tour/`, `.github/workflows/tour.yml`, `.github/actions/e2e-stack`, `tour.webm`, poster, captions nl/en, the newest recording on the page) | #289 | merged; first recording on `v0.4.0-rc.86` (dispatched) |
| 3a | Stills of the main chapters as a gallery of the real screens, and the architecture plate (who uses it, the server, the systems around it, what goes where) in the enterprise section | #313 | merged 2026-11-01 |
| 4 | TransIP: deploy key on the package, environment `website` with the remote, DNS for `openplanner.nl` and `www`, HTTPS and the response headers (HSTS, CSP, Referrer-Policy) in `.htaccess` (host work) | | planned (partly done 2026-12-19): the environment `website` holds its variables and key, the release deploy ran green on `v0.6.0`, HTTPS answers and `http://` redirects, the headers carry CSP, Referrer-Policy, nosniff and frame options. `Strict-Transport-Security` is sent since the release deploy of `v0.7.0` (2026-12-23, one year, from `site/root/.htaccess` of ADR 0113 step 4b). Open: removing the environment `github-pages` and the Pages settings that ADR 0111 left (an administrator, ADR 0113 step 4c) |
| 5 | The trust page (point 12): `site/templates/trust.html`, the texts under `trust` in `site/content/{nl,en}.json`, the link from the main page's built-and-tested section and from the footer, the page in the sitemap and `llms.txt`. With it, the pages beside the main page share one frame (`site/templates/_page.html`) with one head (`_page_head.html`, one copy of the policy), the pages beside it one register (`PAGES` in `scripts/build_site.py`, which also gives the other language's address); one test holds every built page to the site's rules (`test_every_page_keeps_the_sites_rules`). Checks: `tests/scripts/test_build_site_trust.py` (three parts per topic, no phrase that claims conformity), `e2e/tests/site-trust.spec.ts` with the shared steps of `e2e/site-steps.ts`, the page in `e2e/site.ts` and Lighthouse | #1241 | merged |

## Consequences

- A new top-level directory `site/` and a build script; no dependency (Jinja2 and httpx are
  in the lock already; the build uses Jinja2 only).
- `main.yml` gains the job `site` with `contents: write` for the release asset and
  `issues: read` for the roadmap; the deploy step runs in the environment `website`.
- `docs/runbook.md` gains a section on the website: where it is hosted, how it is deployed,
  how to rotate the deploy key, how to roll back (a revert in the host's repository).
- `README.md` links to the website. `docs/architecture.md` does not change: the site is not
  part of the running system and reads nothing from it.
- Threat model: the site is static and takes no input, so no new abuse case; the deploy key
  is a new secret (`docs/threat-model.md`, secrets table).
- The product's texts stay the source for the words on the site: "participant", "agent" per
  ADR 0077; the site uses the same words for the people it addresses as the product does.
