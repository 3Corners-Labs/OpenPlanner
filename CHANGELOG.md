# Changelog

All notable changes are listed here, generated from Conventional Commits on release.

## Unreleased

## 0.8.0 (2026-12-26)

### Improved

- The portal, the participant pages, the favicons and the emails show the new logo: the open tile in the grid is now the square frame with the cut corner. (#1240)
- The proxy carries zlib 1.4, so security scanners no longer report a critical finding for the older version. The reported code was not in the library the proxy uses. (#1249)

### Security

- The bundled TLS proxy no longer contains version 3 of the JOSE library, for which no fixed release exists; its certificate parts now use the fixed version 4. (#1246)

## 0.7.0 (2026-12-22)

### Before you update

- The job that sends an appointment to the contact center has a new name. Log lines and audit events are now called job.dispatch_contact_center_task, so filters on the old name need updating; the audit page shows both as a readable name. (#988)
- The SQLite package for the configuration is removed; the configuration document is the only format. The installer refuses a SQLite file and names the way out: convert it on release 0.6 first. (#1012)
- The bundled proxy no longer starts without WEB_UPSTREAM from docker-compose.yml and refuses a name in WEB_UPSTREAM or IDP_UPSTREAM. For a portal update from an older release, bring the checkout up to date first. (#1031)
- In production the call in our own page stays off until the host sets EMBEDDED_CALL_PRODUCTION_ALLOWED. Without it production does not start with the switch on from the environment, and the portal refuses to save the switch. (#1021)
- OIDC_CLAIM_MODE now defaults to entitlements. If your identity provider sends only the three legacy claims, set OIDC_CLAIM_MODE=legacy in .env before updating (with Helm env.OIDC_CLAIM_MODE=legacy), or no admin can log in after the update. The bundled Keycloak of a new installation already sends the claim. (#1054)
- The values legacy and shadow of OIDC_CLAIM_MODE are going away: with the next minor release the host no longer starts with them. System status now shows a notice in those modes. Have your identity provider send the entitlements claim and set OIDC_CLAIM_MODE to entitlements before you update to that release. (#1076)
- The installer also puts this flow in an existing realm after the start. If it warns that Forgot password still uses Keycloak's own flow, run the installer again. A staff member without a second factor can no longer reset the password by email. (#1127)
- The migration adds a table for the instruction files. The setting 'Largest instruction video' (platform, default 20 MB) limits uploads; the files travel with the configuration package. (#1115)
- An installation that runs 0.7.0-rc.99 or older does not find this version by itself, because its own check still has the fault. Update such an installation once by hand to this version or later; after that it finds new versions by itself again. (#1128)
- The setting Machine API calls per client now counts all calls of a client together; before, every path and every team counted separately. Raise the limit (default 120 a minute, at most 600) if a bot or monitor asks for many teams a minute. (#1186)
- An API address of Webex, the contact center or the SMS gateway that points at an internal address no longer works in production. A stand-in for a platform on an internal address keeps working on an installation that is not set to production. (#980)
- The link to the call of an appointment now works until five minutes after the end of the time slot, instead of thirty. An organisation that wants more overrun sets it under Settings (0 to 30 minutes). A direct call keeps thirty minutes. (#1218)

### New

- In the embedded call a participant can write to the staff member and read the answers in a side bar; each message shows Sent, Delivered or Not delivered. This works for a service whose kind of task is conversation, also when the camera or microphone is not available. (#887)
- Chat messages are deleted together with the appointment's data. The platform administrator sets how often the page looks for new messages and how many messages a participant may send per minute, and the organisation sets the longest message. (#887)
- Work that the contact center holds shows in the own queue as Held by the contact center. It cannot be picked up or checked in there and does not count as next, waiting or not picked up. (#894)
- Under Usage, Capacity of an organisation, each pool shows its utilisation in unit-hours: staffed hours for appointments, appointments, utilisation and unbooked hours. Only hours that have passed count, and a pool with few appointments shows its staffing only. (#897)
- An administrator can now activate flows on the own queue for a service that has an own queue; an update activates nothing and flows to the contact center stay refused. For an on-demand flow, first set the pool's waiting limit, because a new pool has none. (#826)
- A new flow can be a video call: each appointment in the pool gets one Webex meeting, handled in the own queue like other work. Activating it needs a service with a Webex host, and an appointment of a flow without video gets no meeting and no join link. (#906)
- The Helm chart can offer a host of its own that serves webhook routes only, with an allow-list per route at the edge. An example configuration for a TransIP test cluster is added, and the chart refuses a trusted-proxy list that is too wide. (#925)
- On Kubernetes an updater from the chart carries out the portal's updates, with the same steps and reports as the host updater. It is off by default and is switched on with the chart value updater.enabled. (#928)
- On the platform Integrations page the superuser checks webhook registrations and tests delivery with the buttons Check registrations and Test delivery, without the command line. The page opens with the order of testing and warns when the webhook address is not https. (#929)
- Under Help in the portal's manual you find the release notes, with the running version marked, and an overview of the open-source components with version, licence and project address. (#937)
- With a contact center of its own, the card shows the link View the setup. That page lists what the organisation's groups need (skills, teams, queues, channels, assets, entry points) and compares it with the contact center without creating, changing or deleting anything. (#933)
- An organisation can store its own Webex connection (Service App) under Integrations, with a check of the connection. An existing Service App of an own contact center is moved to that card once when this version starts. (#944)
- An organisation's meetings, embedded-call guests and group check go through its own complete Webex connection, otherwise through the installation's. An appointment remembers which connection made its meeting, and the card lists the groups and the number of upcoming meetings made elsewhere. (#950)
- The Helm chart runs under OpenShift's default restricted-v2 security context. With the chart value openshift.enabled it sets no fixed user or group and renders a Route instead of an Ingress. (#911)
- System status shows a section Identity provider of the platform: the bundled provider, the host's own provider, or none. The superuser gets a pointer to the runbook for the admin console. (#959)
- The booking page says when the participant followed the trial call link but nobody entered after the organisation's wait. The wait is an organisation setting (3 minutes by default, 1 to 30). (#974)
- On a staff member's page the table What this person may pick up shows per organisation which active flows the person can take, and for a No which skills are missing. It is visible with the right to view staff. (#975)
- In shadow mode the block Rights from the identity provider on System status shows how many logins got other rights from the entitlement claim than from the three claims. This shows when it is safe to switch to entitlements. (#990)
- The installer gives the installation a name (INSTALLATION_NAME, from the host name) that appears in every log line. System status warns while the name is empty and a log destination exists. (#979)
- Advanced settings has a new tab Proxy with the certificate source, the report of the bundled proxy, the trusted networks to narrow and the timeouts. The portal can only tighten within the limits the host sets. (#993)
- An organisation's own Webex connection gets its own webhook address with its own secret, which can also be rotated and paused. Register webhooks, the check and the test delivery work per organisation. (#1010)
- The bundled proxy can read the visitor's address from the PROXY protocol header of layer 4 load balancers. The host names those balancers in PROXY_PROTOCOL_NETWORKS (installer: --proxy-protocol); the list is shown read-only on the Proxy tab. (#1006)
- On the Setup page Apply creates the missing objects in the contact center: skills, multimedia profile, site, teams, queues, channels and assets. It is off by default and is switched on with CONTACT_CENTER_PROVISIONING_WRITE; you choose the prefix on the card. (#1015)
- The bundled proxy's own log lines now pass through OpenPlanner, with addresses as pseudonyms and without paths or URLs. System status shows the latest lines; how many is a setting. (#1011)
- Advanced settings shows a block Database load with the hourly wait of write actions on the database and warns when an installation nears the limit of one server. The rate-limit counters can also be stored elsewhere with RATE_LIMIT_STORAGE_URI. (#1013)
- The staff list can be downloaded as CSV for an access review, with one row per role and place; every download goes to the audit log. Anyone who has not logged in for the set period is suspended automatically each day. (#983)
- An installation without a route to GitHub can update from an offline release bundle: the installer takes --bundle and the host sets UPDATE_SOURCE. The portal offers the release as usual; an altered or unsigned bundle is refused. (#1007)
- Under Skills and capacity the read-only page How it fits together shows per service the flows with pool, skills and handling, and the flow variables the contact center receives. Open points are named, as is what no flow uses. (#1024)
- Long data migrations of an update run in the background in small batches; the Updates page shows their progress in the card Data migrations. A later update that depends on one refuses to start until it is finished. (#989)
- For a service with the embedded call, the trial call no longer starts as a separate meeting but in OpenPlanner's own page, with an echo test: the participant hears their own recording played back and says whether it worked. The recording stays in the page's memory. The duration is an organisation setting (5 seconds by default, 3 to 10). (#978)
- The staffing page of a counted capacity pool shows for each shortfall which services hold the places, with counts per service. It also lists, per weekday, the services that have their own weekly staffing at the same time, as a warning about counting the same people twice. Nothing is blocked. (#984)
- There is a built-in role Evaluation admin. It holds the rights of an organisation admin, without the IdP mapping, identity providers, installed software and display links. An admin can also no longer hand out a role holding an administrators-only right that they lack themselves. (#1016)
- When a display link is refused because the screen connects from an unexpected address, the system writes one warning to the organisation's audit log at the first refusal per link. Later refusals appear only in the hourly audit event. (#1061)
- Platform › Integrations shows the card Integrations per organisation: per organisation the state of the Webex connection, the contact center, email, SMS and the Webex bot, with a link to that organisation's Integrations tab. The card replaces Message channels, which showed only email and SMS. (#1075)
- There is a switch TENANCY_MODE (single or shared) with HOSTING_COUNTRY, and the install script takes --tenancy. The value shared, one installation for organisations of different data controllers, is still refused in production until every condition is built. The default is single; nothing changes for an existing installation. (#1052)
- Apply on the Setup page now also makes the flows and the entry points in the contact center: OpenPlanner's flow per kind of task and an entry point per asset. A group can name a flow of its own in the field WxCC flow of its own; you make that one yourself in Control Hub. A flow OpenPlanner made earlier, for fewer groups or an earlier release, reads Out of date: Apply does not replace it yet. (#1091)
- Release notes per version and per release candidate: on openplanner.nl/release-notes and in the portal under Help. Version management links every offered version to its notes. (#1096)
- Platform › Advanced settings › Texts: the superuser changes the platform's own wording of every text, per language, and can download a language as a .po file for a translator and upload it again. The largest upload is the setting text_import_max_mb. (#1017)
- An organisation admin can now read the Integrations tab of their own organisation: per service the state of the Webex connection, the contact center, email, SMS and alerts. Changing and testing stays with the superuser; secrets, addresses and other organisations are not shown. (#1097)
- An external PostgreSQL database next to SQLite, for development and test installations: set DATABASE_URL (or DATABASE_URL_FILE); a database on another host is always reached over TLS. A production installation refuses PostgreSQL until backup and retention by the database service are built; System status shows it. (#1074)
- The webhook delivery test shows the address the application saw the call come from and, when the webhooks have a name of their own, also asks whether the portal's name still takes them. The runbook describes what a proxy or ingress of your own must do for webhooks. (#1107)
- An organisation can upload an instruction video with captions and a transcript per language for the test call (Participants, Instruction). Without all three files the text instruction stays. (#1115)
- The Team screen shows the utilisation of the staffing plan: the hours spent in finished calls against the hours agents were scheduled. The figure is hidden while too few slots or calls stand behind it and it is not in the export file or the API. (#1152)
- On the contact-center connection's Setup page, Remove deletes what OpenPlanner created in the contact center once the prefix is typed. Each flow is offered as a download first. Switched off until CONTACT_CENTER_PROVISIONING_WRITE is on. (#1154)
- A video flow can choose how the participant joins the call, whether the way into the video platform is shown and which kind of task the contact center gets; empty follows the service. An appointment keeps the choices of the revision it was made under. (#1153)
- When a service has more than one flow for appointments, the participant first chooses the kind of appointment on the booking page; the default flow is preselected. A service with one flow looks the same. (#1120)
- A monitor or script can now ask whether a group can take video appointments: GET /api/agent/v1/groups/{slug}/readiness gives a verdict (ready, not_ready, unverified, not_applicable) with codes for what is not in order, without a login and without personal data. It needs the new API scope readiness:read, granted per client under API clients. (#1145)
- Check integration walks a conversation service's own chain in the contact center: channel, asset, message address, message events, flow, team and the staff's capacity and sessions. The check only reads and makes no probe task. (#1157)
- With the bundled identity provider you change a staff member's e-mail address in the portal: on the staff member's page and in the list of invited people. The staff member confirms the new address through an e-mail; someone who had not logged in yet gets the invitation again. (#1158)
- The superuser adds, switches on or off and deletes languages under Platform → Advanced settings → Texts. A new language is off until you switch it on; what is not translated yet shows Dutch. (#1088)
- The page of a booking now has an All steps card above the timeline: its events, jobs and requests in one list in order of time. Problems only shows at once what went wrong, such as a failed meeting or a message that did not arrive. (#1092)
- When a participant followed the trial call link and nobody entered after a few minutes, the booking shows a warning about it. The organisation sets the wait in its settings (3 minutes by default). (#1092)
- A service with video no longer takes bookings while its connection does not work: the page and the widget show no times and explain that booking is temporarily unavailable. An organisation can choose to book anyway and warn the planners (video_unavailable_policy). Platform settings: chain_check_max_age_hours and meeting_retry_attempts. (#1176)
- In its settings an organisation can choose to have personal data deleted sooner than 24 hours after the appointment or cancellation, from 1 hour. Without a choice it stays 24 hours; longer or off is not possible. A new period also holds for existing appointments. (#1178)
- The configuration document now holds the languages you added and the platform's own texts, so they move to another installation with it. (#1173)
- An environment can now check itself with a trial booking: python -m app.cli flow-check books a test group as a participant, confirms through the test mailbox, looks for the meeting and cancels again, and reports in codes which step failed. The worker does this after every update and every 24 hours (flow_check_interval_hours), and a failure raises an alert. (#1177)
- The worker now re-checks the SPF, DKIM and DMARC records of every sender domain in use by itself, every 24 hours by default (setting Re-check of sender domains). When a record gets worse, a system event is logged; a first check reports nothing. (#985)

### Improved

- A flow that sends work to the own queue can only be activated when its service has an own queue. The check names the reason and points to the service's settings. (#895)
- A service keeps its own queue while an active flow sends work there. The message asks you to archive that flow first or let it send its work to the contact center. (#826)
- An SMS gateway API key with a space at its start or end is refused at the field, with a message. Such a key cannot travel in an HTTP header and would make every message fail. (#930)
- An organisation's Channels screen is now called Integrations, under Organisations, the organisation, Overview. The old Channels address leads there, and the top lists the order in which to test the integrations. (#936)
- The open-source components page is for administrators only, under the new permission software.view. A copy of the read-only role cannot be given it. (#938)
- The Updates page refreshes the progress of an update with the same live-update mechanism as the rest of the portal, and the page stays usable without JavaScript. (#964)
- A group can only be switched to the contact center when its organisation has its own connection or the installation has a contact center connection. Otherwise the portal refuses the switch with a clear message. (#957)
- The address of a new display link, which is shown only once, has a copy button. Without JavaScript the read-only field stays available to copy from. (#972)
- The Webex Meetings SDK for the call in our own page is now part of the release and the image. The embedded call stays behind the existing setting EMBEDDED_CALL_ENABLED, which is off by default. (#981)
- A stored secret now shows Set with a Replace option, a missing secret shows Not set with the input open. This applies to settings and the cards for email, SMS, contact center and Webex. (#986)
- A booking page without a meeting now says why: no Webex host, no Webex connection, the task is still running or failed, or there is no task. The planner sees at once what to fix. (#1023)
- The audit page shows a readable name in Dutch and English for 56 registered events instead of the technical code. (#1019)
- At start the proxy refuses a WEB_UPSTREAM or IDP_UPSTREAM that is not an address with a port, such as 10.0.0.5 or 10.0.0.5:, with the message must be host:port. Before, a Caddy error followed later. (#1043)
- With the idp-db profile the updater keeps a dump of the bundled provider next to the application's backup, and restores both on a rollback. If the dump fails, the update stops. (#991)
- After the bundled provider's login suffix is changed, accounts with the old suffix stay routed. The setting says a change affects new accounts only and counts the accounts per old suffix. (#991)
- The page How it fits together under an organisation's skills is wide and no longer breaks the names of the variables across lines. For openplannerInteraction it shows the value that is really sent, ready to paste into a contact center flow. (#1077)
- Check integration on a group's settings names the likely cause when Webex refuses the probe meeting for the host: the Service App itself, the missing scope to schedule, or the host (no user of the Webex organisation, no licence, another site). Before, one sentence listed every possible cause. (#1073)
- The client secret of an identity provider, the token of a log destination and the token of the alert bot read Set with the choice Replace, or Not set with an input. There is no longer an empty field next to a stored value. (#1087)
- The weekly staffing card, for a service and for a pool, names the time zone its times are read in. When a block touches the hour that does not exist when the clocks go forward, a note names the day and the blocks. (#1118)
- After you save another time zone for a pool, the confirmation says that the weekly blocks keep their local times and so fall at other moments. (#1118)
- The topics of Advanced settings now follow the order in which you take an installation into use, from login and mail to retention and sessions. At the top, the block 'Not set yet' names what the fallback mail server or the Webex Service App still lacks. (#1130)
- On Advanced settings and an organisation's settings, the source and the bounds of each setting now sit under 'Technical details'. The lock by the server operator and warnings stay in view. (#1130)
- Every page that refreshes itself has a Pause updates button. When the page could not be updated three times in a row, it says in words that what you see may be out of date, and a screen reader reads that out once. (#1138)
- Check integration now shows the contact center's reason when the probe work item is refused. (#1190)
- The Overview counts today's appointments for all teams at once in the database instead of team by team. With many teams the page loads faster; the figures stay the same. (#1209)
- The staff shortfalls on the Overview and in the list of teams are read from the database for all teams together instead of team by team. With many teams these pages load faster; the figures stay the same. (#1210)
- The call page's waiting room shows the appointment, counts down to its start and shows the contact details when it runs late. On a phone the own picture sits below the staff member's and can be hidden. Leaving asks for confirmation first, and a participant who opens the link in a mail app reads how to open it in the browser. (#1216)
- On a large screen the video call in our own page is wider than the organisation's page width (up to 1920 pixels at the default font size), so the picture grows with the screen. The device check, the lobby and the other pages keep the organisation's width. (#1219)
- The page a participant joins the video call from refreshes itself while the call is being prepared or not open yet: the button appears by itself, without pressing Refresh status. (#1218)

### Fixed

- When the watchdog expires or cancels a contact-center attempt, the task is now also ended at the contact center. A task that arrives late for an expired attempt is ended as well. (#893)
- An appointment gets at most one task at the contact center, of one kind, and never a second offer. If a task is still live for work the own queue also holds, the superuser gets the alert Contact center: held twice. (#908)
- When a channel is missing its password or API key, the screen now says it is missing. Before, it wrongly named the limit of 512 characters. (#927)
- A secret such as an SMTP password is now kept exactly as typed, also with a space at its start or end. Before, the space was dropped, so the login failed while the channel showed as configured. (#930)
- On Kubernetes, web and worker warned at start-up about readable secret files although only the application can read them. Read access for the process's own group is now accepted; other permissions are still reported. (#926)
- An empty INSTALLATION_NAME in .env now gives way to the name from the configuration package in the installer, instead of blocking it. (#1018)
- An incomplete list of Webex webhooks (more than 10 pages or an unsafe next link) is now reported as a refused listing instead of cut off silently. A failed sweep of secrets no longer leaves the other store untouched. (#1029)
- On an organisation's display link page the portal read the platform's settings for a superuser or an administrator of several organisations. It said display links were off and hid the form while the organisation had them on. It now shows the organisation's own settings. (#1020)
- A configuration document could switch a group to the contact center while the organisation had no contact center connection. That is now refused, as in the group form. The form also shows its own message when the group uses the own queue. (#1062)
- The Service App check answered with an internal server error when Webex refused the token, for example after authorising again in Control Hub. The check now shows a failed line with the hint to generate new tokens. A WxCC host that cannot be reached is a line in the result as well. (#1089)
- Under How the participant gets into the call, the choice In the organisation's own page was refused with the request to run the Service App check first, even when the check of the organisation's own Webex connection had passed. The choice now reads the check of the connection that makes the guests. (#1090)
- The update check did not always find the newest version: an installation on the release candidate channel kept showing 0.7.0-rc.99 as the newest while newer ones existed. The check now reads every page of releases and picks the highest version. (#1128)
- On the contact center's Setup page the site stayed Unknown for some tenants, so Apply was not available. The comparison now reads the whole list of sites. (#1175)
- Apply on the Setup page now makes the entry point as well; Webex Contact Center refused it before because the flow's version label was missing. The entry point always uses the flow's most recently published version. (#1188)
- Apply on the Setup page now makes OpenPlanner's flow in the format Webex Contact Center expects; before, it was refused. When a flow is refused, the page now shows the contact center's reason. (#1188)
- Check integration can now read the flow of a conversation service; before, the check could not see whether that flow sends a message first. (#1188)
- For a direct call the button on the waiting page now opens the embedded call when the service has chosen it. Before, the participant ended up in the video platform's web app when the service allowed that way out. The back link leads to the waiting page. (#1192)
- Tasks for Webex Contact Center now use the request format that Cisco recently began to require. Without this version the contact center refuses every appointment with rejected_400; cancellations and chat messages use the new format too. (#1190)
- An appointment now reaches its service's queue: OpenPlanner sends the routing value in the work item and its flow reads it there. Change a flow of your own, or one imported before, as step 5 of Setting up the contact center describes. (#1190)
- The wallboard is readable again when your system uses forced colours (a Windows contrast theme): text and tiles follow your colours instead of light text on a light background. (#1185)
- A chat conversation now reaches its service's queue without a routing value too, when the organisation has one service with the task Conversation. The flow that Apply makes ended such a conversation. (#1193)
- A planner can no longer move or cancel a booking that has been picked up in the queue, or ask its participant for a new time. The planner now sees the message to contact the participant. (#1197)
- The overview 'Bookings today per service' now also counts confirmed appointments on a shared capacity pool. (#1202)
- The first email asking to confirm an appointment now has its own 'This wasn't me' link next to 'Confirm appointment'. It opens the page to cancel the appointment; only the button on that page cancels, so a mail scanner opening the link changes nothing. (#1205)
- A moved appointment stays one entry in the participant's calendar: the new time replaces the old one, and a cancellation removes it. Appointments moved before this version stay as they are in the calendar. (#1206)
- The progress indicator on the booking page and in the widget now names the last step after booking 'Check your email' instead of 'Confirmed'. The management page shows 'Confirmed' only for an appointment that really is confirmed; one still awaiting confirmation shows 'Confirm', and a cancelled or lapsed appointment shows no steps. (#1207)
- Apply now also makes the entry point of a service with the task Conversation. The contact center refused that entry point before. (#1211)
- When an appointment that was not yet confirmed by email is cancelled, for example through 'This wasn't me', the cancellation email no longer names anyone and carries no calendar file. The address was never confirmed, so the details that were typed are not sent back to it. (#1212)
- A direct call or an appointment with a slot shorter than ten minutes now also gets its video call. Webex refused a meeting shorter than ten minutes; the call itself may be shorter. (#1213)
- The integration check now warns when the flow's Screen Pop does not open the video call link in a new browser tab. In the desktop's own tab the link takes the staff member out of the agent desktop, and the browser asks whether to leave the site. (#1217)
- On a wide screen the picture of the video call again fills the room beside the chat; it stayed a narrow strip at the top. Without the chat and on narrow screens nothing changes. (#1215)

### Security

- Security updates for several components: packages in the base image and the proxy image, the proxy's Go toolchain and some development tools. Update to this version or newer. (#924)
- In production an SMTP configuration without TLS no longer sends email, also when it was saved earlier. The host can only allow this on purpose with the setting SMTP_PLAINTEXT_RELAY_ALLOWED. (#976)
- The installer sets the staging directory for the configuration document to mode 700 instead of 755, so other users on the host cannot reach the file. The file itself stays readable for the web user. (#1044)
- The bundled proxy allows only POST on /webhooks/, up to 64 KiB, and with WEBHOOK_PROXY_NETWORKS in proxy.env only from the networks you name. With WEBHOOK_BASE_URL the webhooks get a host name of their own, so the portal can stay on an internal name. In the Helm chart ingressAddresses pins the addresses of the ingress. (#1072)
- The bundled proxy has a WAF: OWASP Coraza with the Core Rule Set. By default it runs in detect: findings are logged, nothing is refused. With PROXY_MIN_WAF_MODE=block in proxy.env or the setting on Advanced settings › Proxy it refuses suspicious requests; switching it off is possible on the host only. Many findings from one caller raise a security event. (#1093)
- Forgot password at the bundled Keycloak asks, after the link in the email, for the existing authenticator app or security key first; someone with only the mailbox can no longer set a password or a second factor of their own. (#1127)
- A change to a staff member at the bundled identity provider now writes only the value that changed. Someone who is disabled while a colleague changes their roles or e-mail address at the same moment stays disabled. (#1158)
- Next to the permission check, a second lock in the database checks every row a request or job reads or writes against the organisation it works for. A row of another organisation is refused: the page answers not found, and the superuser sees the security event Organisation boundary enforced. (#1113)
- Refused calls to the machine API now count against the limit per client, and calls without a valid token per IP address. A client can no longer fill the audit log by repeating refused calls. (#1186)
- An API address that an organisation types in the portal (Webex, contact center, SMS gateway) is checked again at every use: it must be public and the call goes to the address that was checked. An internal or redirected address is refused before anything is sent. (#980)
- The machine API now answers a team of another organisation with 404 group_not_found, the same as an unknown team; it was 403 insufficient_scope. A team of the client's own organisation outside its reach stays 403, and the refused attempt is in the audit as before. (#1174)
- The bundled proxy uses a newer version of a logging library, in which the length limit on log values can no longer be bypassed. (#1232)

### Known issues

- Whether the contact center's messaging feature is on cannot be read through its API, so the check always shows a warning that points to Control Hub. A subscription OpenPlanner makes does not hold the message events yet. (#1157)

## 0.6.0 (2026-11-14)

### Release build

- The first tag `v0.6.0` (on the merge of #866) stopped in the mutation job of its build, a
  test bug, so nothing was published. The mutation test gate ran green again: test helper fix
  #870 (the per-booking introspection test ignores mutmut's generated methods). The release is
  tagged again on the merge of this second release PR, so it also carries what merged in
  between:
  - the call page is chosen per service (ADR 0123 step 6a, #862; still off unless the platform
    setting `embedded_call_enabled` is on) and the captions are not drawn again when their
    lines did not change (#869);
  - a webhook secret rotates with an overlap (ADR 0124 step 4, #843);
  - the proxy trusts the edge in front of it, read right to left (ADR 0129, #865), and only the
    login of the bundled identity provider is public, inside `/idp` (ADR 0126, #845);
  - the authentication page shows the steps, warnings and where an address would log in
    (ADR 0083, #867).

### Shipped dark

- Services, named flows, skills and shared capacity pools (ADR 0121, ADR 0122) are in the
  schema, the domain, the configuration package and the admin portal (a group is shown as a
  service; Skills, Capacity pools, Flows and the staffing of a counted pool), but every new
  path stays shut behind the rollback gate: `ROLLBACK_SAFE` is `False` in this release, so the
  flow resolver offers only each service's legacy pool and default flows, and booking on a
  counted pool, immediate intake and check-in, requests and work items, skill enforcement and
  contact-center task requests do not run. Every service received its legacy pool and default
  flows from one rule in the migration (backfilled). The gate opens in a later release after
  the items of `docs/service-flows-gate-checklist.md`; contact-center flows additionally stay
  inactive until G13 to G15 are done.
- The participant's call in OpenPlanner's own page (ADR 0123 steps 1 to 4c): the guest-token
  endpoint, the start state, the device check and joining with the Meetings SDK; in the call
  (steps 5a to 5c): devices, recording and connection notices, the ended state, sharing a
  screen both ways, closed captions and the staff member's screen name. Off until the platform
  setting `embedded_call_enabled` is switched on (default off). A staff member sets their own
  screen name on *My profile* (step 5d).

### Features

- Reporting on use (ADR 0117): a usage store without personal data with rollup, retention and
  backfill; the Volume, Queue and calls, Capacity, Channels and Team reports with charts
  (`report-charts.js`); CSV export and the `openplanner.usage/1` file; the usage API
  `/reports/usage` (scope `reports:read`); a digest by email; the live wallboard and display
  links; usage facts as the log line `usage.fact`.
- Configuration as a JSON document (ADR 0099 steps 1 to 4a): domain, adapter, host commands and
  JSON Schema; the document in the portal with a plan and per-object actions; the API and the
  installer; the SQLite export retired; secrets in clear text only when the host switch
  `CONFIGURATION_PLAINTEXT_EXPORT_ALLOWED` allows it.
- Provider-neutral contact center (ADR 0032 CC-1 to CC-4d): routing, task and dispatcher per
  platform, a webhook route per platform kind, an organisation's own contact-center connection
  and webhook address, and the group form rendered from the platform's descriptor.
- Contact-center health (ADR 0082 steps 2, 3 and 5): connection health, last inbound events,
  WxCC dedupe and reconcile; alerts to email addresses and Webex spaces with a test alert.
- One gate for inbound webhooks (ADR 0124 steps 1 to 3b): one check for every inbound webhook,
  allowed source networks per connection, replays per organisation and by body hash, the pause
  of an address, the refusal alert and what the gate saw on the connection card. Rate limiters
  count an IPv6 caller by its /64.
- Subjects and routing attributes per group (ADR 0081 steps 1 to 4).
- The rebooking assistant (ADR 0057 steps 2 to 4): a proposed new time is held until the
  participant answers; the planner proposes and reviews for a slot, a day or a week; the
  assistant can propose by itself per group.
- Confirm by email (ADR 0056 steps 3 to 4): not-confirmed bookings in the agenda, confirm,
  move and cancel on behalf; the participant corrects name, phone and answers.
- A refused booking is explained by email only (ADR 0066 step 8).
- Contact details on a booking are shown on request, every request audited, with an hourly
  alert on many requests by one person (ADR 0044 §2).
- Machine API: change requests by phone number and appointment code, which stop with their
  client, with a quiet period and retention (ADR 0023 step 2).
- Own queue: lobby join time and the not-picked-up event (ADR 0043 step 4).
- Admin structure (ADR 0047 steps 4 to 6): six group tabs with sub-tabs, a readiness checklist,
  the closures filter and list pattern, settings screens declaring their topics in the register.
- Overview: each admin's own layout, Add widget and Edit overview (ADR 0096 steps 2 and 3).
- Optional motion of the product mark (ADR 0060 step 2).
- Releases (ADR 0116 steps 3 to 6): the upgrade fixture and matrix from released data (this is
  the first release that attaches `upgrade-fixture-0.6.0.sqlite`), maintenance lines
  `release/X.Y`, line, window, `apply_after`, support status and upgrade stop on the updates
  page, and every release `vX.Y.Z` in the public packages.
- Process: a decision merges with its first build step (ADR 0119).
- Releases: the independent audit by a second model is optional and gates nothing (ADR 0128).

### Fixes

- Login: a production install with the bundled identity provider starts; production accepts an
  http discovery URL only for the exact internal address of the bundled provider with an https
  issuer (ADR 0125). Every hop on the host to the bundled provider goes to a fixed address, and
  a host that ran on the name gets new client secrets (ADR 0125 step 2). `--idp own` removes the
  bundled route and stops its containers.
- Updates: an update request whose updater went silent ends, so auto-apply goes on; design
  and documentation lines are marked in the version picker.
- Admin: pages fit a 1280 px screen and System status names the environment; another group's
  booking is not found through this group's booking page; the rebook form's POST checks the
  same rule as its GET; the audited downloads refuse cross-site requests (ASVS V3.5.3); the
  sign-in keeps only the page's view query; agenda row actions are 24 px targets (WCAG 2.5.8);
  top-bar counts keep the visible text as their accessible name (WCAG 2.5.3); the Team usage
  view offers no download of its own screen.
- Configuration: an export without secrets opens no secret.
- Seed and demo data use neutral subjects, examples and contacts.

### Security and CI

- `pull_request_target` only for the decision gate, allowed by an event policy; the backport
  starts from the merge (ADR 0120).
- syft and grype run from their images.

## 0.5.1 (2026-11-07)

## 0.5.0 (2026-11-06)

## 0.4.0 (2026-11-04)

### Features

- Kubernetes trial (ADR 0114): a Helm chart in `deploy/helm/openplanner/` runs the signed images as
  one pod (web and worker, one replica, `Recreate`) on one ReadWriteOnce volume, with secrets as
  files, the cluster's ingress and the organisation's own login; `docs/kubernetes.md` covers
  install, upgrade, backup and TransIP notes. Tested by rendering; the first run on a cluster is
  open.
- Try it on any computer (`docs/try-it.md`): `scripts/try.sh` (macOS, Linux, WSL, Git Bash) and
  `scripts/try.ps1` (Windows) check Docker, Compose and the ports, write `.env`, build and start the
  demo stack (web, worker, Mailpit, development Keycloak), wait until it is ready, load the demo
  group and print the addresses; `down` and `reset` stop it. Only Docker is needed. The README
  quick start and openplanner.nl use it. `docs/release-checklist.md` is the reusable step plan of
  a release, from the inventory of open items to the check of the website.
- The release is a workflow (ADR 0079, steps 1 and 2): `release.yml` opens the release PR
  (`release-pr` dispatch; `scripts/release_pr.py` edits `pyproject.toml`, `uv.lock` and
  `CHANGELOG.md` and fills the PR template), runs the audit of a minor or major release
  with `openai/codex-action` and writes it into the PR with `Verdict: open`, and sets the
  annotated tag on the merged release (`tag` dispatch) with the dispatcher as the recorded
  instruction. A `dry_run` input shows the result without opening or tagging anything.
- Version picker (ADR 0067, step 3): the updates page lists every version newer than the
  running one on the channel, with the release notes as plain text (PR titles and numbers),
  and installs the chosen one; going back stays the 24-hour restore. The worker stores the
  listing of each check (`release_listing`, migration 0071); the release adapter lists releases
  and candidates alike and the channel is applied by the domain.
- Update history from the audit log (ADR 0067, step 2): the updates page lists requests,
  outcomes, cancellations and version changes from the global audit log with who did it
  (name, `system`, updater or host), and links to the audit page filtered on the subject
  *Updates*; the audit page gains a *subject* filter. The web process records the running
  version at start-up (`running_versions`, migration 0070) and audits a change nobody
  requested in the portal as `system.version` by actor `host`; the page says so.
- Version management in the portal (ADR 0067, step 1): the update channel and auto-apply
  are class C settings the superuser changes in the portal (topic Updates), read live by web
  and worker; `rc` and auto-apply are not usable in production. The installer's `--channel`
  flag is gone; which images the updater trusts follows the installer mode (test and lab
  also trust `main`), and `--version X.Y.Z-rc.N` pins a candidate outside production.
- Release candidates (ADR 0059, step 1): every merge to `main` becomes `vX.Y.Z-rc.N`, a
  signed image and a GitHub pre-release with SBOM, published after the ZAP baseline without
  waiting for the mutation test; `make release-plan` ignores candidates, and
  `python -m scripts.release_plan --candidate` prints the next one. A hand-pushed `rc` tag
  fails the tag check.
- Update channel per installation (ADR 0059, step 2): `UPDATE_CHANNEL=rc` offers release
  candidates `X.Y.Z-rc.N` next to releases (test and lab hosts; refused in production), and
  `UPDATE_AUTO_APPLY=true` lets the worker request a newer version itself (actor `system`,
  audited). `scripts/install.sh --channel rc` writes the channel and lets the updater trust
  images signed on `main`; the updates page shows the channel.

## 0.3.0 (2026-10-29)

### Features

- Closure content (ADR 0037, CL-1): optional heading per locale on a closure, a team's own
  contact block overriding the organisation default, and a copy of the block that applies taken
  when a closure starts; an update can take over the current block.
- Closure pages for participants (ADR 0037, CL-2): while a team is closed its page shows the
  closure page (heading, period, notice, contact options) instead of the calendar; the banner of
  an upcoming closure links to that page at `/g/{slug}/closure`; the page of a booking on hold
  shows the contact options above its actions. `seed-closures` adds the examples that e2e checks
  (axe, Lighthouse, keyboard) in nl and en; refused in production.
- Release and versioning policy (ADR 0052): version rules from Conventional Commits,
  `make release-plan`, a release PR plus tag, CI refuses a tag off `main` or out of step with
  `pyproject.toml`; every image carries its commit (`APP_COMMIT`), shown on `/admin/updates`
  and by `python -m app.cli version`.
- Closure image (ADR 0037, CL-3): a running or planned closure can carry one PNG, JPEG or WebP
  image (at most 500 kB, type from the magic bytes, metadata such as EXIF and XMP stripped),
  with a text alternative in nl and en or marked decorative; shown on the closure page and
  served from our origin only while the closure is visible. Magic-byte recognition and the
  multipart upload reader are shared with the logo (`app/domain/images.py`,
  `app/admin/uploads.py`). Migration 0040. Manual topic for the closure screen.
- Closure scenarios (ADR 0037, CL-4): organisation scenarios (`organisation.closure`) and a
  team's own (`closure.manage`) with name, notices, headings, an optional contact block and an
  image that only admins see. "Close the team" and "close the organisation" start from a
  scenario (or empty) and copy it; later edits never change a running closure. Audited as
  `closure.start,scenario:N,bookings:N`. Migration 0047. Manual topic with examples to copy.
- Closure mails (ADR 0037, CL-5): the suspension and update mails carry the closure's heading,
  notice and copy of the contact options as a fixed block in the HTML and plain-text parts, and
  link to the closure page; the image is not mailed. Snapshot tests in nl and en.
- Embedding on host websites (ADR 0035, EM-1): allowed origins per organisation under
  Insluiten (`embedding.manage`, organisation admin and superuser), exact `https` origins,
  localhost only outside production; a group's own switch "Insluiten op websites" (off by
  default); audited with counts. ADR 0035 accepted.
- Widget API (ADR 0035, EM-2): `/api/v1/widget/{org}/{group}/` with the group, its form and
  texts, the month and the times of a day, and booking; CORS only for the organisation's
  allowed origins, `require_allowed_origin` on bookings, the standalone page's rate limits and
  honeypot, no token or personal data in answers.
- `<openplanner-booking>` Web Component (ADR 0035, EM-3/EM-4): vanilla JS under `widget/`, Shadow DOM,
  `--booking-*` tokens, `::part()`, ARIA grid with roving tabindex, focus to each step's
  heading, live region; bundled by esbuild in the image build and CI; served at
  `/widget/v1/openplanner-booking.js` with its SRI hash shown in the admin portal. Test host page on
  another origin with a strict CSP; axe, Lighthouse and a keyboard-only flow in nl and en.
- Documentation for host websites (ADR 0035, EM-5): `docs/widget.md` (allowing an origin,
  the code, attributes, CSP, versions and integrity, tokens and parts, privacy,
  troubleshooting) and a runbook section.
- admin: Make a new group's web address from its name (#56)
- admin: Staff directory with just-in-time records from OIDC (ADR 0046 step 1) (#61)
- admin: Live progress of updates, steps reported by the host updater (ADR 0048) (#63)
- admin: Maintenance mode switch and read-only enforcement (ADR 0038, MM-1, MM-2) (#65)
- audit: One event schema openplanner.event/1 (ADR 0040 part 2) (#70)
- audit: Ship audit events to a log platform, security events deduplicated (ADR 0034) (#72)
- audit: Filters per level, category, period and trace; CSV export (ADR 0040 part 3) (#79)
- settings: Settings registry, consistency test and settings CLI (ADR 0042 step 1) (#77)
- admin: Disable refused buttons during maintenance, from the matrix (ADR 0038, MM-2) (#66)
- audit: Diagnostic mode and retention per category (ADR 0040 part 4) (#84)
- admin: Navigation register, grouped side navigation and theme choice (ADR 0047 step 2) (#80)
- participant: Maintenance page and machine-API write refusal (ADR 0038, MM-3) (#67)
- updater: Maintenance mode around backup, update and restore (ADR 0038, MM-4) (#68)
- cli: Lockout diagnostics, oidc-check and host closure commands (ADR 0042 step 8) (#73)
- admin: Group agenda with agents and shortfalls per slot (ADR 0044 step 1) (#81)
- admin: Custom roles within fixed bounds, role editor and change history (ADR 0039 step 3) (#71)
- admin: Planner moves, cancels and accepts shortfalls from the agenda (ADR 0044 step 2) (#92)
- admin: Ask participants to choose a new time, one by one or per short slot (ADR 0044 step 3) (#98)
- worker: Report long maintenance; runbook, threat model, architecture (ADR 0038, MM-5) (#69)
- audit: Security events for attempts on public entry points (ADR 0053) (#97)
- settings: X_FILE for bootstrap secrets and app.cli init (ADR 0042 step 2) (#99)
- groups: Dispatch kind per group and own-queue change deadline (ADR 0043 step 1) (#88)
- settings: Platform settings with env lock, live reload and Advanced settings (ADR 0042 step 3) (#106)
- install: Host installer that installs, repairs and re-checks a host (ADR 0050) (#82)
- settings: Change class C settings in the portal and from the host (ADR 0042 step 4) (#108)
- queue: OpenPlanner's own queue with claim and release (ADR 0043 step 2) (#89)
- settings: Class D settings per organisation (ADR 0042 step 5) (#110)

### Security

- config: Refuse dev-only placeholder secrets in production (#103)

### Fixes

- e2e: Calendar tests no longer depend on the day of the month (#100)
- ci: Exempt authors with write access from the CLA box, also with a private membership (#104)
- migrations: Join the heads 0042 (dispatch kind) and 0048 (platform settings)
- migrations: Join the heads 0043 (own queue) and 0051 (organisation settings) (#112)

### Documentation

- adr: Dispatch option with own queue (0043) and planner agenda (0044) (#57)
- ADR 0042 lockout recovery without a login bypass (#58)
- adr: Dedicated Webex site and enforced meeting policy (0045) (#59)
- adr: Role and scope paired in one claim value (0049) (#64)
- adr: Admin information architecture and structure guard (0047) (#62)
- licence: EUPL-1.2 for every file, contributor licence agreement (ADR 0054) (#102)
- readme: Pitch OpenPlanner as a general Webex video-meeting scheduler (#105)

### Tooling and tests

- ci: Keep every dependency current, fail on deprecations (ADR 0051) (#94)
- tests: Run the test suite on every core with pytest-xdist (#101)
- e2e: Keep the direct-call group away from midnight (#78)
- ci: Run CI for the merge queue (#112)

## 0.2.0 (2026-10-28)

- Alternative contact options per organisation (ADR 0037, CB-1): up to six phone, email,
  website, chat and address options with labels and opening hours in nl/en, validated per
  kind, with a preview; the shared block for closure and maintenance pages.

## 0.1.0 (2026-10-27)

- Project skeleton: FastAPI app with health endpoints, worker loop with heartbeat, SQLite (WAL)
  via SQLAlchemy async, Alembic baseline, structlog JSON logging with PII masking, Docker image
  and compose file, CI pipeline.
- Docstring (ruff `D`, Google style) and copy-paste (jscpd) gates; layer contracts in
  import-linter.
- Browser accessibility harness (`e2e/`: Playwright, axe-core, Lighthouse), mutation testing,
  GHCR publishing with cosign signing and SBOM attestation.
- ADRs 0004 (i18n module), 0005 (modularity and documentation), 0006 (CI tooling and signing);
  skill map in `docs/skills.md`.
- i18n core (`app/i18n`): locale negotiation (`?lang=` → cookie → browser → default Dutch),
  lookup chain with override hook, safe placeholder formatting, nl/en catalogues.
- Bilingual home page `/` with an accessible language switcher; shared HTML layer `app/web`.
- Domain: groups, weekly schedules with per-date overrides, DST-safe slot calculation,
  booking with capacity snapshots, cancel and reschedule, reminder rules and job planning.
- Persistence: booking schema (migration 0002), SQL unit of work with `BEGIN IMMEDIATE`,
  UTC-safe datetime columns.
- ADRs 0007 (WxCC Tasks API), 0008 (admin-managed secrets), 0009 (channels and templates).
- Bookings are read-only from the WxCC dispatch moment (`dispatch_lead_minutes` per group,
  default 5): cancel and reschedule raise `booking_locked`.
- ADR 0010: live meeting status (state, participants, host joined) for group admins.
- Participant booking pages: group page with week slot picker, contact form, management page,
  cancel and reschedule; same-origin checks, honeypot and rate limits.
- Confirmation, change, reminder and cancellation emails with calendar attachment, sent by
  the worker with retries; PII purge job executed.
- Authorisation matrix as the single source of rights (ADR 0014): scoped admin queries,
  audit events for logins, logouts and denials, generated `docs/authorization.md`.
- Admin portal with OIDC login (ADR 0013; httpx + PyJWT, PKCE, RP-initiated logout), pages for
  overview, group, my rights, matrix and audit log; menu and actions follow the matrix.
- Audit log shows admins by name (`admin_profiles`, migration 0005) and lets organisation
  admins see the logins of their own admins.
- Development Keycloak with one test user per role; Playwright specs walk the portal as every
  role, with axe on every admin page, also in CI.
- Modern admin layout: side navigation, cards, one fixed look, no JavaScript (ADR 0016).
- Groups and planning in the admin portal: create groups, settings (incl. WxCC queue), weekly
  opening hours with capacity, exceptions per date, a preview of the participant's slots;
  changes audited with the changed fields (migration 0006).
- Changes need a login of at most 60 minutes (ADR 0015).
- Webex Meetings (ADR 0017): a meeting per booking on behalf of the group's host, staff as
  cohost, guests in the lobby, chat on; deleted on cancellation.
- WxCC work items (ADR 0018): Create Task v2 at T−5 with reference, first name, start, group
  and meeting link; routing value per group for the flow.
- Direct video call (ADR 0019): start a call right away while the team is open; waiting page
  that says honestly when no agent is available.
- Join page for participants (link never expires; opens 15 minutes before the start).
- Signed webhooks from Webex and WxCC; booking timeline and call status; agenda and
  integrations status in the admin portal; register-webhooks command.
- Service App tokens refreshed and stored AES-256-GCM encrypted (ADR 0008).
- Migrations: SQLite table rebuilds work on databases with data.
- ADR 0011: management tokens derived from a per-booking salt and a server key.
- `seed-demo` command and a Mailpit `dev` profile for demos.
- Participant pages (WP3b, ADR 0020): month calendar with "first available", times grouped by
  part of the day, steps indicator, confirmation before moving a booking, a modern layout on
  `--booking-*` tokens, and an ARIA grid with arrow keys as progressive enhancement; days
  beyond the booking horizon are marked "nog niet te boeken"; a filter "Wanneer past het u?"
  (weekdays, from/until) finds the first slot that fits.
- Branding per organisation (O5): display name, accent colour (at least 4.5:1 against white)
  and logo (PNG/JPEG/WebP) on every participant page; Admin → Branding for the superuser
  (`branding.manage`, migration 0011).

- Message channels per organisation (ADR 0022): SMTP server and sender (STARTTLS, TLS or
  none) and a Webex Connect SMS service under Koppelingen → Berichtkanalen, superuser only;
  password and service key encrypted and write-only (migration 0013). `SMTP_HOST` stays the
  fallback.
- SMS reminders through the Webex Connect SMS API; the worker chooses the sender per
  organisation and channel and fails `channel_not_configured` jobs visibly.
- Admin tabs per group: Herinneringen (reminder rules: email or SMS, 5 minutes to 30 days,
  at most five) and Berichtteksten (subject, introduction, closing and SMS text per locale,
  with allow-listed placeholders).
- "Koppeling controleren" per group: a read-only check of the Webex host, the WxCC routing
  chain and the webhooks, with translated findings and an audit entry.
- Simulator on admin booking pages (`SIMULATOR_ENABLED`, off by default, refused in
  production): stand-in meeting and task, and signed platform events played through
  OpenPlanner's own webhook endpoints.
- Environment bar on every admin page outside production ("Ontwikkelomgeving",
  "Testomgeving").
