# 0161. Accessibility: one register, checked at every change and against the latest standard

Status: proposed (2026-12-28), requested by the product owner in the conversation of 2026-12-28.
Partly built: steps 0 to 2 in the PR that adds it; steps 3 to 5 planned. Extends ADR 0118 (the
gates of a page with islands) and ADR 0123 (the call page). Same way of reporting as ADR 0155.

## Context

The product owner wants to pass an examination by an outside auditor, and wants every change of the
interface and every new edition of the standard to be followed. Contrast, the keyboard and support
for text to speech were named. The controls must be generic, not one solution on top of another, and
whoever changes the interface must look at the result.

What we had: axe on every page, Lighthouse, keyboard runs of the main flows, and checklists for a
person for two parts of the product. What was missing:

- **Nobody watched the standard.** EN 301 549 V4.1.1 appeared in September 2026, with WCAG 2.2 and
  requirements for calls that no document of ours named.
- **A green CI was easily read as "accessible".** DigiToegankelijk writes that more than 80 % of the
  requirements need the judgement of a person. No person has done a pass yet.
- **The checks looked at a page at rest, in light.** The first run of the checks of this ADR found
  that every focused link of the portal had too little contrast on its yellow fill, that numbers in
  the busiest-hours table had too little in dark with more contrast, and that four pages scrolled
  sideways at 320 px. Looking at the pictures then showed what no check saw: words broken in the
  middle on nine pages, and forms whose class had no rule in any sheet. Both are checks now. The keyboard test of the island pages passed as soon as one control took focus.
- **Faults were solved where they were found.** Four rules let a code or a value wrap in one
  component each, while other pages went wrong.

## Decision

1. **The bar is WCAG 2.2 A and AA and the clauses of EN 301 549 V4.1.1 that apply to a web service
   with a video call**, ahead of the law, which still points at WCAG 2.1. WCAG 3 is a draft; we
   follow it when it is a recommendation.
2. **One register.** `docs/accessibility/criteria.toml` holds each requirement with the check in CI
   that covers a part of it, the question a person answers, the passes people did, and the known
   gaps. `conformance.md` is generated from it. It says "not judged" until a person looked, whatever
   CI says.
3. **A fault is solved at its source and looked for everywhere.** The source is a token, a shared
   style, template or script. The check goes into `e2e/wcag.ts` and runs on every page of
   `e2e/pages.json`; it proves on a small page that it finds its fault. No tests of one page for a
   rule that holds for all.
4. **The style sheets are held as one system** by `tests/web/test_stylesheets.py`: colours are
   tokens, every token exists, motion is only added for who did not ask for less, nothing wins from
   a person's own settings, the portal's text sizes come from a closed list, a class in a template
   has a rule, and the widget starts from the same values as the booking page.
5. **Whoever changes the interface looks at the result.** The skill `accessibility-review` is part
   of the review before every pull request. It answers the register's questions for what changed,
   and requires looking at the pages in light, dark, more contrast and at 320 px. "Not looked at"
   is a finding.
6. **A weekly watch.** `accessibility-watch.yml` compares the register with the editions W3C and
   ETSI publish. It also lists a surface without a pass in the last year, an examination older than
   three years and a law nobody read for a quarter. It keeps one open issue. A source that cannot be
   read turns the run red.
7. **The person's own settings and software win.** No accessibility overlay, and no contrast or
   read-aloud button of our own. We follow the settings of the browser and the system, and test that
   screen readers and read-aloud functions can use the pages.
8. **People decide whether it is good enough**: a pass per surface every year, use by people with a
   disability, and an outside examination by WCAG-EM. The accessibility statement is the
   organisation's; we deliver the evidence.

## Settings

None in steps 1 and 2: everything runs in this repository. Step 3 adds the address of an
organisation's accessibility statement (class D).

**Fixed on purpose:** the periods of the watch (a year, three years, a quarter), which follow rules
outside this project, and the thresholds of WCAG.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #PRNUM | merged |
| 1 | The register with its report, the weekly watch, the review skill, the pass for every surface | #PRNUM | merged |
| 2 | The checks on every page (`e2e/wcag.ts`) and on the style sheets; the faults they found solved | #PRNUM | merged |
| 3 | The organisation's accessibility statement: its address as a setting, a link on every participant page, a manual topic on the accessibility features (EN 301 549, 12.3), and a question about audio description where the instruction video is uploaded | | planned |
| 4 | The first pass by a person on every surface, and use by people with a disability | | planned |
| 5 | Real-time text and live captions in the call: the supplier's conformance report, the auditor's reading, then a decision | | planned |

## Consequences

- The issue *Accessibility watch* is open from the first run, because no person did a pass yet. That
  is the true state, and it is public.
- **The call page is the greatest risk in an examination by the whole of EN 301 549.** Clause 6.2.1.1
  asks for real-time text wherever there is two-way voice. The chat is not that. We cannot solve it
  by ourselves, because the call runs on the supplier's SDK.
- The Chromium job of the full lane takes longer: about 80 pages, each walked with the Tab key.
- The checks know the pages as they open. A dialog or a step after a click is covered by its own
  flow test, which can call the same checks.
- The keyboard test of the island pages is gone; the one on every page replaces it, in Chromium
  only. Firefox and WebKit keep the keyboard runs of the main flows.
- The public website has its own style sheet, with colours outside its tokens. It passes axe; the
  rules of point 4 do not hold for it yet.
- The portal has 16 text sizes, more than it needs. The list is closed; making it shorter is a
  change of its look and a pull request of its own.
