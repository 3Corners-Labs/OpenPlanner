# Authorisation matrix

Generated from `app/domain/authorization.py` by `python -m app.cli authz-matrix`.
Do not edit by hand: CI fails when this file differs from the code (ADR 0014).

## Admins

Roles come from the identity provider (ADR 0013). A role grants a permission only
within its reach: superuser everywhere; organisation admin and auditor in the
organisations of their claim and those organisations' groups; group admin in the
groups of their claim. The auditor reads only and never sees personal data (ADR 0039).

Bounds (ADR 0039): *locked* permissions belong to the superuser only; *personal data*
permissions show participants' data and are never held by the auditor.

Maintenance (ADR 0038): while maintenance mode is on, every change is refused except
for the permissions marked *maintenance*, and those only for the superuser. Reading
stays open to every role as usual.

| Permission | Level | Bounds | Superuser | Organisation admin | Service admin | Compliance and privacy (read-only) | Agent | Evaluation admin |
|---|---|---|---|---|---|---|---|---|
| View overview (`dashboard.view`) | Portal | – | yes | yes | yes | yes | yes | yes |
| View own rights (`rights.view`) | Portal | – | yes | yes | yes | yes | yes | yes |
| View rights matrix (`matrix.view`) | Portal | – | yes | yes | yes | yes | yes | yes |
| Manage organisations (`organisation.manage`) | Portal | locked | yes | – | – | – | – | – |
| Delete organisations (`organisation.delete`) | Portal | locked | yes | – | – | – | – | – |
| Switch diagnostic mode (`diagnostics.manage`) | Portal | locked | yes | – | – | – | – | – |
| Maintain holiday calendars (for every organisation) (`holidays.manage`) | Portal | locked | yes | – | – | – | – | – |
| Manage API clients (`api_clients.manage`) | Portal | locked | yes | – | – | – | – | – |
| Update the installation (`system.update`) | Portal | locked, maintenance | yes | – | – | – | – | – |
| Switch maintenance mode on and off (`system.maintenance`) | Portal | locked, maintenance | yes | – | – | – | – | – |
| Adjust roles (`roles.manage`) | Portal | locked | yes | – | – | – | – | – |
| Erase a staff member's data (`staff.erase`) | Portal | locked, needs `staff.view` | yes | – | – | – | – | – |
| View system status and advanced settings (`settings.platform.view`) | Portal | – | yes | – | – | yes | – | – |
| Change platform settings (`settings.platform.manage`) | Portal | locked | yes | – | – | – | – | – |
| Change the login mapping (claims and roles) (`settings.login.manage`) | Portal | locked | yes | – | – | – | – | – |
| Change the platform's texts in every language (`texts.global.manage`) | Portal | locked | yes | – | – | – | – | – |
| Register and change identity providers (`identity_providers.manage`) | Portal | locked | yes | – | – | – | – | – |
| See the log destinations and their status (`logging.view`) | Portal | – | yes | – | – | yes | – | – |
| Create, change, test and delete log destinations (`logging.manage`) | Portal | locked | yes | – | – | – | – | – |
| See the installed open-source components and their versions (`software.view`) | Portal | – | yes | yes | yes | – | – | – |
| View an organisation (`organisation.view`) | Organisation | – | yes | yes | – | yes | – | yes |
| Manage integrations and secrets (`integrations.manage`) | Organisation | locked, maintenance, needs `integrations.view` | yes | – | – | – | – | – |
| View the organisation's integrations (`integrations.view`) | Organisation | – | yes | yes | – | – | – | yes |
| Manage an organisation's branding (`branding.manage`) | Organisation | – | yes | – | – | – | – | – |
| Choose holiday calendars for an organisation (`holidays.assign`) | Organisation | – | yes | yes | – | – | – | yes |
| Create services (`group.create`) | Organisation | – | yes | yes | – | – | – | yes |
| Archive services (`group.delete`) | Organisation | – | yes | yes | – | – | – | yes |
| Close every team of an organisation at once (`organisation.closure`) | Organisation | needs `closure.manage` | yes | yes | – | – | – | yes |
| View retention (`retention.view`) | Organisation | – | yes | yes | – | yes | – | yes |
| Manage the digest of the reports (`reports.digest.manage`) | Organisation | needs `reports.view` | yes | yes | – | – | – | yes |
| See the load per team member in the reports (`reports.staff.view`) | Organisation | personal data, needs `reports.view` | yes | yes | – | – | – | yes |
| Make and revoke display links for the wallboard (`reports.wallboard.link.manage`) | Organisation | needs `reports.view`, `reports.wallboard.view` | yes | yes | – | – | – | – |
| Manage staff (`staff.manage`) | Organisation | needs `staff.view` | yes | yes | – | – | – | yes |
| Send a password reset or invitation (`staff.reset_password`) | Organisation | needs `staff.view` | yes | yes | – | – | – | yes |
| Manage embedding on websites (`embedding.manage`) | Organisation | – | yes | yes | – | – | – | yes |
| Manage and grant skills (`skills.manage`) | Organisation | – | yes | yes | – | – | – | yes |
| Manage capacity pools (`capacity.manage`) | Organisation | – | yes | yes | – | – | – | yes |
| Change the organisation's settings (`settings.organisation.manage`) | Organisation | – | yes | yes | – | – | – | yes |
| Change the organisation's texts (`texts.organisation.manage`) | Organisation | – | yes | yes | – | – | – | yes |
| View the identity provider mapping (`idp_mapping.view`) | Organisation | – | yes | yes | – | yes | – | – |
| Change a service's IdP value (`idp_mapping.manage`) | Organisation | needs `idp_mapping.view` | yes | yes | – | – | – | – |
| See the organisation's identity providers (`identity_providers.view`) | Organisation | – | yes | yes | – | yes | – | – |
| View audit log (`audit.view`) | Service | – | yes | yes | yes | yes | – | yes |
| Export audit log (`audit.export`) | Service | – | yes | yes | – | yes | – | yes |
| View service (`group.view`) | Service | – | yes | yes | yes | yes | yes | yes |
| Change service settings (`group.edit`) | Service | needs `group.view` | yes | yes | – | – | – | yes |
| Manage staffing and staffing exceptions (`schedule.manage`) | Service | needs `group.view` | yes | yes | yes | – | – | yes |
| Manage texts (`texts.manage`) | Service | needs `group.view` | yes | yes | yes | – | – | yes |
| Manage reminders (`reminders.manage`) | Service | needs `group.view` | yes | yes | – | – | – | yes |
| View bookings (`bookings.view`) | Service | personal data | yes | yes | yes | – | – | yes |
| Change bookings (`bookings.manage`) | Service | personal data, needs `bookings.view`, `group.view` | yes | yes | yes | – | – | yes |
| Close a team in an emergency and handle appointments on hold (`closure.manage`) | Service | needs `group.view` | yes | yes | yes | – | – | yes |
| View usage reports (`reports.view`) | Service | – | yes | yes | yes | yes | – | yes |
| Download usage reports (`reports.export`) | Service | needs `reports.view` | yes | yes | yes | yes | – | yes |
| Show the live wallboard of the services (`reports.wallboard.view`) | Service | needs `reports.view` | yes | yes | yes | – | – | yes |
| View staff (`staff.view`) | Service | – | yes | yes | yes | yes | – | yes |
| Pick up appointments in the own queue (`queue.work`) | Service | personal data | yes | yes | yes | – | yes | yes |

