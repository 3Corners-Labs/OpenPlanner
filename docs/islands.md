# Islands: the scripts that enhance a page

An *island* is an own script under `app/web/static/` that only enhances content the server
already rendered (ADR 0118). The page is complete and correct without it: every task and every
number works with scripts off, and a script that fails to load leaves the content as it was.

This file is the one list of them. `tests/web/test_static.py` fails when a script under
`app/web/static/` has no `### ` entry below, when an entry names a script that
is gone, when a script is over 30 KB or all scripts together over 100 KB gzipped, or when a script
turns text into markup or code (`innerHTML` and `outerHTML` assignments, `srcdoc`, `insertAdjacentHTML`,
`createContextualFragment`, `document.write`, `eval`, `Function`). The semgrep rule
`no-script-markup-sink` (tested by `make semgrep` and CI) checks the same on `app/`; the pytest is a
second, simpler net. Neither can prove that a script is safe, only catch the usual sinks.

## The rules every island follows

- Served from our own origin with `script-src 'self'` (`SCRIPT_CSP`, set when a page renders with
  `kind=PageKind.SCRIPTED`); no inline script, no `eval`, no external origin.
- All text in the DOM is the server's own or comes from a code; a script sets it with
  `textContent` and never builds markup from a string. A label from outside the page (a group
  name) is never trusted.
- The browser only ever receives what the person may see: scope filtering and suppression are on
  the server; nothing hidden is sent and hidden again.
- Live updates use the one mechanism `live-region.js` (ADR 0072 step 2 moved the updates page onto it); focus is never lost; a change is announced in
  a polite live region and never by moving focus.
- WCAG 2.2 AA: keyboard path for everything a pointer does, no hover-only content, targets of at
  least 24 × 24 px, `prefers-reduced-motion` and `forced-colors` honoured.
- A **new** island is an ES module that defines a custom element `op-…` wrapping server-rendered
  content, and gets an entry here with the fields below before it merges. A third-party library
  needs its own ADR first (ADR 0118 point 6).

Every entry states: what the server renders inside, how the script finds it, the keyboard map, the
roles and live regions, the browser features used, what happens without the script, and its size
(gzipped, measured by the test above; it changes, so the number is a guide).

## The gates of an island page

A page that loads an island carries `"island": true` in `e2e/pages.json`. `e2e/tests/islands.spec.ts`
then runs, in every locale of that page: scripts off (heading, content and axe), the layout at
320 px (which is also 400 % zoom, WCAG 1.4.10), forced colours with reduced motion and axe, and no
content-security-policy or script error in the console (ADR 0118 point 10). The run with the keyboard
through every control is a check of every page, island or not (`e2e/tests/pages.spec.ts`, ADR 0161).
A new island sets the flag on the pages that show it before it merges.

Those gates see the page as the server rendered it. The call page has states that only its scripts
reach after the click that joins; `e2e/tests/call-page-states.spec.ts` walks each of them against the
test double of the video SDK (connecting, the lobby, the call, the call with the chat, the failure,
left and ended) and runs the same gates there, without "scripts off" (ADR 0123 step 8a). A new state
of the call page is added to its list.

## The call page, a third kind of page

Besides the page without scripts and the island page there is one more kind (ADR 0123 point 2):
the **call page**, `GET /b/m/{ref}/call`, the only page that may load a third-party script, the
vendored SDK below. It is not an island: it is not an enhancement of a complete page. It is not a
`PageKind` a route can choose either: only `render_call_page()` applies its policy (`app/web/security_policy.py`),
`CALL_CSP` (`SCRIPT_CSP` plus the call's five hosts in `connect-src`, `media-src` and `worker-src`
named, no `unsafe-` token) and a `Permissions-Policy` with camera, microphone and screen capture for
our own origin. A syntax-tree test names the modules that may use it
(`tests/web/test_page_kinds.py`), the route does not exist while
`embedded_call_enabled` is off, and the page contacts nobody before the participant's click. The
call page's own scripts follow the accessibility rules above and the ban on markup sinks. Since
step 4b the page has one script of ours, `call-page.js`, and one stylesheet, `call-page.css`
(entries below). Since step 4c that script, at the click that joins, adds one more script element: the
vendored file of the call itself, only when the server named it in the markup, with its checksum as
subresource integrity (entry below).

## Existing scripts

