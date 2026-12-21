# 0136. The test call runs in our own page

Status: accepted (2026-12-19), requested by the product owner in the conversation of 2026-12-19
(the inventory of ADR 0045): a trial is a separate Webex meeting, and OpenPlanner may offer a test
call of its own, with an instruction video and an echo as a microphone check. Partly built: step 0 and
step 1 in the pull request that adds this ADR, step 2 (the instruction video) in #1115, the browser
checks of both in the pull request after it; the check of the echo test in a real Safari and on an
iPhone is open, and a person does it; see *Build status*. Amends
ADR 0071 (the trial call) and ADR 0123 point 9 (the trial call on the call page): for a service
that uses the call page, the test call is no longer a Webex meeting. ADR 0071 stands for a service
whose participants join through Webex's own page. Settings per ADR 0042.

## Context

ADR 0071 gives a participant a trial call: a real Webex meeting, scheduled by the group's host,
that the participant enters alone and that lasts a few minutes. ADR 0123 point 9 carried it into
the call page: the page joins that trial meeting with a guest token.

That costs more than it gives a first-time caller:

- **A meeting per try.** Every trial creates a meeting on the group's host account, with a delete
  job, a counter (`trial_calls_per_booking`) and a public page that can make Webex create things.
  The booking's own limit is the real protection (ADR 0071 point 5).
- **A trial meeting needs different rules from an appointment.** It must be enterable without the
  host and without the lobby (`TRIAL_OPTIONS`). ADR 0045 asks for a site whose floor keeps the
  lobby on and keeps everyone out before the host. A site with those rules keeps the trial
  participant waiting (ADR 0075 finding 5, group check `webex.trial_lobby`). The two cannot both
  hold on one site, and an organisation has one site (ADR 0045 point 1).
- **It tests the wrong thing.** The participant wants to know that camera, microphone and
  speakers work and what to do when they do not. The call page already answers most of that
  before any meeting exists: the device check of ADR 0123 point 10 shows the own picture, a level
  meter and a test sound, and explains a refused permission. What it cannot do is tell the
  participant that *they* are heard: the meter shows that the microphone moves, not that someone
  at the other end would hear it.

A test call that stays in the participant's browser needs no meeting, no host, no lobby and no
Webex site rule, and can say more than the trial does.

## Decision

1. **A service that uses the call page gets a test call that makes no meeting.** The test page
   (`/b/m/{ref}/test`) offers it for a confirmed booking before its start, while the group's trial
   switch (`trial_call_enabled`) is on and the group has video. It no longer creates a Webex
   meeting, no longer needs a host account or a connection, and no longer counts: the settings
   `trial_call_minutes` and `trial_calls_per_booking` do not apply to such a service.
2. **The test call is the call page in a test mode.** `GET /b/m/{ref}/test/call` serves the same
   page, with the start state and the device check of ADR 0123, and in the place of the button
   that joins it shows the echo test (point 3) and, when the organisation has one, the
   instruction video (point 4). It asks for no token, names no SDK file and loads none, makes no
   request to the video platform and shows no staff name or chat. It has the same response policy
   as the call page (camera and microphone allowed), because it is the same kind of page, not a
   new exception: no other page gains the permission.
3. **The echo test.** The participant presses a button; the page records the microphone for
   `test_call_echo_seconds` and plays the recording back to the speaker chosen in the check, then
   asks whether they heard themself, with two answers in words ("I hear myself", "I hear nothing
   or not well"). A "not well" answer shows what to look at, in order: the microphone and speaker
   chosen above, the volume of the device, a headset instead of the laptop's microphone, and the
   organisation's contact details. All of it stays in the browser: the recording is held in
   memory, played through the page's audio context (nothing is loaded from a URL, so the page's
   `media-src` stays `'self'`), and dropped when the page asks again or leaves; nothing is sent,
   stored, logged or written to the booking. A browser without a recorder says so and shows the
   level meter's check alone. The recording is a fixed length and a record-then-play-back, not a
   live loop, because a live loop through speakers makes feedback.
4. **The instruction video** (step 2) is the organisation's own file: a short video, its captions
   (WebVTT) and a text transcript, per locale, uploaded by the organisation's administrator,
   served from our own origin and shown in the test call before the device check. Without one the
   page shows the same instruction as text. A video autoplays never, has controls, has captions
   on by default and is never loaded from another host. As built:
   - **Three files per language.** A language (`nl`, `en`) has a video (MP4 or WebM), captions
     (WebVTT, UTF-8) and a transcript (plain text, UTF-8). Each is recognised from its bytes, not
     its name or type. The video is shown only when all three are stored; otherwise that language
     shows the text instruction, so no participant gets a video without captions or a text
     alternative (WCAG 2.2 AA, 1.2.2 and 1.2.3). The transcript sits in a `<details>` under the
     video and works without scripts.
   - **Where it lives.** The files are rows of `organisation_instruction` (organisation, locale,
     kind), like the logo and the fonts, and part of the configuration package (ADR 0089) and the
     backups. They are served at `/o/{slug}/instruction/{locale}/{kind}?v={digest}`, with byte
     ranges (`206`, `416`) because Safari will not play a video without them, rate limited like
     the other brand assets, and public like them: they hold no personal data.
   - **Who changes it.** The permission `branding.manage` (what participants see), on the
     organisation's *Participants* tab as the sub-tab *Instruction video* (ADR 0047): upload per
     file, remove per file, audited with language and kind, never the content.
   - **The size.** The video is capped by the class C setting `max_instruction_video_bytes`; the
     captions (200 kB) and the transcript (50 kB) are fixed.
