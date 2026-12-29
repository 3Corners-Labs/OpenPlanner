# Accessibility: where we stand

Generated from `criteria.toml` by `python -m scripts.accessibility doc` (ADR 0161). Do
not edit by hand. This is our own working record, not an accessibility statement and not
an examination by an auditor.

Held against: WCAG22 of 20241212, EN 301 549 V4.1.1, WCAG-EM of 20260723. The law points at EN 301 549 V3.2.1 (read on 2026-12-28). The Dutch rules for the public sector ask for WCAG 2.1 A and AA (50 criteria) until V4.1.1 is cited in the Official Journal; then WCAG 2.2 (55). No edition is cited under the European Accessibility Act yet. We hold ourselves to WCAG 2.2 and V4.1.1 already.

## Tested by a person

| Surface | Last pass | With | Did not pass |
|---|---|---|---|
| Booking pages and the page of an appointment | never | | not judged |
| Embedded widget | never | | not judged |
| Call page, test call and waiting room | never | | not judged |
| Admin portal | never | | not judged |
| Emails, calendar files and documents | never | | not judged |
| Public website | never | | not judged |

Last examination by an outside auditor: none yet.

## Known gaps

| Requirement | Surface | What | Next |
|---|---|---|---|
| 6.2.1.1, 6.2.1.2 | Call page, test call and waiting room | The call page has voice but no real-time text. The chat sends whole messages, exists only where a service chose it, and is not real-time text in the sense of the standard. Looked up on 2026-12-28: the published web SDK (plugin-meetings 3.13.1) and the supplier's conformance reports for the web app (45.7) and the contact center (2.0) do not name real-time text, and staff type in the supplier's agent desktop, which sends whole messages. | Ask the supplier for a written answer, and the auditor how they judge this clause for a call in a web page. Then decide: a place of our own where staff type during a call, or the limit stated in the accessibility statement with the alternative. |
| 1.2.4 | Call page, test call and waiting room | Live captions show only when the meeting offers them. The group check warns when the video site has the option off, but nobody has seen Dutch live captions in a real call yet (open decision O8). | Settle O8 with the organisation that runs the service, and prove Dutch captions in a real call. The Dutch public-sector rules leave live captions out; WCAG 2.2 AA does not. |
| 6.1.1, 6.1.2, 6.5.2, 6.5.3, 6.5.4 | Call page, test call and waiting room | Sound and picture quality come from the video platform; the supplier publishes a conformance report for its web app, not for the web SDK, and not on EN 301 549. | Ask the supplier for its accessibility conformance report (VPAT, EN 301 549 edition) for the web SDK and keep it with the assurance documents. |
| 12.3 | Booking pages and the page of an appointment | No page tells a participant which accessibility features exist, how to use them and where to report a problem; the pages have no link to an accessibility statement. | ADR 0161 step 3: the organisation's statement address as a setting with its link on every participant page, and a topic in the manual. |
| 1.2.5 | Call page, test call and waiting room | The manual says that audio description of an instruction video is the organisation's own responsibility; the upload form does not ask for it, so a video without it can go live. | ADR 0161 step 3: ask it on the upload form, next to the captions and the transcript. |

## Every requirement

*Checked in CI* covers a part of a requirement; *A person judges* is the rest. The state
is that of the last passes by a person.

### WCAG 2.2, level A and AA (55)

