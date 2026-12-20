# 0142. The legacy claims and the modes `legacy` and `shadow` go away

Status: accepted (2026-12-20), requested by the product owner in the conversation of
2026-12-20 as step 4e of ADR 0049. Partly built: steps 0 and 1 in the pull request that adds
this ADR (ADR 0119); steps 2 and 3 are planned for the two releases after it; see *Build
status*. Amends ADR 0049 (point 13: the removal it announced "in a new ADR"), ADR 0039 (point 6:
the claim value of a custom role) and ADR 0013 (point 3: which claims carry rights).

## Context

ADR 0049 put role and scope in one claim, the entitlement claim, and kept the three claims of
ADR 0013 (roles, organisations, groups) behind the deployment switch `OIDC_CLAIM_MODE`. Its
step 4d made `entitlements` the default and kept `legacy` and `shadow` for one release, as the
rollback. Both modes cost something while they exist:

- **Two ways to get rights.** `legacy_grants`, the ambiguity safety net (point 14), the
  `shadow` comparison with its audit event and System status count (step 4a), and the cross
  product of roles and scopes that nobody granted. Every change to authorisation has to be
  thought through twice.
- **Eight platform settings that mean nothing in the default mode**: the claim names
  (`oidc_role_claim`, `oidc_organisation_claim`, `oidc_group_claim`) and the five role values
  (`oidc_role_superuser` … `oidc_role_agent`), with their dry run on the login page.
- **A meaning of the custom role's `claim_value`** (`roles.claim_value`, ADR 0039 point 6): the
  value in the role claim that links the role. `entitlements` mode does not read it; it links
  a custom role by its key (`custom.<id>`, ADR 0049 point 15). The column itself is also the
  role's identity in the configuration package (ADR 0089, 0099), so it is not dropped.
- **Test fixtures that speak the old claims.** The fake identity provider and the login
  helpers send the three claims, so since step 4d `tests/support/settings.py` pins `legacy`;
  the default path is covered by the entitlement tests only.

The organisation providers of ADR 0083 never had the legacy claims: they work in
`entitlements` mode only, inside their organisation. Only the platform provider still can.

ADR 0116 (expand and contract) decides how a persisted name goes away: a release creates or
stops using, the next one drops. A patch release carries no migration.

## Decision

1. **Three releases, one thing each.** With *N* the release that carries step 4d of ADR 0049:
   - **N, announce.** Nothing is removed. System status says in `legacy` and `shadow` that the
     modes are deprecated and stop working in the next release (step 1). The notice only helps if
     step 1 ships in release N: it merges before the release that carries ADR 0049 step 4d is cut.
   - **N+1, stop using.** The code stops reading the legacy claims (step 2). Nothing persisted
     is dropped.
   - **N+2, drop.** The persisted names go (step 3).
2. **A removed mode is refused at start, never mapped.** In N+1 `web` and `worker` refuse to
   start with `OIDC_CLAIM_MODE=legacy` or `shadow`, with a message that names the setting and
   the entitlement claim. A host that still sends only the three claims must not silently get
   another set of rights, or none; it stops at a visible place. `entitlements` stays the only
   accepted value until N+2. In N+2 the field is gone from `Settings`, but the refusal stays: a
   startup check reads the raw environment and refuses a leftover `legacy` or `shadow`. A host
   may skip a release (ADR 0116 point 6 supports two minors behind), and none of the paths may
   end in silently different rights.
3. **N+1 removes, in code:** `ClaimMode.LEGACY` and `ClaimMode.SHADOW`, `legacy_grants`,
   `is_ambiguous` and the `ambiguous_claims` refusal, the shadow comparison
   (`mismatch_detail`), the legacy claim parsing in the OIDC adapter and the session, the
   System status block of step 4a, and the oidc-check lines for the legacy claims. The
   organisation providers and the platform provider then resolve rights the same way.
4. **N+1 stops using, in data:** the eight platform settings above are no longer read, shown or
   dry-run, and a value left in the database is ignored. The custom role's `claim_value` stays
   as the role's stable key (package identity, uniqueness, `is_claim_value` check); it loses
   its meaning as a link to the role claim: the form calls it the role's key, and
   `RoleCatalogue.by_claim_value` goes with the legacy resolution. A later rename of the column
   to `key` is a change of its own (ADR 0116) and not part of this ADR. The audit events
   `auth.entitlement_mismatch` and `auth.ambiguous_claims` are never written again; their rows
   stay in the audit log and keep their labels, since the log is a history.