## Custom roles

The superuser can make custom roles (ADR 0039): a copy of a template below, with a
name, a role claim value of its own and delegable permissions switched on or off. A
custom role keeps the reach of its template and never reaches everything. Every role
holds the permissions every admin holds and the permissions its permissions need. A
copy of the auditor only reads and never holds a personal-data permission. Custom
roles are data; `decide` clips each one to these bounds again on every request.
Held back from custom roles for now: `branding.manage` (ADR 0039 B3, until O5).

| Template | Reach | Delegable permissions |
|---|---|---|
| Organisation admin | organisations | `audit.export`, `audit.view`, `bookings.manage`, `bookings.view`, `capacity.manage`, `closure.manage`, `dashboard.view`, `embedding.manage`, `group.create`, `group.delete`, `group.edit`, `group.view`, `holidays.assign`, `identity_providers.view`, `idp_mapping.manage`, `idp_mapping.view`, `integrations.view`, `logging.view`, `matrix.view`, `organisation.closure`, `organisation.view`, `queue.work`, `reminders.manage`, `reports.digest.manage`, `reports.export`, `reports.staff.view`, `reports.view`, `reports.wallboard.link.manage`, `reports.wallboard.view`, `retention.view`, `rights.view`, `schedule.manage`, `settings.organisation.manage`, `settings.platform.view`, `skills.manage`, `software.view`, `staff.manage`, `staff.reset_password`, `staff.view`, `texts.manage`, `texts.organisation.manage` |
| Service admin | groups | `audit.export`, `audit.view`, `bookings.manage`, `bookings.view`, `closure.manage`, `dashboard.view`, `group.edit`, `group.view`, `logging.view`, `matrix.view`, `queue.work`, `reminders.manage`, `reports.export`, `reports.view`, `reports.wallboard.view`, `rights.view`, `schedule.manage`, `settings.platform.view`, `software.view`, `staff.view`, `texts.manage` |
| Compliance and privacy (read-only) | organisations | `audit.export`, `audit.view`, `dashboard.view`, `group.view`, `identity_providers.view`, `idp_mapping.view`, `logging.view`, `matrix.view`, `organisation.view`, `reports.export`, `reports.view`, `reports.wallboard.view`, `retention.view`, `rights.view`, `settings.platform.view`, `staff.view` |

## Participants

Participants never log in. Their rights depend on the management link from their
confirmation email and on two moments (ADR 0069): moving closes at the group's change
deadline (`participant_change_lead_minutes` before the start, never shorter than the
dispatch lead), cancelling at the start.

| Action | Condition |
|---|---|
| View available times (`participant.availability_view`) | Anyone |
| Book an appointment (`participant.book`) | Anyone |
| View own appointment (`participant.booking_view`) | With the management link from the confirmation |
| Move own appointment (`participant.booking_change`) | With the management link, until the number of minutes before the start that the service sets |
| Cancel own appointment (`participant.booking_cancel`) | With the management link, until the start |
| Move or cancel an appointment on hold (`participant.suspended_booking_change`) | With the management link, while the appointment is on hold |

## Machines (API clients)

Contact-center bots never get a role (ADR 0023). The superuser registers each one as
an API client of one organisation, optionally narrowed to some of its groups, with
the scopes below. There is no superuser equivalent for machines. The last two scopes
belong to the operations client alone (ADR 0159): the host declares it, and it has no
organisation and reaches no group.

| Scope | Level |
|---|---|
| Read free times (`availability:read`) | Service |
| Read the hourly usage figures (`reports:read`) | Service |
| Read whether a group can take video appointments (`readiness:read`) | Service |
| Export and import the configuration package (whole installation) (`configuration:transfer`) | Portal |
| Ask to cancel or move (with phone number and appointment code; the participant confirms) (`bookings:request_change`) | Service |
| Read the status of the installation (operations client only) (`installation:status`) | Portal |
| Create organisations and invite their first administrator (operations client only) (`organisations:manage`) | Portal |
