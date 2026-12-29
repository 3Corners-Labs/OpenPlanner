# 0100. Admin login requires a second factor, shown by the identity provider

Status: accepted (2026-11-01), requested by the product owner after the question about MFA,
step-up and four-eyes during ADR 0095. Refines ADR 0013 (OIDC) and ADR 0090 (bundled identity
provider). Built: steps 1 and 3 in PR #357, step 2 (the reset flow that asks for the second
factor, realm SMTP from ADR 0106 step 5) in PR #1127. Later on request, on purpose: self-service
limited to the domain suffix, step-up per action, four-eyes and an MFA step of OpenPlanner's own
(points 5, 7 and 9); see *Build status*. Point 9 superseded by ADR 0162: steps 3 and 4 build a real
login and an approval before a heavy change.

## Context

Admins hold broad rights over groups of participants. A password alone is a weak proof, and
OpenPlanner has no accounts of its own (ADR 0013, no break-glass login). The best practice is
that the identity provider owns multi-factor authentication (enrolment, recovery, policy) and
the relying party verifies the proof: the `amr` claim (RFC 8176) and the `acr` claim (OIDC
Core §2), asked for with `acr_values` (OIDC Core §3.1.2.1). The product owner chose the small
version: only MFA, configured at the IdP, requested and checked by OpenPlanner.

## Decision

1. **MFA is the IdP's.** A provider of the organisation (PingFederate) is the IdP team's to
   configure. The bundled Keycloak (ADR 0090) is configured by `deploy/keycloak/realm.template.json`:
   `acr` `mfa` is level 2 (`acr.loa.map`), the client asks for it by default, and the browser
   flow asks for an authenticator app (OTP) or a security key (WebAuthn) at that level.
   `super` must register an OTP at the first login (`CONFIGURE_TOTP`).
2. **Request.** `start_login` adds `acr_values` (`OIDC_ACR_VALUES`, default `mfa`) when not
   empty. An IdP that does not know the value ignores it (it is voluntary, Core §3.1.2.1).
3. **Verify.** `finish_login` (and the trial and test logins, which share the token check)
   refuses an ID token that shows no second factor with `IdentityError("mfa_required")`. The
   proof is an `amr` containing one of `OIDC_MFA_AMR_VALUES` (default the RFC 8176 values
   `mfa`, `otp`, `hwk`, `swk`), or an `acr` equal to one of `OIDC_MFA_ACR_VALUES` (empty: the
   values asked for in `OIDC_ACR_VALUES`). Any other `acr`/`amr` is no proof. Fails closed: a
   missing claim is a refusal. The accepted values are configurable because the `acr` of
   PingFederate is not yet known (tracker S-WP7).
4. **Refusal.** The login callback answers 401 with a clear text (`admin.login_refused.mfa_required`,
   nl and en), records the security event `admin.login` with reason `mfa_required` for
   `anonymous`, and logs `oidc.mfa_missing` with the provider key only. No claim value, name or
   address reaches a log or event.
5. **Organisation providers (step 3).** Each registered provider (ADR 0083) has an MFA
   policy: `off`, `record` or `require`, and the `amr`/`acr` values that count as proof (empty:
   `amr` `mfa otp hwk swk`, no `acr`). `record` is the default: the login goes on, the
   adapter marks the claims (`LoginClaims.mfa_missing`) and the callback writes the security
   event `admin.login.mfa_missing` with `provider:<key>`, no personal data. `require` refuses
   as point 3. The test login reports whether a second factor showed, so the superuser can
   verify the values before choosing `require`. The platform provider keeps the switch of
   point 6. These are columns of the registration (migration 0082), set by the superuser on
   the Login sub-tab: a protection that can only be lowered by someone who may register the
   provider, audited as `idp.updated`, never a class C/D setting. Whether OpenPlanner adds an
   MFA step of its own where a provider gives none (TOTP held in OpenPlanner) is a separate
   decision: it makes OpenPlanner hold authentication secrets and needs its own ADR.
6. **The switch.** `ADMIN_MFA_REQUIRED` (class B, default `false`). It is set to `true` for the
   bundled Keycloak (ADR 0090; by hand in `.env` until its installer step), whose realm
   enforces MFA. For another provider it stays off until the IdP team names its `amr`/`acr`
   values; then the operator sets them and turns the switch on. Why not on by default: an
   unknown policy would lock every admin out. A protection is never switched off from the
   portal (class B).