5. **N+2 drops:** a migration deletes the eight settings' rows (reversible: `down` restores the
   defaults, not the values, ADR 0116), and `OIDC_CLAIM_MODE` itself leaves `Settings` and the
   registry. N+1 and N+2 are minors; a patch carries no migration. A configuration
   package (ADR 0089, 0099) that still holds these keys is read with a note, never refused. The
   two audit events stay registered in the log catalogue, as history.
6. **The development and bundled realms** keep sending the entitlement claim; the role,
   organisation and group attributes and mappers of their users are removed in N+1.
7. **The tests move first.** Step 2 changes the fake identity provider and the login helpers to
   send the entitlement claim and removes the pin in `tests/support/settings.py`; the legacy
   tests go with the code they test, the entitlement tests stay.
8. **The work list is everything reachable from `ClaimMode.LEGACY` and the eight keys**, and
   `make deadcode` is the check. The starting list: `app/domain/entitlements.py`,
   `app/domain/login_mapping.py`, `app/domain/settings_registry.py`, `app/adapters/oidc.py`,
   `app/adapters/configuration_context.py`, `app/cli.py` (`CLAIM_SETTINGS`, the lockout reset),
   `app/main.py` (the wiring), `app/web/settings_labels.py`, `app/admin/role_routes.py` and
   `app/admin/forms.py` (the role form), the System status route and template.
   **Where the old modes are named** change in step 2 (and the leftovers in step 3):
   `.env.example`, the Helm `env.OIDC_CLAIM_MODE` line, `docs/install.md` (*Upgrading*), the
   generated `docs/settings.md`, `docs/settings` entries in the registry, and the manual.
9. **The runbook** drops the `legacy` → `shadow` → `entitlements` procedure in N+1 and keeps the
   section *PingFederate attribute contract*; the manual drops the block *Rights from the
   identity provider* with the System status block.

## Settings

None are added. These go (class C unless stated), as points 4 and 5 say:

| Key | Class | Default | Gone from | Note |
|---|---|---|---|---|
| `oidc_role_claim`, `oidc_organisation_claim`, `oidc_group_claim` | C platform | `roles`, `organisations`, `groups` | N+1 (not read); N+2 (rows deleted) | The claim names of ADR 0013. |
| `oidc_role_superuser`, `oidc_role_org_admin`, `oidc_role_group_admin`, `oidc_role_auditor`, `oidc_role_agent` | C platform | `openplanner-<role>` | N+1 (not read); N+2 (rows deleted) | The role values of ADR 0013. |
| `OIDC_CLAIM_MODE` | B deployment | `entitlements` | N+1 (only `entitlements` accepted); N+2 (removed) | The kill switch of ADR 0049 point 13; with the legacy mode gone there is nothing to switch. |

`idp_mapping_refused_window_days` stays: the mapping page uses it for refused values.

**Fixed on purpose:** the refusal at start (point 2) is not a setting. A switch that let a host
keep the removed modes would keep the code this ADR removes.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted | #1064 | merged |
| 1 | System status marks `legacy` and `shadow` as deprecated, with the release they go in (point 1, N); manual, runbook | #1064 | merged |
| 2 | Stop using (points 2, 3, 4, 6, 7, 8, 9): refusal at start, code, settings, role form, realms, test fixtures | | planned |
| 3 | Drop (point 5): migration for the settings rows, `OIDC_CLAIM_MODE` removed from `Settings` with the startup check for a leftover value | | planned |

## Consequences

- **One way to get rights.** `decide` and `scope_for` read grants from the entitlement claim
  only; the threat model's abuse cases A3 (ambiguous legacy claims) and A13 (`shadow` with a
  richer claim) lose their subject and are marked as removed in step 2, with their tests.
- **An installation that still sends only the three claims has one release to move.** N shows
  the notice; N+1 stops at start. The runbook's *Switching over* is the way; the bundled
  Keycloak already sends the claim.
- **The update path.** A host that pinned `OIDC_CLAIM_MODE=legacy` for the rollback of step 4d
  is refused at start in N+1 until it has moved: the failure is loud and names the cure.
- **Data flow and manual.** `docs/dataflow.md` loses the legacy claims; the manual loses the
  System status block in step 2 and calls the role form's field the role's key.
- **No new dependency, no new setting, no new screen.** The System status block of step 1 sits
  where step 4a put it (Settings > System status).