| | Requirement | Level | Checked in CI | A person judges | State |
|---|---|---|---|---|---|
| 1.1.1 | Non-text content | A | axe, shell | Does the text alternative say what the image or icon means here, and is a decorative one empty? | not judged |
| 1.2.1 | Audio-only and video-only (prerecorded) | A | – | Is there a recording with only sound or only picture, and does a text say the same? | not judged |
| 1.2.2 | Captions (prerecorded) | A | instruction | Do the captions of the instruction video match what is said, sounds included? | not judged |
| 1.2.3 | Audio description or media alternative (prerecorded) | A | instruction | Does the transcript of the instruction video also tell what is only shown? | not judged |
| 1.2.4 | Captions (live) | AA | captions | Do captions appear in a real call, in the language spoken, and can they be followed? | gap |
| 1.2.5 | Audio description (prerecorded) | AA | – | Is anything in the instruction video only shown, and is it described in the sound? A transcript is not enough here. | gap |
| 1.3.1 | Info and relationships | A | axe, shell | Are headings, lists, tables, groups and labels announced as what they look like? | not judged |
| 1.3.2 | Meaningful sequence | A | – | Does the page read in a sensible order with a screen reader and with the browser's read-aloud function? | not judged |
| 1.3.3 | Sensory characteristics | A | – | Does no instruction depend on shape, colour, place or sound alone? | not judged |
| 1.3.4 | Orientation | AA | – | Does every page work in portrait and in landscape on a phone? | not judged |
| 1.3.5 | Identify input purpose | AA | axe | Does the browser offer to fill in name, email address and phone number? | not judged |
| 1.4.1 | Use of colour | A | axe, pages | With the page in greyscale: is every state, link, error and chart series still clear? | not judged |
| 1.4.2 | Audio control | A | axe | Does no sound start by itself for more than three seconds, or can it be stopped at once? | not judged |
| 1.4.3 | Contrast (minimum) | AA | axe, shell, pages, theme | Text on images, gradients and disabled-looking controls, which axe reports as undecided. | not judged |
| 1.4.4 | Resize text | AA | axe | At 200 % text size: is everything there and usable? | not judged |
| 1.4.5 | Images of text | AA | – | Is there no picture of text, apart from a logo? | not judged |
| 1.4.10 | Reflow | AA | pages, islands | At 320 px: no sideways scroll except inside a data table, and nothing lost. | not judged |
| 1.4.11 | Non-text contrast | AA | theme | Do field borders, icons, focus rings, charts and switches stand out at 3:1 in every appearance? | not judged |
| 1.4.12 | Text spacing | AA | pages | With the text spacing bookmarklet: does no text overlap? | not judged |
| 1.4.13 | Content on hover or focus | AA | – | Can a tooltip be dismissed with Escape, pointed at, and does it stay until dismissed? | not judged |
| 2.1.1 | Keyboard | A | pages, booking, widget | Can every task be finished with the keyboard, the calendar and the call controls included? | not judged |
| 2.1.2 | No keyboard trap | A | pages | Does focus leave every part again, the video, the chat and the pop-ups included? | not judged |
| 2.1.4 | Character key shortcuts | A | – | Is there no shortcut of a single letter, digit or sign, outside the part that has focus? | not judged |
| 2.2.1 | Timing adjustable | A | – | Does nothing a person fills in expire without a warning and a way to go on (the session, the held time, the call)? | not judged |
| 2.2.2 | Pause, stop, hide | A | live | Can everything that updates or moves by itself be paused? | not judged |
| 2.3.1 | Three flashes or below threshold | A | – | Does nothing flash more than three times a second? | not judged |
| 2.4.1 | Bypass blocks | A | axe, shell | Does the skip link work and move the focus? | not judged |
| 2.4.2 | Page titled | A | axe, shell | Does each title say which page and which step this is, an error included? | not judged |
| 2.4.3 | Focus order | A | pages, booking | Does focus go to a sensible place after a step, an error and a closed pop-up? | not judged |
| 2.4.4 | Link purpose (in context) | A | axe, shell | Is each link clear from its text or its sentence? | not judged |
| 2.4.5 | Multiple ways | AA | – | Is each page found in two ways, unless it is a step in a process? | not judged |
| 2.4.6 | Headings and labels | AA | – | Do headings and labels say what follows? | not judged |
| 2.4.7 | Focus visible | AA | pages | Is the focus easy to find on every control, in light, dark and forced colours? | not judged |
| 2.4.11 | Focus not obscured (minimum) | AA | pages | Does the focused control stay in sight under fixed bars, also on a phone and when zoomed in? | not judged |
| 2.5.1 | Pointer gestures | A | – | Does everything work with one finger and one tap? | not judged |
| 2.5.2 | Pointer cancellation | A | – | Does nothing happen on press, and can a press be undone by moving away? | not judged |
| 2.5.3 | Label in name | A | axe | Can voice control press each button by the words on it? | not judged |
| 2.5.4 | Motion actuation | A | – | Does nothing react to shaking or tilting? | not judged |
| 2.5.7 | Dragging movements | AA | – | Is there a way without dragging for everything that can be dragged? | not judged |
| 2.5.8 | Target size (minimum) | AA | axe, shell | Are targets 24 by 24 px or spaced as such, also in dense tables? | not judged |
| 3.1.1 | Language of page | A | axe, shell | Is the language of the page the language that is read out? | not judged |
| 3.1.2 | Language of parts | AA | axe | Is text in another language marked, an organisation's own texts included? | not judged |
| 3.2.1 | On focus | A | – | Does nothing change only because it gets focus? | not judged |
| 3.2.2 | On input | A | – | Does choosing or typing never open another page without a warning? | not judged |
| 3.2.3 | Consistent navigation | AA | – | Is the menu in the same order on every page? | not judged |
| 3.2.4 | Consistent identification | AA | – | Does the same function have the same name and icon everywhere? | not judged |
| 3.2.6 | Consistent help | A | – | Are contact details and help in the same place on every page that has them? | not judged |
| 3.3.1 | Error identification | A | – | Is each error said in text, with the field it is about? | not judged |
| 3.3.2 | Labels or instructions | A | axe, shell | Is it clear what to fill in, and what is required, before an error? | not judged |
| 3.3.3 | Error suggestion | AA | – | Does each error say how to put it right? | not judged |
| 3.3.4 | Error prevention (legal, financial, data) | AA | – | Can a booking be checked, corrected or cancelled, and a deletion be confirmed? | not judged |
| 3.3.7 | Redundant entry | A | – | Is nothing asked twice in one process, moving an appointment included? | not judged |
| 3.3.8 | Accessible authentication (minimum) | AA | – | Can a person log in with a password manager and paste a code, on the identity provider's pages too? | not judged |
| 4.1.2 | Name, role, value | A | axe, shell, islands | Does a screen reader say the name, the role and the state of every own control, the calendar and the switches included? | not judged |
| 4.1.3 | Status messages | AA | live, chat | Is a result, an error or a new message read once, without moving the focus? | not judged |

