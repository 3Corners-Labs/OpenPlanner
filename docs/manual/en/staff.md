# Staff

This screen shows who uses the admin portal. Open it through **Staff** in the menu. For each
person you see their roles, the organisations and groups those roles apply to, and when they
last logged in, were active and logged out.

Who you see depends on your own role:

- **Organisation admin**, **Evaluation admin** and **Compliance and privacy**: staff of your
  own organisations and their groups.
- **Group admin**: staff of your own groups.
- **Superuser**: everyone.

Only the superuser sees superusers. If someone also works for another organisation, you do
not see that: you only see the organisations and groups you manage yourself.

## Where the data comes from

Roles, organisations and groups come from the identity provider (your organisation's login
service). OpenPlanner takes them over at every login. If the IdP team changes someone's role,
you see it here only after that person's next login. Grant or revoke rights at the identity
provider, not here.

Every change OpenPlanner notices at a login is in the audit log as **Roles or memberships
changed**, with what was added and what was removed.

The email address on a person's page is the address the identity provider gave at their last
login, kept only when the provider says it is verified. The usage digest (*Reports*) is sent
to it. It is replaced or cleared at every login and deleted when the person is erased.

When you change the address at the bundled identity provider (*Change e-mail address*, below),
the address here is emptied at once: the old address is no longer used. The new address appears
at the first login after the staff member confirmed it. Until then the staff member does not
get the usage digest. The audit log holds the change with the admin and the staff member's
identifier, without an address.

## Rights not recognised

When the identity provider sends values at a login that OpenPlanner does not recognise (a typo
in the role, an unknown organisation or group), they are on the person's page under **Rights
not recognised**, with the reason and the moment. The filter **Only with unrecognised rights**
finds these people. The right values are on **Identity provider mapping**; pass the difference
on to the IdP team.

## Managing staff in the bundled identity provider

**Log in again.** This is needed for a change to a member of staff by the superuser, such as
inviting, giving a role or suspending. You must have entered your password or second factor
yourself a short while ago, even when you are working in the portal already. This keeps somebody
with a stolen session from doing it. You go to the login screen first, or the page shows **Log in
again**: use that before you fill in the form. The login then counts for 60 minutes, unless the
superuser chose a shorter time.
If your installation chose who approves such changes, changes to superusers wait under
[Approvals](approvals.md) after that.

If this platform uses the bundled Keycloak (test and lab installations) you manage staff here.
With an identity provider of your own, such as PingFederate, you do not see these buttons: the
IdP team changes rights there.

- **Invite staff member** (button above the list): enter email address, first and last name
  and choose the first role and place. The staff member receives an email with a link to choose
  a password. The link is valid for 7 days by default (the superuser can change this).
- **User name**: the staff member logs in as `firstname.lastname@organisation.openplanner.internal`
  (a superuser as `name@openplanner.internal`). You may choose the part before the @ yourself:
  lower-case letters, digits, dots and hyphens. When the proposed name is taken it gets `-2`,
  `-3` and so on. The user name cannot be changed afterwards; the email address remains the
  address for the invitation, the password reset and calendar invitations, and also works to
  log in. The superuser sets the suffix (*User name suffix*); a change applies to new accounts
  only. Existing accounts keep their suffix, and the settings row lists how many accounts still
  carry each replaced suffix; it keeps going to the platform login until none does, and is then
  forgotten.
- **Invited, not logged in yet**: people you created who have not logged in. You can resend the
  invitation.
  The list and a person's page show the **user name** next to the **e-mail address**: either
  logs in, and mail goes to the address. Give new staff their user name when their address
  belongs to an identity provider of the organisation's own.
- On a person's page, under **Managed at the identity provider**: remove a role, add a role
  with a place, disable or enable the person, and send a password reset. A change takes effect at
  the next login.
- **Change e-mail address** (button on a person's page and in the list *Invited, not logged in
  yet*): enter the new address. The staff member gets an e-mail there with a link that
  confirms the address and then asks for a new password; until then it reads *Not confirmed
  yet*. Someone who has not logged in yet gets
  the invitation again at the new address: this is how you repair a typing error in an
  invitation. Someone who is disabled gets no e-mail. The user name does not change. If the
  e-mail did not arrive, enter the current address again: while it is not confirmed, the link
  is sent again. An address that is someone else's, that is a colleague's user name or that
  ends in a user name suffix is refused.