### `live-region.js`

- **ADR:** 0072 §6 (the mechanism), 0061 §4 (shared announce element).
- **Server renders:** a region `[data-live]` holding one `[data-live-fragment]` with a poll URL
  (`data-poll`) and an interval (`data-poll-seconds`, the platform setting `QUEUE_REFRESH_SECONDS`),
  a status sentence `[data-live-status]`, and a polite live element.
- **Does:** asks the poll URL at each interval (minimum 5 s); the server answers 204 while nothing
  changed; otherwise the fragment is replaced, its status sentence is announced, and the region
  fires a bubbling `live:replaced` event. Focus that was inside the replaced part moves to the heading
  the region names (`data-heading`), so it is never lost. A failed request is retried at the next
  interval; a redirect (the session ended) or a fragment without a poll URL (the state is final) stops it.
  A region that names `data-stale-after="3"` (the wallboard, ADR 0117 step 13) counts failed requests in
  a row and, at that count or when the session ended or was refused (401 or 403, which also stops it), sets `data-stale` on the region and announces
  the fragment's `[data-live-stale-status]` sentence once; the stylesheet shows the old-data state in
  words, and the next good answer removes it. A button `[data-live-pause]` in the region (rendered
  `hidden`, revealed by the script) pauses and resumes the asking, with `aria-pressed` and
  `data-paused` on the region. A status sentence is written to the polite element only when it
  differs from what stands there, so an unchanged state is not read out again.
- **Keyboard:** none of its own; focus is kept as above.
- **Live regions:** the region's own `[data-live-announce]`, or the element named in `data-announce`.
- **Without the script:** the page shows the state it loaded with and offers a *Refresh* link.
- **Used by:** the participant's waiting page and join page (while the call is not open yet), the own queue, a claimed booking, the agenda day view,
  the overview alerts, the wallboard (ADR 0117 step 13), the open update request's steps on the updates
  page (ADR 0048, ADR 0072 step 2: every 5 s, fixed, `PROGRESS_POLL_SECONDS`).
- **Rules of ADR 0118 point 4 (step 3):** every region counts failed requests (three in a row, or its
  `data-stale-after`) and then shows the old-data sentence, sets `aria-busy="true"` on the fragment while
  a request is out, and has the pause button, which is shown only while the region still asks (a fragment
  without a poll address, or a refused or ended session, hides it). A region gets the button and the two
  sentences from the macro `live_controls()` in `app/web/templates/_live.html`, which each
  `data-live` element must call (`tests/web/test_live_regions.py`); the wallboard keeps its own, with
  a time (its sentences are as of a clock time, and its full-screen sizes are its own, so it keeps its
  own button and two banners, styled in `admin.css`). The rules themselves are tested in `e2e/tests/live-region.spec.ts`, on a page of the test's own.

### `calendar.js`

- **ADR:** 0020.
- **Server renders:** `[data-picker]` holding a month calendar as a table of links (`[data-calendar]`
  with `.calendar__day` cells) and `[data-announce]`.
- **Does:** turns the table into an ARIA grid with one tab stop (roving tabindex); choosing a day
  fetches that day's page and swaps in its times, announces the result and moves focus to the times
  heading. Any failure falls back to normal navigation.
- **Keyboard:** arrow keys move a day or a week; Home and End go to the start or end of the week; Page
  Up and Page Down change month; Enter or Space chooses the focused free day (a click does the same).
- **Live regions:** `[data-announce]`.
- **Without the script:** each free day is a link and each choice reloads the page; the other days are
  plain cells.

### `alert-popups.js`

- **ADR:** 0061 §7.
- **Server renders:** `[data-alert-popups]` with `data-popup-level`, the alerts widget items
  (`[data-alert-token]`, level, title, text, link), and the page's polite live region
  `#overview-announce`.
- **Does:** on `live:replaced`, pops up the alerts that were not on the page before, at the levels the
  admin chose (info, warning, outage; absent means none). A pop-up stays at least 8 seconds; hovering or
  focusing it pauses the time and leaving starts the full time again; Escape or its button closes it.
  Each new alert is read out once; focus is never moved.
- **Keyboard:** Escape closes a pop-up; its button is reachable with Tab.
- **Without the script:** the alerts are in the widget and, for outages, in the banner.

### `brand-motion.js`

