# Advanced settings

This screen shows how the installation is configured and where each value comes from. Open it
with **Advanced settings** in the menu. The superuser and the Compliance and privacy role can
view it. The superuser can change some of the settings; the auditor only reads.

Secret values, such as passwords and keys, are never shown: only whether they are set. A stored secret shows **Set** with a **Replace** disclosure; a missing one shows **Not set** and the input.

The screen has four tabs under its title:

- **System status**: the environment, the certificate and the data fields;
- **Proxy**: the bundled HTTPS proxy, its certificate source, the edge it trusts and its
  timeouts;
- **Settings**: every platform setting by topic, with *On this page* at the top, a list of links
  to each topic, and the trial of the login mapping. The topics follow the order in which an
  installation is taken into use: login, mail, Webex, contact center, updates, display and the
  defaults of the organisations, then operations, retention, storage, rate limits and sessions.
  When you have started to set up the fallback mail server or the installation's Webex Service
  App and a value is still missing, the block **Not set yet** at the top names it and links to
  its topic. It is a view only, and it is left out when nothing is missing;
- **Configuration package** (the superuser only): export and import.

A change or an error shows on the tab of the form you used.

## System status

The settings that only the server operator sets, in the server's environment or in a file.
They are needed before the portal or the database works, or they belong to the server itself.
For each one you see whether it is set and where it comes from, never its value.

When the installation does not run as production (for example a test environment), the
screen also lists what production would refuse: a missing key or an address without https.
Production never starts with any of these.

### Rights from the identity provider

In `legacy` and `shadow` mode (`OIDC_CLAIM_MODE`) the block *Rights from the identity provider*
sits below the organisation providers and starts with a notice that both modes are deprecated
(ADR 0142): they stop working in the release after the one that made `entitlements` the default (the host then
refuses to start). In `shadow` mode it shows how many logins in the last
days (the setting *Show unrecognised values for (days)*, 30 by default) got
other rights from the entitlement claim than from the three claims. At 0 it says the
entitlement claim gives the same rights; otherwise a warning appears and the block points to
the audit log (`auth.entitlement_mismatch`) for the values. Switch to `entitlements` only when
no new difference has appeared for a full working week (the audit log shows when each one
happened). In `legacy` mode the block says nothing is
measured; in `entitlements` mode it does not appear. Only numbers appear, never names or
values.

### Key rotation

While `SETTINGS_ENCRYPTION_KEY_PREVIOUS` or `MANAGEMENT_TOKEN_KEY_PREVIOUS` is set, a block
*Key rotation* shows how many encrypted secrets are still under the previous settings key and
how many open bookings still have a link under the previous token key. Only numbers appear,
never keys or contents. At 0 the screen says the previous key can be removed; otherwise it
says what to do first (run `rekey` on the host, or wait until those bookings are over). Without
a previous key the block does not appear. The procedure is in the runbook, *Rotating secrets*,
and the inventory of all keys in `docs/cryptography.md`.

### Update back-ups

Before every update the updater copies the database so that it can roll back. That copy holds
personal data, so it is deleted after 24 hours, by the updater and, as a second safety net, by
the worker, also when the updater or its timer does not run. The block shows how many copies
there are and how old the oldest is. When the oldest is more than two hours past its 24 hours,
a warning appears: neither deleter has worked, so check that the worker runs and that the data
volume is writable. File names are never shown. Back-ups for disaster recovery are a matter of
the hosting party, not of this screen (runbook, *Backup and restore*).

### Database load

Every write to the database waits for the write lock, one at a time. The block adds up the last
24 hours for the web and the worker together: how many writes there were, how long the slowest
5 % of the web's writes took, the average and the longest wait for the lock, and how many writes gave up waiting. A
warning appears when one write gave up waiting, or when the slowest 5 % take longer than the
limit *Slow write above (ms)* (1000 ms by default). Both are triggers for the step beyond one
server (runbook, *Scaling*): they mean the installation outgrows one host with one database file.
The figures are counts and milliseconds; no booking or person is named. The hourly figures are
kept for the number of days of *Keep write measurements (days)* (30 by default).

