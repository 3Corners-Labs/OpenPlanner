## What

## Why

## Assumptions
<!-- Ambiguous requirements and the assumption taken. -->

## Review questions
1. **Which endpoint or job is new or changed, and is `require_scope` on it?**
2. **Which input comes from outside, and where is it validated?**
3. **Can PII reach a log, error message, URL or external payload here?**
4. **Which test would fail if this change were wrong?**
5. **Is a dependency added, and why?**
6. **Which settings does this add or change (key, class A–D, default, bounds, permission), and which tunable value stays hard-coded, and why?** <!-- ADR 0042 -->
7. **Which admin screen or setting is new or moved, where does it live (scope → object → tab), and why does it fit there?** <!-- ADR 0047; a new section, top-level entry or seventh tab needs an ADR -->
8. **Does this change name a client or a sector (in code, tests, docs, texts or commit messages)?** <!-- ADR 0115; the test in tests/test_terminology.py fails on it -->

## Security review
<!-- Paste the findings of the security-review skill. -->

## Accessibility review
<!-- Paste the output of the accessibility-review skill (ADR 0161), or "No interface change". -->

## How tested

## Checklist
- [ ] I agree to the OpenPlanner Contributor Licence Agreement (`docs/cla.md`)
- [ ] `make check` green
- [ ] Label `ci:full` set if this touches authorisation, navigation, templates or the widget (ADR 0058)
- [ ] Auto-merge enabled; if the *decision gate* is red, this PR changes a decision and waits for the product owner's label `po:approved` (ADR 0078)
- [ ] Release note added in `docs/release-notes/unreleased/` (nl and en) for a `feat`, `fix`, `security` or `perf` change, or the line `Release note: none (reason)` in this description (ADR 0144)
- [ ] Screenshots for UI changes
- [ ] i18n checked (nl/en)
- [ ] Manual updated for every admin screen this PR adds or changes (`docs/manual/`, ADR 0033)
- [ ] Migration reversible: yes / no / n.a.; expand/contract (nothing dropped or renamed that the previous minor still uses; a patch has none, ADR 0116)
- [ ] Docs updated (threat model, dataflow, runbook, ADR) where a flow changed
- [ ] For every ADR this PR builds a step of: its *Build status* row, its Status line and its row in `docs/adr-status.md` say what is built now, not what is decided (ADR 0059)