- **ADR:** 0060 §7 (build step 2); the first island in the form ADR 0118 asks for: an ES module
  defining the custom element `op-brand-mark`.
- **Server renders:** the product mark as inline SVG (`_brand.html`, macro `brand_mark`) inside
  `<op-brand-mark data-sign-in="…">` in the admin top bar; `data-sign-in` is the session's sign-in
  moment in epoch seconds (no secret). The animation itself is CSS (`brand-mark--settle`, in
  `admin.css` and `site.css`), so the loading loop and the one-shot settle on the booking
  confirmation run without any script.
- **Does:** on connect, unless `prefers-reduced-motion: reduce` is set, adds `brand-mark--settle`
  once per sign-in and tab (remembered in `sessionStorage`; refused storage means no motion), so
  the open tile crosses the grid once and settles in its place.
- **Keyboard:** none; the mark is decorative (`aria-hidden`) and never takes focus.
- **Live regions:** none; nothing is announced.
- **Browser features:** custom elements, ES modules, `matchMedia`, `sessionStorage`, CSS animation
  of `transform` on SVG (all Baseline widely available); `forced-colors` gets system colours and no
  change of meaning. The shared rules are in `brand-mark.css`.
- **Without the script:** the static mark, exactly as before.
- **Used by:** the overview (loaded with the page's other scripts when the overview refreshes
  itself).
- **Size:** under 1 KB gzipped.
- **Open:** the island checks of ADR 0118 point 10 run once that ADR's step 2 adds the `island`
  flag to `e2e/pages.json`; the overview is listed there already for axe and keyboard runs.


### `report-charts.js`

- **ADR:** 0117 point 19 (build step 12), 0118.
- **Server renders:** the usage charts of `admin/_report_chart.html`: `<op-report-chart>` with the
  words in `data-toolbar`, `data-svg`, `data-png` and `data-hint` (in the page's language), a
  figure with an SVG whose points carry `data-i` (the category, the table row beside the chart) and
  `data-s` (the series), and directly after it the table with the same numbers. For a chart of days
  the row header is an ordinary link to the same page for that one day (suppression applies there too).
- **Does:** a tip on hover and on keyboard focus whose text is the table row (set with
  `textContent`); series toggles as buttons with `aria-pressed` (the scale stays); download as SVG
  (with its colours inlined) or as PNG (drawn on a canvas, since the CSP allows no image from a
  blob); Enter on a focused day follows its link.
- **Keyboard:** the chart frame is a tab stop; arrow keys, Home and End move between categories,
  Enter opens a day, Escape closes the tip; the buttons are reachable with Tab.
- **Live regions:** a polite status element announces the tip's words; focus is never moved.
- **Browser features:** custom elements, ES modules, `XMLSerializer`, `canvas`, `Blob`
  (all Baseline widely available); `forced-colors` gets system colours.
- **Without the script:** the chart, its table and the day links as the server drew them.
- **Used by:** the *Usage* pages of an organisation and a group (script CSP on these pages only).
- **Size:** about 3 KB gzipped.

### `copy-link.js`

- **ADR:** 0117 point 20 (the copy button of the shown-once display link), 0118. An ES module defining the
  custom element `op-copy-link`.
- **Server renders:** `<op-copy-link data-done data-selected>` around the read-only field of the new link
  (`[data-copy-source]`), a button `[data-copy-button]` (rendered `hidden`) and a polite status element
  `[data-copy-status]`. The two sentences are in the page's language; the script has no text of its own.
- **Does:** reveals the button. A click selects the field and writes its value to the clipboard, then
  says `data-done`. Where the browser refuses the clipboard (an insecure address, a denied permission)
  the field stays selected and the status says `data-selected` (how to copy it by hand). The sentence is
  set with `textContent`; the address is read from the field and goes nowhere else.
- **Keyboard:** the button is reachable with Tab and works with Enter and Space; focus is never moved.
- **Live regions:** the status element is polite; it is cleared and set again so a second click is read out too.
- **Browser features:** custom elements, ES modules, the async clipboard API (optional, with the
  selection as the fallback; all Baseline widely available).
- **Without the script:** the field and the sentence that the address is shown once; the button stays hidden.
- **Used by:** the page that answers the form of a new display link (`wallboard_link_created.html`, script
  CSP on that page only). That page is the answer to a POST and cannot be listed in `e2e/pages.json`, so the
  island gates of `islands.spec.ts` do not reach it; `e2e/tests/admin-wallboard.spec.ts` makes a link and runs
  the keyboard path and axe on it.
- **Size:** under 1 KB gzipped.

### `call-page.js`

The call page's script is fourteen files that share one object, `window.openplannerCall` (no build step,
each under 500 lines, each with a header that says what it owns and never does). The page loads them
in this order: `call-status.js`, `call-sound.js`, `call-devices.js`, `call-connection.js`, `call-media.js`,
`call-captions.js`, `call-remote.js`, `call-render.js`, `call-lobby.js`, `call-events.js`, `call-chat.js` (only for a booking that has a chat; the markup names it only then, and `call-page.js` supplies a chat that wants nothing otherwise) `call-echo.js` (only for the test call, ADR 0136; `call-page.js` supplies an echo that wants nothing otherwise) and `call-poll.js` only define, `call-page.js` starts them. A file needs nothing at load time that a later file
makes (`call-devices.js` makes the store of chosen device ids, `app.choice`, which `call-media.js` uses;
`call-connection.js` makes `app.call`, which `call-media.js`, `call-captions.js`, `call-remote.js` and `call-events.js` use; `call-render.js` makes `app.view`, which `call-page.js` uses; `call-poll.js` makes `app.poll`, which `call-page.js` uses and which reads `app.call.epoch` and asks `app.chat`); a call from one file
to another at run time goes through `app` and may reach a file loaded later.

