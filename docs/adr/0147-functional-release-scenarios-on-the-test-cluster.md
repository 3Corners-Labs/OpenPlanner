# 0147. Functional release scenarios on the test cluster, after every update

Status: proposed (2026-12-20), requested by the product owner in the conversation of
2026-12-20, who accepted the five choices of point 1 to 5. Partly built: steps 0 and 1 (the
suite with A1, A2, A5 and V1, Mailpit, the reports volume and the Job, started by hand) come in
the pull request that adds this ADR (ADR 0119); steps 2 to 7 are not built; see *Build status*. Extends ADR 0058 (the quality
gates), ADR 0059 (a candidate per merge, the test host on `rc`) and the cluster updater of
`docs/kubernetes.md`. Leaves the release checklist's walk-through by a person
(`docs/release-checklist.md`, A) as it is until step 4 replaces its booking part.

## Context

The gates of ADR 0058 run on a local stack with fakes for every provider: no real Webex, no real
contact center, no real mail. Whether a release candidate works end to end on a real
installation was checked by hand, by a person, now and then. On 2026-12-20 the real meeting of
ADR 0123 step 8b waited for a person, a free slot and a sign-in, and the test cluster had been
stuck on an older candidate for days without anyone noticing.

The product owner asked for functional scenarios that repeat automatically per release candidate
and per release, in which the machine plays both sides: the participant (books, receives the
mail, confirms, moves, cancels, joins the call) and the staff member (portal, agenda, admits,
takes the call), across every queue and flow form the product supports. The report should look
like a test manager's: scenarios grouped by feature, a result per version and a history that
shows since which candidate something fails. Existing tools should be reused, not rebuilt.

Constraints: no real personal data, no booking-link token, password or participant value in
evidence (CLAUDE.md, *Privacy rules*); test credentials never in the repository; licences from
the allowed list (CLAUDE.md, *Security baseline*); the test cluster is reachable from the
internet, its mail capture and its reports must not be.

## Decision

1. **A test organisation of its own on the test cluster.** The scenarios run in an organisation
   `regressie` with one service per queue or flow form under test. The demo and showcase
   organisations are never touched. Every participant is made up for the run
   (`regressie.<run>@example.org`, a reserved domain, and a first name `Proefdeelnemer`);
   its appointments are deleted by the ordinary purge (ADR 0102). The staff members are test
   accounts of the bundled identity provider in that organisation only, a planner and a staff
   member; their passwords (and a TOTP secret where the realm asks for one) live in a Kubernetes
   Secret of the cluster, never in the repository, a log or a report.
2. **Mail is caught inside the cluster.** A Mailpit runs in the cluster as a `ClusterIP` service
   without an ingress, and the email channel of `regressie` points at it. Other organisations
   mail as before. Mailpit keeps at most a bounded number of messages, so it never grows.
3. **The suite is Playwright, the report is Allure.** The scenarios are Playwright tests under
   `e2e/release/`, reusing the helpers of `e2e/` and of the `verify-openplanner` skill (slot
   picker, Mailpit client, masking of tokens and participant values in screenshots and text).
   Each scenario is one test with steps (`test.step`), tags by phase and kind (`@phase1`, `@mail`,
   `@video`, `@contact-center`) and Allure labels (epic, feature, story, the version under test).
   Allure Report 3 with `allure-playwright` (both Apache-2.0, Node, no Java) builds the report
   and keeps the history per version. Playwright's own HTML report stays for a single run.
4. **The suite runs inside the cluster, after every update.** A Kubernetes Job with the
   Playwright image runs the suite against the installation's own address and reaches Mailpit
   over the cluster network. The cluster updater starts it after an update that succeeded (step
   2) and an operator can start it by hand at any time. Nothing outside the cluster needs a
   kubeconfig, and Mailpit is never exposed. The Job fails when a scenario fails, so the
   cluster's own job history shows it too.
5. **The report is for the superuser, behind `/qa/`.** The Allure site of the last runs lies on a
   volume of the cluster and is served by the installation at `/qa/` to a superuser only, behind
   the ordinary login and a permission of its own in the matrix (step 3). It is never public: it
   shows screenshots of pages, even with every participant value masked.
6. **A fixed Webex test host for the lobby.** Only a host can admit a participant from the lobby.
   For the scenarios with a lobby (video with lobby, own queue) a Webex test user is the fixed
   host: the product owner authorises it once through an OAuth integration, the refresh token
   lives in the cluster's Secret, and the staff side runs as a second Webex SDK client in a
   headless page that admits the participant (step 6). Until then the trial call, which has no
   lobby (ADR 0071), covers the technical path of the call page with the real SDK and a real
   meeting.
7. **What stays a person's work.** The screen reader passes (NVDA with Firefox, VoiceOver with
   Safari) and the real phones (ADR 0123 steps 8b and 9) stay manual. Keyboard-only, axe, 400 %
   zoom and forced colours on the real call page are in the suite.
8. **The catalogue.** `docs/release-scenarios.md` lists every scenario with its two roles and
   what counts as passed, and says which step built it. Phase 1 covers the appointment: book,
   confirm by mail, not confirmed (reminders and lapse), move, cancel by the participant and by
   the staff member, reminders, limits, language, the trial call and the video call with lobby.
   Phase 2 covers the queue and flow forms: the direct call (ADR 0072), the own queue (ADR 0043),
   the calendar invitation, the contact-center task (ADR 0018), the conversation task (ADR 0123),
   the choice between flows and the request without an appointment (ADR 0121), the emergency
   closure (ADR 0024) and the retention (the next nightly run sees yesterday's fields deleted).
   Time-bound scenarios do not move a clock: the services of `regressie` take the shortest
   periods their bounds allow (class D, ADR 0042) and the scenario books just past them.

## Settings

None in the application. The suite reads its target, organisation and credentials from the
Job's environment and Secret, not from `Settings`. The periods that the time-bound scenarios
need are existing class D settings of the `regressie` services, set within their bounds. The
updater's switch to start the Job after an update is a value of the cluster's deployment
(step 2), not an application setting.

**Fixed on purpose:** the made-up participant (reserved domain `example.org`), the masking of
tokens and participant values in evidence, and that the report is never public.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1129 | merged |
| 1 | Suite under `e2e/release/` with Allure; Mailpit, report volume and Job for the test cluster; catalogue `docs/release-scenarios.md`; scenarios book (A1), confirm (A2), cancel by participant (A5) and trial call on the call page (V1); started by hand | #1129 | merged |
| 2 | The cluster updater starts the Job after a successful update | | planned |
| 3 | `/qa/` serves the report to the superuser, with its own permission | | planned |
| 4 | The rest of phase 1: not confirmed, move, cancel by staff, reminders, limits, language; the release checklist's booking walk-through points at the report | | planned |
| 5 | Phase 2 forms: direct call, own queue, calendar invitation, flows, request without appointment, closure | | planned |
| 6 | Webex test host: video with lobby and own queue; contact-center and conversation task | | planned |
| 7 | Retention check and the nightly run | | planned |

## Consequences

- A release candidate on the test cluster gets a functional verdict without a person, within
  minutes of its update, with evidence per scenario and the history per version.
- The test cluster carries one organisation more, a Mailpit, a volume for reports and a Job;
  they do not exist on other installations.
- A failing scenario can be the cluster (a provider down, a slow node) rather than the code; the
  report's categories separate a provider failure from a product failure, and a rerun by hand
  tells them apart.
- New dependencies of the e2e tooling (`allure-playwright`, `allure`), reviewed in
  `docs/dependencies.md`; nothing is added to the image.