### Address and proxy

Above the certificate is what the installation knows about its own address. Every link in an
email, the login redirect and the widget is built on the public address, never on the address of
the request; that one address decides whether participants reach the installation. The block
shows:

- **Installation**: the bundled proxy, an own reverse proxy or no proxy (a lab);
- **Public address** and, when it differs, the **Webhook address**;
- the **trusted proxy address** (`FORWARDED_ALLOW_IPS`);
- the **OIDC redirect URI**, to compare with what is registered at the identity provider, and the
  **widget loader**, to compare with the site that embeds the widget.

These values are set on the server, in the environment (class B): they cannot be changed here,
because a wrong public address would lock every administrator out at the next login. A change
needs a restart; the procedure is in the runbook, *Address and proxy*.

Under **Round trip** is the outcome of the check the server makes every few hours: it asks the
public address for `/api/v1/instance`, as a participant's browser does, and judges the answer
with one finding and the time. The findings are **fine**, **not reachable** (with the reason of
the network or the server), **another installation**, **not https**, **proxy not trusted**,
**no forwarded headers** and **redirected**. With *proxy not trusted*, `FORWARDED_ALLOW_IPS` is
not the address the web container sees the proxy connect from: every visitor then shares one
address and the app's own redirects point to `http://`. When the check is switched off on the
server (`PUBLIC_ADDRESS_CHECK_ENABLED`) the page says *not checked*, never *fine*.

When the web server sees requests with `X-Forwarded-For` or `X-Forwarded-Proto` from a proxy it
does not trust, that shows here too, with the count and the kind of sender (loopback, private or
public). The address is shown only when it is a proxy in your own network, never that of a
visitor. Every finding that is not *fine* is also a system event `public_address` in the audit
log, repeated while it lasts (setting *Repeat the certificate report every*). In the Overview
widget System status one row *Proxy* then points here.

**Latest lines of the proxy** (with the bundled proxy, ADR 0129 step 3) lists the proxy's own
log lines, newest first: start, reload, certificates and refusals, never a request. An address is
shown as a caller pseudonym, the same one the security log uses, and paths and URLs are left out,
so no link or token can appear. The worker passes every line, masked the same way, to the system
and security logs and to the log destinations. *Advanced settings › Proxy* sets how many lines
this page shows.

### Certificate of the public address

Below the environment is the certificate visitors reach the installation with: the address,
who issued it, until when it is valid (with the days left), when it was last checked and one
finding:

- **Fine**: the certificate is trusted and valid for a good while. Renewal happens on its own.
- **Expiring soon**: fewer days are left than the setting *Warn when the certificate is valid
  for fewer than*. Automatic renewal seems to be failing; tell the server operator.
- **Not trusted**: the certificate comes from a test, private or unknown certificate
  authority. Normal during a trial installation with Let's Encrypt's staging environment; in
  production browsers warn visitors.
- **Expired**, **wrong name**, **not yet valid**, **unreachable**, **no https**: the text next
  to the finding says what is going on.

The server checks the certificate every few hours (setting *Check the certificate every*). A
finding other than *fine* is also in the audit log as a system event `tls.certificate`, repeated
while it lasts (setting *Repeat the certificate report every*). *Not checked yet* means the
server has not run a round yet.

**Check now** (superuser) checks the certificate at once instead of waiting for the next
round, for example after changing the source below.

Support may ask for a screenshot of this screen instead of the server's configuration.

## Proxy

On a small installation the bundled HTTPS proxy is the installation's security shell
(ADR 0129). This tab gathers what the portal may set on it. The server operator sets the limits
in `proxy.env`; the portal can only tighten within them, never loosen them.

### Certificate source

On a small installation the bundled HTTPS proxy serves the certificate, and the superuser
chooses where it comes from:

- **Let's Encrypt (automatic)**, the default: the proxy obtains the certificate itself and
  renews it; nothing to do.
- **Own certificate**: the proxy serves the certificate placed here, for example a PKIoverheid
  or other organisation-validated certificate. Renewal is then yours: place the new chain
  before the old one expires; the finding *expiring soon* on *System status* is the reminder.

