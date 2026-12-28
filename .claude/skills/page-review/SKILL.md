---
name: page-review
description: Review of the pages a change touches in this repo - accessibility (WCAG 2.2 AA and EN 301 549), layout, form, text and content. Checks that a fault is solved at its source and looked for on every page, that new pages are covered, looks at the rendered pages, reads them, and answers what no test can answer. `pre-pr-review` runs it for a change of a template, style sheet, script, the widget or a text; use it on its own for a "page check", "UX review", "layout check", "accessibility check", "WCAG check" or after a UX change.
---

# Page review (repo skill)

Review the scope you are handed; on your own, take the scope of `pre-pr-review` §1. Its read-only
rule holds either way. Read `docs/accessibility/README.md` first. Report findings; do not fix them.

Answer "No interface change" and stop when the scope touches no template, style sheet, script the
browser runs, widget file, email layout, catalogue text or website content.

## 1. Generic, not a point solution

This is the first question, and a finding of medium or higher when the answer is no.

- Is the cause solved where it is: a token, a shared style (`site.css`, the shared part of
  `admin.css`), a shared template or script? Look for the same fault on other pages with a search
  before you accept a rule for one page or one component.
- Does the change add a second rule for something the shared base already settles (focus, target
  size, wrapping, contrast, motion, error messages, live regions)? Name the existing one.
- Is every new page in `e2e/pages.json`? Is a new kind of fault a check in `e2e/page-checks.ts` or
  `e2e/layout.mjs`, with its proof in `e2e/tests/page-checks.spec.ts`, instead of a test of one page?
- Does the change add an overlay, a contrast or read-aloud button, or `forced-color-adjust: none`,
  or does it override a setting of the person's browser or system? High.

## 2. The register's questions

`docs/accessibility/criteria.toml` holds one question per requirement in `person`. Pick the
requirements the change touches and answer them from the code, and in the running page
(`verify-openplanner`) when the change is visible. For a change of:

| Change | At least |
|---|---|
| A colour, a token, a style | 1.4.1, 1.4.3, 1.4.11, 2.4.7, 9.7; also with focus, hover, dark, more contrast |
| Layout | 1.3.2, 1.4.4, 1.4.10, 1.4.12, 2.4.11, 2.5.8 |
| A control or a script | 2.1.1, 2.1.2, 2.4.3, 2.5.2, 2.5.7, 3.2.1, 3.2.2, 4.1.2, 4.1.3 |
| A form or an error | 1.3.5, 3.3.1 to 3.3.4, 3.3.7, 3.3.8 |
| A page or the menu | 2.4.1, 2.4.2, 2.4.5, 2.4.6, 3.2.3, 3.2.4, 3.2.6 |
| A text, an icon, a picture | 1.1.1, 2.4.4, 2.5.3, 3.1.2 |
| Sound, video or the call | 1.2.1 to 1.2.5, 1.4.2 and the clauses of chapters 6 and 7 |
| An email, a document, the manual | 12.1, 12.2, 12.3 |

"Looks fine" is no answer: name the file and line, or what you saw. A question that needs a screen
reader or a real call is answered "a person", and says what to listen for.

## 3. Look at the result and read it

A test sees a rule; only looking shows whether the page is right. For every change that can be
seen, and never skipped because the tests are green:

1. Start the stack (`verify-openplanner`) and run, in `e2e/`,
   `LOOK=<folder> BASE_URL=<stack> npx playwright test tests/pages.spec.ts --project=chromium`, with
   `-g "<page>"` for the pages concerned. A change of a shared style, token or template concerns
   every page. It checks each page and saves it in light, more contrast, dark and at 320 px, in
   every language.
2. Open the pictures, one page of each kind at least. Is the page there at all, with its content
   loaded? Then judge:
   - **Layout:** alignment with what is around it, one rhythm of spacing, nothing squeezed, cut off
     or overlapping, and the most important thing seen first.
   - **Form:** a button, field, card, label and message looks like the same part elsewhere; a state
     is not told by colour alone.
   - **Text:** plain words and short sentences, one tone, the same word for the same thing on every
     page and in the menu, no spelling fault, in Dutch and in English.
   - **Content:** it is right (compare with the code, a number with its source), complete, and says
     what the reader can do next, also when the page is empty, waiting or in error. A participant
     never reads a word of our own (slot, flow, dispatch).
   Compare with a run on `origin/main` when in doubt whether the change caused a fault.
3. A fault you see goes to section 1: solve it at its source, and make a check of it when a machine
   can find it (`e2e/page-checks.ts` or `e2e/layout.mjs` for a page, `tests/web/test_stylesheets.py`
   for a style sheet, `tests/i18n/` for a text).

Name in the output which pages and appearances you looked at. When the stack cannot run, write "Not
looked at", with the reason; that is a finding, not a pass.

## 4. The register itself

- Does the change solve a `[[gap]]`? Then it goes, and `conformance.md` is generated again. Does it
  open one that stays? Then it is added.
- Does the change make a surface work differently? Then its last pass by a person no longer covers
  it: say that a new pass is due.

## Output

```
## Page review
**Verdict:** ready / fix first, and the number of findings
**Requirements touched:** ids, each with its answer in a few words and file:line
**Findings:** numbered, severity, subject (a requirement, layout, form, text or content), file:line, the source to fix it at
**Looked at:** pages and appearances, and what you saw
**For a person:** what to test, on which surface, with what; or "nothing"
```

Severity: *high* when a person cannot finish a task or an auditor would fail the requirement;
*medium* when it hinders or misleads, or is a point solution; *low* for the rest.
