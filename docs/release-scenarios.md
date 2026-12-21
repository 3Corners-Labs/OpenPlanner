# Release scenarios on the test cluster

Functional scenarios that run against a real installation, the test cluster, with the machine
playing both sides: a made-up participant who books, reads the mail and joins, and a staff member
who signs in at the bundled identity provider and reads the agenda (ADR 0147). They complement
the gates of ADR 0058, which run on a local stack with fakes for every provider.

- The suite: `e2e/release/` (Playwright, its own config), reusing the helpers of `e2e/` and of the
  `verify-openplanner` skill (slot picker, Mailpit client, token blanking).
- The report: Allure Report 3 from `allure-playwright`, grouped by epic, feature and story, with the
  version under test as a label and the trend of earlier runs from one history file. Playwright's
  own HTML report stays for a single local run.
- On the cluster: Mailpit, a volume for the reports and a Job template in
  `deploy/kubernetes/transip-test/manifests/`, started with
  `deploy/kubernetes/transip-test/release-scenarios.sh`.

## Catalogue

Each scenario is one test with named steps, runs alone and in any order, and makes its own
appointment with a participant of its own (`Proefdeelnemer`, last name `Run-<run>-<code>`, email
`regressie.<run>-<code>@example.org`). The tag `@<code>` names the scenario; `@phase1` or
`@phase2` its phase; `@mail`, `@video` and `@contact-center` what it needs of the cluster. A
scenario that books cancels its appointment again at the end, so the services do not fill up run
after run; the ordinary purge deletes the participant's fields afterwards (ADR 0102).

### Phase 1: the appointment

| Code | Scenario | Participant | Staff member | Passed when | Tags | Step |
|---|---|---|---|---|---|---|
| A1 | Book | books the first free time on `/g/afspraak`, confirms by the emailed link, opens the management link of the confirmation email | planner signs in and reads the agenda day | the confirmation email holds a management link that opens *Uw afspraak*; the agenda has one more held appointment of a made-up participant at that time | `@A1 @phase1 @mail` | 1 (built) |
| A2 | Confirm by email (ADR 0056) | books, opens the link of *Bevestig uw afspraak met …*, confirms | planner reads the agenda before and after | the confirm page's address holds no token (ADR 0093); the agenda shows *Niet bevestigd, uiterlijk …* before and a held appointment after; the management page says *Bevestigd*; the confirmation email arrives | `@A2 @phase1 @mail` | 1 (built) |
| A3 | Not confirmed: reminders and lapse | books and does not confirm | planner reads the agenda | the reminders arrive in the service's shortest periods, the appointment lapses and its time is free again | `@A3 @phase1 @mail` | 4 |
| A4 | Move | moves the appointment through the management link | planner reads both agenda days | the change email arrives, the old time is free, the new one is held | `@A4 @phase1 @mail` | 4 |
| A5 | Cancel by the participant | books, confirms, opens the management link and cancels | planner reads the agenda | the cancellation email arrives; the time is offered again on the service's page; the agenda shows the appointment as *Geannuleerd* | `@A5 @phase1 @mail` | 1 (built) |
| A6 | Cancel by the staff member | receives the cancellation | planner cancels with a reason | the participant's email names the reason; the agenda shows it cancelled | `@A6 @phase1 @mail` | 4 |
| A7 | Reminders | books a time just past the reminder periods | – | each reminder arrives once, with the management link | `@A7 @phase1 @mail` | 4 |
| A8 | Limits | books a second time with the same address | – | the second booking is refused with the service's text (ADR 0066) | `@A8 @phase1` | 4 |
| A9 | Language | books with `?lang=en` | – | the pages and the emails are English | `@A9 @phase1 @mail` | 4 |
| V1 | Trial call on the call page (ADR 0071, 0123, 0136) | books on `/g/video`, confirms, opens *Uw verbinding vooraf uitproberen* on the management page and starts the test call with the browser's fake camera and microphone | – | the device check says *Uw camera en microfoon zijn klaar.* with live camera and microphone tracks; the echo test ends on *Goed: uw microfoon en uw luidsprekers werken.*; the page loads no SDK and asks no other origin; the browser reports no CSP violation on any page of the scenario; the back link leads to *Proefgesprek* | `@V1 @phase1 @mail @video` | 1 (built) |
| V2 | Video call with lobby | joins the call page of the appointment | the Webex test host admits from the lobby (ADR 0147 point 6) | both are in the meeting with live media; leaving ends on the page's end text | `@V2 @phase1 @video` | 6 |