The private key of an own certificate is made on this server and never leaves it: it is not in
the database, not in a backup of it, and never shown. To get an own certificate:

1. Choose **Make a new key and request**. The screen shows a certificate signing request (CSR)
   for the public address, as text and as a download. A request does not disturb a certificate
   already in use; a new request replaces an earlier one.
2. Hand the request to your certificate authority. You receive a certificate chain (PEM).
3. Place the chain under **Place or replace the certificate chain** (server certificate first,
   then the intermediates). The upload is checked before anything is stored: the file must be
   readable, the chain must belong to the key made here (or to the key already in use, for a
   renewal), the certificate must be valid for the public address of this installation, and it
   must be neither expired nor not yet valid. A refusal names the reason at the field. The
   screen then shows the certificate's fingerprint, subject, names, expiry date, when it was
   placed, and that its key is present on this server.
4. Choose **Own certificate** as the source and save. The proxy switches within about half a
   minute; press **Check now** to see the result.

To migrate an existing certificate once, place the chain and, in the second field, its
private key together; the key goes straight to the proxy's storage on this server and is not
kept anywhere else.

Switching back to **Let's Encrypt (automatic)** takes effect the same way; the certificate and
the key stay for later. **Remove the uploaded certificate** deletes the certificate (never the
key) and is possible only while Let's Encrypt is the source.

**Private key missing on this server** appears when the database was restored on another
server: the certificate came along, the key did not. Make a new request and place its chain,
or migrate the pair again; until then the proxy uses Let's Encrypt.

Every request, upload and removal is recorded in the audit log with the certificate's
fingerprint and expiry date, never a key. You need a recent login for any of these changes.

When the server operator manages the certificate on the server itself, the setting is **locked
by the server operator** and there are no forms. When HTTPS ends at a reverse proxy or load
balancer of your own, the screen says the source does not apply: the certificate is managed
there, and *System status* still shows what visitors see.

### Bundled proxy

The block **Bundled proxy** shows what the proxy itself reports: whether it runs with the
portal's last settings, when it wrote its report, the networks it trusts and the timeouts it
applies. After a change the proxy picks it up within about ten seconds; until then the block
says so, and refreshing the page shows the result.

- **The proxy refused the portal's settings (line …)**: the proxy could not read what the
  portal wrote, usually because its image is older than the portal. It keeps the last good
  settings; ask the server operator to update the proxy.
- **Caddy refused the new configuration**: the last good configuration stays. The proxy's log
  says why.
- **No readable report**: the proxy predates this release or cannot write its report. Until
  then the trusted edge cannot be changed here.

**PROXY protocol.** The load balancers at layer 4 that hand the visitor's address on with the
PROXY protocol (`PROXY_PROTOCOL_NETWORKS`). From them the proxy takes the address from that
header; a header from any other address refuses the connection. This list is shown here only: the
server operator sets it.

**Trusted edge.** Reverse proxies, WAFs and load balancers in front of the bundled proxy, as the
server operator names them (`PROXY_TRUSTED_NETWORKS`). From a ticked network the proxy takes
the visitor's address out of `X-Forwarded-For`. Untick a network and save to stop trusting it,
for example when an edge is taken out of service. A new network can only be added by the server
operator. Untick only an edge that no longer carries traffic: while visitors still come through
it, they all arrive with the edge's address, so they share one rate limit and one caller
pseudonym, and webhooks sent through it may be refused by their source networks.

**Timeouts.** The table shows the timeouts the proxy applies and the longest the server operator
allows. Under the topic *Proxy* below the superuser can shorten them: how long a visitor may
take to send the request headers and the body, how long the proxy may take to write the answer,
and how long an idle connection stays open. A value is used only when it is shorter than the
operator's.