7. **Self-service at the bundled Keycloak.** The realm sets `resetPasswordAllowed`, so the
   login prompt offers *Forgot password*, and a user changes the password and registers the
   authenticator app again (delete the old OTP, add a new one) under *Signing in* in the
   Keycloak account console. Both are the IdP's, not OpenPlanner's. *Forgot password* runs the
   realm's own flow `openplanner reset` (step 2): the mailed link, then the OTP or security key
   the user already has, then a new password (Keycloak sets the password only once the flow has
   passed, so a wrong code leaves the old one); it offers no setup of a new one and removes none.
   Keycloak's built-in `reset credentials` flow ends in a conditional *Reset OTP*: with only the
   mailbox, someone set a new password and registered an OTP of their own and then logged in with
   a second factor (Keycloak 26.8.1, 2026-12-20). With the realm's flow that stops at the existing
   OTP, and a user without a second factor cannot reset by mail at all (the same refusal as a
   wrong password, so no account is revealed); such a user goes to the superuser (point 8). A
   realm is imported once, so the installer gives a realm made before step 2 the same flow
   (`idp_reset_flow` in `scripts/install.sh`). The realm's outgoing mail (SMTP) that the link needs
   is set by the installer (`idp_mail`, ADR 0106 step 5, PR #483). Limiting *Forgot password* to
   users whose email domain suffix is active on the bundled Keycloak (ADR 0083 domain routing) is
   later, on request: the bundled realm holds the platform's own staff, and the filter needs a
   Keycloak extension.
8. **Locked out** (lost authenticator, a policy that sends no `amr`): fixed at the IdP; no
   break-glass login (ADR 0042 §8). `docs/runbook.md` says how, with the bundled Keycloak and
   with the host CLI.
9. **Not now.** Step-up per action (the half-built `RequirePermission(fresh=True)` with
   `ADMIN_REAUTH_MINUTES`) asking for MFA again, and four-eyes approval of a sensitive change
   by a second admin, are later options, built only on request.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `ADMIN_MFA_REQUIRED` | B deployment | `false` (`true` for the bundled Keycloak) | bool | environment | A protection: switching it off is never C or D. Not A: the login works without it. |
| `OIDC_MFA_AMR_VALUES` | B deployment | `hwk mfa otp swk` | space separated | environment | Which `amr` values show a second factor; the IdP's policy names them. |
| `OIDC_MFA_ACR_VALUES` | B deployment | empty (the values asked for) | space separated | environment | Which `acr` values show a second factor; PingFederate's is not yet known. |
| `OIDC_ACR_VALUES` | B deployment | `mfa` | space separated; empty asks for nothing | environment | Tied to what the IdP's policy is called; wrong values lock the login, so not in the portal. |

**Fixed on purpose:** the refusal itself (fail closed on a missing claim) is not a setting.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 3 | Per-provider MFA policy `off`/`record`/`require` and accepted values for organisation providers (point 5): migration 0082, Login sub-tab, security event, test login | #357 | merged |
| 2 | *Forgot password* asks for the existing OTP or security key: flow `openplanner reset` in the realm template and `idp_reset_flow` in the installer for a realm made before it (point 7); realm SMTP came with ADR 0106 step 5 (#483) | #1127 | merged |
| 1 | `app/domain/mfa.py`, `acr_values` and the check in `app/adapters/oidc.py`, the two settings, login message, Keycloak realm flow, runbook, threat model, manual | #357 | merged |

## Consequences

An installation that turns the switch on while its IdP does not emit `amr`/`acr` stops logging
in until the IdP team maps its MFA policy or the switch is turned off again. The Keycloak flows in the
realm template are checked by a structure test; the reset flow and the installer's steps were run
against Keycloak 26.8.1 (2026-12-20); a live run on the bundled `idp` belongs to the next host
test. A staff member without a second factor cannot use *Forgot password*; the superuser resets
the password in the admin console (`docs/runbook.md`). `docs/settings.md`, `.env.example`, `docs/runbook.md`,
`docs/threat-model.md`, `docs/manual/{nl,en}/staff.md` and `organisation-login.md` are updated.
