# 0152. A mutation minimum per critical module, not one average

Status: accepted (2026-12-21), requested by the product owner; built in the PR that adds it.
Amends ADR 0006 §3 (an average of 80% over the domain, on every merge to `main`).

## Context

Mutation testing changes the code in small ways and checks that a test fails. It answers one
question: would our tests notice this mistake? That matters more here than elsewhere, because one
model writes most of the code and most of its tests.

Until now one average over `app/domain` and `app/i18n` had to reach 80%. Three things were wrong
with it, measured on 2026-12-21:

- **The average hides the weak spots.** `authorization.py` reached 97.0% and `capacity.py` 98.0%,
  while `login_service.py` reached 65.1%. There, the limit that keeps a login inside the
  organisation of its identity provider is applied twice; removing either one left every login
  test green (removing both did not).
- **It takes too long to run on every merge.** The run of 2026-12-20 took 85 of its 90 minutes for
  56,478 mutants. A day later there were 62,658.
- **Part of it says the same thing twice.** 11,238 mutants come in pairs that replace an argument
  by `None` and leave it out; where both were measured, 783 of 836 pairs had the same outcome.

## Decision

1. **A minimum per module.** Every module in `scripts/mutation_floors.json` reaches at least 90%
   by itself. The list holds the modules where a mistake that no test notices hurts most and
   gives no error of its own: rights, deletion of personal data, capacity, and deadlines. Each
   entry says why it is there.
2. **On every merge to `main` and on every release tag** `main.yml` runs only those modules. One
   module under the minimum fails the run, and a release is not built then. A release candidate
   does not wait for it (ADR 0059 point 2, unchanged).
3. **Every night** `mutation.yml` runs all of `app/domain` and `app/i18n` and lists each module,
   weakest first, in the summary of the run. It has no minimum: it shows where the next weak spot
   is. A module that turns out to guard one of the four subjects moves to the list.
4. **The list cannot be emptied unnoticed.** A listed module without mutants, or with mutants that
   were not judged, fails the run, so a rename does not switch its check off. The list and the
   script are decision paths of the gate (ADR 0078): lowering the minimum or removing a module
   waits for the product owner.
5. **A gap is closed with a test of behaviour**, never with a test that repeats the code to kill a
   mutant. A mutant that changes nothing a caller can see stays; that is what the ten percent is
   for.

What this test does not cover, and what guards it instead: the connections with Webex and the
contact center (contract tests and a real call), a requirement nobody wrote down (review), and
rights in the pages (the authorisation matrix). The run uses the tests of `tests/domain` and
`tests/i18n` only, so a line that only a page test guards counts as not noticed.
`capacity_service.py` is left off the list for that reason: it composes what the capacity pages
show; the rules are in `capacity.py`, `pool_accounting.py` and `pool_booking.py`.

## Settings

None in the application. The minimum and the list are fixed values in the repository, because they
judge the code, not an installation.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1200 | merged |
| 1 | `scripts/mutation_floors.json`, the score per module in `scripts/check_mutation_score.py`, `make mutation` and `make mutation-overview`, the job in `main.yml`, the nightly `mutation.yml`, the decision paths, and the tests that bring every listed module to 90% | #1200 | merged |

## Consequences

- The run on `main` gets shorter and says which module is weak, instead of one number.
- The minimum may be missed by a merge that adds code to a listed module without tests for its
  edges. Then `main` is red and no release can be built until a test is added.
- The nightly overview is read by a person; nothing fails when a module outside the list drops.