- **ADR:** 0123 points 3, 5, 6, 10, 11, 13, 14, 15 and 16 (build steps 4b, 4c, 5a, 5b, 5c and 7c). Not an island: the call page is a kind of page
  of its own (above), and the scripts are the page's, loaded by no other.
- **Server renders:** the start state (the appointment, the sentence of what the call needs, the begin
  button, `hidden`; for a page opened in the web view of a mail or social app, read from the `User-Agent` by
  `app/web/in_app_browser.py`, the steps to open the emailed link in a browser), the device check with its three refused-permission panels, the states connecting,
  lobby, call, failed, left and ended, the unavailable state, in the call the four notices (recording,
  connection being restored, the participant sharing a screen with its stop button, the staff member
  sharing one), the staff member's screen (a second `video`, `hidden`), the captions' box (a `group`
  named "Captions", empty, never a live region), the bar's captions and share toggles (`hidden`) and the
  panel of devices (a button with `aria-expanded` and three lists, `hidden`), one polite status element
  `[data-call-status]` and every sentence the scripts say as `[data-text]`, once (a failure or ended
  sentence is the state's own paragraph). All of it in the page's language; the scripts have no text of
  their own. The root carries `data-call-token-url`, `data-call-seconds` and `data-call-attempts` (the two
  connection settings), `data-call-staff-url` and `data-call-poll-seconds` (the address of our own endpoint for who the participant
  talks to and `embedded_call_chat_poll_seconds`), for a booking that has a chat `data-call-chat-url` and `data-call-chat-max`
  (the chat's address and `embedded_call_chat_max_chars`; the side bar `[data-call-chat]`, `hidden`, with its log, its closed
  sentence, its labelled field and its button, and the chat's sentences as `[data-text]`) and, only when the server found the vendored file whole (placed, checksum of the
  pinned version, equal bytes), `data-call-sdk` and `data-call-sdk-integrity`.
- **`call-page.js` owns** the page's one `state` and the one way to change it, `go(screen, patch)`: a table
  of allowed moves, one `render`, focus on the new heading and one sentence for the live region. It also
  owns the texts and the wiring of the buttons; the way out opens a question first (`leaving`, step 5e: "No, stay"
  takes focus, Escape closes it, "Yes, leave" leaves), and the switch *Own picture* in the call's panel of devices hides or shows the
  participant's own tile without touching the camera (`selfView`). The state also
  holds `panel`, `recording` and `connection` and, from step 5b, `share` (off, asking, mine, theirs),
  `captions` (off, starting, on), `lines`, `interim` and `can` (what the meeting offers); leaving the lobby and
  the call closes the panel, ends the notices, stops showing a share and drops the captions with their lines
  (one function, `inCallParts`, is the start of all of them). `render` shows the two toggles only in the call
  and only where the meeting offers them, sets `data-call-share` on the stage (a hook for the style only) and
  asks `call-render.js` (pure drawing of the call's parts out of the state) to draw the pictures, the notices,
  the sharing switches and the captions' lines. Where focus goes for the stop button that went away with a
  share is decided in `render` out of what had focus when it began (the notice's stop button): no field in the state.
  The picture gives way to what is shown above and below it by layout alone (`call-page.css`): while the call shows,
  the body, main, the call and its section are grids with a `1fr` row under a `min-height` of the window, so the
  picture grows into what is left, from 8 rem up to 16 by 9 of the column's width (`cqw`), and the page scrolls only when
  the minimums do not fit; no script measures anything for it.
- **`call-status.js` owns** the queue behind the one polite status element: one sentence at a time, each
  kept on screen for a minimum time, none dropped, none repeated.
- **`call-sound.js` owns** the level meter (a bar and a text that says whether the participant is heard) and
  the test sound of the check, with the audio context. The call has neither.
- **`call-devices.js` owns** the devices: after the begin button it asks the browser for the camera and the
  microphone (never on load); shows the participant's own picture, native selects for camera, microphone and
  (where the browser allows it) speaker, and toggles to join with either off. A refused permission is told
  apart from a missing device and explained in the panel of that kind. It is the one home of the lists of
  devices and of the one store of chosen device ids: the panel of devices in the call is filled by the same
  list, and a choice made there goes to `call-media.js` (camera, microphone) or to the other side's sound
  (speaker, `setSinkId`, at once; a choice that settles after the call ended says nothing).
- **`call-connection.js` owns** the call from the click that joins on, except the participant's own devices:
  it loads the SDK file with its checksum as `integrity`, then asks `POST …/call/token` (the one request
  the scripts make), initialises the SDK with the token (logs never uploaded, registration temporary, no
  real-time data link at the join: captions ask for it at their own press), creates the meeting from the guest link and joins. An attempt
  that fails or takes longer than `data-call-seconds` leaves the meeting and unregisters, and the next
  starts by itself, up to `data-call-attempts`; one token serves the attempts of a click and is forgotten
  when the joining ends or the platform refuses it (at registration, creating the meeting or joining). A
  file the browser refuses, or that fails to load, ends the joining at once as "not available in this
  page"; a file that never answers is only a failed attempt like any other and, after the last, "we tried
  N times". Then the lobby, the meeting's end, leaving, and the failure state with a sentence per refusal
  of the endpoint. The token lives in memory only: never in storage, an address, the page or a log. Before
  the click nothing is requested and no file is loaded; nothing is stored.
  `tests/web/test_call_page_assets.py` fails on any other network, storage, style, markup or console call.
- **`call-media.js` owns** the participant's camera, microphone and screen in the lobby and the call: taking the
  streams, sending a new one when it arrives and the media is in, giving a device back when it is off (taken
  out of the meeting and stopped; if that is refused it is muted and the page says so), and stopping one
  that cannot be sent. Choosing another camera or microphone in the call takes the new one, sends it by the
  same rule as a toggle and only then stops the old one; a choice that fails keeps the old device. A press
  while the media is being added waits, and is dropped if the call ended. The screen is a third kind of
  stream on the same rule: taken only at the press (the browser's own picker; a closed picker is no error and
  says nothing), sent as the meeting's screen share, never two at once. It ends in one place whoever ends it:
  the stop button, the browser's own control (the track's `ended`), the meeting, the staff member sharing
  theirs (one share in a meeting; one sentence says both) or the end of the call; the capture is stopped
  first, taking it out of the meeting follows. A share that cannot be sent is stopped and said.
- **`call-captions.js` owns** the captions: whether the meeting offers them, the toggle's press (the meeting is
  asked for its real-time link and then to start, in the page's language where the meeting offers that; a start
  that was given up and completes later is stopped again), each caption into the state (the last three lines, an
  interim line until its final text; "You" for the participant's own member and, for the rest, the label of the other side's picture
  (step 5c: "name · term", or the term alone while no name is known, as in the approved mock-up; never the name the
  platform reports) and which lines are shown (`shown`; `call-render.js` draws them as text
  nodes in a box that scrolls inside itself and takes focus only when it can). Captions are in memory only,
  are never put in a live region, and are stopped when switched off and when the call ends.
- **`call-remote.js` owns** the other side's picture, sound and screen: whether their picture moves (said once
  each way), playing their sound (and the button when the browser wants a tap), and the staff member's screen,
  which takes the place of their picture; their start ends the participant's own share through
  `app.callMedia.endShare`, and one sentence says both. A screen that arrives while their share is off waits only as pending (dropped at the end of the call or when it is no longer running) and is not kept as theirs.
- **`call-poll.js` owns** the page's one poll of our own server (step 5c): while the page is in the lobby or the call it asks
  `GET /b/m/{ref}/call/staff` on entering the lobby, on entering the call and then every `data-call-poll-seconds`, with one
  timer and one request in flight. The answer is a name or nothing and is put into `state.staffName`; what the polite
  region last said is kept apart (`state.staffSaid`), so a name learned in the lobby is said once on entering the call,
  the same answer again is not said again, a change is said once more, and a cleared name is not announced (the label is
  the term again). An answer of 404 clears the name; any other refusal or a network error keeps it and doubles the wait to
  the next turn (up to 30 seconds), a success brings the interval back, and nothing is announced for a failure. The poll
  stops on leaving, ending and failing and a page restored from the browser's memory, and an answer on its way is dropped
  when the call's epoch has moved. It asks nobody but our own addresses, never the video platform, and stores nothing. The
  chat of step 7c is asked for in the same turns (`app.chat.wants` and `app.chat.turn`; a turn went well only when both
  requests did), in every state after the start until the chat is closed and read; the poll stops by itself when nothing
  is wanted any more. The visible label on the picture is `aria-hidden`: the picture carries
  the same words as its accessible name, so they are read once.
- **`call-chat.js` owns** the side bar (step 7c): the thread as a log (a polite live region that only gains nodes; every
  message has a node of its own kept by its key and changed only where its words changed, so a reader's place and a screen
  reader's place hold, and the history of a first read is drawn with the region switched off), the labelled field with the
  characters left said in text, sending (the button, Enter; Shift and Enter break the line; a message keeps the identifier
  the page made for it until it is sent, so a retry is the same message), the state of each own message in words, a failed
  send that keeps the text and says so beside the field and in the polite line, and the closed state (the field makes way for
  a sentence that says why; focus moves to it only when the field had it). It has no timer: `call-poll.js` calls its `turn`.
  A staff line keeps the label it was first drawn with. A read that says `more` is followed at once by the next; a send
  answered 403 or 404 (and a read likewise) ends the chat with a sentence and no retry; a send answered 409 `closed`
  leaves the reason to one more read. On a touch keyboard (`(pointer: coarse)`) Enter starts a new line and the button
  sends, and the hint says so. The log is a tab stop only while it scrolls. Everything a participant or a staff member
  wrote is set with `textContent`; nothing is stored in the browser.
- **`call-render.js` owns** the drawing of the call's parts out of the state, as pure functions: the pictures with the
  label on the other side's (the name and the team's word, or the word alone; also the picture's accessible name),
  the notices, the sharing switches and the staff member's screen, the captions' lines and the bar with its
  panel, and in the bar either the way out or the question that follows it (step 5e). It decides nothing and moves
  no focus; `render` in `call-page.js` is the one caller.
- **`call-lobby.js` owns** the waiting room's clock (ADR 0123 step 5e): for an appointment (the root carries
  `data-call-lobby-start`, `data-call-lobby-now`, the server's time at rendering, and `data-call-lobby-late-minutes`,
  `embedded_call_lobby_late_minutes`) it works out, against the server's clock and to the minute, whether the
  appointment begins in n minutes, has begun, or has run late, puts that in the state through `go` (`lobby`,
  `lobbyMinutes`), says the start and the late moment once each, and draws the line and the late notice with the
  organisation's contact details. A direct call and the test call carry no start: no line, no notice.
- **`call-events.js` owns** every registration on the meeting: the staff member letting the participant in,
  the other side's picture and sound, the meeting's end, the staff member's screen starting and stopping, the
  meeting ending the participant's share, what the meeting offers (read each time it says it changed), the
  captions, and the notices: the recording and the connection being restored last while they hold (in the lobby and the call) and are said once each way, a recording
  that began before the lobby is said once when its notice first shows; a connection lost for good ends in the
  failure state. Events of a connection that is over are ignored and what an event carries is never read,
  except a caption's text, which goes to `call-captions.js` and is shown as text.
- The controls of the lobby and the call are one bar, in the markup once, a child of the whole call area (`render`
  shows it on those two screens): the toggles (microphone, camera and, in the call where the meeting offers them, captions and share screen),
  the devices button with its panel and the way out (named "Call controls"; the way out reads "Leave the waiting room" in the lobby and "Leave the call" in the call). It is fixed at
  the foot of the window (a sticky bar leaves the foot at the page's end), and the page keeps room for it at its end; its row of buttons is at most half the window
  (on a window under 32 rem high the buttons are 2 rem high, under 20 rem the toggles' words "on" and "off" are
  for assistive technology only; up to 40 rem wide "Share screen" shows as "Share" and keeps its full name for assistive technology), the panel of devices overlays the page above the row (out of flow, at most half the window less 1.5 rem),
  and scrolls inside itself. `scroll-padding-bottom` and the page's bottom padding exist only while the bar shows and are 4.5 rem (under 72 rem wide, where the longer row of step 5b wraps to two rows: `min(50vh, 8.5rem)`; under 46 rem, three rows: 11.5 rem; under 40 rem, up to five: 17.5 rem; estimates from the buttons' widths, to be measured), the bar's height at most. The panel
  is a disclosure wired in `call-page.js` with the page's other controls.

- **Keyboard:** every control is a native button, link or select in reading order; nothing is a pointer
  gesture. The panel of devices is a disclosure (Escape or its button closes it and focus returns to the button;
  it is no trap: Tab goes on to the way out); the bar of controls stays in view, the picture gives way. Focus moves to the heading of each state (`h1`, or `h2` of a refused-permission panel) and, after
  a successful try again, back to the heading of the check.
- **Live regions:** the one polite status element: checking, ready, no device found, test sound playing,
  camera and microphone on or off, sharing a screen started and stopped (each once), the staff member's
  screen started and stopped (each once; one sentence when it ended the participant's own share),
  captions on, off or not started (the captions themselves are never in it), the staff member's name when it arrives or changes in the call (once each), setting up the call, the first new attempt (the count stays visible),
  waiting to be let in, admitted, left, ended, the other side's camera going off or on, the browser
  blocking the sound (with a button to hear), a device changed or a change that did not work, the recording
  starting and stopping, the connection interrupted and back, and the sentence of why it failed (the heading, which has
  focus, is never repeated). The level meter is never in a live region; its words change only after a short
  while of quiet or sound.
- **Browser features:** `getUserMedia`, `enumerateDevices`, `AudioContext`, `MediaStream`, `AbortController`
  (Baseline widely available); `getDisplayMedia` for sharing a screen, where it exists (a phone has none: the
  toggle is not offered); `setSinkId` for the speaker choice where it exists, in the check and in the call. A browser without them
  keeps the start state with the sentence of what the call needs.
- **Without the scripts:** the start state, the appointment, the sentence that says the call needs a browser
  with JavaScript, a camera and a microphone, the organisation's contact details (or one plain sentence
  when it has none) and, where the organisation allows it, the link to join another way.
- **Used by:** the call page only (`call.html`, with `call-page.css`).
- **Size** (lines): `call-status.js` 56, `call-sound.js` 130, `call-devices.js` 389, `call-connection.js` 439,
  `call-media.js` 342, `call-captions.js` 194, `call-remote.js` 142, `call-render.js` 165, `call-lobby.js` 95, `call-events.js` 110,
  `call-chat.js` 427, `call-poll.js` 168, `call-page.js` 441; about 0.9, 1.8, 4.0, 5.2, 4.3, 2.8, 2.1, 2.5, 1.7, 4.8, 2.7 and 5.7 KB gzipped (in
  the order of the loading; `call-lobby.js` about 1.3 KB), about 6 KB gzipped (styles). `call-connection.js` and `call-devices.js` are the files to watch.

### `call-status.js`

- **ADR:** 0123 points 3, 5, 6, 10, 11, 13 and 16 (steps 4b, 4c, 5a, 5b and 5c). The polite status line; one of the twelve files described under
  `call-page.js` (what it owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-sound.js`

- **ADR:** 0123 points 3, 5, 6, 10, 11, 13 and 16 (steps 4b, 4c, 5a, 5b and 5c). The level meter and the test sound of the check; one of the twelve files described under
  `call-page.js` (what it owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-devices.js`

- **ADR:** 0123 points 3, 5, 6, 10, 11, 13 and 16 (steps 4b, 4c, 5a, 5b and 5c). The devices, their lists and the choice; one of the twelve files described under
  `call-page.js` (what it owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-connection.js`

- **ADR:** 0123 points 3, 5, 6, 10, 11, 13 and 16 (steps 4b, 4c, 5a, 5b and 5c). The call: token, SDK, attempts, lobby, leaving; one of the twelve files described under
  `call-page.js` (what it owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-media.js`

- **ADR:** 0123 points 3, 5, 6, 10, 11, 13 and 16 (steps 4b, 4c, 5a, 5b and 5c). The participant's camera, microphone and screen in the lobby and the call; one of the twelve files described under
  `call-page.js` (what it owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-events.js`

- **ADR:** 0123 points 3, 5, 6, 10, 11, 12, 13 and 16 (steps 4b, 4c, 5a, 5b and 5c). What the meeting tells the page; one of the twelve files described under
  `call-page.js` (what it owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `vendor/webex/meetings.min.js`

- **ADR:** 0123 point 3. Not an island and not ours: a vendored third-party file, listed here so that
  every script under `app/web/static/` has one entry.
- **Server renders:** nothing as a tag. Its address (`/static/vendor/webex/meetings.min.js?v=…`) and its
  checksum are attributes of the call page's root, only when the file is placed and equal to the manifest's
  checksum; `call-connection.js` adds the script element, with `integrity`, at the click that joins.
- **Does:** runs the call for the participant, loaded only after that click. The end-to-end stack replaces it
  with a test double (`e2e/vendor/webex/`, mounted over it in the test container only).
- **Without the script:** the page says the call is not available and links back to the join page; the
  service-app check reports why (the line *Call page SDK file*).
- **Used by:** the call page only (`CALL_CSP`).
- **Size:** 915 KB gzipped (3.13.0), with its own gate of 1.2 MB (`tests/web/test_vendor.py`); exempt
  from the budgets above. Committed and in the image since ADR 0123 step 2b; the manifest next to it
  names the version and the checksum.

### `call-captions.js`

- **ADR:** 0123 points 12, 13 and 16 (step 5b). The closed captions: the toggle, the lines, who speaks; one of the ten
  files described under `call-page.js` (what it owns and never does is in its header), loaded before `call-events.js`
  and `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-remote.js`

- **ADR:** 0123 points 10 and 13 (steps 4c, 5a and 5b). The other side's picture, sound and screen; one of the ten
  files described under `call-page.js` (what it owns and never does is in its header), loaded before
  `call-events.js` and `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-chat.js`

- **ADR:** 0123 point 8 (step 7c). The chat beside the call: the thread, sending, the closed state; one of the
  twelve files described under `call-page.js` (what it owns and never does is in its header), loaded before
  `call-poll.js` and only for a booking that has a chat (the markup names it only then), and started by `call-page.js`.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-echo.js`

- **ADR:** 0136 point 3. The echo test of the test call: it records the microphone of the check for
  `test_call_echo_seconds`, plays the recording back to the chosen speaker through the page's audio context
  and asks whether the participant heard themself; one of the files described under `call-page.js` (what it
  owns and never does is in its header), loaded before `call-poll.js` and only on the test call (the markup
  names it only there), and started by `call-page.js`. The recording stays in memory: no request, no address,
  nothing stored.
- **Used by:** the test call only. **Size:** see `call-page.js`.

### `call-poll.js`

- **ADR:** 0123 points 8, 10 and 13 (step 5c). The one poll of our own server for who the participant talks to; one of the
  twelve files described under `call-page.js` (what it owns and never does is in its header), loaded before
  `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-lobby.js`

- **ADR:** 0123 point 10 (step 5e). The waiting room's clock; one of the files described under `call-page.js` (what it
  owns and never does is in its header), loaded before `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.

### `call-render.js`

- **ADR:** 0123 points 10, 12, 13 and 15 (steps 5a and 5b). How the call's parts look, as functions of the state; one
  of the twelve files described under `call-page.js` (what it owns and never does is in its header), loaded before
  `call-page.js`, which starts it.
- **Used by:** the call page only. **Size:** see `call-page.js`.