What you may do:

- An **organisation admin** works only inside their own organisations and never grants more
  than their own rights: only the superuser can grant the superuser role.
- For a person who also works outside your organisations, roles elsewhere are left alone, and
  only the superuser can disable them or change their e-mail address. The e-mail address is
  where the password reset goes, so it follows the rule of disabling.
- For the same reason you do not change the e-mail address of someone who holds more rights
  within your organisations than you do: the button is absent. Someone who holds those rights,
  or the superuser, does it. A refused attempt is in the audit log.
- You cannot change your own roles or disable yourself. Your own e-mail address you do change
  yourself: it gives no rights and the user name keeps working.

Every change is in the audit log, with role names and places and without names or email
addresses. When the identity provider cannot be reached the screen says so, without repeating
the provider's own message.

A yellow notice that the bundled identity provider is **not fully connected** means Keycloak
runs but the server lacks a setting; the notice names which. The server administrator fixes it
(runbook, *Bundled identity provider*); until then the buttons are missing. The superuser also
sees the state on **System status**, under *Staff management*. Every administrator who reads
System status sees above it whose identity provider signs staff in (*Identity provider of the
platform*); the superuser also gets a pointer to the runbook (*Opening the admin console*),
because the provider's own admin console is not published.

## Filters

- **Organisation**, **Group** and **Role**: only staff who belong to it.
- **Login service**: only staff who log in through this identity provider (*Platform*, or the
  key of an organisation's own provider). The column of the same name shows it per person; the
  filter appears once there is more than one login service.
- **Only people without a login**: staff without a login in the configured period (90 days by
  default). Use it for a periodic access review: does this person still need access?

## A person's page

Click a name. You see their access, the times and their recent activity from the audit log:
logins, logouts and changes, within your own organisations or groups.

## What a person may pick up

The section **What this person may pick up** on a person's page answers, per organisation, which
active flows of the services you may see the person can take work from, and, when not, which
skills are missing. A *No* is always followed by the missing skills; a subject that adds skills
to a flow has a row of its own. The table is about skills only: whether the person may open a
service's queue at all follows from their rights. Skills are given on the same page, under
**Skills**; the full explanation is in [Skills and capacity](organisation-skills-capacity.md).

## Times

- **Last login**: the last time the person logged in through the identity provider.
- **Last active**: the last time the person opened a page. Updated at most once every five
  minutes.
- **Last logout**: the last time the person clicked **Log out**. A session that expires on
  its own (after 8 hours) does not count as a logout. The same goes for a session that ends because it was idle
  for too long (60 minutes by default) or because a newer login replaced it.

## End a staff member's sessions

A staff member's page has the button **End all sessions**. Organisation admins and the
superuser see it (permission `staff.manage`). It works for every staff member you see in
the overview; for anyone outside it, it is refused and the attempt is in the audit log.

A session belongs to the person, not to an organisation. If you end all sessions of someone who
works for two organisations, what they use for the other organisation ends too. That is
intended: ending protects and gives nobody more rights. The staff member has to log in again.
Use it, for example, when someone has been switched off at the identity provider: otherwise
their session keeps working until it goes idle (60 minutes by default). The audit log has an
event with you, the staff member and the number of sessions. Everyone can see and end their own
sessions on [My sessions](my-sessions.md).

## Suspend, reinstate and erase a staff member

Under **Access** on a staff member's page you can **suspend** the person (permission
`staff.manage`, organisation admins and the superuser). Suspending blocks the admin portal for
that person whatever the identity provider still says about their rights, and ends all their
sessions at once. A login is refused with the message *your access is suspended*, and the
attempt is in the audit log. **Lift suspension** lets the person log in again; their rights
then come from the identity provider afresh. You cannot suspend yourself, and only the
superuser can suspend a superuser. Every step is an audit event (`staff.suspended`,
`staff.reinstated`) with the administrator and the person, without a name.

The superuser can also **erase** a suspended person's data (permission `staff.erase`): the
name, email address, roles and memberships go and the page then says *Erased staff member*. The audit log keeps
pointing to that erased person. This cannot be undone. A person who logs in again afterwards
starts a fresh record.