**Web application firewall (WAF).** The proxy checks every request with OWASP Coraza and the
OWASP Core Rule Set at paranoia level 1. In *detect* mode a finding is only logged; in *block*
mode a request that reaches the anomaly threshold is also refused with 403. The page shows the
mode the proxy runs and the server operator's minimum (`PROXY_MIN_WAF_MODE`). Under the topic
*Proxy* the superuser can raise detect to block, never switch the WAF off: that is the server
operator's alone. Webhooks and the configuration package are not inspected (they are signed or
sealed); the text fields of the portal and the passwords at login are not read either, so a
note in the portal cannot trip a rule. A finding goes to the security log with the rule, its
attack class, the class of the path (booking page, portal, login, …) and the caller as a
pseudonym, never the path, the query or what was sent. When one caller has
`waf_burst_findings` findings within `waf_burst_minutes`, the audit log gets the security event
*Many WAF findings from one caller*. One request gives several findings (one per matching
rule, and the anomaly evaluation that adds them up and, in block mode, refuses), so the
threshold counts findings, not requests. A rule that keeps refusing ordinary use is a false
positive: report its rule id.

When the server operator keeps a part to themselves (`PROXY_PORTAL_LOCKED`), it is shown
without a form. Every change and every refusal is recorded in the audit log; you need a recent
login to make one. Without the bundled proxy (a reverse proxy of your own, or `--no-tls`) these
settings do not apply, and the tab says so.

## Platform settings

Below System status, every setting of the platform is listed by topic, with its label, the
name of its variable and its current value. Under **Technical details** at each row you find the
source and the bounds the portal accepts (for example *1–30 per hour*). The details are closed by
default and work without a script. The lock by the server operator, a value outside the bounds and
a value the portal ignores stay in view, because they ask for an action or explain why a field
cannot be changed. The source is one of:

- **Default**: the value the software ships with.
- **Admin portal**: a value set in the portal.
- **Environment**: a value the server operator set. The setting is then **locked by the server
  operator**, and the screen names the variable. A value in the portal does not apply while
  the lock is there.
- **File**: a secret the server reads from a file.

A changed value applies within about ten seconds, without a restart.

## Changing a setting

The superuser changes the settings for operations, retention, storage, rate limits, admin
sessions, staff and the planner, the fallback mail server, the update check and the Webex
Service App with the WxCC host. The webhook secrets (generated by the server) and the login
mapping follow in a later version. A changed Webex value connects the video calls and work
items again within about ten seconds. Set the client id, client secret and refresh token of a new Service App together.

- Each topic is one form with one **Save** button at the bottom. Enter the new value at the
  settings you want to change (on or off is chosen from a list) and choose **Save**; only the
  values that differ from the current ones are saved. The portal only accepts values within
  its bounds, for example 1 to 30 bookings per hour per address. A value outside them is
  refused at the row, with the reason; the values above it in the same form are saved by
  then, the ones below it not yet.
- Some settings depend on each other: critical storage must stay below low storage, and the
  reminder to rebook must come before the request lapses. A value that contradicts another
  setting is refused.
