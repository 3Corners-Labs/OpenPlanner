# Organisation integrations

On this screen the superuser records every connection of an organisation to another platform: the
mail server (SMTP) for email, the SMS gateway for text messages, the organisation's own Webex
connection, its own contact center and the alerts to the team. You open it through **Organisations → organisation → Overview →
Integrations**; the old address of the **Channels** screen leads here. Passwords and API keys are
write-only: a stored secret shows as **Set**, with a **Replace** disclosure that opens the input; a secret that is still missing shows **Not set** and the input straight away (ADR 0022, ADR 0135). A
password is stored exactly as you type it, spaces at the start or end included. An API key travels
in an HTTP header: only the letters A–Z, digits and punctuation, without a space at its start or
end; the screen refuses another key with a message at the field. The installation's own integrations
(the Webex Service App) are on **Platform → Integrations** ([more](integrations.md)).

Each card says in one word how its integration stands, in the same words as the overview on
**Platform → Integrations**: **Own connection**, **Incomplete**, **Through the installation
(default)** (Webex and email through the installation's Service App or mail server, which stay),
**Through the installation (for now)** (the contact center, which a later version no longer
borrows from the installation) or **Not used**. The Webex bot's card only says whether there is a token.

## Read-only for the organisation's admin

An organisation's admin opens the same screen and sees an overview instead of forms (ADR 0131,
point O2; decided on 2026-12-20). For each service it shows the state, written as words and not
by colour alone, and what the service uses:

- **Own connection**: the organisation set the connection up itself and it is complete;
- **Incomplete**: something is stored, but a detail is missing;
- **Through the installation (default)** or **(for now)**: the organisation has no connection of
  its own and uses what the installation offers. What that is, is not shown here;
- **Not used**: there is no connection of its own and no default either.

For Webex and the contact center the overview names the services that use the connection, with a
link to their settings. It shows no secrets, no addresses, no result of a check and nothing of
other organisations or of the installation. Setting up, changing, checking or testing a connection
stays with the superuser.

## How to test the integrations

The top of the screen lists the order in which to test; each step links to the card that runs
it. Work from top to bottom:

1. **Webex**: save the organisation's Service App and choose **Check connection**.
2. **Webhooks**: choose **Register webhooks**, then **Check registrations**.
3. **Delivery**: choose **Test delivery**. A signed test event must arrive at the
   organisation's own addresses.
4. **Contact center**: save the connection. OpenPlanner registers the webhook address with the
   contact center itself; when that fails, the card says so.
5. **Email**: save the mail server, send a test email and check the sender domain.
6. **SMS**: save the SMS service's details.
7. **Alerts to the team**: add an email address or Webex space and send a test alert.
8. **Per group**: open the group from the organisation's overview and choose **Check
   integration** on the group's settings. That check runs a probe meeting and a probe task from
   start to end, through the connections the group's appointments use: the organisation's when
   it has one, the installation's otherwise. When the group uses the organisation's own
   connection, it also checks the webhooks at the organisation's own addresses.

## Email

Enter the organisation's mail server: host, port, security (STARTTLS on 587, TLS on 465) and,
when the server asks for it, a user name with password. A login without STARTTLS or TLS is
refused: the password would travel readable over the line. In production a server without
STARTTLS or TLS (*none*) is refused as well: the mail holds names, addresses and join links. Only
the server operator can allow an exception, with the host setting `SMTP_PLAINTEXT_RELAY_ALLOWED`;
an older server of that kind is shown as an error on the overview and is no longer used for sending: the mail is not sent and the test email says why. Change the server to STARTTLS or TLS.

The **sender address** is what participants see in their inbox. Use an address in the
organisation's own domain, for example `appointments@city.example`, with a **sender name**
such as "City of Demo, appointments". The **reply address** is where a participant's reply ends
up; leave it empty when the sender address itself is staffed. The **DKIM selector** is only
needed for the check below; ask your mail administrator for it.

Without settings of its own, the organisation's email goes through the installation's mail
server, if the server operator has configured one.

## Test email

A test email goes through exactly the server the system uses for this organisation. When it
succeeds, the server accepts the mail; that says nothing yet about the participant's inbox. When it
fails, the page says why, in its own words and without the server's answer.

## Sender domain

Whether an email lands in the inbox or in the spam folder is decided by receivers (Gmail,
Outlook, the Dutch providers), mostly on the DNS records of the domain in the sender address.
The button **Check sender domain** reads those records and gives a verdict per record:

