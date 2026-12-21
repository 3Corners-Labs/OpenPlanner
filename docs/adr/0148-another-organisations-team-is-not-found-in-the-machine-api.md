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

A client of organisation A can therefore tell which team slugs exist in organisation B, an
existence oracle across organisations. The admin portal does not have this oracle: since ADR
0138 step 2, a page that reads a row of another organisation answers as not found
(`tenant_boundary`, 404). The machine API kept its 403 because a status code of `/api/v1` is
part of the contract (`docs/agent-api.md`), and CLAUDE.md asks for an ADR before such a change.

## Decision

1. **Another organisation's team answers like an unknown one.** A request for a team whose
   organisation is not the client's own organisation answers `404 group_not_found`, the same
   body as a slug that exists nowhere.
2. **Narrowing stays a 403.** A team of the client's own organisation that its grant does not
   reach (a client narrowed to some teams) still answers `403 insufficient_scope`. The client
   knows its own organisation's teams through `GET /me`, so the 403 reveals nothing.
3. **The refusal stays audited.** The denied call is written as before (`api.call`, outcome
   `denied`, with the decision's reason and the team), so the superuser still sees the probe.
   Only the answer to the client changes.
4. **One place.** `ApiAccessService.authorize` makes the choice. No route answers it on its
   own.

## Settings

None, after checking. The answer is a fixed rule of the API's contract, not a tunable value.

**Fixed on purpose:** that another organisation's team is not found. Making it configurable
would let an installation reopen the oracle that ADR 0138 point 6 closes.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1174 | merged |
| 1 | `ApiAccessService.authorize` answers `group_not_found` for another organisation's team, the denial still audited; `docs/agent-api.md`, the threat-model row and the tests | #1174 | merged |

## Consequences

- **Bots:** a bot that called a team of another organisation gets 404 instead of 403. Both
  were refusals, and a correctly configured bot never makes that call, so no working
  integration changes. The release note says so.
- **Docs:** the error table of `docs/agent-api.md` and the threat-model row *Scope escalation
  or another organisation's group* name the new answer, and the test that proves it is
  renamed.
- **Data flow, manual and migrations:** no change.
