# 0095. Staff and roles of the bundled identity provider, managed in the portal

Status: accepted (2026-11-01, `po:approved` on #310), requested by the product owner. Extends
ADR 0090 (bundled identity provider), ADR 0013 (OIDC admin login), ADR 0049 (entitlements) and
ADR 0083 (identity providers per organisation). Built: steps 1–4 merged (#361); step 5 merged
(#959, with the System status directory check of ADR 0106 step 2, #429): System status names the
platform's provider and the directory state, data flow and the end-to-end run; step 6 merged
(#PRNUMBER): *Change e-mail address*. Point 4's console
link is dropped: ADR 0126 made the console reachable on the host's loopback only, so
System status points the superuser to the runbook instead of a link; see *Build status*.
Amended on 2026-11-01 (re-evaluation): point 3's `staff.manage` is the permission ADR 0046
already defines (suspend, end sessions), extended here with create, change and disable for the
bundled provider; it is not a second permission of the same name. This ADR amends ADR 0046 U1
for the bundled provider only. The claims written follow ADR 0049 E1 (role key and `idp_key`).
Decided on 2026-12-20 (product owner, in conversation): `KEYCLOAK_DIRECTORY_CLIENT_SECRET` stays
class A. It is tied to the host, which is one of the reasons ADR 0042 §1 gives for A: the installer
generates it once, writes it to the host's environment and into the realm import of the same
Keycloak in one step (`deploy/keycloak/realm.template.json`; a test checks that both sides hold the
same value), and rotates it together with `OIDC_CLIENT_SECRET`. A sealed copy in the database
(ADR 0008) would be a second value that has to match the host's Keycloak, and it would be edited
in a portal whose own login depends on that Keycloak. Where the platform's provider is the
operator's own, the directory is not used and the secret is absent.

Amendment of 2026-12-20, built as step 6. The product owner asked in conversation for an action
that changes a staff member's e-mail address; the rules below are approved with the pull request
that builds it. The actions of point 2 gain *Change e-mail address*, under the same
`staff.manage`. The address is where a password reset goes, and the realm lets a person ask for
one on the login page, so whoever sets an address can become that person. Therefore:

- An admin changes the address only of a person who works in no place outside the admin's scope
  (the rule of disabling) and who holds no right in scope that the admin lacks (the rule of
  granting, point 3). The superuser changes anyone's. A refusal is audited, and so is from
  now on a refused disabling of a person who works elsewhere. The audit event of a change or
  such a refusal names the admin and the provider's id of the person, never an address.
- The own address is the one change an admin makes to themselves, an exception to "nobody
  changes themselves": it gives no rights and the user name keeps working.
- An address that is someone else's address or user name, or that lies under a login suffix
  (the current one or a replaced one, ADR 0106), is refused, because the provider also logs a
  person in by their address; for the same reason an invitation hands out no user name that
  somebody holds as their address.
- Mail that the portal itself sends to staff (the usage digest, ADR 0117) never goes to an
  address that is not confirmed, and the address a login stored is emptied with the change,
  so it does not keep going to the old one.
- The provider holds a changed address as unconfirmed and mails it a link: the confirmation, or
  the invitation again for someone who never logged in. Asking for the same unconfirmed address
  again sends the link again. The link's lifetime is `staff_invite_expiry_days`, so there is no
  new setting.
- A person is acted on only under the provider's own id of them: an id that the provider would
  resolve to another record is nobody, for every action of this ADR.

## Context

Not every deployment talks to an identity provider of its own. ADR 0090 makes the bundled
Keycloak the default for `test` and `lab` installations, but leaves its staff management to
Keycloak's own admin console on the host. For a superuser who has no identity team that is a
second product to learn: staff, roles, organisations and groups are changed in one place, and
OpenPlanner shows them (the Staff screen) read-only with the note that changing happens at the
identity provider.

The product owner wants the bundled provider to feel part of the platform: accessible from the
portal and, where it is OpenPlanner's own, integrated.

## Decision

1. **One adapter, one port.** `IdentityProvider` in `app/domain/ports.py` gets a second,
   optional capability `StaffDirectory` (list, create, disable, reset password, set the claims
   of ADR 0049). Only the Keycloak adapter implements it, through Keycloak's admin REST API
   with a service-account client `openplanner-directory` (client credentials) limited to the
   realm's `manage-users` and `view-realm` roles. A provider without the capability (the
   organisation's PingFederate, any provider of ADR 0083) keeps today's read-only Staff screen.
2. **Same home, no new section.** Staff stays under Manage › Staff (ADR 0047). When the
   bundled provider is the user's source, the screen gains actions: *Invite staff member*,
   *Change roles and places*, *Disable*, *Send password reset*. A staff member from another
   provider shows no actions and names the provider that owns them. No second screen, no
   "which organisation?" question: the scope of the permission decides which rows an admin can
   change (an organisation admin only their own organisation's staff).
3. **The matrix stays the only source of rights.** New permissions `staff.manage` (create,
   change, disable) and `staff.reset_password`, granted to the superuser at platform level and
   to the organisation admin at organisation level; the claims written to Keycloak are derived
   from the matrix's role names and never grant more than the acting admin holds. Every change
   goes to `audit_events` without PII (member id, action, role names, not names or emails).
4. **The superuser can always get in.** The initial `super` of ADR 0090 stays the bootstrap;
   OpenPlanner never creates a local account, a session without OIDC or a break-glass login
   (ADR 0042 §8). The portal link *Open identity provider console* shows for the superuser
   only, as a link to the console on the public address, nothing proxied.
5. **Participants are never users.** The directory holds staff only; no participant data
   reaches Keycloak.
6. **Bundled or own is visible.** System status shows which provider is the platform's, and
   whether the directory capability is on (the service account answers).

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `KEYCLOAK_ADMIN_URL`, `KEYCLOAK_DIRECTORY_CLIENT_ID`, `KEYCLOAK_DIRECTORY_CLIENT_SECRET` | A bootstrap | filled by the installer in the bundled modes | | operator | needed before the portal can ask Keycloak anything; secret via `_FILE` |
| `staff_invite_expiry_days` | C platform | 7 | 1–30 | `settings.platform.manage` | validity of the invite and reset link |
| `staff_directory_enabled` | C platform | on when the bundled provider is configured | on/off | `settings.platform.manage` | hides the actions; the provider's data is untouched |

**Fixed on purpose:** the list of claims written (ADR 0049) and the required action
*change password at first login*: security rules, not tunable.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #310 | merged |
| 1 | `StaffDirectory` port, fake, Keycloak adapter, service account in the realm template | #361 | merged |
| 2 | Permissions `staff.manage`, `staff.reset_password`; matrix, `docs/authorization.md` | #361 | merged |
| 3 | Staff screen actions (invite, add and remove a role, disable, password reset), manual topic nl/en, audit events | #361 | merged |
| 4 | Threat model (service-account secret, privilege escalation by claims) | #361 | merged |
| 5 | System status shows the platform's provider and the directory state (point 6; the directory state was built as ADR 0106 step 2, #429); the superuser's pointer to the runbook in place of the console link (point 4, ADR 0126); data flow; e2e spec `admin-system-status-provider.spec.ts` | #959 | merged |
| 6 | *Change e-mail address* on a person's page and in the list of invited people: `StaffDirectory.set_email`, `staff_directory.may_set_address`, the form page, the unconfirmed mark, the confirmation or invitation mail and sending it again, audit details `directory.email_changed:<id>` and `directory.email_link_sent:<id>` and the audited refusal, a person's id as one path segment in the adapter, `StaffDirectory.address_taken` for user names, no digest to an unconfirmed address, manual topic nl/en, threat model | #PRNUMBER | merged |

## Consequences

- A test installation is administered from one portal; the Keycloak console is the exception.
- OpenPlanner now holds a credential that can create users in the bundled realm: it lives in
  a `_FILE` secret, is limited to the realm's user management, and the threat model gets an
  abuse case "an organisation admin grants a role above their own".
- A new dependency is not needed (`httpx`).
- Organisations with their own provider notice nothing.
