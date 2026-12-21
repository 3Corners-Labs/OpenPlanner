# 0148. Another organisation's team is not found in the machine API

Status: accepted (2026-12-21) by the product owner's approval of the pull request that adds it
(`po:approved`, ADR 0078); requested by the product owner in the conversation of 2026-12-21,
after the review of ADR 0138 step 2 (#1113). Built: steps 0 and 1 come in that same pull request
(ADR 0119); see *Build status*. Amends ADR 0023 (the machine API and its error table) and
follows ADR 0138 point 6 (a row of another organisation answers as not found).

## Context

The machine API (`/api/agent/v1`, ADR 0023) refuses a team in two ways:

- **A slug that exists in no organisation:** `404 group_not_found`.
- **A slug of another organisation's team:** `403 insufficient_scope`, decided by
  `decide_client` after `ApiAccessService.authorize` read the team wherever it is.

A client of organisation A can therefore tell from the answer which team slugs exist in
organisation B. The threat model (H5) named this and accepted it, because a slug is public: the
booking page `/g/{slug}` shows that a team exists.

Two things have changed since. ADR 0138 allows several organisations that do not know each other
on one installation, and its point 6 makes a row of another organisation answer as not found. The
portal and the widget do so since step 2; the machine API is the exception. A status code is part
of the API's contract (`docs/agent-api.md`), so the change needs an ADR.

The gain is one rule for every surface, not a secret: a slug can still be tried on `/g/{slug}`.

## Decision

1. **Another organisation's team answers like an unknown one.** A request for a team whose
   organisation is not the client's own answers `404 group_not_found`, with the same status, body
   and headers as a slug that exists nowhere. This replaces the acceptance in H5.
2. **An own team out of reach stays a 403.** A team of the client's own organisation that a
   narrowed client does not reach still answers `403 insufficient_scope`, which tells the
   integrator to widen the client. The client can learn that a sibling team exists; that is
   accepted, as it stays inside one organisation. `GET /reports/usage?group=` keeps answering
   `group_not_found` for every team outside the grant, as it did.
3. **The refusal stays audited.** The denied call is written as before: action the scope (for
   example `availability:read`), outcome `denied`, under the organisation of the team that was
   tried, so that organisation's admins and the superuser see it.
4. **One place.** `ApiAccessService.authorize` makes the choice for every route with a team in
   its path.

**Residual risk, accepted.** Only a refusal for an existing team writes an audit event, so it
takes slightly longer than one for an unknown slug, and repeated calls can tell them apart. What
that reveals is what `/g/{slug}` shows to anyone.

## Settings

None, after checking. The answer is a fixed rule of the API's contract, not a tunable value.

**Fixed on purpose:** that another organisation's team is not found. It is the rule of ADR 0138
point 6 on every surface, and a contract that differs per installation helps no integrator.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1174 | merged |
| 1 | `ApiAccessService.authorize` answers `group_not_found` for another organisation's team, the denial still audited; `docs/agent-api.md`, the threat-model rows and the tests | #1174 | merged |

## Consequences

- **Bots:** a bot that called a team of another organisation gets 404 instead of 403. Both
  were refusals, and a correctly configured bot never makes that call, so no working
  integration changes. The release note says so.
- **Docs:** the error table of `docs/agent-api.md` and two threat-model rows (*Scope escalation
  or another organisation's group*, and H5) name the new answer.
- **Data flow, manual and migrations:** no change.