| Record | What it is | In order when |
|---|---|---|
| SPF | Which servers may send on behalf of the domain | There is one record ending in `-all` or `~all` |
| DKIM | The signature the mail server puts on every message, with the public key in DNS | The key of the entered selector is found |
| DMARC | What a receiver does when SPF and DKIM do not align, and where it reports that | The policy is `quarantine` or `reject` |

The verdicts mean:

- **OK**: the record is there and well-formed.
- **Attention**: the record is there but does not protect. For SPF it ends in `+all` or
  `?all`; for DMARC the policy is `none` (report only).
- **Missing** or **Invalid**: ask your mail administrator to add or check the record.
- **Could not determine**: the DNS lookup failed. Try again later; if it stays that way, warn
  the server operator.
- **Not checked**: only for DKIM, as long as no selector is entered.

For domains of organisations with a strict mail policy SPF, DKIM and DMARC with `p=reject` are mandatory (Forum
Standaardisatie, "comply or explain"). The independent test for that is **internet.nl**; use it
as the final check.

### The automatic re-check

You do not have to remember to press the button. The worker re-checks every sender domain in
use (the senders of all organisations and the platform's fallback sender) at the interval the
superuser sets (by default every 24 hours). When a record gets worse, for example the DMARC
record has disappeared, the superuser sees a system event `mail.domain_check` with the domain and
the record, and again when the domain is in order. A lookup that fails changes nothing, so a
DNS outage raises no alarm. The first look at a domain is only stored. Run **Check sender
domain** to see the details.

### What the check does not see

The check reads DNS only. It does not see whether your mail server really signs the mail, nor
with which domain. That is the pitfall: DMARC passes only when the domain the server signs with
(or the domain SPF checks) equals the domain of the sender address. If you send
`appointments@city.example` through a provider that signs for `provider.example`, the mail
lands in spam however good the records are. So ask your mail administrator two things: that the
server signs with the domain of the sender address, and which selector it uses for that.

It also helps to keep one fixed sender per organisation (never switch), short and predictable
subject lines, and, when problems persist, to have the mail administrator read the DMARC
reports.

## SMS

Choose the provider, enter the API host and the API key, and the sender participants see: a name of
at most eleven characters or a registered number. The country code applies to numbers entered
without one.

## Webex

Only the superuser sets this. An organisation with its own Webex organisation authorises a
Service App there; this card keeps it (ADR 0131). Enter the Service App's **Client ID**, the
**Client secret** and the **Refresh token** that the Webex organisation's administrator received
on authorising it. The **Webex API host** is needed only for a host other than the public one:
`https://` with a host name only, no path; a host on this server or in an internal network is
refused. A new connection asks for both secrets. The secrets are stored encrypted and never shown
again; **Replace** opens the input for a new secret, and leaving it empty keeps the stored one. Changing the client ID or the host is another
Service App: enter both secrets again then. The portal never sends the stored secrets to another
Service App or host.

The card says in a word which connection the organisation uses:

- **Own connection**: the Service App is stored in full.
- **Incomplete**: the client secret or the refresh token is missing; the check does not run, and
  the contact center still signs in with its own details.
- **Through the installation (default)**: no own connection; the organisation uses the
  installation's Service App. An own connection replaces it for this organisation.
- **Not used**: no own connection and no Service App of the installation.

**What uses this connection** lists what works with it now. A contact center of the kind Webex
Contact Center signs in with this connection once it is complete: its card then asks for no client
ID and secrets of its own. The meetings of the organisation's groups go through this connection
too once it is complete: the trial call, the meeting of an appointment and the embedded call. The
card then names every group with a Webex host, with a link to its settings. Until the connection
is complete, meetings go through the installation's Service App.

A meeting stays with the connection that made it. Moving, cancelling, the call's status and the
guest of the embedded call go through that connection, also when the organisation saves or
removes a connection of its own afterwards. Only new meetings go through the connection in use
now. When upcoming meetings made by the other connection remain, the card says how many. A new
client ID or host in another Webex organisation cannot reach the meetings of the previous Service
App; so switch only when no upcoming meetings remain.

**Check connection** runs the checks of `wxcc-check` with this organisation's tokens: getting a
token, and every kind of call OpenPlanner makes, without changing anything. When the contact
center signs in with this connection, the calls to Webex Contact Center are checked too. The
result stays on the card with a verdict and a hint per call, as on **Platform → Integrations**.

**Remove Webex connection** erases the connection, its tokens and the last check. A contact
center that signed in with it then uses its own client ID and secrets again, if it still has
them. New meetings go through the installation's Service App; a meeting this connection made, and
the guest of its embedded call, can then no longer be deleted or updated by OpenPlanner. So remove the connection only when none of
its meetings are upcoming, or clean those meetings up in Webex yourself. Its webhooks stay at
Webex and keep pointing at the organisation's address, which no longer answers them: ask the
host team to run `webhooks-reset --organisation` before you remove it, or have the Webex
administrator delete them afterwards. Another client ID or host erases the tokens and the last
check too.

If an organisation already had its own Webex Contact Center with a Service App, OpenPlanner
moves that Service App to this card once, when this version starts, with the tokens already
issued. The audit log calls that *Integration moved to the Webex connection*. In this version the
contact center keeps its own copy. It happens once: a connection you remove afterwards does not
come back at a restart.

### Webhooks

Webex reports the start and end of this organisation's meetings at an address of its own,
`/webhooks/webex/{organisation}`, shown on the card. The address has a secret of its own that
OpenPlanner makes when the connection is saved; nobody types or sees it. At that address
OpenPlanner looks up only meetings that this connection made for one of this organisation's
appointments. A meeting of the installation or of another organisation is unknown there.

- **Register webhooks** registers or updates one set of Webex webhooks per host account of the
  groups with video, at the organisation's own address. When the organisation has a Webex Contact
  Center, its subscription is renewed too: the new one is made before the old one at the same
  address goes, as with **Save**. No webhook is deleted and no registration at another address is
  touched, also when organisations share a Webex organisation. Existing webhooks are given the
  current secret. Register again after adding or changing a group's host, and after saving another
  Service App or API host: it gets a new secret, and the webhooks from before are updated only then.
- **Make a new webhook secret** replaces the secret and gives it to the existing webhooks at
  once. The previous secret keeps working for the overlap the platform administrator set (60
  minutes by default); the card says until when.
- **Pause deliveries** makes the address answer verified deliveries without handling them, as
  for the contact center. Webex keeps its webhooks.
- **Check registrations** lists what Webex has at the organisation's own addresses: current,
  missing or stale. A registration at another organisation's address or the installation's is
  shown with its full address and left alone.
- **Test delivery** sends a signed and a wrongly signed test event to each of the own addresses.
  The signed one must arrive and counts as a test, never as unknown work; the other must be
  refused. Neither changes a booking or raises an alert. When the connection has a list of
  source networks, this server's own address is not on it and the test reports the refusal for
  the network: the list holds the platform's networks. A delivered signed test event shows the
  address the application saw the call come from.

The host's administrator cleans up a stale registration with
`webhooks-reset --organisation {organisation}` (first without `--yes`, to see what would go).
It deletes only stale registrations at this organisation's own addresses.

## Contact center

Only the superuser sets this. An organisation can connect its own contact center, also when that
is another environment (tenant) than the installation's. Choose the **Platform**, enter the **API
address** of your region (https only), the Service App's **Client ID** and its **Client secret**.
The **Refresh token** is the token the Service App received when your environment's administrator
authorised it. The secrets are stored encrypted and never shown again; **Replace** opens the input
for a new secret, and leaving it empty keeps the stored one.

After saving you see this organisation's **Webhook address**. The contact center reports the
status of tasks there. OpenPlanner checks every report with a secret the server makes itself;
nobody types or sees it. **Make a new webhook secret** replaces it, for example when you suspect
it leaked. The contact center is told the new secret at once. The old secret keeps working for a
short time (the platform administrator sets how long, 60 minutes by default), so that no event is
lost while the contact center takes the new one up; the card says until when. Making yet another
new secret straight after stops the old ones at once: that is how you end a secret that leaked
without waiting (the platform administrator can also set that time to 0). *Deliveries seen* counts
how many deliveries were still verified with the old secret: when that stays at zero the contact
center uses the new one. If the card says the contact center was not told the new secret, or that
there is no subscription now, nothing retries by itself: check the Service App's rights and press
**Save** on the card to register again. **Remove the own connection** erases the connection
and its secrets.

As long as an organisation has no connection of its own, it uses the installation's. That
fallback goes away in a later version. With an own connection this organisation's tasks go only
through it; while the client secret or the refresh token is missing, they wait until the
connection is complete. An API address on this server or in an internal network is refused. The
On saving, OpenPlanner registers the webhook address and its secret with the contact center, and
again after **Make a new webhook secret**. If that fails, the message at the top of the screen
says so; check the Service App's rights (cjp:config_write), then make a new webhook secret.
Connect or disconnect an organisation when none of its tasks is open: a task made through the
previous connection is not ended through the new one.

### Pause deliveries

Use the **Pause deliveries** button on the card to **pause** this organisation's webhook address,
for example while you change the platform's flows. It is a button of its own, not a field of the
form above; **Resume deliveries** puts it back. A paused address still checks every call exactly as
before (network, signature, time): a call that would be refused is refused. A call that checks out
gets the usual `204`, so the platform keeps its subscription and does not switch it off, but its
event is dropped: nothing is recorded on the booking and nothing is remembered, so the platform's
redelivery after you resume is handled. The card shows a *Paused* note while it lasts and counts the
events it dropped, and the status screens (*Integrations* and the overview's status widget) show the
address as paused: the *last event* there stands still, which is neither a healthy nor a quiet
connection. Pausing or resuming changes neither the webhook secret
nor the registration at the platform.

Resuming does not replay what was dropped. The states of the open tasks are brought back by the
periodic check of the tasks (it runs on a schedule and cannot be started from the card), so a
state may take a while to catch up.

<!-- field: cc_allowed_networks -->
### Allowed source networks

The networks the contact center's webhooks to this organisation's address may come from, one per
line in CIDR notation (for example `203.0.113.0/24`; a single address is allowed too), at most 32.
Ask the contact-center supplier for its current ranges. The list **replaces** the installation's
default for this connection; empty, the installation's default applies, and without a default any
source may call.

The card always says which of three states the address is in: *not restricted* (any source may
call; the signature still decides), *restricted to N networks* (from this connection's own list or
the installation's default), or *a list is required and missing* (the host demands a list, so the
address accepts no call until one is set). A list is defence in depth, not the lock: the supplier's
ranges are shared by all its customers, so every call from inside the list still has to carry a
correct signature, and a list that has gone stale refuses the supplier itself. Keep it current when
the supplier announces new ranges.

A list can only be evaluated while the proxy in front of OpenPlanner hands on the caller's address
correctly. When the proxy trust `FORWARDED_ALLOW_IPS` is `*` or wider than one host, the card says
so in red and calls to this address are refused until the host repairs it. A single call whose
address cannot be trusted (forwarded headers its peer was not trusted to send) is refused on its
own; the repair is in the runbook, *Webhooks refused for their network*. Saving only the list
changes neither the webhook secret nor the registration at the platform.

Three set-ups cannot use a list: a proxy that is trusted by a whole network instead of a single
address (a Kubernetes ingress, whose pods change), a content delivery network in front of the proxy
(the caller becomes its address, and listing it would admit all its customers), and a supplier that
calls a public name from a private address. For these, leave the list empty and rely on the
signature, or ask your platform administrator.

A network that covers a whole address family (`0.0.0.0/0` or `::/0`, or an IPv6 network such as
`::/1` that also holds every IPv4 address written as IPv6) is refused: that is no list.
If the stored list cannot be read, the card says so and the address accepts no call until you
save the list again.

**After you set a list, send a test delivery** and check on the card, under *Deliveries seen*, that
it is accepted. A list that locks the supplier out shows there as a refusal for the network.

### Deliveries seen

Under the pause the card shows what OpenPlanner saw at this address: *Last accepted*, *Last refused*
with its reason in words, the number of calls in the current window per outcome (accepted, accepted
but already seen, verified and dropped while paused, verified but about work this connection did
not create, and each reason for a refusal), the faults of single calls whose source address could
not be trusted, by kind, and how many refusals came from inside your own list of networks. Use it
to see whether the supplier gets through and why a call was refused.

These numbers are of the running web process since the window began (the security-event window, a
setting of the platform administrator). A restart empties them and each process counts for itself,
so a quiet card after a restart means nothing. The last times stay while the process runs.

There are two alerts, each at most once per window, so one cannot hide the other. When more than
the platform's *refusal alert* number (20 by default) of the following happen at this address
inside the window, one system event tells you. Group *signed*: a delivery that was signed but is
too old, a refusal for a call from inside your own list of networks, or an event about work this
connection did not create (the subscription may point at the wrong address); a stranger cannot
cause these alone (when your list is a range the supplier shares with others, a caller inside it who is not the supplier can also raise this alert; the signature still refuses them). Group *list*: refusals for the network after a delivery was accepted, which
means your list may be out of date. A stranger who knows the address can also cause the *list*
alert while real deliveries arrive: it costs one event per window and hides nothing. Other calls
from strangers that fail are counted on the card and raise nothing.

### Chat messages

For a service whose participant gets a chat beside the call, the contact center delivers the
messages of the conversation to a second address on the card, **Chat messages**, which ends in
`/messages`. It has a secret of its own, separate from the webhook secret.

1. Choose **Make a secret for this address**. The next page shows the address and the secret
   **once**; OpenPlanner keeps the secret sealed and cannot show it again.
2. In the contact center's console, set the address as the webhook address of the messaging
   asset and the secret as its secret.
3. Lost it? Make a new one. The secret that worked until then keeps working for the overlap the
   platform administrator set (60 minutes by default), so no message is lost while you paste the
   new one; the card says until when.

Until a secret is made the address does not exist and every call to it is answered as an unknown
address. The pause and the allowed source networks of the card apply to this address too. If the
address cannot be reached, the contact center's flow fails at its first message step and the task
ends before a staff member sees it.

The staff member's messages are kept with the appointment and deleted with it, at most 24 hours
after the appointment, like the participant's details. The contact center keeps its own transcript of the
conversation; OpenPlanner's deletion does not reach it. The meeting's own chat is switched off for
these services, so staff answer in the contact center's desktop only.

### Setup

With a connection of its own, the card shows the link **View the setup**. That page sets what this
organisation's groups need in the contact center beside what is already there: skills, multimedia
profile, site, teams, queues, channels, assets, flows and entry points. Opened, the page shows only what
is needed. **Compare with the contact center** reads the contact center, with the organisation's
own Service App, and shows for each object whether it is there. Comparing creates, changes and
deletes nothing; **Apply** (below) makes what is missing and **Remove** deletes what OpenPlanner made.

What OpenPlanner needs follows from its own data:

- a skill for each skill of the organisation that has a contact-center code;
- a team and a queue for each group that passes appointments to the contact center (a work item
  queue, or for a conversation a custom messaging queue);
- a channel per kind of task: the channel the group names, else a channel with the prefix;
- an asset and an entry point per channel and business address;
- a flow per kind of task: OpenPlanner's flow, with a branch per group to its queue, unless the
  group names a flow of its own in *WxCC flow of its own* on its contact-center fields.

Every name starts with the **prefix**. You choose it on the card, under **Prefix**: 2 to 20
characters, only upper-case letters A-Z, digits and `_` (no `-`). Without a choice it is the
organisation's short name in upper case, without `-` (`acme-demo` becomes `ACMEDEMO`). A prefix that
equals another organisation's, continues it with `_` (`ACME_2` beside `ACME`) or is continued by it
with `_` is refused: OpenPlanner would otherwise take the other's objects for its own. Once **Apply**
has made an object, the prefix is fixed; the card then shows it without a form. A channel a group
names itself keeps that name; the page marks it *Name from the group, without the prefix*. A
flow a group names is marked *The group's own flow*: OpenPlanner reads it by name and never makes,
imports or changes it.

Each object shows one of five words:

- **Present**: the contact center has an object that matches it. An asset counts as present when
  there is an asset on the group's channel with the group's business address, whatever it is
  called; an entry point when there is one for that asset. What you set up by hand counts.
- **Missing**: nothing matches it and the name is free.
- **In the way**: the name is taken by something else, or the object has the wrong type (for
  example a channel that is not a work item channel).
- **Unknown**: the contact center did not let this part be read. It needs `cjp:config_read` and the
  Contact Center admin role.
- **Out of date**: OpenPlanner's flow is there, made for fewer groups or by an earlier release.
  Apply does not replace it yet and makes no new entry point onto it; give a group without its
  branch that branch and its entry point by hand in Control Hub.

A group without a business address needs no asset yet: you choose the address, on the group.

#### Apply

After a comparison without an error and without **Unknown**, the page shows **Apply**, when this
installation allows it. The host's operators switch that on with
`CONTACT_CENTER_PROVISIONING_WRITE`; when it is off, the page says so and only compares.
The Service App then needs `cjp:config_write` next to `cjp:config_read`; without that scope the
contact center refuses the first object and the result shows its reason.

Apply makes each object that is **Missing** and carries the prefix, in the order of the page:
skills, multimedia profile, site, teams, queues, channels, assets, flows and entry points. It
changes and deletes nothing that exists, and leaves an object **In the way**, a name from the group
and a group's own flow alone. OpenPlanner's flow is imported into the organisation's Flow Designer
and published; an entry point starts the flow of its groups, so groups that share a business
address must choose the same flow. The values an object gets are under
*Overview › Settings › Contact center setup*: a queue's service level threshold and longest wait,
and how many work items and conversations an agent handles at once. The queue of a group with a
service that requires skills with a contact-center code routes on skills; the others to the agent
longest available. A channel made fills the empty *Channel* field of its groups. A conversation's
asset gets the message address and its secret; make that secret on this card first.

Apply works on the plan you saw. When the contact center or the groups changed since, it makes
nothing and shows the new plan. When the contact center refuses an object, it stops: what was made
stays recorded, the contact center's reason is in the result, and an object that refers to
something missing is skipped. Every object made or refused goes to the audit log, with its kind,
name and the contact center's id. OpenPlanner renews an expired token itself, once per request.

#### Remove

Once OpenPlanner has made something here, the page shows **Remove**, if this installation writes
(`CONTACT_CENTER_PROVISIONING_WRITE`). Type the prefix and choose **Remove**: OpenPlanner then
deletes what it made and recorded with **Apply**, the last made first, so entry points, flows,
assets, channels, queues, teams, site, multimedia profile and skills. Another prefix deletes
nothing.

An object is found by the contact center's id, not by its name. What someone else made, with the
prefix too, stays. An object whose name no longer carries the prefix stays as well (*Left in
place*) and stays recorded; give it its name back and the next Remove deletes it. An object that
is already gone only has its record forgotten (*Already gone*).

A flow is exported first. The outcome offers each exported flow as a download (JSON); save it at
once, as OpenPlanner does not keep the export. Flow Designer imports a flow again. A flow that
cannot be exported is not deleted.

When the contact center refuses an object, a team that someone else's queue still uses, say, Remove
stops: what came after it was not tried and stays recorded, and the reason is in the outcome. Every
object removed, found gone or refused goes to the audit log, with its kind, name and the contact
center's id. Once nothing is recorded, the prefix can be chosen on the card again. Remove never
touches users or their assignments.

## What is recorded

Every change goes to the audit log with the names of the changed fields, never the values. Of
a test email the log holds the outcome, not the address; of a domain check the verdict, not the
records.

## Alerts to administrators

**Log in again.** This is needed for a change to the alerts. You must have entered your password
or second factor yourself a short while ago, even when you are working in the portal already. This
keeps somebody with a stolen session from doing it. You go to the login screen first, or the page
shows **Log in again**: use that before you fill in the form. The login then counts for 60
minutes, unless the superuser chose a shorter time.
If your installation chose who approves such changes, most of them wait under
[Approvals](approvals.md) after that.

Where OpenPlanner sends alerts when something goes wrong with this organisation's connections or
its groups' tasks: an administrators' email address or a Webex space. Per address you choose
**From**: all warnings and outages, or outages only. At most ten addresses. **Send a test
alert** checks an address at once. The recipient opens the link in that message and chooses
**Confirm**; the column **Confirmed** shows until when that counts. After that OpenPlanner asks
again. An address that did not confirm gets the alerts too.

A lasting alert comes again after the repeat interval (setting *Send an alert again after*,
four hours by default); in between OpenPlanner only counts, and the next message says how often.
When sending fails, OpenPlanner tries again after 1, 5 and 15 minutes. A message holds only codes,
the organisation, the group, the time and a link into the portal: never participants' data.

When one staff member views many participants' contact details within an hour, that is a warning
too. It is sent again only when it happens again. When no address here takes warnings, or
sending keeps failing, it goes to the addresses of the whole platform. That last part also holds
for the alert that a group gets far more bookings than usual.

**Email** goes through the mail channel above (or the platform's fallback).

**Webex space**: create a bot in the Webex developer portal (only the right
`spark:messages_write`), add the bot to the space, paste the bot's token under **Webex bot** and
enter the space's id as the address. The token is stored encrypted and never shown again: it reads
**Set**, and **Replace** opens the input for a new one. Step by
step, with a group's fallback to its own queue: see
[Setting up the contact center](contact-center-setup.md), steps 10 and 11.