### EN 301 549, beyond the web criteria (26)

| | Requirement | Level | Checked in CI | A person judges | State |
|---|---|---|---|---|---|
| 5.2 | Activation of accessibility features | EN | – | Can each accessibility feature we describe (captions, dark, more contrast) be switched on by the person who needs it, without help? | not judged |
| 5.4 | Preservation of accessibility information during conversion | EN | – | Does a page that is printed or exported (a report, a calendar file) keep headings, labels and language? | not judged |
| 6.1.1 | Voice communication interoperability | EN | – | Does our documentation name the specifications the call uses for its sound? | gap |
| 6.1.2 | Audio bandwidth for voice communication | EN | – | Does the video platform carry the sound band the clause asks for? Ask the supplier for its conformance report. | gap |
| 6.2.1.1 | Real-time text: functionality | EN | – | Can the participant and the staff member type to each other in real time during the call, letter by letter? | gap |
| 6.2.1.2 | Real-time text: together with voice | EN | – | Can both be used at the same time? | gap |
| 6.3 | Caller ID | EN | – | Does a screen reader read who is calling or speaking, in text? | not judged |
| 6.5.2 | Video: resolution | EN | – | Is the picture sharp enough for sign language? Ask the supplier for its conformance report. | gap |
| 6.5.3 | Video: frame rate | EN | – | Does the picture move smoothly enough for sign language? Ask the supplier for its conformance report. | gap |
| 6.5.4 | Video: synchronisation of sound and picture | EN | – | Do sound and lips match to within 100 ms? Ask the supplier for its conformance report. | gap |
| 6.5.5 | Video: indicator of audio | EN | – | Can a person who does not hear see that somebody is speaking? | not judged |
| 6.5.6 | Video: all active participants shown | EN | – | Where a speaker is pointed out: is a person who signs pointed out too? | not judged |
| 7.1.1 | Subtitle playback | EN | instruction, captions | Can the subtitles of the instruction video and the captions of the call be switched on? | not judged |
| 7.1.2 | Subtitle synchronization | EN | – | Do the subtitles of the instruction video appear together with the words? | not judged |
| 7.1.3 | Preservation of subtitles | EN | – | Does the instruction video show the subtitles as they were uploaded, marks and line breaks included? | not judged |
| 7.1.4 | Subtitle characteristics | EN | – | Can the participant change how the captions look (size, colour, background)? | not judged |
| 7.1.5 | Spoken subtitles | EN | – | When an instruction video has spoken subtitles, can they be switched on? | not judged |
| 7.2.1 | Audio description playback | EN | – | Can a participant choose a version of the instruction video with audio description, when the organisation has one? | not judged |
| 7.2.2 | Audio description synchronization | EN | – | When there is audio description, does it keep step with the picture? | not judged |
| 7.2.3 | Preservation of audio description | EN | – | Is audio description that was uploaded with the video still there when it plays? | not judged |
| 7.3 | User control of accessibility features of video | EN | captions | Are the captions switched on with one action, at the same level as the volume? | not judged |
| 9.6 | WCAG conformance requirements | EN | – | Does each process conform from its first page to its last, the login and the pages of others included? | not judged |
| 9.7 | User preferences for web pages | EN | pages, islands | Do the browser's and the system's settings for colour, contrast, text size and motion win from ours? | not judged |
| 12.1 | Accessible information about products | EN | – | Do the manuals (web, Word, PDF) meet the same requirements? | not judged |
| 12.2 | Accessible information about services | EN | – | Do the emails, the calendar file and the help texts meet the same requirements? | not judged |
| 12.3 | Accessibility and compatibility features | EN | – | Is there a page that says which accessibility features exist, how to use them and where to get help with them? | gap |

The names under *Checked in CI*:

- axe: `e2e/tests/a11y.spec.ts`
- shell: `e2e/tests/admin-shell.spec.ts`
- pages: `e2e/tests/pages.spec.ts`
- booking: `e2e/tests/booking-flow.spec.ts`
- islands: `e2e/tests/islands.spec.ts`
- widget: `e2e/tests/widget.spec.ts`
- live: `e2e/tests/live-region.spec.ts`
- chat: `e2e/tests/call-page-chat.spec.ts`
- captions: `e2e/tests/call-page-sharing-captions.spec.ts`
- theme: `tests/domain/test_theme.py`
- instruction: `tests/domain/test_instruction.py`