**V1 and the real SDK.** ADR 0147 point 6 expected the trial call to reach a real meeting with the
real SDK. Since ADR 0136 the trial call of a call-page service is a test call in that page: no
meeting, no guest token and no SDK are loaded, so V1 checks the devices, the echo test and that
nothing leaves the page. The path through the real SDK into a real meeting is V2, with the test
host of step 6.

### Phase 2: the queue and flow forms

| Code | Scenario | Participant | Staff member | Passed when | Tags | Step |
|---|---|---|---|---|---|---|
| F1 | Direct call (ADR 0072) | starts a call now in a staffed block | takes the call | both are connected; the queue feedback is shown | `@F1 @phase2 @video` | 5 |
| F2 | Own queue (ADR 0043) | waits in the own queue | claims the next one and joins | the claim and the join reach both sides | `@F2 @phase2 @video` | 5 / 6 |
| F3 | Calendar invitation | books on a service with invitations | receives the invitation | the invitation's time and link match the booking | `@F3 @phase2 @mail` | 5 |
| F4 | Contact-center task (ADR 0018) | books | the task reaches the contact center | the task carries the allowed fields only, the timeline shows it | `@F4 @phase2 @contact-center` | 6 |
| F5 | Conversation task (ADR 0123) | chats beside the call page | answers in the conversation | both see the other's messages | `@F5 @phase2 @contact-center @video` | 6 |
| F6 | Choice between flows | chooses a flow on the service page | – | the chosen flow's form and outcome | `@F6 @phase2` | 5 |
| F7 | Request without an appointment (ADR 0121) | sends a request | sees it in the list | the request is stored and confirmed by email | `@F7 @phase2 @mail` | 5 |
| F8 | Emergency closure (ADR 0024) | receives the closure email and picks a new time | planner closes and reopens | the appointment is suspended, then rebooked | `@F8 @phase2 @mail` | 5 |
| R1 | Retention | – | – | the next nightly run sees yesterday's fields deleted | `@R1 @phase2` | 7 |

## Evidence

No booking-link token, password or participant value is kept (CLAUDE.md, *Privacy rules*):

- Each step attaches its own full-page screenshot with the participant's form fields and every
  place their values show masked. The runner's own screenshots, videos and traces are off: they
  would show them unmasked, and a trace holds every address and request.
- An email is attached as a note of its subject, recipients, links with tokens blanked
  (`/b/<token>`) and attachment names; never its body or the raw message.
- An emailed link is opened from the page (`location.assign`), so its address never becomes a step
  title or an error message; the scenario waits for the address without a token.
- Passwords and one-time codes are put into the fields through the page, so no step title or log
  holds them.
- After a run, `node release/scrub.mjs` rewrites every text file the runner wrote (results, error
  context) with tokens blanked and participant values replaced, before the report is built.
  `--trackers` then takes the analytics tag out of Allure's pages, which load one unasked.

## Setting up `regressie` on the test cluster

Once per cluster; the steps are done by the superuser in the portal and with `kubectl` on the
cluster. Nothing here goes into the repository: the Secret's values stay on the cluster.

1. **Mailpit and the reports volume.** `kubectl apply -f deploy/kubernetes/transip-test/manifests/`
   (with the rest of the kick-start, *A test cluster on TransIP with public webhooks* in
   `docs/kubernetes.md`) creates `mailpit` (Deployment, ClusterIP Service on 1025 and 8025,
   NetworkPolicy) and the claim `release-scenarios-reports`. Check
   `kubectl -n openplanner get pods -l app.kubernetes.io/name=mailpit`.
2. **The node's address on the portal.** The Job opens the installation through its public address,
   so its outbound address, the node's `EXTERNAL-IP` (`kubectl get nodes -o wide`; `185.10.48.182`
   on the test cluster today), must be in `portal-sources` in `manifests/middlewares.yaml`.
3. **The call page on the installation.** *Platform → Advanced settings → Settings*:
   `EMBEDDED_CALL_ENABLED` on (the test cluster runs with `ENVIRONMENT=test`). *Platform →
   Integrations → Webex*: the Service App check has created a guest (its guest scopes), which the
   choice *In the organisation's own page* needs.
4. **The organisation.** *Manage → Organisations*, **New**: web address `regressie`,
   default language Dutch. Never use the demo or showcase organisations.
5. **The email channel.** On the organisation, *Integrations → Email*: host
   `mailpit.openplanner.svc`, port `1025`, security *none*, no user name; sender address
   `afspraken@regressie.example.org`. *none* is allowed because the installation is not in
   production. Send a test email and read it in Mailpit (step 9).
