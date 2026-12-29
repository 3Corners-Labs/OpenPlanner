# Approvals

Some changes decide who watches or who has many rights. Such a **far-reaching change** can wait until
it is approved. On this screen the superuser sees what waits, approves it, stops it or carries it
out. Open it with **Approvals** in the menu.

As long as nobody chose who approves, nothing waits. *System status* then says so.

## Who approves

You choose this under **Advanced settings**, with the sessions of the admin portal, with **Who
approves a far-reaching change**.

- **Two people**: another superuser approves every change. The same login cannot, and
  neither can another login with the same email address. OpenPlanner sees two logins, not two people:
  that they really are two people is up to you. You can choose this only when there is a second
  active superuser with an email address of their own. The recipients of the alerts get a message
  with a link to stop the change here too.
- **One administrator**: the change waits, 24 hours by default. Every recipient
  of the alerts gets a message with a link to stop it. If nobody stops it, it may go ahead. Nobody
  else approved it then, and the audit log says so. You can choose this only when at least one
  recipient of the platform's alerts has confirmed (see [Integrations](integrations.md)).

The choice cannot be switched off in the portal. Going from two people to one administrator, or a
shorter waiting time, is a far-reaching change itself and waits too. The administrator of the server
can change the choice; the recipients of the alerts hear about it.

If you choose two people while a change of one administrator still waits, that change lapses. Propose
it again.

## What waits

- adding, changing, switching on or off or deleting a log destination;
- removing a recipient of the alerts, or replacing or removing the Webex bot of the alerts;
- changing or removing the platform's mail server: the messages about these changes travel by it.
  So set up the mail server before you choose who approves;
- adding, changing, switching on or deleting an identity provider or an email domain;
- who is a superuser: inviting somebody, giving rights, letting somebody back in, another address,
  a new set-up of the login, or deleting them;
- changing which login details give which role;
- adding, changing or switching on an API client or giving it a new secret, and switching the API on;
- reading in a configuration document that does something on this list, and an export with secrets or
  without encryption;
- deleting an organisation.

**Closing off access never waits.** Suspending or disabling somebody, switching off an identity provider or an API
client or revoking a secret happens at once. So do an emergency closure and an extra recipient of the
alerts.

## How it goes

1. You fill in the usual form and save. The change is not made yet: you arrive on this screen and see
   it there.
2. Another superuser opens this screen, sees what changes and chooses **Approve** or **Stop**. With
   one administrator the waiting time runs, from the first message that reached a recipient of the
   platform.
3. Whoever proposed the change chooses **Carry out**. Only then does something change. You see a new
   secret of an API client at that moment, once.

Approving and carrying out ask that you entered your password or second factor yourself a short while
ago. Stopping does not.

When the change is refused while carrying it out, for example because a name is taken by now, it stays
there. Stop it and propose it again. That also goes when something changed in the meantime, so that the
change is no longer what was approved, such as the email address of the person.

When a change says **Interrupted**, the server stopped while it was being carried out. Look yourself
whether it was made.

One person can propose 20 changes a day. That way a message that matters does not get lost.

A secret is never on this screen: you see only that there is a new secret value. When a change is
wrong, or you do not know it, stop it and ask who proposed it. When it is about a new superuser, call
that person yourself before you approve. The screen shows whether that person
confirmed the email address. If not, somebody else may know the password.

## When it takes too long

A change that is not approved or carried out in time lapses. By default that is 7 days to
approve it, and then another 7 days to carry it out. What it held is then deleted. The audit log keeps that it was there, who proposed it and who approved it.

When the message reaches nobody, the waiting time does not start. Add a recipient that can be reached,
for example in Webex; that does not wait. Or ask the administrator of the server to repair the mail
server (runbook).

<!-- field: passphrase -->
## Passphrase

The passphrase of an export or a document is not kept while the change waits. You enter it again at
**Carry out**.

<!-- field: passphrase_repeat -->
## Repeat passphrase

The same passphrase once more, so that a typing error does not make the export unreadable.
