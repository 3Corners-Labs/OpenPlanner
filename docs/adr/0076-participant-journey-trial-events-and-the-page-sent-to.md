# 0076. The participant's journey on the timeline: trial call events and the page sent to

Status: accepted (2026-10-30), requested by the product owner: follow the journey of the
participant as far as possible, and be able to troubleshoot it. Extends ADR 0010 (timeline),
ADR 0068 (troubleshooting per booking), ADR 0071 (trial call) and ADR 0075 (the page the
join link opens). Built: steps 1 to 3 are merged (#171, #974, #PR_STEP3); see *Build status*.

## Context

The booking page shows a call timeline (ADR 0010), the booking's jobs and the requests made
to Webex (ADR 0068). The product owner asked to follow the participant's journey from booking
to call, on a platform that is not specific to one sector, and to be able to troubleshoot it.
Looking at what is recorded, three gaps showed (2026-10-30):

1. **The trial call is blind.** Webex reports who joins and leaves a meeting, and OpenPlanner
   receives these events for its host accounts. They were matched on the appointment's own
   meeting only. The trial call (ADR 0071) is a meeting of its own, so its events were
   dropped as unknown: the timeline shows *trial opened* and *link followed*, and nothing
   about whether anyone got in. On the test site a guest in the trial call waited in the
   lobby for a host who never comes (ADR 0075), and the booking page could not show it.
2. **The click does not say which page the participant was sent to.** Since ADR 0075 that is
   Webex's web app or Webex's own choice page. A report such as "I saw the app question"
   cannot be told from a link that lost its parameter.
3. **There is no single journey.** Booking, confirmation, changes, mails, the trial call and
   the call are spread over the timeline, the jobs list and the audit log. This ADR records
   the gap; it does not close it yet.

Constraint (CLAUDE.md, ADR 0010): no names, addresses or IP addresses of participants; only
ids, counts, flags and times.

## Decision

1. **Webex events of the trial meeting reach the timeline.** An event for a meeting that is
   not a booking's own meeting is matched on the booking's open trial meeting
   (`get_booking_by_trial_meeting`). A participant that joins is recorded as `trial_entered`,
   one that leaves as `trial_left`, both through the same deduplication as every Webex event.
   The meeting's `started` and `ended` are ignored (outcome `ignored`): our own jobs open and
   delete the meeting, and a late event of a deleted trial meeting is unknown like any other.
2. **The appointment's call status is never touched by the trial call.** The trial kinds change
   no participant count, no *host joined* flag and no meeting state; only `updated_at` moves,
   as for the other trial events.
3. **A host in the trial call is noted.** A join by a host or cohost is `trial_entered` with
   detail `host`: nobody from the team is meant to be in the trial call (ADR 0071 point 2),
   so it is worth seeing.
4. **The click names the page.** `join_clicked` and `trial_joined` carry the participant's
   `join_client` (`browser` or `choice`, ADR 0075) as their detail. It is a fixed word, never
   an address, and shows next to the event on the booking page like the other codes.
5. **The booking page shows the merged journey, with *problems only*** (step 3). One list
   merges what is stored: the booking's call events, its jobs (which include the messages sent
   to the participant) and the requests made to the video platform and the contact center, in
   order of time; a job stands at the moment it ran or is planned to run. A step is a *problem*
   when it is:
   - a call event of kind `meeting_failed`, `trial_failed`, `task_failed`, `end_not_possible`,
     `fallback_queued` or `integration_error`;
   - a job that failed, so a message that was not delivered shows as a failed send job;
   - a request that was refused, failed or is retried;
   - the signal *link followed, nobody entered* of step 2, placed at the end of the wait.

   `?journey=problems` keeps only these; the page says *Problem* in words as well as colour, and
   works without JavaScript. The list is derived at render (`app/domain/journey.py`), never
   stored, and shows ids, codes and times only, as the three lists it merges do.
6. **Not done:** measuring on the participant's device (scripts, device data). It would
   contradict the rule of no tracking and no personal data.

## Settings

Step 2 adds one: `trial_entry_wait_minutes`, class D (organisation, permission
`settings.organisation.manage`), default 3, bounds 1 to 30. It is how long after the
participant followed the trial link the booking page flags that nobody entered. The ignored
event kinds and the detail words stay fixed. Step 3 adds no setting: what counts as a problem
is a fixed rule (decision 5), not a tunable value.

**Fixed on purpose:**

- The one-minute slack (`TRIAL_ENTRY_SLACK`) that lets an entry written a moment before the
  click still answer it covers clock and delivery skew between two processes, not a policy. An
  entry that follows an earlier click belongs to that earlier visit and answers nothing.
- The signal ignores a host in the trial call (the same exception as decision 3) and ends when
  the trial meeting is deleted: nobody can wait in it any more, and the timeline keeps the facts.
- Which Webex events are recorded for the trial meeting follows from what the webhooks deliver
  (ADR 0017).
- The detail word of decision 4 is the value of the group's setting and has no bounds of its own.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 1 | Trial meeting events matched and recorded (`trial_entered`, `trial_left`), `ignored` outcome, the page named on `join_clicked` and `trial_joined`, texts in nl and en, `docs/webhooks.md` | #171 | merged |
| 2 | The signal *followed, nobody entered*, as a derived flag on the booking page: `trial_unanswered_click` in `app/domain/calls.py`, the warning on the booking page, setting `trial_entry_wait_minutes` (D), manual nl and en | #974 | merged |
| 3 | The merged journey on the booking page, with *problems only*: `app/domain/journey.py`, the list above the timeline, `?journey=problems`, manual nl and en | #PR_STEP3 | merged |

## Consequences

- No migration: `booking_events.kind` is a free string, and the new kinds fit its length.
- `docs/webhooks.md` explains the trial meeting's events; `docs/dataflow.md` and
  `docs/threat-model.md` are unchanged (no new endpoint, no new personal data: the events
  carry the same ids and flags as the appointment's).
- The trial call's webhook events share the 30 days of remembered keys (ADR 0010) and the
  retention of the timeline of the booking they belong to.
- Whoever opens a booking after a trial call now sees whether anyone entered. A click without
  an entry afterwards is the first hint of a guest stuck in a lobby or on an app question;
  step 2 makes that explicit: from the stored events and the organisation's period, derived
  at render, never stored (no migration).
- The merged journey (decision 5) adds no table and no setting; a failure that is added to the
  call events later joins the list in `PROBLEM_EVENTS`.
