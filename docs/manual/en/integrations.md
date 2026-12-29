# Integrations

This screen shows the state of the connections with Webex (video meetings) and Webex Contact
Center (WxCC) for the whole installation. Open it with **Integrations** in the menu. Only the
superuser sees it. Secrets are stored encrypted and are never shown.

At the top, **How to test the integrations** lists the checks in the order you do them, each
with a link to its card. Three of them are buttons on this screen: **Check the Service App**,
**Check registrations** and **Test delivery**. None of the three changes a booking. Only
registering and cleaning up webhooks stay on the command line of the web container (runbook,
*Webex meetings and Webex Contact Center*, steps 4 and 8).

## Webex Service App

The card shows whether the Service App is connected, until when the access token and the
refresh token are valid, and whether Webex Contact Center is connected. *Not used yet* means
no token has been requested so far.

When the refresh token expires soon, a warning at the top of the screen gives the date. Create
a new token before that date, as the runbook describes; otherwise meetings and work items can
no longer be created.

## Integrations per organisation

A table with one row per organisation shows the state of each service: the **Webex connection**
(Meetings), the **contact center**, **email**, **SMS** and the **Webex bot** for alerts. The
state is always written out:

- **Own connection**: the organisation uses its own details, and they are complete.
- **Incomplete**: details of its own are stored, but something is missing, such as a secret.
  The contact center then does not hand its tasks to the installation: they wait until the
  connection is complete.
- **Through the installation (default)**: the organisation has no Webex connection or no mail
  server of its own and uses the installation's Service App or mail server. That stays until it
  has a connection of its own.
- **Through the installation (for now)**: the organisation has no contact center of its own and
  uses the installation's. A later version no longer offers this; set up its own contact center
  before you update.
- **Not used**: no details of its own and nothing of the installation's to fall back to.

