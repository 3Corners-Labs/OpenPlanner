# 0139. The chain says why, and a group that cannot call takes no video bookings

Status: accepted (2026-12-20), requested by the product owner in the conversation of
2026-12-20. Built: steps 0 and 1 are merged (#1023), step 2 (#1145) is merged, step 3 is built in
#1176, step 4 in #1177 and step 5 in #1179; see *Build status*.

This ADR extends:
- ADR 0065, the group check and its probe meeting;
- ADR 0068, the booking page's jobs and its retry;
- ADR 0047 §5, the readiness checklist of a group;
- ADR 0131, the Webex connection per organisation.

## Context

On 2026-12-19 a test booking on the beta environment was accepted, confirmed by email, and got
no meeting. The join page said "being prepared" for as long as anyone looked. Nobody could say
why, because:

1. **The reason is not recorded.** `CallService.ensure_meeting` returns quietly when the group
   has no Webex host, when the booking's flow has no video, or when neither the organisation's
   connection nor the installation's Service App exists. The job succeeds, nothing lands on the
   timeline, and the booking page shows an empty cell.
2. **The checks need a person.** The group check (ADR 0065), the readiness checklist (ADR 0047)
   and the worker check (ADR 0068) are admin screens. A session of Claude, a monitor or a
   release step cannot read them.
3. **A broken chain does not stop bookings.** The checklist counts a failed connection check as
   "missing", but only the admin portal reads it. The public page and the booking route offer
   times and accept bookings for a group whose video does not work, so a participant gets a
   confirmed appointment that cannot take place as promised.
4. **No run covers the whole flow on a real environment.** The Playwright suite runs the
   journey against the simulator (ADR 0071, 0076). Nothing books, confirms, reads the meeting
   and follows the join link on beta or on the test host, so a step such as ADR 0075 step 3
   stays a manual check.

## Decision

### 1. Say why a booking has no meeting (step 1)

1. `app.domain.meeting_gap.meeting_gap` returns, for an active booking without a meeting, one
   stable code: `not_a_video_call`, `no_video_host`, `no_provider`, `job_pending`,
   `job_failed`, `job_done_without_meeting` or `no_job`; and `None` for a booking that has a
   meeting, does not go ahead, or was purged. It is pure: the caller passes the facts (the flow
   has video, a provider exists for the organisation, the booking's jobs).
2. A code asks for action unless it is `not_a_video_call` (by design) or `job_pending` (still
   to run). The portal draws a warning or a note by it (`app/web/gap_labels.py`).
3. The admin booking page shows the code as a sentence above the contact card, in Dutch and
   English, saying what to fix and where. The words come from the catalogue; the code carries no
   text and no personal data.
4. `meeting_blocker(group, video_flow, provider)` is the one rule for the first three codes. The
   worker (`nothing_to_do`), the planner's retry (`_missing`) and the page read it, in the order
   the worker always tested (host, flow, provider), so they cannot disagree. `CallService.meeting_gap`
   answers the provider question with the `VideoChoice` that makes the meeting. What stays
   as it was: `ensure_meeting` still returns without a trace when no provider is chosen; step 2
   records it.

### 2. One machine-readable readiness per group (step 2)

5. A group's *chain readiness* (`app.domain.chain_readiness`) gathers what a video booking
   needs: the host, a provider (`CallService.can_make_meetings`, the question a new booking asks),
   the latest group check and its age, and the worker's heartbeat and the group's failed and
   overdue jobs read live (`IntegrationCheckService.worker_status`; the worker findings stored
   with the check are left out, so a worker that came back or died is not out of date until the
   next check). It reuses the findings of `app.domain.checks` and `worker_check` and the rule
   `meeting_blocker`; it adds none of its own (ADR 0005). The answer is a verdict (`ready`,
   `not_ready`, `unverified` for a group never checked, `not_applicable` for a group without a
   host) and reasons: a code, an area and a status, never the names inside a finding. Only the links
   of a video booking count (the platform and Webex links of the check, the worker's
   `create_video_room` and queue findings): a fault of the contact-center routing, its webhooks
   or its dispatch jobs stops a task, not a meeting, and is left out (the checklist of ADR 0047
   still shows it). A failure makes it `not_ready`; a warning is listed and does not. The age of the check is given in
   minutes, so a caller can apply its own freshness limit; step 3 adds the platform's.
6. It is served read-only at `GET /api/agent/v1/groups/{slug}/readiness`, in the machine API of
   ADR 0023 (the one that already has tokens, per-client limits and per-group scopes), under a
   new API scope `readiness:read` at group level, granted per client by the superuser. The
   first draft named `/api/v1/groups/...`; `/api/v1` is the public participant API without
   tokens, so the route lives where the tokens are. No login is bypassed, no personal data is
   in the answer, nothing is checked or written by the call.

### 3. A group that cannot call takes no video bookings (step 3)

7. A group with video is *bookable* only while its chain readiness holds: the latest group
   check did not fail and is not older than `chain_check_max_age_hours`. A group never checked
   is checked first (by the worker), not refused for it. The worker's own findings (a heartbeat
   that is gone, failed jobs) are part of the readiness of point 5 but do not close the group:
   a worker that stands still for a while, after an update say, delays the meeting and the retry
   of point 10 makes it; the product owner chose this on 2026-12-21.
8. When it does not hold, the public page offers no times and says so in the participant's
   language; the booking route and the widget API answer `409` with a stable code (ADR 0121
   step 8's refusal of a booking row stands). A group without video is never affected.
9. `video_unavailable_policy` lets the organisation choose `refuse` (default) or
   `book_and_warn`: the booking is taken and the planners get a system event (action
   `booking.video_unavailable`, reason the blocking code) in the group's log, next to the alert
   of the failing check (ADR 0065); no second banner alert is raised. Switching the check
   off altogether is not a setting (CLAUDE.md, configurable by default).
10. A meeting that fails after the booking was taken (between two checks) is retried by the
    worker and reported to the planners after `meeting_retry_attempts` retries (the first try
    not counted, so the default 3 is the retry of ADR 0068); the booking page
    shows `job_failed` (point 1).

### 4. A synthetic run on a real environment (step 4)

11. `python -m app.cli flow-check --base-url ... --group ...` books a test group's slot as a
    participant, confirms it through the mailbox of the environment, checks that a meeting and a
    join link exist, that `/join/go` carries `launchApp=true` for a group on `browser` (ADR 0075
    step 3, apart from the test with the Webex app installed), cancels, and says which step
    failed in codes. It uses a test group and test addresses only.
12. The worker runs it after every update (ADR 0116) and on an interval, and a failure raises
    the alert of ADR 0082.

### 5. The same flow as a regression suite (step 5)

13. The Playwright journey of ADR 0071 and 0076 gains the same assertions on the verify stack
    with the simulator: a group without a host, with a failed check and with a working chain.
    `make check` stays free of network.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| – | – | – | – | – | Step 1 adds none. |

**Planned with the steps that build them**, each with an entry in
`app/domain/settings_registry.py`:

| Key | Class | Default | Bounds | Step |
|---|---|---|---|---|
| `chain_check_max_age_hours` | C platform | 48 (2 × the default interval); never below the interval plus one hour | 1–168 | 3 |
| `video_unavailable_policy` | D organisation | `refuse` | `refuse`, `book_and_warn` | 3 |
| `meeting_retry_attempts` | C platform | 3 | 1–10 | 3 |
| `flow_check_interval_hours` | C platform | 24 | 1–168 | 4 |
| `flow_check_group`, `flow_check_email`, `flow_check_mail_url` | B deployment (env) | empty = off | a slug, an address, a URL | 4 |

**Fixed on purpose:** the codes of point 1 and the rule that a group without video is never
refused: they are the contract of the page and the API, not tuning.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted | #1023 | merged |
| 1 | `meeting_gap` and the booking page's sentence, nl and en; `meeting_blocker` read by the worker and the retry, `CallService.meeting_gap`, the tone `warning`/`info` in `app/web/gap_labels.py`, the rule `.alert--warning`; the manual topic `group-agenda` | #1023 | merged |
| 2 | Chain readiness per group (`chain_readiness`, `ChainReadinessService`, `CallService.can_make_meetings`, `IntegrationCheckService.worker_status`), the scope `readiness:read` and `GET /api/agent/v1/groups/{slug}/readiness`; `docs/agent-api.md`, the manual of API clients, the threat model | #1145 | merged |
| 3 | The bookability gate: page, route, widget API; the settings `chain_check_max_age_hours`, `video_unavailable_policy` and `meeting_retry_attempts`; `BookingService.video_decision`, `app/domain/bookability.py`, `app/domain/video_gate.py`, the page `video_unavailable.html`, the retry budget of a meeting in the runner; the manual topic of organisation settings | #1176 | merged |
| 4 | `flow-check` on a real environment, after an update and on an interval: `app/domain/flow_check.py`, `app/adapters/flow_check.py`, `app/flow_check_wiring.py`, the CLI command, the worker's `FlowWatch` and the alert `flow.check`; the settings `flow_check_interval_hours`, `flow_check_group`, `flow_check_email`, `flow_check_mail_url`; `docs/runbook.md`, `app/cli_flow_check.py` | #1177 | merged |
| 5 | The three states on the end-to-end stack: `app/adapters/chain_gate_seed.py` (written by `seed-closures`), `e2e/tests/chain-gate.spec.ts`, `tests/api/test_chain_gate_seed.py`; the stack is the CI one (simulator and dummy connection of its own), not the verify skill's, which has no provider | #1179 | merged |

## Consequences

- **Easier:** a planner, and Claude through step 2, can tell in one look why a booking has no
  meeting. A participant is no longer promised a video call the platform cannot make. ADR 0075
  step 3 becomes a run, apart from the test with the Webex app.
- **Harder:** a group whose Webex connection fails stops taking bookings until it is fixed
  (the default `refuse`); organisations must watch the alert. A new page text for the refusal
  in every locale.
- **Docs:** `docs/manual/{nl,en}/group-agenda.md` (step 1), `docs/agent-api.md` section 4a, the
  manual of API clients and `docs/threat-model.md` for the readiness endpoint (step 2; no
  secrets, codes only).
- **No migration** in step 1.