6. **Two services.** *Manage → Services*, **New**, in `regressie`:
   - `afspraak`: the appointment scenarios (A1, A2, A5). Weekly staffing Monday to Friday, 08:00 to
     18:00, with at least two staff per block, so every day has free times; *Minimum notice* 60 minutes
     (or set `RELEASE_NOTICE_MINUTES` in the Secret to its value).
   - `video`: the trial call (V1). The same staffing and notice; *How the participant gets into the
     call* set to *In the organisation's own page*; *Trial call for the participant* on.
   Each service's *Ready for bookings* checklist must show no *Missing*. Every booking asks for
   confirmation (ADR 0056), so no third service for A2 is needed.
7. **Two staff accounts in the bundled identity provider**, for `regressie` only. *Manage → Staff →
   Invite staff member*, each with an address that reaches the person who sets them up:
   - the planner: role *Service admin* for `afspraak` and `video` (it reads their agendas);
   - the staff member: role *Agent* for `video` (used from step 5 on).
   Open each invitation, choose a password, and sign in once. If the realm asks for a second
   factor, set up the authenticator with *Unable to scan?* and keep the shown key (base32).
8. **The Secret** `release-scenarios` in the namespace, from a shell that does not keep history:

   ```sh
   kubectl -n openplanner create secret generic release-scenarios \
     --from-literal=RELEASE_PLANNER_USERNAME='<user name of the planner>' \
     --from-literal=RELEASE_PLANNER_PASSWORD='<password>' \
     --from-literal=RELEASE_PLANNER_TOTP='<base32 key, or leave this line out>' \
     --from-literal=RELEASE_STAFF_USERNAME='<user name of the staff member>' \
     --from-literal=RELEASE_STAFF_PASSWORD='<password>' \
     --from-literal=RELEASE_STAFF_TOTP='<base32 key, or leave this line out>'
   ```

   Optional keys, with their defaults: `RELEASE_ORG` (`regressie`), `RELEASE_SERVICE_BOOK`
   (`afspraak`), `RELEASE_SERVICE_VIDEO` (`video`), `RELEASE_NOTICE_MINUTES` (`60`). The Job sets
   the address, Mailpit's API, the version and the commit itself.
9. **Mailpit by hand**, to read the mail of a run: `kubectl -n openplanner port-forward svc/mailpit
   8025` and open `http://127.0.0.1:8025`. It is never published.

## Running

On the cluster, from a checkout with a `kubectl` context on it:

```sh
deploy/kubernetes/transip-test/release-scenarios.sh run      # start, follow, exit with the result
deploy/kubernetes/transip-test/release-scenarios.sh report   # copy the latest report to ./release-report
deploy/kubernetes/transip-test/release-scenarios.sh logs     # the log of the latest run
```

`run` reads the version and the commit from the running image (`python -m app.cli version`;
neither `/api/v1/instance` nor `/readyz` says them) and the public address from its
`PUBLIC_BASE_URL`, fills them into `manifests/release-scenarios/job.yaml` and creates the Job. The
Job clones the public repository at exactly that commit, runs `npm ci` and the suite, scrubs the
results and builds the Allure site on the reports volume (`site/`, beside the history file
`history.jsonl`). It exits non-zero when a scenario fails, ends after 30 minutes at most and is
removed a week after it finished. `run` refuses to start while another run is active (both would
book the same times and count the same agenda rows): it first creates the ConfigMap
`release-scenarios-lock`, which the cluster refuses a second time, and deletes it when it ends; a
run that was killed leaves it behind, to delete by hand. `run` stops waiting when the Job is gone,
retries a passing kubectl error, and gives up 5 minutes after the Job's own deadline. A commit from before the suite existed has no `e2e/release/`:
the run stops at once. Four bookings come from the node's address per run, against a limit of 10
per address per hour: run it at most twice an hour.

`report` copies the latest site through a short-lived pod with the volume read-only; open it with
`(cd e2e && npx allure open <folder>)`.

From a machine of your own, against any installation with a `regressie` organisation and a
reachable Mailpit API (a port-forward, or the local stack of the verify skill):

```sh
cd e2e
export RELEASE_BASE_URL=https://<installation> RELEASE_MAIL_URL=http://127.0.0.1:8025
export RELEASE_PLANNER_USERNAME=... RELEASE_PLANNER_PASSWORD=...   # never in a file in the repository
npm run release                                   # all; or: npm run release -- --grep @A5
npm run release:scrub && npm run release:report   # release/allure-report, history in release/
```