The organisation's name leads to its **Integrations** screen, where you set up and test
everything (see [the organisation's Integrations](organisation-integrations.md)). Nothing of an
organisation is changed on this screen.

## Check the Service App

<!-- field: service_app_check -->
### Check the Service App button

The button makes every kind of call OpenPlanner makes to Webex and WxCC, without changing
anything: WxCC refuses an empty task and an unknown task id, and that is the expected answer.
Per call the table shows the HTTP status and a verdict:

- **OK**: the call succeeds.
- **Failed**: a required call fails. Read the explanation; on a 401 or 403 it names the scope
  that is probably missing. See the runbook (Service App).
- **Warning**: a call that is not required fails.

The result stays on the screen with the time of the last check. The check is also recorded in
the audit log as passed or failed. While maintenance mode is on you can still use it, to test
a repaired integration. Without a check yet the screen shows the command line alternative
(`python -m app.cli wxcc-check`).

## Health and last events

How the connections are doing. **Last event per platform** says when Webex and the contact
center last reported something, which kind of event and what OpenPlanner did with it
(`recorded`, `duplicate` already received, `unknown` not OpenPlanner's, `ignored` not
needed). When nothing comes in for a long time while calls take place, the webhook is
probably switched off.

**Health per organisation** is computed every few minutes by the background process from the
requests OpenPlanner itself made in the last quarter of an hour:

- **OK**: few or no failed requests.
- **Degraded**: more than a quarter failed (setting *Degraded above this share*).
- **Down**: more than three quarters failed, refreshing the Service App's token failed, or the
  probe work item of the group check did not complete.
- **Unknown**: fewer than three requests; too few to tell.

A degraded or down connection is an alert on the overview and in the banner. It returns to
*OK* only after ten minutes without failures (setting *Recovered after*).

OpenPlanner checks tasks the contact center did not report back itself: a task that stays
*queued* or *connected* too long after its start is looked up at the contact center by the
background process. A difference goes on the appointment's timeline as `reconciled`, followed
by the alert *Events from the contact center*: then look at the registrations below.

## Alerts to administrators

**Log in again.** This is needed for a change to the alerts. You must have entered your password
or second factor yourself a short while ago, even when you are working in the portal already. This
keeps somebody with a stolen session from doing it. You go to the login screen first, or the page
shows **Log in again**: use that before you fill in the form. The login then counts for 60
minutes, unless the superuser chose a shorter time.
If your installation chose who approves such changes, most of them wait under
[Approvals](approvals.md) after that.

The addresses and the Webex bot for alerts of the whole platform (updates, certificates, the
background process, requests of no organisation). They work as for an organisation: see
[the organisation's Integrations](organisation-integrations.md). Creating the bot is step 11 of
[Setting up the contact center](contact-center-setup.md).

### Two confirmed recipients

An address on the list does not prove that somebody reads the alerts. So OpenPlanner asks:

1. Add two addresses, of two different people. The card proposes the address of the first
   superuser who logged in.
2. Choose **Send a test alert** next to each address.
3. The recipient opens the link in that message and chooses **Confirm**. The column **Confirmed**
   shows until when that counts.

The link works once and for a limited time. Before the confirmation ends, OpenPlanner asks the
recipient again by itself (setting *A recipient's confirmation counts for*, 180 days by default).
When you change the mail server or the bot, the confirmation ends: send a new test alert then.
While fewer than two are confirmed, this card, the overview and **System status** show a warning.
Nothing is blocked: an address that did not confirm gets the alerts too. OpenPlanner sees two
addresses, not whether two people are behind them.

When you remove an address, it gets one last message and the other addresses are told too. The same
goes for the Webex spaces when you replace or remove the bot, and for the email addresses when you
change the mail server: they get the message by the old route. The words of that last message are fixed.

## Webhooks

The two addresses that receive the events of Webex and WxCC, each with whether a secret is
set. An address without a secret is disabled. Register the addresses at the platforms with
`python -m app.cli register-webhooks`.

## Registrations at Webex and WxCC

A list of every webhook and subscription at the platforms that points at OpenPlanner, with its
state at the last check:

- **Current**: in order.
- **Stale**: still there but no longer right. The reason is under the state: another address
  (an old tunnel or base URL), no host filter, a host account no group uses, an event
  OpenPlanner does not use, inactive, or a duplicate.
- **Not OpenPlanner's**: belongs to another application and is left alone.

Under **Missing** are registrations that should exist but do not. The button **Check
registrations** asks Webex and WxCC for the list again and changes nothing there; on the command
line `python -m app.cli webhooks-list` does the same. The button shows once the Service App and
`WEBEX_WEBHOOK_SECRET` are set. Clean up stale registrations with `python -m app.cli
webhooks-reset` (runbook, *Webex meetings and Webex Contact Center*, step 8).

## Delivery self-test

Signed test events sent through the webhook address to OpenPlanner itself, with unknown ids so
no appointment changes. Per address and test the result says whether it was delivered and
verified, refused as it should be (a wrong signature), or what went wrong: a signature that
differs from the web container's secret, verification that is switched off, an address that
does not reach OpenPlanner, a tunnel or proxy error, or an address that cannot be reached.
The button **Test delivery** sends the events again; on the command line `python -m app.cli
webhooks-health` does the same. Without a webhook secret the address is disabled and there is
nothing to test: the **Webhooks** card then names the variable to set in the environment.
A delivered signed test event also shows the address the application saw the call come from:
read it before you rely on a list of allowed networks, because the list must hold the address the
chain in front of the application keeps (`docs/runbook.md`, *Webhooks behind your own proxy or
ingress*). When the webhooks have a name of their own, one more line asks the portal's name for
the video platform's address with a wrong signature: it must not serve webhooks, and a failure
there means the portal's name still takes them.
When the webhook address is not https, this card shows a warning: Webex and WxCC only call
public https addresses, so they do not deliver there, even when the test passes.

## Groups

A table of every group with whether video is on and whether work items are sent to WxCC (with
the routing value). The group's name leads to its settings, where you change this.