Erasing also happens by itself. A person who has not logged in for 365 days (the superuser
sets this in *Advanced settings*, 90 to 1825 days: *Erase staff data after*) is erased by the
worker, once a day, as a system event `staff.erased`. Someone who comes back before that
moment is kept.

### Suspend automatically after a long absence

An organisation admin can switch **Suspend staff automatically after a long absence** off or on (the
organisation's settings, *Staff*; on by default) and choose after how many days without a login,
30 to 730 (default 180). The worker then suspends, once a day, everyone who has not logged in for
that long, as a system event `staff.suspended` with the reason *inactive*, and ends their
sessions. A person who belongs to several organisations is suspended only when all of them have
switched this on and the longest period has passed. A superuser is never suspended this way.
To get back in, the person asks an administrator with `staff.manage` to **lift the suspension**;
they then have a fresh period to log in. Choose a period below *Erase staff data after*,
otherwise the record is erased first.

## Export the list for an access review

Above the list, **Download as CSV (for an access review)** gives the list as it is shown now,
with the same filters and only the people you may see. There is one row per role and place
(organisation and group): name, email address, status, identity provider, first login, last login,
last seen, whether the person is dormant, and the number of rights not recognised. A person
without a place, such as a superuser, has one row without organisation. An erased person has no
name or address. Every download is an audit event (`staff.exported`) with the number of people.
If the list is too long for one file, narrow it with a filter.

<!-- field: screen_name -->
## Screen name

On a staff member's page, under **Screen name**, you set the name the participant sees in a call
on the organisation's own call page: next to the staff member's picture, with the organisation's
own word for staff beside it ("Sanne · agent"), and in the captions. Whoever holds `staff.manage`
(organisation admins and the superuser) fills it in for the people they see; an empty field removes
the name. A staff member can also set their own screen name, on **My profile** (the topic
[My profile](my-profile.md)); a manager's change and the person's own change are the same name.

The staff member must not be findable by their account name, so the participant sees a screen name
and never the account name by default. Choose a **first name or a made-up name**, not the full name.
It has 2 to 40 characters: letters of any script, digits, spaces, a hyphen, an apostrophe and a
full stop. A staff member without a screen name is shown by the organisation's word for staff alone.

The organisation chooses what the participant is told in *Organisation settings* (the setting
*embedded_call_staff_name*): the screen name (the default), the name of the account, or the word
alone. While the screen name is chosen, the staff list marks everyone who has none with
**No screen name**, so you see who is still shown by the word alone.

A screen name needs at least one letter or digit, and an accent only after a letter. The portal
stores it in the normal form of Unicode and counts the characters after that. Zero-width and direction
characters are refused, which also refuses, for now, a name that can only be spelled with a
zero-width non-joiner or joiner (some Persian names); at most four accents in a row are accepted.

There is one screen name per person, whichever organisation's participants see it: a manager of
one organisation sets what the participants of every organisation of that person see. The list
marks a person as having **No screen name** when any of their organisations (those you see) shows
the screen name.

The screen name is personal data of the staff member. Erasing the staff record deletes it, and the
audit log says that it was set or cleared, never what it is.

## Second factor (MFA)

Staff log in with a second factor besides their password: a code from an authenticator app
or a security key. OpenPlanner does not set this up and does not store it; the identity
provider does (ADR 0100). At login OpenPlanner asks the provider for it and checks that the
provider says it was used. If it was not, the login is refused with the message *your
account shows no second factor*. Set up multi-factor authentication at your identity provider
(with the bundled Keycloak: the first login asks for an authenticator app) and sign in again.
Still refused? Ask the IdP team; the refusal is in the audit log as `mfa_required`, without
any personal data.

Forgot your password? With the bundled Keycloak choose *Forgot password* at the login and follow
the link in the email. Keycloak then asks for the code from your authenticator app (or your
security key), and only after that for the new password: the link alone is not enough, so someone
who reads your mail cannot take over your account. No second factor yet? Ask an administrator to
send you a password reset from the Staff screen. Lost your authenticator app as well? The host's
operator removes it in Keycloak, and the next login asks you to set up a new one.
