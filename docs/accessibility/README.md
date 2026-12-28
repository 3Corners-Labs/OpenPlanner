# Accessibility: how we keep to it

What we hold ourselves to, how a change of the interface is checked, and how we notice that the
standard moved or that our own checks are out of date (ADR 0161).

| File | What |
|---|---|
| `criteria.toml` | The register: every requirement, the check in CI that covers a part of it, the question a person answers, the passes people did, the gaps we know |
| `conformance.md` | Where we stand, generated from the register. Never edited by hand |
| `../a11y-audit.md` | How a person does a pass, what to add for the call page and the live parts, and the findings in full |

## The standards in short

- **WCAG 2.2, level A and AA**: 55 requirements for web pages, by W3C. WCAG 3 is a draft and not
  expected for some years; W3C itself says that meeting 2.2 is the best way to prepare for it.
- **EN 301 549**: the European standard. It takes over WCAG and adds requirements for, among other
  things, voice and video calls, documentation and support. V4.1.1 (September 2026) uses WCAG 2.2.
- **The law** points at an edition of EN 301 549 through the Official Journal of the EU. On
  2026-12-28 that was still V3.2.1 with WCAG 2.1. An organisation in the Dutch public sector
  publishes an accessibility statement, backed by an examination of at most three years old, and
  brings it up to date every year.
- **WCAG-EM 2.0**: the method by which an auditor picks pages and reports. More than 80 % of the
  requirements need the judgement of a person, so a green CI is never a pass.

The statement belongs to the organisation that offers the service. We deliver the evidence.

## Every change of the interface

1. **Fix at the source.** A fault is solved in a token, a shared style, a shared template or a
   shared script, so that it is gone on every page. A rule for one page or one component is only
   right when the cause is there alone, and the pull request says why.
2. **Check everywhere.** A fault that a person or an auditor found, and that a machine can find,
   becomes a check in `e2e/page-checks.ts` or `e2e/layout.mjs`. It then runs on every page of
   `e2e/pages.json`. A check proves in `e2e/tests/page-checks.spec.ts` that it finds its fault.
   Never add a test of the one page where the fault was found.
   The style sheets are held by `tests/web/test_stylesheets.py`: colours are tokens, motion is only
   for who did not ask for less, nothing wins from a person's own settings, text sizes come from a
   closed list, distances and corners are steps of one scale (`../styling.md`), a class in a template has a rule, and the widget starts from the values of the
   booking page.
3. **List the page.** A new page is in `e2e/pages.json`; that alone gives it every check.
4. **Review.** `pre-pr-review` runs the skill `page-review` on every change of a template, a style
   sheet, a script, the widget or a text. Whoever does it opens the pages and looks at them, in
   light, dark, more contrast and at 320 px, and reads them (`LOOK=<folder>` with
   `e2e/tests/pages.spec.ts`). Its result goes into the pull request.

## The standard check of a page

An auditor looks at accessibility; a person who uses the page sees all of it. Every page of
`e2e/pages.json` gets the same check (`e2e/tests/pages.spec.ts`), and the review judges the rest:

| Subject | The check finds | The review judges |
|---|---|---|
| Accessibility | what axe finds, the Tab key, focus, contrast in every appearance, text spacing | the questions of the register |
| Layout | sideways scroll, something past its box, blocks that touch or overlap, broken words, cut tables | alignment, rhythm, what draws the eye |
| Form | a control without a style, controls on one row that differ in height; in the style sheets: colours, sizes and classes from the shared set | whether the same part looks the same everywhere |
| Text | a text key, an unfilled placeholder, a word twice, a wrong space, a text that was not translated | plain language, one tone, the same word for the same thing |
| Content | no title, not exactly one level 1 heading, something empty, a part that did not load, a link that leads nowhere | whether it is right, complete, and says what to do next |

What we do not add: an accessibility overlay, or a contrast or read-aloud button of our own. A
person has set up their browser, system and reading software for every website. We follow those
settings (`prefers-contrast`, `forced-colors`, `prefers-reduced-motion`, dark in the portal, text
size) and keep the pages readable for screen readers and the read-aloud function of the browser or
an extension. An overlay does not solve a fault in the page and can get in the way of that software.

## A person's pass

- **When:** once a year per surface, before an examination, and after a change that makes a surface
  work differently (a new flow, another menu, another calendar).
- **How:** `../a11y-audit.md`. The questions are those of the register, the same for every surface.
- **Afterwards:** add a `[[pass]]` to `criteria.toml`, one per set-up (a screen reader and a
  browser) from the list `setups`, with what you used in `versions`: a pass with one never hides
  what another found. Write the role of the tester, never a
  name, a disability or an internal address: this repository is public. Each requirement that
  did not pass gets a `[[gap]]` until it is solved; a test holds the two together. Then run
  `uv run python -m scripts.accessibility doc > docs/accessibility/conformance.md`.

## The weekly watch

`accessibility-watch.yml` compares the register with what W3C and ETSI publish and keeps the one
open issue `Accessibility watch <date>`. It lists a new edition, a surface that was not tested in
the last year, an examination older than three years, and a law that nobody read for a quarter. It
closes by itself when nothing is due. A red run means that a source could not be read.

### A new edition

1. Read what changed: W3C's "What's new", or the history in the annexes of EN 301 549.
2. Add, change or remove the requirements in `criteria.toml`. Give a new one its question, and a
   check in `e2e/page-checks.ts` when a machine can find the fault. Update the count in
   `tests/scripts/test_accessibility.py` and the rule tags in `e2e/helpers.ts`.
3. Test the changed requirements by hand on every surface; make a `[[gap]]` of what fails.
4. Set the edition in `[norms]`, and in `[law]` when the Official Journal cites it. Generate the
   report. All of this is one pull request.

### The law

There is no feed for it. Look every quarter whether the Commission's page on the accessibility
standard names a newer edition for Directive (EU) 2016/2102 or (EU) 2019/882, and what
digitoegankelijk.nl asks, and set `checked` in `[law]`.

## Before an outside examination

- [ ] The issue *Accessibility watch* names only the examination itself.
- [ ] Every surface in scope has a pass of a person of the last year, with a screen reader and with
      the keyboard alone.
- [ ] People with a disability have used the booking flow and the call.
- [ ] Every gap is solved, or is known to the organisation with its alternative for the statement.
- [ ] The scope is agreed in writing: which surfaces, WCAG 2.2, which clauses of EN 301 549, the
      login of the identity provider and the organisation's own texts, colours and video included.
- [ ] The suppliers' conformance reports (the video platform, the contact center) are on file.
- [ ] The auditor gets an installation with example data, accounts per role, `conformance.md` and
      the list of pages in `e2e/pages.json`.
