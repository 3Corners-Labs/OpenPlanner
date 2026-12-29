# Attacks: how we know the list is complete, and keep it so

Who would attack OpenPlanner, how, what stops them and how it is seen (ADR 0163).

| File | What |
|---|---|
| `register.toml` | The register: every attack, the tests that hold it, the public lists it is counted against, and who tried it |
| `coverage.md` | The overview, generated from the register. Never edited by hand |
| `../threat-model.md` | The detail per flow: every threat with its measure and test |
| `../asvs.md` | The defences, counted against OWASP ASVS |
| `../assurance/pre-pentest-beta.md` | How our own team attacks a test installation |

## What complete means

No list holds every attack. So we count against several lists that each look from another side, and
a test fails while an item has neither an attack nor a reason why it does not apply.

| List | Looks from |
|---|---|
| MITRE ATT&CK | the intruder: every stage of a break-in, also outside the application |
| OWASP Top 10 and API Security Top 10 | the usual faults of web applications and machine interfaces |
| OWASP Automated Threats | bots that misuse a function that works as designed |
| OWASP Top 10 for Agentic Applications | the AI agents that help to build this product |
| LINDDUN | harm to a participant, also without a break-in |

STRIDE is how `threat-model.md` finds threats per flow; ASVS is how we check defences. Both stay.
ISO 27001, the BIO and OWASP SAMM look at an organisation, not at a product: whoever runs OpenPlanner
applies them. A covered item says that we thought of it, not that nobody gets through.

## The rhythm

| When | What | Who |
|---|---|---|
| Every change | The threat model follows the flow; a new kind of attack joins the register | whoever makes the change |
| Every day | Published images against known faults (ADR 0155) | the workflow |
| Every week | `attack-watch.yml`: a new edition, a list to read again, an attack to try | the workflow, one open issue |
| Every half year | Read every list again at its source | a person |
| Every year | Try every attack by hand; the penetration test by an outside party | team, model, pentester |
| After an incident or a report | Add the attack, its test and its signal | whoever solves it |

## Trying an attack

1. `uv run python -m scripts.attacks brief remove-witness` prints the assignment.
2. Give it to a colleague, or to a language model of another supplier than the one that wrote the
   code: another model has other blind spots. Give it this public repository and nothing else: no
   secrets, no data and no findings that are not solved. `make release-audit` (ADR 0128) does the
   same for everything since the last release.
3. Check every finding against the code. A model is often sure and wrong: a finding counts when a
   test fails because of it.
4. Solve it at the source, look for the same fault elsewhere, and add a `[[tried]]` row.

This repository is public. A weakness that is not solved is a private report (`SECURITY.md`),
never an issue, a row here or a line in an ADR.

## A new edition

Read what changed at the source, change the items and `edition` and `checked` of the list, run the
tests: they name every item without an attack. Add the attack or the reason, then:

    uv run python -m scripts.attacks doc > docs/attacks/coverage.md