5. **What the booking records.** The participant opening the test call is one event on the
   booking's timeline (`trial_joined`, detail `own_page`), written once per booking, as today. No
   answer to the echo question is recorded: it is the participant's own check.
   The event makes no usage fact: metric T1 counts trial meetings joined (ADR 0071, 0076), and
   the test call joins none (`call_facts` skips detail `own_page`).
6. **A service whose participants join through Webex's page keeps ADR 0071** unchanged: a
   separate Webex meeting, outside the meeting policy of ADR 0045 (that ADR leaves it out, so its
   fixed lobby and its site floor apply to appointments only). Where the site's floor keeps such a
   trial participant in the lobby, the group check's warning `webex.trial_lobby` (ADR 0075) says
   so, and the instruction is to give those services the test call of this ADR.
7. **The trial path through the call page goes.** What served the trial call on the call page,
   the trial token route and `CallTokenService.issue_trial`, `TrialCallService.enter_page`, the
   `trial_until` branches of the call page and `trial_request(..., call_page=...)`, are deleted
   in step 1 with their tests (ADR 0127). A trial meeting that was open when this lands expires
   and is deleted by its job as before.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `test_call_echo_seconds` | D organisation | 5 | 3–10 | `settings.organisation.manage` | the length of the recording of the echo test (point 3); long enough to say a sentence, short enough not to hold the microphone open |
| `max_instruction_video_bytes` | C platform | 20 000 000 | 1 000 000–100 000 000 | superuser (advanced settings) | the largest instruction video of point 4; it is stored in the database and in every backup and configuration package, so the platform sets the ceiling and the organisation stays under it |

`trial_call_enabled` (the group's switch) keeps meaning "this group offers a test call", for both
kinds. `trial_call_minutes` and `trial_calls_per_booking` stay for the services of point 6.

**Fixed on purpose:** the echo is record-then-play-back (point 3: a live loop makes feedback); the
video is never autoplayed, never external and always has captions (WCAG 2.2 AA, 1.2.2); a video
without its captions and transcript is not shown; the ceilings of the captions and the transcript
(200 kB, 50 kB) are limits of a text file, not a policy.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted; ADR 0071, 0123 and 0045 point at it | #978 | merged |
| 1 | The test call without a meeting: `/b/m/{ref}/test/call` in test mode, the echo test (`call-echo.js`, `test_call_echo_seconds`), the test page for a call-page service without meeting, counter or host, the trial token route and `issue_trial` and `enter_page` deleted | #978 | merged |
| 2 | The instruction video: upload, captions and transcript per organisation and locale, shown in the test call; text instruction without one | #1115 | merged |
| 3 | The browser checks of steps 1 and 2: the test call is a page of `e2e/pages.json` (axe, Lighthouse and the island gates, in both languages), the seeded instruction video is walked in `call-page-test-call.spec.ts`, and so is a speaker that the recording is refused on | PR_NUMBER | merged |
| 4 | The echo test checked by a person in real Safari on macOS and on an iPhone (the made-up devices of CI do not tell what a real microphone and speaker do); written in `docs/a11y-audit.md` | – | follow-up |

## Consequences

- **Easier:** no Webex meeting, host account, delete job or counter for a test call; the site rules
  of ADR 0045 (lobby, nobody before the host) no longer clash with the trial; the participant is
  told whether they are heard, which the trial never told them.
- **Harder:** the test call no longer proves that Webex accepts the participant's browser, the SDK
  and the network path to the platform. The device check, the echo and the connection of the real
  call (ADR 0123 point 11, retries and the organisation's contact details) cover the browser; the
  group check of ADR 0065 still probes Webex with a real meeting, once, for the organisation.
- **Privacy:** no personal data. The recording never leaves the page (point 3); the timeline event
  carries no content; the instruction files are organisation content like the logo.
  `docs/dataflow.md` and `docs/threat-model.md` are updated in steps 1 and 2.
- **Manual:** the participant-facing text is in the page; the admin manual topic of the group's
  trial settings says which settings apply to which kind of service.
- **Migration:** step 1 none; step 2 adds the table `organisation_instruction` (migration 0129,
  reversible).