- **Use the default** removes the value set here; the default (or the server's value)
  applies again.
- A setting **locked by the server operator** has no field: change it in the server's
  environment, or ask the operator. **Manage this here from now on** copies the server's value
  into the portal; then ask the operator to remove the variable named on the row and restart.
  Until then the server's value still applies.
- **Passwords and tokens** (the mail server's password, the update check's read token) are
  write-only: the screen only says whether one is set. Leave the field empty to keep the
  current one; **Use the default** removes it. They are stored encrypted and need the server's
  `SETTINGS_ENCRYPTION_KEY`.
- The **log level** always falls back to the default by itself, after at most 24 hours; the
  level TRACE after at most the hours of *TRACE_LEVEL_MAX_HOURS* (4 by default). Enter after
  how many hours. Personal data stays masked in the log at every level; TRACE lines carry only
  the fixed fields of `docs/logging.md`.
- Two planner settings warn about many actions by one person within an hour: **Alert above
  changes per planner per hour** (50 by default, 5 to 1000) and **Alert above requests for
  contact details per person per hour** (20 by default, 5 to 500). Above the limit, one warning
  goes into the audit log naming who it was and how often. The changes and requests themselves
  still go ahead: a stolen session or misuse stands out without stopping a planner. They cannot
  be switched off.
- **Who approves a far-reaching change**, with the waiting time and how long such a change stays
  open, is explained under [Approvals](approvals.md).

You need a recent login to change a setting. Every change is recorded in the audit log with
the old and the new value; a refused change is recorded too.

## Configuration package

**Log in again.** This is needed for exporting and reading in. You must have entered your password
or second factor yourself a short while ago, even when you are working in the portal already. This
keeps somebody with a stolen session from doing it. You go to the login screen first, or the page
shows **Log in again**: use that before you fill in the form. The login then counts for 60
minutes, unless the superuser chose a shorter time.
If your installation chose who approves such changes, most of them wait under
[Approvals](approvals.md) after that.

**As a JSON document.** The top block of this tab exports the whole configuration, or reads a
document in. A document is a JSON file you can edit by hand: objects are named by their own
keys, never by numbers, so it stays valid across versions, and the published schema
(`docs/configuration-schema/v1.json`) lets an editor complete field names and flag a typo.
Choose **Export document**, with or without secrets (sealed under a passphrase of at least 16
characters, repeated). To read one in, choose the file and **Show plan**: you see for each
object whether it is created, changed or deleted and which fields, never their values, and any
refusal that stops it. Only then does **Apply plan** write everything in one go, or nothing if
any part fails. A document holding sealed secrets asks for its passphrase again. A secret may also be written readable in a document as `{"plain": "…"}`; that is handy for writing a base installation by hand, and OpenPlanner seals it when it stores it. Keep such a file as private as the secret itself.

**Exporting without encryption.** Under the export form is **Without encryption**, but only when the host administrator has allowed it (`CONFIGURATION_PLAINTEXT_EXPORT_ALLOWED=true` in the environment; off by default). The file then holds every secret readable and needs no passphrase. You must confirm you understand that, the export is in the audit log, and encrypting or sharing it safely is up to you (an AES zip, `age`, `sops` or a vault). A document in
*replace* mode deletes what it does not list, so read its plan carefully. The organisation's
own document is on **Overview → Configuration** of that organisation. Every applied change is
in the audit log, without values, and you must have logged in recently.

**The old SQLite package is gone.** Earlier versions exported the whole configuration as a
SQLite file, and the versions after them could still read one. That is over: this tab has no
SQLite block any more and no release reads a package. A package that still exists is converted
once on an installation of release 0.6 (the runbook says how); export the result as a document.
The server's bootstrap keys (`SETTINGS_ENCRYPTION_KEY` and the other two) never travel in a
document: every installation keeps its own. After an apply the settings take effect within ten
seconds.

Every applied change is in the audit log, without the passphrase and without values. You must
have logged in recently. The largest file allowed is the platform setting *Largest configuration
document*.

**Through the API.** A pipeline can do the same without the portal: an API client with the
scope *Export and import the configuration package* (`configuration:transfer`, granted on
**API clients**) fetches and places the document with `GET` and `PUT
/api/agent/v1/configuration`, the passphrase in a header. That scope covers the whole
installation, whatever organisation and teams the client has; grant it only to a client that
provisions installations, never to a bot. The same rules and the same audit log apply, with
the client id as actor.

## Changing the login mapping

Only the superuser can change which claims of the identity provider carry the roles,
organisations and groups, and which value is which role. Fill in **Change the login mapping**
and choose **Test with a new login**. You are sent to the identity provider to log in again.
The new mapping is applied to that login: it is saved only if it still makes you superuser.
Otherwise nothing changes and the screen says so. This keeps anyone from locking everybody out
by mistake.

When a value is locked by the server operator, the whole mapping is theirs and the form is not
shown. If the identity provider changes a claim or role value later, the server operator can
put the mapping right from the server.

## Notes

- **Outside the portal bounds**: the server operator set a value the portal itself would not
  accept, such as a very short retention period. It applies, but check with the operator that
  it is intended.
- **Stored value breaks the rules and is ignored**: a stored value is no longer valid, for
  example because it was edited outside the portal. The default or the server's value applies
  instead.
