# 0163. One register of attacks, counted against public lists

Status: accepted (2026-12-28), requested by the product owner in the conversation of 2026-12-28.
Built: steps 0 and 1. Adds to ADR 0155 (known faults) and ADR 0128 (a second model).

## Context

The product owner asked: what are all the attacks, is the list complete, how do we keep it
complete, how does it recur, and which existing frameworks do we use? The pieces were there: a
threat model per flow (STRIDE), the defences counted against OWASP ASVS, a daily look at known
faults and a plan for an exercise. Nothing could show that no kind of attack was missed, and
nothing said when somebody should look again. No list of attackers' methods was in use.

## Decision

1. **One register**, `docs/attacks/register.toml`: who attacks, for what, how, what stops it, how
   it is seen, the tests that hold it, and who tried it.
2. **Complete means counted.** Each item of these lists has an attack or a reason why it does not
   apply, and a test fails otherwise: MITRE ATT&CK (the 15 tactics of Enterprise), OWASP Top 10,
   OWASP API Security Top 10, OWASP Automated Threats, OWASP Top 10 for Agentic Applications and
   LINDDUN. We count tactics and not the hundreds of techniques of ATT&CK: most of those are about
   workplaces and networks, and a list that nobody can keep current is worth nothing.
3. **It recurs by itself.** `attack-watch.yml` compares the editions every week and keeps one open
   issue with what is due: a new edition, a list last read half a year ago, an attack nobody tried
   in a year. A source that cannot be read fails the run.
4. **A second look by another model** may try an attack: `scripts/attacks.py brief` prints an
   assignment that works with any supplier. No supplier becomes a dependency and no check waits
   for a verdict, as in ADR 0128. A finding counts when a test shows it.
5. **Nothing unsolved in public.** The register names measures; a weakness that is not solved goes
   to a private report.

Rejected: a tool for threat modelling (a second home beside the documents and the tests), and
ISO 27001, the BIO or OWASP SAMM as a list here (they judge an organisation, not a product).

## Settings

None: nothing here runs in the product. The periods are constants of `scripts/attacks.py`.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted | #1299 | merged |
| 1 | The register, the overview, the test, the assignment and the weekly watch | #1299 | merged |

## Consequences

- A new edition, or an attack that nobody ever tried, becomes a visible task instead of a memory.
- The first issue lists nearly every attack as never tried by hand: that is the true state.
- Counted is not proven. The tests show that a measure is there; only an attempt shows that it
  holds.
- An attack that is in none of the lists is still found by people only: after an incident, in the
  exercise and in the penetration test.
