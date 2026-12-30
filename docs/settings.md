# Settings

Generated from `app/domain/settings_registry.py` by
`python -m app.cli settings-doc > docs/settings.md`; do not edit by hand. CI fails when this
file differs from the code. The classes and their rules are in
[ADR 0042](adr/0042-settings-layers-env-lock-and-advanced-settings.md).

- **A and B** are read from the environment only; their values never appear in the portal.
  A bootstrap secret `X` may instead come from the file named by `X_FILE` (§9);
  `python -m app.cli init` generates the three keys into `secrets/secrets.env`.
- **C and D** will be set in the portal (build step 3 onwards). An environment variable
  *locks* them: it wins, and the portal shows the setting read-only. A locked value outside
  the portal bounds is accepted but flagged by `python -m app.cli settings list`.
- Secrets are write-only: the portal and the CLI only say whether they are set.

On the host, `python -m app.cli settings list` shows every setting with its source;
`python -m app.cli settings show KEY` shows one.

## A. Bootstrap (environment only)

| Variable | Kind | Default | Note |
|---|---|---|---|
| `ENVIRONMENT` | enum | `prod` | Selects the production checks. |
| `DATABASE_URL` | secret | — | The database the portal settings live in: SQLite (`sqlite+aiosqlite:`) or an external PostgreSQL (`postgresql+asyncpg:`, ADR 0143). The address may carry a password, so it is a secret. A PostgreSQL host other than this machine is reached over TLS with the host name checked; the URL may not choose that itself. |
| `SETTINGS_ENCRYPTION_KEY` | secret | — | Seals every secret in the database (ADR 0008). |
| `MANAGEMENT_TOKEN_KEY` | secret | — | Derives management tokens (ADR 0011); required in production. |
| `SETTINGS_ENCRYPTION_KEY_PREVIOUS` | secret | — | The key before a rotation (at least 32 bytes); sealed values under it stay readable until `rekey` has run. Empty outside a rotation (ADR 0094). |
| `MANAGEMENT_TOKEN_KEY_PREVIOUS` | secret | — | The token key before a rotation (at least 32 bytes); links of bookings made under it keep working. Empty outside a rotation (ADR 0094). |
| `OPERATIONS_CLIENT_SECRET` | secret | — | Secret of the operations client, the machine account of who runs the installation (`ops_` and at least 43 characters); without it there is no such client (ADR 0159). |
| `SESSION_SECRET` | secret | — | Signs admin sessions; required in production. |
| `OIDC_DISCOVERY_URL` | url | — | IdP discovery document; without it the admin portal is disabled. |
| `OIDC_CLIENT_ID` | string | `openplanner-admin` | OIDC client of the portal. |
| `OIDC_CLIENT_SECRET` | secret | — | OIDC client secret. |
| `OIDC_SCOPES` | string | `openid profile email` | Scopes requested at login; wrong scopes break login. |
| `KEYCLOAK_ADMIN_URL` | url | — | Admin API of the bundled Keycloak realm, ending in /admin/realms/<realm>; empty: staff is not managed in the portal (ADR 0095). |
| `KEYCLOAK_DIRECTORY_CLIENT_ID` | string | `openplanner-directory` | Service account of the bundled Keycloak that creates and changes staff (ADR 0095). |
| `KEYCLOAK_DIRECTORY_CLIENT_SECRET` | secret | — | Secret of that service account (ADR 0095). |

## B. Deployment (environment only)

| Variable | Kind | Default | Note |
|---|---|---|---|
| `DATABASE_SSL_ROOT_CERT` | path | — | File with the CA certificate that signs the PostgreSQL host's certificate; empty uses the system's (ADR 0143). Tied to the host. |
| `DATABASE_POOL_SIZE` | int | `10` | Database connections each `web` and `worker` process keeps open. Tied to the database's own connection limit (ADR 0143). |
| `OIDC_ISSUER` | url | — | Issuer the IdP announces, when it differs from the discovery URL without its suffix. |
| `ADMIN_MFA_REQUIRED` | bool | `false` | Refuse an admin login without a second factor (ADR 0100); on for the bundled Keycloak. |
| `ADMIN_PROVEN_LOGIN_REQUIRED` | bool | `true` | Ask a real login, not single sign-on, before a heavy change (ADR 0162); off only for a provider that sends no auth_time. |
| `OIDC_ACR_VALUES` | string | `mfa` | acr_values requested at login; an acr from this list counts as proof of MFA (ADR 0100). |
| `OIDC_MFA_AMR_VALUES` | string | `hwk mfa otp swk` | amr values that count as proof of MFA (RFC 8176), space separated (ADR 0100). |
| `OIDC_MFA_ACR_VALUES` | string | `""` | acr values that count as proof of MFA; empty: the values asked for (ADR 0100). |
| `PUBLIC_BASE_URL` | url | `http://127.0.0.1:8000` | Base of every link and of the OIDC redirect; https in production. |
| `WEBHOOK_BASE_URL` | url | — | Where Webex and WxCC deliver webhooks, if not PUBLIC_BASE_URL. |
| `FLOW_CHECK_GROUP` | string | — | Slug of the test group the worker books as a participant after every update and every FLOW_CHECK_INTERVAL_HOURS; empty switches the run off (ADR 0139). |
| `FLOW_CHECK_EMAIL` | string | — | The test address of that booking; its mail must arrive in the mailbox of FLOW_CHECK_MAIL_URL (ADR 0139). |
| `FLOW_CHECK_MAIL_URL` | url | — | The API of the environment's test mailbox (Mailpit), never published, where the confirmation of the flow check arrives (ADR 0139). |
| `FORWARDED_ALLOW_IPS` | string | — | Address of the reverse proxy (read by uvicorn). Other than the bundled proxy's, System status warns unless web serves TLS (ADR 0091). |
| `PUBLIC_ADDRESS_CHECK_ENABLED` | bool | `true` | Switches the worker's round trip to the public address off, for a network that cannot reach its own public name from inside; System status then says it is not checked (ADR 0086). |
| `TLS_INTERNAL_CA_FILE` | path | `/internal-ca/root.crt` | The public root certificate of the proxy's internal authority (ADR 0112). The host's own certificate and address checks trust it when the file exists; the proxy writes it. |
| `CONTACT_CENTER_PROVISIONING_WRITE` | bool | `false` | Whether this installation may create and delete objects in an organisation's contact center at all (ADR 0132 step 2 Apply, step 4 Remove of what it made). Off: the portal only plans. B: a host decides whether its OpenPlanner writes into other systems; off is the safe side. |
| `ORGANISATION_IDPS_ENABLED` | bool | `false` | Lets logins go to organisation identity providers by e-mail domain; off routes every login to the platform provider and ends their sessions (ADR 0083). |
| `WEB_TLS_CERT_FILE` | path | — | Certificate chain (PEM) for uvicorn, for an own reverse proxy on another machine; with WEB_TLS_KEY_FILE web serves HTTPS (ADR 0091). |
| `WEB_TLS_KEY_FILE` | path | — | Private key (PEM) of WEB_TLS_CERT_FILE; readable by the web user only (ADR 0091). |
| `TLS_DOMAIN` | string | — | Certificate domain (proxy.env, ADR 0030). |
| `ACME_EMAIL` | string | — | Mailbox for CA notices (proxy.env). |
| `ACME_CA` | url | — | ACME directory (proxy.env). |
| `TLS_CERT_FILE` | path | — | Own certificate chain (PEM) for the proxy; with TLS_KEY_FILE it replaces ACME (proxy.env, ADR 0064). |
| `TLS_KEY_FILE` | path | — | Private key of the own certificate (proxy.env, ADR 0064). |
| `TLS_PROXY_BUNDLED` | bool | `false` | The bundled HTTPS proxy runs, so the portal manages the certificate source (docker-compose.yml sets it from OPENPLANNER_TLS; ADR 0072). |
| `TLS_PORTAL_CERTIFICATE_DIR` | path | `portal-certs` | The volume shared with the proxy that holds the own certificate's private key, its request and the served pair; never under data/ (ADR 0072). |
| `TLS_PORTAL_POLL_SECONDS` | int | `10` | How often the proxy looks for a changed certificate from the portal (proxy.env, ADR 0072). |
| `PROXY_STATUS_DIR` | path | `proxy-status` | The volume the bundled proxy writes its report to, read-only for web; what it applies of the portal's proxy settings, and why not (ADR 0129 step 2). |
| `PROXY_TRUSTED_NETWORKS` | string | `""` | The reverse proxies, WAFs and load balancers in front of the bundled proxy (proxy.env, ADR 0129): addresses or CIDR ranges, at most 32, never a range of length 0. The widest trust there is: the portal can only stop trusting entries of it. |
| `PROXY_PROTOCOL_NETWORKS` | string | `""` | The load balancers at layer 4 in front of the bundled proxy that send the PROXY protocol (proxy.env, ADR 0129 step 2b): addresses or CIDR ranges, at most 32, never a range of length 0. From them the visitor's address is the header's; a header from anyone else refuses the connection. Empty: no PROXY protocol is read. |
| `WEBHOOK_PROXY_NETWORKS` | string | `""` | The only sources the bundled proxy lets through to /webhooks/* (proxy.env, ADR 0124 point 11): addresses or CIDR ranges, at most 32, never a range of length 0. Every other call is refused with a 403 before the application sees it. Empty: any source; the application's own lists and the signature still apply. The host's alone: a protection is not switched off from the portal. |
| `PROXY_PORTAL_LOCKED` | string | `""` | What the host keeps to itself, so the proxy ignores the portal's value (proxy.env, ADR 0129 steps 2 and 4): `networks`, `timeouts`, `waf`, or `all`, space or comma separated. |
| `PROXY_MIN_WAF_MODE` | enum | `detect` | The WAF's mode the host requires at least (proxy.env, ADR 0129 step 4): `off`, `detect` (findings logged, nothing refused) or `block`. The portal's proxy_waf_mode can only raise it; `off` is the host's kill switch, never the portal's. |
| `PROXY_MAX_READ_HEADER_SECONDS` | int | `10` | The longest the proxy waits for a request's headers (proxy.env, ADR 0129 step 2); the portal can only shorten it. |
| `PROXY_MAX_READ_BODY_SECONDS` | int | `30` | The longest the proxy takes to read a whole request (proxy.env, ADR 0129 step 2); the portal can only shorten it. |
| `PROXY_MAX_WRITE_SECONDS` | int | `60` | The longest the proxy takes to write an answer (proxy.env, ADR 0129 step 2); the portal can only shorten it. |
| `PROXY_MAX_IDLE_SECONDS` | int | `120` | The longest the proxy keeps an idle connection open (proxy.env, ADR 0129 step 2); the portal can only shorten it. |
| `WORKER_HEARTBEAT_PATH` | path | `data/worker.heartbeat` | Heartbeat file the worker healthcheck reads. |
| `WORKER_HEARTBEAT_MAX_AGE_SECONDS` | float | `120.0` | Age after which the worker healthcheck fails. |
| `APP_VERSION` | string | `""` | Baked into release images (ADR 0029). |
| `APP_COMMIT` | string | `""` | Git commit baked into every image (ADR 0052). |
| `APP_IMAGE_DIGEST` | string | `""` | Registry digest the host pinned this image at, for the evidence report (WP-C2). |
| `MIN_UPGRADE_FROM` | string | `1.0.0` | Baked into the image (ADR 0116 point 6): a database last run by an older version upgrades through this release first (`upgrade_path_required`); images before it know no stop. |
| `INSTALLATION_NAME` | string | `""` | Name of this installation in every log line and event record (ADR 0040/0034). |
| `WEBEX_API_BASE_URL` | url | `https://webexapis.com/v1` | Webex API endpoint; changed only for test doubles. |
| `SIMULATOR_ENABLED` | bool | `false` | Platform-event simulator on admin booking pages; refused in production. |
| `TENANCY_MODE` | enum | `single` | One data controller (`single`) or several sharing the installation (`shared`, ADR 0138); production refuses `shared` while a condition of ADR 0138 is open. |
| `HOSTING_COUNTRY` | string | — | ISO 3166-1 alpha-2 code of the country the installation runs in; `shared` needs a member state of the European Union (ADR 0138). |
| `EVALUATION_SIGNUP_ENABLED` | bool | `false` | Public sign-up of evaluation organisations on a demo installation; refused in production (ADR 0137). |
| `AGENT_API_ENABLED` | bool | `false` | Machine API for contact-center bots; off means the routes do not exist (ADR 0023). |
| `OPERATIONS_CLIENT_NETWORKS` | string | `""` | Networks (CIDR, comma separated) the operations client may work from; required with its secret, and never every address (ADR 0159). |
| `RATE_LIMIT_ENABLED` | bool | `true` | Off switch for every rate limit; never in the portal. |
| `RATE_LIMIT_STORAGE_URI` | secret | — | Where the rate-limit counters live: empty or `memory://` (this process) or a shared store of the limits library, once more than one `web` process runs (ADR 0036). Tied to the host; its address may carry credentials, so it is a secret. |
| `LOG_SHIPPING_ENABLED` | bool | `true` | Kill switch of the log destinations (ADR 0085); off stops every one, never in the portal. |
| `MAINTENANCE_MODE` | bool | `false` | Maintenance mode from the host, also while the database is unavailable (ADR 0038); the portal cannot switch it off. |
| `DEV_TOKEN_KEY_PATH` | path | `data/dev-token.key` | Development management-token key file. |
| `DEV_SESSION_KEY_PATH` | path | `data/dev-session.key` | Development session key file. |
| `DEV_SETTINGS_KEY_PATH` | path | `data/dev-settings.key` | Development settings key file. |
| `CONFIGURATION_PLAINTEXT_EXPORT_ALLOWED` | bool | `false` | Allow the superuser to export the configuration with its secrets in clear text (ADR 0099 point 8a). Off by default; never in the portal, because it switches a protection off. |
| `WEBHOOK_SOURCE_NETWORKS_REQUIRED` | bool | `false` | Whether an inbound webhook address without allowed networks refuses every call. Class B because whether a list is mandatory is a protection, and a protection is not switched off from the portal (ADR 0124 point 3). |
| `OIDC_CLAIM_MODE` | enum | `entitlements` | Where rights come from: entitlements (one claim, the default), shadow (compare) or legacy (three claims, the rollback; ADR 0049); moving back to legacy weakens a protection, so env only. |
| `SMTP_PLAINTEXT_RELAY_ALLOWED` | bool | `false` | Allow mail without TLS in production, for a relay on a trusted network (ADR 0091); otherwise saving it is refused and System status reports it. Never in the portal. |
| `UPDATE_INDEX_URL` | string | — | Where a host without GitHub reads the release index of its bundle (ADR 0116 point 11): an `https://` address or a `file:///` path on the worker's volume. Empty: the releases of `UPDATE_REPOSITORY`. Tied to the host's network, so not in the portal. |
| `EMBEDDED_CALL_PRODUCTION_ALLOWED` | bool | `false` | The host's record that the conditions of ADR 0123 point 18 are met; in production EMBEDDED_CALL_ENABLED stays off without it, and saving it in the portal is refused. Never in the portal. |

## C. Platform (portal, *Advanced settings*; lockable by env)

| Variable | Kind | Default | Portal bounds | Permission | Note |
|---|---|---|---|---|---|
| `DATABASE_LOCK_TIMEOUT_MS` | int | `5000` | 1000–60000 | `settings.platform.manage` | How long a writer waits for the write lock before the request is refused as busy (milliseconds). A change reaches a writer at once on PostgreSQL and every connection opened after it on SQLite (ADR 0143). |
| `DATABASE_STATEMENT_TIMEOUT_S` | int | `30` | 5–300 | `settings.platform.manage` | PostgreSQL only: a statement running longer than this is ended by the server, so one stuck query cannot hold the write lock for everyone. A change is live (ADR 0143). |
| `DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_S` | int | `60` | 10–600 | `settings.platform.manage` | PostgreSQL only: a transaction that does nothing for this long is ended by the server, so a hung process releases the write lock (ADR 0143). |
| `LOG_LEVEL` | enum | `INFO` | TRACE, DEBUG, INFO, WARNING, ERROR, CRITICAL | `settings.platform.manage` | Log level; set in the portal it expires after at most 24 hours (TRACE: after at most TRACE_LEVEL_MAX_HOURS). |
| `TRACE_LEVEL_MAX_HOURS` | int | `4` | 1–24 | `settings.platform.manage` | Hours after which LOG_LEVEL=TRACE set in the portal falls back (ADR 0085). |
| `LOG_SHIP_BATCH_SIZE` | int | `100` | 1–1000 | `settings.platform.manage` | Lines a log destination receives in one delivery at most (ADR 0085). |
| `LOG_SHIP_FLUSH_SECONDS` | int | `2` | 1–60 | `settings.platform.manage` | Seconds a log destination waits to fill a delivery (ADR 0085). |
| `LOG_SHIP_TIMEOUT_SECONDS` | int | `5` | 1–30 | `settings.platform.manage` | Seconds a delivery to a log destination may take to connect and send (ADR 0085). |
| `LOG_SHIP_QUEUE_SIZE` | int | `10000` | 1000–100000 | `settings.platform.manage` | Lines each process keeps per log destination; the oldest go when full (ADR 0085). |
| `LOG_SHIP_BACKOFF_MAX_SECONDS` | int | `300` | 10–3600 | `settings.platform.manage` | Longest wait between two attempts to reach a failing log destination (ADR 0085). |
| `SQL_SLOW_MS` | int | `200` | 10–10000 | `settings.platform.manage` | A statement slower than this many milliseconds leaves a sql.slow trace line (ADR 0085). |
| `WORKER_POLL_SECONDS` | float | `30.0` | 5–300 | `settings.platform.manage` | Interval of the worker loop. |
| `MAINTENANCE_CACHE_SECONDS` | float | `5.0` | 0–5 | `settings.platform.manage` | How long the web process trusts its last read of the maintenance switch (ADR 0038). |
| `MAINTENANCE_RETRY_AFTER_SECONDS` | int | `300` | 30–3600 | `settings.platform.manage` | Retry-After of the 503 that participants and the machine API get during maintenance (ADR 0038). |
| `MAINTENANCE_ALERT_HOURS` | int | `4` | 1–72 | `settings.platform.manage` | Maintenance on longer than this is reported as a system event (ADR 0038). |
| `MAINTENANCE_ALERT_REPEAT_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | The overdue maintenance event repeats at this interval while it lasts (ADR 0038). |
| `TLS_CHECK_INTERVAL_HOURS` | int | `6` | 1–168 | `settings.platform.manage` | How often the worker probes the certificate of the public address (ADR 0064). |
| `TLS_EXPIRY_WARNING_DAYS` | int | `20` | 1–60 | `settings.platform.manage` | Fewer days left than this makes the certificate finding 'expiring' (ADR 0064). |
| `TLS_ALERT_REPEAT_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | A lasting certificate finding is reported again at this interval (ADR 0064). |
| `TLS_CERTIFICATE_SOURCE` | enum | `acme` | acme, own | `settings.platform.manage` | Where the bundled proxy's certificate comes from: Let's Encrypt (acme) or the pair uploaded in the portal (own); 'own' needs an upload (ADR 0072). |
| `INTEGRATION_CHECK_INTERVAL_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | The worker checks every group with a Webex host or a contact-center mapping this often and reports a broken chain as a system event (ADR 0065, 0082). |
| `CHAIN_CHECK_MAX_AGE_HOURS` | int | `48` | 1–168 | `settings.platform.manage` | How old a group's latest connection check may be before a group with video takes no bookings until it is checked again; in effect never below the check interval plus one hour, so a slow interval cannot close every group (ADR 0139). |
| `FLOW_CHECK_INTERVAL_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | How often the worker runs the synthetic booking of the test group, besides once after every update; a failure raises an alert (ADR 0139). |
| `MEETING_RETRY_ATTEMPTS` | int | `3` | 1–10 | `settings.platform.manage` | How often the worker tries to make a meeting that failed after the booking, before it reports the failure to the planners (ADR 0139). |
| `TASK_RECONCILE_INTERVAL_MINUTES` | int | `5` | 1–60 | `settings.platform.manage` | How often the worker reads the state of tasks the webhooks left queued or connected, and recomputes the health of the connections (ADR 0082). |
| `TASK_RECONCILE_AFTER_MINUTES` | int | `10` | 1–120 | `settings.platform.manage` | A task still queued or connected this long after its start and its last change is read at the contact center (ADR 0082). |
| `CONTACT_CENTER_RECONCILE_MINUTES` | int | `10` | 2–120 | `settings.platform.manage` | A task for request work whose creation at the contact center had an unknown outcome is given up this long after it was sent: the request goes to the own queue, and a task that turns up later is ended (ADR 0121 step 6b). |
| `INTEGRATION_HEALTH_WINDOW_MINUTES` | int | `15` | 5–120 | `settings.platform.manage` | The window of request events the health of a connection is computed over (ADR 0082). |
| `INTEGRATION_DEGRADED_FAILURE_PERCENT` | int | `25` | 1–100 | `settings.platform.manage` | Share of failed requests above which a connection is degraded, a warning (ADR 0082). |
| `INTEGRATION_DOWN_FAILURE_PERCENT` | int | `75` | 1–100 | `settings.platform.manage` | Share of failed requests above which a connection is down, an outage; at least the degraded share (ADR 0082). |
| `INTEGRATION_RECOVERY_MINUTES` | int | `10` | 1–120 | `settings.platform.manage` | A failing connection is healthy this long, without a failed request, before it counts as ok again (ADR 0082). |
| `ALERT_REPEAT_HOURS` | int | `4` | 1–168 | `settings.platform.manage` | A lasting alert is sent to its email addresses and Webex spaces again after this many hours; reports in between are counted, not sent (ADR 0082). |
| `ALERT_RECIPIENT_CONFIRM_DAYS` | int | `180` | 30–365 | `settings.platform.manage` | A recipient of the alerts counts as confirmed this many days after it followed the link in a test alert; it is asked again in the last tenth of them (ADR 0162). |
| `SIGNAL_OPEN_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | A security signal (many contact details opened, a refused read of another organisation's data, an attack burst) stays an open alert this many hours after it last happened (ADR 0156). |
| `ALERT_EVENTS_READ` | int | `200` | 50–2000 | `settings.platform.manage` | How many of the newest events per kind the open alerts are worked out from; raise it when many teams have warnings at the same time (ADR 0158). |
| `API_MISUSE_ALERT_MINUTES` | int | `60` | 5–1440 | `settings.platform.manage` | At most one signal, and one revocation of its tokens, per API client per this many minutes when its secret or token is used from a network that is not allowed (ADR 0158). |
| `INTEGRATION_PROBE_TIMEOUT_SECONDS` | int | `60` | 10–300 | `settings.platform.manage` | How long a group check waits for the task:new and task:ended events of its probe work item before it reports the webhook path broken (ADR 0082). |
| `CONTACT_CENTER_CHECK_SESSION_DAYS` | int | `7` | 1–30 | `settings.platform.manage` | How many days of staff sessions the group check of a conversation task looks at: it warns when none of the queue's team was logged in to the messaging channel in that time (ADR 0123 step 7d). |
| `JOB_OVERDUE_MINUTES` | int | `10` | 1–1440 | `settings.platform.manage` | A pending job this many minutes past its planned time counts as overdue in a group's integration check (ADR 0068). |
| `STAFF_INVITE_EXPIRY_DAYS` | int | `7` | 1–30 | `settings.platform.manage` | Days an invitation or password reset link of a staff member stays valid (ADR 0095). |
| `STAFF_DIRECTORY_ENABLED` | bool | `true` | — | `settings.platform.manage` | Show the actions that create and change staff in the bundled identity provider; off hides them and leaves the provider's data untouched (ADR 0095). |
| `BUNDLED_IDP_LOGIN_SUFFIX` | string | `openplanner.internal` | — | `settings.platform.manage` | Domain under which staff of the bundled identity provider get their user name: name@<organisation>.<suffix>; a change applies to new accounts only (ADR 0106). |
| `STAFF_LAST_SEEN_INTERVAL_SECONDS` | int | `300` | 60–3600 | `settings.platform.manage` | An admin's last-seen time is written at most once per this interval (ADR 0046). |
| `STAFF_RETENTION_DAYS` | int | `365` | 90–1825 | `settings.platform.manage` | Days without a login after which a person's name, roles and memberships are erased from the staff list; the subject stays for the audit log (ADR 0046). |
| `SYSTEM_EVENT_RETENTION_DAYS` | int | `90` | 30–3650 | `settings.platform.manage` | Days after which system events leave the audit log (ADR 0031). |
| `INTEGRATION_REQUEST_RETENTION_DAYS` | int | `30` | 1–365 | `settings.platform.manage` | Days after which request events (every call to Webex and WxCC for a booking) leave the audit log, apart from the other system events (ADR 0068). |
| `GROUP_ERASE_AFTER_DAYS` | int | `30` | 1–365 | `settings.platform.manage` | Days after a group was archived before the worker erases its row, once nothing refers to it any more (ADR 0084); the audit log keeps the slug meanwhile. |
| `AUDIT_RETENTION_DAYS` | int | `730` | 365–3650 | `settings.platform.manage` | Days after which admin actions leave the audit log (ADR 0040). |
| `BOOKING_ROW_RETENTION_DAYS` | int | `730` | 365–3650 | `settings.platform.manage` | Days after the personal data of a booking was deleted before its row is merged into a daily count per group and removed (ADR 0102). |
| `REPORTING_ENABLED` | bool | `true` | — | `settings.platform.manage` | Writes a usage fact for every booking state change, for the reports; off writes nothing and hides the report screens (ADR 0117). A feature switch, not a protection. |
| `REPORTING_EVENT_RETENTION_DAYS` | int | `35` | 7–90 | `settings.platform.manage` | Days a usage fact stays as the outbox of the rollup and the source for a rebuild (ADR 0117). |
| `REPORTING_RETENTION_MONTHS` | int | `25` | 13–60 | `settings.platform.manage` | Months the hourly usage rollup is kept; 25 gives two full years and the running one (ADR 0117). |
| `REPORTING_ROLLUP_INTERVAL_MINUTES` | int | `15` | 5–240 | `settings.platform.manage` | Minutes between two rollups of usage facts into the hourly table; System status warns when the rollup is four times this behind (ADR 0117). |
| `REPORTING_MIN_CELL_SIZE` | int | `5` | 3–20 | `settings.platform.manage` | The smallest count a usage report shows; a smaller cell reads < n and its sum and mean are hidden. Never below 3 (ADR 0117 point 8). |
| `REPORTING_WALLBOARD_REFRESH_SECONDS` | int | `10` | 5–120 | `settings.platform.manage` | How often the wallboard asks for fresh figures, in seconds (ADR 0117 point 20). |
| `REPORTING_WALLBOARD_LINK_MAX_DAYS` | int | `30` | 1–90 | `settings.platform.manage` | The longest life of a display link, in days (ADR 0117 point 20). |
| `REPORTING_USAGE_EVENTS_TO_LOG` | bool | `false` | — | `settings.platform.manage` | Also write every usage fact as the log line usage.fact for the log destinations: counts and codes only, no personal data (ADR 0117 point 15). |
| `REPORTING_EXPORT_MAX_ROWS` | int | `100000` | 1000–1000000 | `settings.platform.manage` | Most rows one CSV export of a usage report may hold; more is refused (ADR 0117 point 12). |
| `REPORTING_EXPORT_MAX_DAYS` | int | `400` | 31–1100 | `settings.platform.manage` | Most days one CSV export of a usage report may cover (ADR 0117 point 12). |
| `REPORTING_API_PAGE_SIZE` | int | `1000` | 100–10000 | `settings.platform.manage` | Most cells in one page of the usage API (ADR 0117 point 13). |
| `REPORTING_API_RATE_PER_MINUTE` | int | `30` | 5–300 | `settings.platform.manage` | Calls per minute per API client to the usage API, next to the machine API's call limit (ADR 0117 point 13); the off switch stays RATE_LIMIT_ENABLED. |
| `REPORTING_DIGEST_LATE_HOURS` | int | `24` | 1–72 | `settings.platform.manage` | Latest a missed digest is still sent, in hours after its time; later it is skipped (ADR 0117 point 16). |
| `REPORTING_DIGEST_MAX_SUBSCRIPTIONS` | int | `20` | 1–200 | `settings.platform.manage` | Most digest subscriptions one organisation may have (ADR 0117 point 16). |
| `SECURITY_EVENT_RETENTION_DAYS` | int | `365` | 30–3650 | `settings.platform.manage` | Days after which security events leave the audit log (ADR 0040). |
| `DIAGNOSTIC_EVENT_RETENTION_DAYS` | int | `7` | 1–90 | `settings.platform.manage` | Days after which debug events of diagnostic mode are deleted (ADR 0040). |
| `DIAGNOSTIC_MODE_HOURS` | int | `24` | 1–72 | `settings.platform.manage` | Hours after which diagnostic mode ends by itself (ADR 0040). |
| `SECURITY_EVENT_WINDOW_MINUTES` | int | `15` | 1–1440 | `settings.platform.manage` | One security event per source and reason per window; repeats are counted (ADR 0034). |
| `SECURITY_EVENT_MAX_SOURCES` | int | `1000` | 10–100000 | `settings.platform.manage` | Windows (kind of event × caller) a process keeps; beyond that, callers count as many (ADR 0053). |
| `AUDIT_EXPORT_MAX_ROWS` | int | `100000` | 1000–1000000 | `settings.platform.manage` | Most rows one CSV export of the audit log may hold; more is refused (ADR 0040). |
| `MAX_FONT_UNPACKED_BYTES` | int | `2000000` | 256000–8000000 | `settings.platform.manage` | Largest unpacked size (WOFF2 totalSfntSize) of an uploaded font, in bytes (ADR 0092). |
| `MAX_INSTRUCTION_VIDEO_BYTES` | int | `20000000` | 1000000–100000000 | `settings.platform.manage` | Largest instruction video of the test call, in bytes (ADR 0136). |
| `TEXT_IMPORT_MAX_MB` | int | `4` | 1–16 | `settings.platform.manage` | Largest .po file (MB) the portal accepts as the texts of one language (ADR 0004). |
| `LANGUAGES_MAX` | int | `10` | 1–30 | `settings.platform.manage` | How many languages may be added to the shipped Dutch and English (ADR 0004 §7). |
| `CONFIGURATION_PACKAGE_MAX_MB` | int | `64` | 1–512 | `settings.platform.manage` | Largest configuration document (MB) the portal and the API accept (ADR 0089, ADR 0099). |
| `CONFIGURATION_APPLY_MAX_CHANGES` | int | `500` | 1–10000 | `settings.platform.manage` | Most changes one configuration document may apply; a larger plan is refused (ADR 0099). |
| `CONFIGURATION_REVIEW_MINUTES` | int | `30` | 5–240 | `settings.platform.manage` | Minutes the portal keeps an uploaded configuration document after its plan (ADR 0099). |
| `AUDIT_EXPORT_MAX_DAYS` | int | `366` | 1–3660 | `settings.platform.manage` | Most days one CSV export of the audit log may cover (ADR 0040). |
| `EMBEDDING_MAX_ORIGINS` | int | `20` | 1–100 | `settings.platform.manage` | Most host websites one organisation may allow for the embedded widget (ADR 0035). |
| `LOAD_P95_WARN_MS` | int | `1000` | 100–10000 | `settings.platform.manage` | Time in milliseconds above which the 95th percentile of a write transaction is too slow: System status warns. One of the triggers of ADR 0036 (1000 there). |
| `LOAD_RETENTION_DAYS` | int | `30` | 7–365 | `settings.platform.manage` | How many days the hourly write-lock measurements are kept (ADR 0036); counts and milliseconds only, no personal data. |
| `STORAGE_LOW_FREE_PERCENT` | float | `15.0` | 1–50 | `settings.platform.manage` | Free space below which storage is low (ADR 0040). |
| `STORAGE_CRITICAL_FREE_PERCENT` | float | `5.0` | 1–50 | `settings.platform.manage` | Free space below which storage is critical; below the low limit. |
| `DATABASE_MAX_MB` | int | — | empty or ≥ 100 | `settings.platform.manage` | Database size above which storage is degraded; empty means no limit. |
| `RATE_LIMIT_BOOKINGS` | rate | `10/hour` | 1–30 per hour | `settings.platform.manage` | Bookings per IP address. |
| `RATE_LIMIT_READS` | rate | `60/minute` | 10–300 per minute | `settings.platform.manage` | Availability reads per IP address. |
| `RATE_LIMIT_UNKNOWN_LINKS` | rate | `20/hour` | 5–100 per hour | `settings.platform.manage` | Unknown management links per IP address. |
| `RATE_LIMIT_WEBHOOK_PER_MINUTE` | int | `600` | 60–6000 | `settings.platform.manage` | Inbound webhook calls per minute, per platform, organisation and source address (ADR 0124 point 5); the off switch stays RATE_LIMIT_ENABLED. |
| `WEBHOOK_SOURCE_NETWORKS_VIDEO` | string | `""` | — | `settings.platform.manage` | The networks (CIDR, comma or line separated, at most 32) the video platform's webhooks may come from. Empty means any source, shown as a finding; a defence in depth, the signature is what stops a stranger (ADR 0124 point 3). |
| `WEBHOOK_SOURCE_NETWORKS_CONTACT_CENTER` | string | `""` | — | `settings.platform.manage` | The default networks (CIDR, comma or line separated, at most 32) contact-center webhooks may come from; a connection's own list replaces it. Empty means any source, shown as a finding (ADR 0124 point 3). |
| `WEBHOOK_REFUSAL_ALERT_COUNT` | int | `20` | 5–1000 | `settings.platform.manage` | Refusals of the kinds a passer-by cannot cause alone (a stale delivery, a refusal from inside a connection's own list of networks, a refusal for the network after a delivery, an event about work the connection did not create) at one webhook address inside the event window, above which one system event for the organisation says so (ADR 0124 point 10). |
| `WEBHOOK_SECRET_OVERLAP_MINUTES` | int | `60` | 0–1440 | `settings.platform.manage` | How long the previous webhook secret keeps verifying after a rotation, for an organisation's secret and for the installation's own; 0 means at once. A secret that was rotated away because it leaked still verifies for this long, so set it to 0 first (ADR 0124 point 8). |
| `RATE_LIMIT_AGENT_TOKENS` | rate | `10/minute` | 1–30 per minute | `settings.platform.manage` | Machine API token requests per client. |
| `RATE_LIMIT_AGENT_CALLS` | rate | `120/minute` | 10–600 per minute | `settings.platform.manage` | Machine API calls per client, over all paths and refused calls included; a call without a valid token counts per address. |
| `AGENT_CHANGE_REQUESTS_PER_HOUR` | int | `20` | 1–120 | `settings.platform.manage` | Change requests per API client per hour, next to the machine API's call limit (ADR 0023 step 2); the off switch stays RATE_LIMIT_ENABLED. |
| `AGENT_CHANGE_REQUEST_RETENTION_DAYS` | int | `30` | 1–365 | `settings.platform.manage` | Days after expiry that a bot's change request is kept, matched or not; then it is deleted and its status no longer found (ADR 0023 step 2b). |
| `ADMIN_SESSION_HOURS` | int | `8` | 1–8 | `settings.platform.manage` | Lifetime of an admin session. |
| `ADMIN_REAUTH_MINUTES` | int | `60` | 5–60 | `settings.platform.manage` | Maximum login age for a change (ADR 0015) and for showing contact details (ADR 0156). |
| `ADMIN_IDLE_MINUTES` | int | `60` | 15–120 | `settings.platform.manage` | Idle time after which an admin session ends (ADR 0098). |
| `ADMIN_MAX_SESSIONS_PER_PERSON` | int | `5` | 1–20 | `settings.platform.manage` | Admin sessions one person may hold at once; the one idle longest lapses (ADR 0098). |
| `HEAVY_CHANGE_APPROVAL` | enum | `none` | none, two_people, one_administrator | `settings.platform.manage` | Who approves a heavy change (ADR 0162): two_people, another superuser; one_administrator, after a waiting time in which every recipient of the alerts can stop it; none, not chosen yet, so nothing waits. The portal cannot go back to none. |
| `HEAVY_CHANGE_WAIT_HOURS` | int | `24` | 4–168 | `settings.platform.manage` | How long a heavy change of one administrator waits, from the first message that reached a recipient of the platform's alerts (ADR 0162). |
| `HEAVY_CHANGE_OPEN_DAYS` | int | `7` | 1–30 | `settings.platform.manage` | How long a heavy change stays open for its approval, and after that to be carried out; then it lapses (ADR 0162). |
| `OIDC_ROLE_CLAIM` | string | `roles` | — | `settings.login.manage` | Claim holding the roles. |
| `OIDC_ORGANISATION_CLAIM` | string | `organisations` | — | `settings.login.manage` | Claim holding the organisations. |
| `OIDC_GROUP_CLAIM` | string | `groups` | — | `settings.login.manage` | Claim holding the groups. |
| `OIDC_ROLE_SUPERUSER` | string | `openplanner-superuser` | — | `settings.login.manage` | Role value of a superuser. |
| `OIDC_ROLE_ORG_ADMIN` | string | `openplanner-org-admin` | — | `settings.login.manage` | Role value of an organisation admin. |
| `OIDC_ROLE_GROUP_ADMIN` | string | `openplanner-group-admin` | — | `settings.login.manage` | Role value of a group admin. |
| `OIDC_ROLE_AUDITOR` | string | `openplanner-auditor` | — | `settings.login.manage` | Role value of an auditor (ADR 0039). |
| `OIDC_ROLE_AGENT` | string | `openplanner-agent` | — | `settings.login.manage` | Role value of an agent who works a group's own queue (ADR 0043). |
| `OIDC_ENTITLEMENT_CLAIM` | string | `openplanner_entitlements` | — | `settings.login.manage` | Claim holding the entitlements, one value per role and target (ADR 0049). |
| `OIDC_ENTITLEMENT_PREFIX` | string | `openplanner` | — | `settings.login.manage` | Prefix of every entitlement value; separates installations that share one IdP. |
| `OIDC_ENTITLEMENTS_MAX_VALUES` | int | `200` | 20–1000 | `settings.login.manage` | Values in the entitlement claim above which the login is refused (ADR 0049). |
| `IDP_MAPPING_REFUSED_WINDOW_DAYS` | int | `30` | 7–365 | `settings.platform.manage` | How far back the identity provider mapping page lists refused values and System status counts shadow mismatches (ADR 0049). |
| `IDP_MAX_PER_ORGANISATION` | int | `2` | 1–5 | `settings.login.manage` | Identity providers an organisation may register (ADR 0083); two allows moving from one to the next without a gap. |
| `IDP_DOMAIN_GRACE_DAYS` | int | `7` | 0–30 | `settings.login.manage` | Days a verified login domain keeps routing after its TXT record went missing; then it stops (ADR 0083 point 12). |
| `IDP_DOMAIN_RECHECK_HOURS` | int | `24` | 1–168 | `settings.login.manage` | Hours between the worker's re-checks of the TXT record of each routing login domain (ADR 0083 point 12). |
| `SMTP_HOST` | string | — | — | `settings.platform.manage` | Fallback mail server (ADR 0022); empty means no fallback mail. |
| `SMTP_PORT` | int | `25` | 1–65535 | `settings.platform.manage` | Port of the fallback mail server. |
| `SMTP_STARTTLS` | bool | `false` | — | `settings.platform.manage` | Upgrade the connection with STARTTLS. |
| `SMTP_TLS` | bool | `false` | — | `settings.platform.manage` | Implicit TLS (also on port 465). |
| `SMTP_USERNAME` | string | — | — | `settings.platform.manage` | Login; needs STARTTLS or TLS. Also accepted: `SMTP_USER`. |
| `SMTP_PASSWORD` | secret | — | — | `settings.platform.manage` | Password of the login; write-only. Also accepted: `SMTP_USER_PASSWORD`. |
| `MAIL_FROM` | string | `OpenPlanner <noreply@openplanner.invalid>` | — | `settings.platform.manage` | Fallback sender. |
| `MAIL_DOMAIN_RECHECK_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | Hours between the worker's re-checks of SPF, DKIM and DMARC of each sender domain; a verdict that gets worse is a system event (ADR 0073 step 2). |
| `WEBEX_CLIENT_ID` | string | — | — | `settings.platform.manage` | Service App (ADR 0017/0018); moves to the organisation with ADR 0032. |
| `WEBEX_CLIENT_SECRET` | secret | — | — | `settings.platform.manage` | Service App secret; write-only. |
| `WEBEX_REFRESH_TOKEN` | secret | — | — | `settings.platform.manage` | Bootstraps the token store; write-only. |
| `WEBEX_WEBHOOK_SECRET` | secret | — | — | `settings.platform.manage` | Webex webhook secret; to be generated and rotated by the server. |
| `WEBEX_WEBHOOK_SECRET_PREVIOUS` | secret | — | — | `settings.platform.manage` | The video platform's webhook secret before a rotation; set only during one, then removed. It verifies for `webhook_secret_overlap_minutes` from the moment the application first saw the current secret. Declared exactly like `webex_webhook_secret`: class C, set in the environment, not editable in the portal and no `X_FILE` (that is for the bootstrap secrets of classes A and B), so one rule holds for the four webhook secrets (ADR 0124 point 8). |
| `WXCC_WEBHOOK_SECRET_PREVIOUS` | secret | — | — | `settings.platform.manage` | The installation-wide contact-center webhook secret before a rotation; as `webex_webhook_secret_previous`, set only during one (ADR 0124 point 8). |
| `WXCC_API_BASE_URL` | url | — | https only | `settings.platform.manage` | WxCC API host of the region. |
| `WXCC_WEBHOOK_SECRET` | secret | — | — | `settings.platform.manage` | WxCC webhook secret; to be generated and rotated by the server. |
| `UPDATE_REPOSITORY` | string | — | — | `settings.platform.manage` | owner/name of the release repository (ADR 0029). |
| `UPDATE_CHECK_TOKEN` | secret | — | — | `settings.platform.manage` | Read token for a private repository; write-only. |
| `UPDATE_CHANNEL` | enum | `release` | release, rc | `settings.platform.manage` | What the installation follows (ADR 0059, 0065): releases only, or release candidates (`rc`) too; `rc` is not usable in production. |
| `UPDATE_AUTO_APPLY` | bool | `false` | — | `settings.platform.manage` | The worker requests a newer version itself as soon as the check finds one (ADR 0059, 0065); in production only with `update_window` set (ADR 0116). |
| `UPDATE_LINE` | string | `""` | — | `settings.platform.manage` | Follow the patches of one minor `X.Y` only (ADR 0116 point 9); empty follows everything the channel offers. |
| `UPDATE_WINDOW` | string | `""` | — | `settings.platform.manage` | When automatic updates happen, in `admin_timezone`: up to 7 ranges such as `mon 02:00-04:00, sat 01:00-05:00`, each at least 30 minutes (ADR 0116 point 9); empty is any time. A superuser's click is immediate. |
| `RELEASE_NOTES_URL` | url | `https://openplanner.nl/release-notes/` | https only | `settings.platform.manage` | Where the release notes for readers are (ADR 0144): the updates page and the help link every version to its heading on that page. Empty: no link, for an installation whose administrators cannot reach it. |
| `UPDATE_CHECK_MINUTES` | int | `60` | 5–1440 | `settings.platform.manage` | Minutes between two release checks by the worker (ADR 0067); "Check now" on the updates page asks for one ahead of time. |
| `UPDATE_STALLED_MINUTES` | int | `120` | 15–1440 | `settings.platform.manage` | Minutes a request the host updater claimed may stay silent (no step reported) before the application ends it as failed (`updater_stalled`), so it stops blocking later updates. |
| `DATA_MIGRATION_BATCH_ROWS` | int | `500` | 50–10000 | `settings.platform.manage` | Rows a long data migration handles in one batch under the write lock (ADR 0116 point 8); a smaller batch holds the lock for a shorter time and takes more rounds. |
| `DATA_MIGRATION_RETRY_MINUTES` | int | `15` | 1–1440 | `settings.platform.manage` | Minutes a failed data migration waits before the worker tries its next batch again (ADR 0116 point 8). |
| `PLANNER_CHANGES_ALERT_PER_HOUR` | int | `50` | 5–1000 | `settings.platform.manage` | Changes by one planner per hour above which a system event warns (ADR 0044). |
| `CONTACT_REVEALS_ALERT_PER_HOUR` | int | `20` | 5–500 | `settings.platform.manage` | Requests for participants' contact details by one person per hour above which a system event warns (ADR 0044 §2). |
| `CONTACT_REVEALS_LOGIN_LIMIT` | int | `50` | 10–1000 | `settings.platform.manage` | Requests for participants' contact details by one person that one real login allows; above it their sessions end and the login provider asks them to log in anew (ADR 0158). |
| `CONTACT_REVEALS_LOGIN_HOURS` | int | `24` | 1–168 | `settings.platform.manage` | The hours over which contact_reveals_login_limit counts (ADR 0158). |
| `QUEUE_REFRESH_SECONDS` | int | `10` | 5–60 | `settings.platform.manage` | Seconds between two refreshes of the own queue, a claimed booking and the participant's waiting page (ADR 0072). |
| `OVERVIEW_LIVE_ENABLED` | bool | `true` | — | `settings.platform.manage` | Lets the overview's widgets refresh themselves and pop up new alerts; off, the page shows what it loaded with and a Refresh link (ADR 0061 §3, §4). |
| `OVERVIEW_POLL_SECONDS` | int | `10` | 5–60 | `settings.platform.manage` | Seconds between two refreshes of a live widget on the overview (ADR 0061 §4). |
| `OVERVIEW_MAX_WIDGETS` | int | `12` | 4–24 | `settings.platform.manage` | Most widgets an admin's own overview layout may hold; adding beyond it is refused (ADR 0096). |
| `MEETING_STATUS_REFRESH_SECONDS` | int | `30` | 10–300 | `settings.platform.manage` | Seconds a meeting status on the agenda may be old before the video provider is asked (webhooks come first), and between two refreshes of the agenda's status columns (ADR 0010). |
| `BOOKING_FORM_MAX_CUSTOM_FIELDS` | int | `5` | 0–15 | `settings.platform.manage` | Custom fields a group's booking form may have at most; 0 switches them off (ADR 0055). |
| `MAX_SUBJECTS_PER_GROUP` | int | `20` | 1–100 | `settings.platform.manage` | Subjects a group may give participants to choose from at most (ADR 0081). |
| `MAX_SKILLS_PER_ORGANISATION` | int | `100` | 10–500 | `settings.platform.manage` | Skills an organisation may keep in its catalogue at most, archived ones not counted (ADR 0121). |
| `MAX_CAPACITY_POOLS_PER_ORGANISATION` | int | `50` | 5–200 | `settings.platform.manage` | Counted capacity pools an organisation may keep at most, archived ones and the pools of existing services not counted (ADR 0121). |
| `MAX_FLOWS_PER_SERVICE` | int | `20` | 3–100 | `settings.platform.manage` | Flows a service may keep at most, archived ones and the existing flows of a service not counted (ADR 0121). |
| `BOOKING_CONFIRM_MIN_MINUTES` | int | `15` | 5–120 | `settings.platform.manage` | Less time to confirm than this: confirm until the change deadline, no reminder. |
| `PARTICIPANT_LINK_SESSION_HOURS` | int | `24` | 20–168 | `settings.platform.manage` | Hours after its last use that a participant's browser may still use a booking it opened from the emailed link (ADR 0093); the email link always works again. |
| `PROXY_UNTRUSTED_NETWORKS` | string | `""` | — | `settings.platform.manage` | Entries of the host's PROXY_TRUSTED_NETWORKS that the bundled proxy no longer trusts, as the host wrote them; the portal can only narrow the host's list (ADR 0129 step 2). |
| `PROXY_READ_HEADER_TIMEOUT_SECONDS` | int | `10` | 2–10 | `settings.platform.manage` | Seconds the bundled proxy waits for a request's headers; it applies at most PROXY_MAX_READ_HEADER_SECONDS of the host (ADR 0129 step 2). |
| `PROXY_READ_BODY_TIMEOUT_SECONDS` | int | `30` | 10–30 | `settings.platform.manage` | Seconds the bundled proxy takes to read a whole request; it applies at most PROXY_MAX_READ_BODY_SECONDS of the host (ADR 0129 step 2). |
| `PROXY_WRITE_TIMEOUT_SECONDS` | int | `60` | 10–60 | `settings.platform.manage` | Seconds the bundled proxy takes to write an answer; it applies at most PROXY_MAX_WRITE_SECONDS of the host (ADR 0129 step 2). |
| `PROXY_IDLE_TIMEOUT_SECONDS` | int | `120` | 10–120 | `settings.platform.manage` | Seconds the bundled proxy keeps an idle connection open; it applies at most PROXY_MAX_IDLE_SECONDS of the host (ADR 0129 step 2). |
| `PROXY_WAF_MODE` | enum | `detect` | detect, block | `settings.platform.manage` | The bundled proxy's WAF (OWASP Coraza with the Core Rule Set, ADR 0129 step 4): detect logs its findings, block also refuses a request whose score reaches the threshold. It applies at least the host's PROXY_MIN_WAF_MODE; the portal can raise it, never switch it off. |
| `WAF_BURST_FINDINGS` | int | `30` | 5–1000 | `settings.platform.manage` | WAF findings of one caller within waf_burst_minutes that raise a security event (ADR 0129 step 4); the caller is named by its pseudonym, never its address. |
| `WAF_BURST_MINUTES` | int | `5` | 1–60 | `settings.platform.manage` | The period in minutes over which the WAF findings of one caller are counted for waf_burst_findings (ADR 0129 step 4). |
| `PROXY_LOG_LINES_SHOWN` | int | `20` | 5–100 | `settings.platform.manage` | How many of the bundled proxy's latest log lines System status shows, masked (ADR 0129 step 3); the worker passes every line to the logs whatever this says. |
| `EMBEDDED_CALL_ENABLED` | bool | `false` | — | `settings.platform.manage` | Whether groups on this installation may let participants join the call in the organisation's own page instead of the Webex app; off until the conditions of ADR 0123 point 18 are met. |
| `EMBEDDED_CALL_CONNECT_SECONDS` | int | `30` | 10–90 | `settings.platform.manage` | Seconds the call page waits for one attempt at registering or joining before it tries again (ADR 0123). |
| `EMBEDDED_CALL_CONNECT_ATTEMPTS` | int | `3` | 1–5 | `settings.platform.manage` | Attempts the call page makes before it says it cannot connect (ADR 0123). |
| `EMBEDDED_CALL_TOKEN_PER_BOOKING_PER_HOUR` | int | `10` | 5–30 | `settings.platform.manage` | Guest tokens one booking may ask for in an hour on the call page; per address the common read limit applies (ADR 0123 point 6). |
| `EMBEDDED_CALL_CHAT_POLL_SECONDS` | int | `3` | 2–10 | `settings.platform.manage` | Seconds between two looks of the call page at who is in the call and at the new messages of the chat beside it: the one poll of the page, in the lobby and the call for the name and in every state after the start for the chat (ADR 0123). |
| `EMBEDDED_CALL_CHAT_PER_MINUTE` | int | `20` | 5–60 | `settings.platform.manage` | Chat messages one participant may send in a minute on the call page (ADR 0123 step 7b). |

## D. Organisation (portal, organisation settings; lockable by env)

| Variable | Kind | Default | Portal bounds | Permission | Note |
|---|---|---|---|---|---|
| `CONTACT_CENTER_QUEUE_SERVICE_LEVEL_SECONDS` | int | `60` | 1–3600 | `settings.organisation.manage` | The service level threshold of a queue that Apply makes in the organisation's contact center (ADR 0132 step 2); an existing queue is never changed. |
| `CONTACT_CENTER_QUEUE_MAX_WAIT_SECONDS` | int | `3600` | 60–86400 | `settings.organisation.manage` | The longest time in queue of a queue that Apply makes (ADR 0132 step 2). |
| `CONTACT_CENTER_AGENT_CAPACITY_FORM` | int | `1` | 1–5 | `settings.organisation.manage` | How many work items an agent handles at once, in the multimedia profile Apply makes (ADR 0132 step 2). |
| `CONTACT_CENTER_AGENT_CAPACITY_CONVERSATION` | int | `1` | 1–5 | `settings.organisation.manage` | How many conversations an agent handles at once, in the multimedia profile Apply makes (ADR 0132 step 2). |
| `REPORTING_ORG_MIN_CELL_SIZE` | int | `3` | 3–50 | `settings.organisation.manage` | The smallest count the organisation's own usage reports show. It can only raise the platform value; the larger of the two applies (ADR 0117 point 8). |
| `REPORTING_STAFF_VIEW_ENABLED` | bool | `false` | — | `settings.organisation.manage` | Whether the load of each team member (calls handled, call minutes, claims, on-time share) is written and shown on the Team report. Off by default: no team fact is written while it is off (ADR 0117 point 9). |
| `REPORTING_WALLBOARD_WAIT_ALERT_MINUTES` | int | `5` | 1–60 | `settings.organisation.manage` | A wait of the own queue beyond this many minutes shows on the wallboard with the words long wait (ADR 0117 point 20). |
| `REPORTING_WALLBOARD_DISPLAY_LINKS_ENABLED` | bool | `false` | — | `settings.organisation.manage` | Whether an organisation admin may make display links: addresses that show the wallboard on a screen nobody signs in at. Off by default (ADR 0117 point 20). |
| `REPORTING_WALLBOARD_LINK_NETWORKS` | string | `""` | — | `settings.organisation.manage` | The networks (CIDR ranges, one per line, up to 20) a display link works from. Empty means any network; a link may narrow it (ADR 0117 point 20). |
| `REPORTING_WALLBOARD_LINK_PIN_DEFAULT` | bool | `false` | — | `settings.organisation.manage` | Whether pin to the first address is ticked when a display link is made; always changeable per link (ADR 0117 point 20). |
| `REPORTING_DIGEST_SEND_HOUR` | int | `7` | 0–23 | `settings.organisation.manage` | The local hour (in the organisation's time zone) the digest of the reports is sent (ADR 0117 point 16). |
| `REPORTING_DIGEST_INCLUDE_NUMBERS` | bool | `true` | — | `settings.organisation.manage` | Whether the digest mail holds the figures; off, it holds only the link to the report (ADR 0117 point 16). |
| `AGENT_CHANGE_REQUESTS_ENABLED` | bool | `false` | — | `settings.organisation.manage` | Whether a bot may ask to cancel or move this organisation's bookings by phone number and appointment code, and whether pages and messages show that code (ADR 0023 step 2). |
| `AGENT_CHANGE_REQUEST_MINUTES` | int | `60` | 10–1440 | `settings.organisation.manage` | Minutes the participant has to confirm a bot's change request (ADR 0023 step 2). |
| `AGENT_CHANGE_REQUEST_COOLDOWN_MINUTES` | int | `10` | 1–1440 | `settings.organisation.manage` | After a bot's change request reached a booking, minutes in which a new one for it sends the participant nothing (ADR 0023 step 2b). Cannot be switched off. |
| `TIME_FORMAT` | enum | `24h` | 24h, 12h, locale | `settings.organisation.manage` | How clock times are written. |
| `ADMIN_TIMEZONE` | string | `Europe/Amsterdam` | — | `settings.organisation.manage` | IANA time zone of the admin portal. |
| `PRODUCT_FOOTER` | bool | `true` | — | `settings.organisation.manage` | "Appointments via OpenPlanner" with the product mark at the foot of the booking pages and in the HTML part of emails (ADR 0060 §6). |
| `STAFF_DORMANT_AFTER_DAYS` | int | `90` | 14–365 | `settings.organisation.manage` | Days without a login after which a person is marked dormant in the staff list (ADR 0046). |
| `STAFF_AUTO_SUSPEND_ENABLED` | bool | `true` | — | `settings.organisation.manage` | Whether the portal suspends a person of this organisation who has not logged in for the period below, before their record is erased (ADR 0046 point 9b). On by default. |
| `STAFF_AUTO_SUSPEND_AFTER_DAYS` | int | `180` | 30–730 | `settings.organisation.manage` | Days without a login after which a person is suspended automatically; keep it below the retention of staff records (ADR 0046 point 9b). |
| `SHORTFALL_HORIZON_DAYS` | int | `14` | 1–60 | `settings.organisation.manage` | Days ahead the shortfall notice on group pages and the dashboard looks (ADR 0044). |
| `TREATMENT_BUFFER_MINUTES` | int | `0` | 0–120 | `settings.organisation.manage` | Wrap-up minutes added to every appointment of a shared capacity pool; read when an appointment is admitted and fixed into its commitment (ADR 0122). |
| `ASSIGNMENT_START_LEASE_MINUTES` | int | `5` | 1–30 | `settings.organisation.manage` | Minutes a claimed request without video may wait for its start before it goes back to the queue; fixed into the work item at the claim (ADR 0121 step 5). |
| `REQUEST_UNRESOLVED_HOURS` | int | `24` | 1–168 | `settings.organisation.manage` | Hours after an appointment's end before work that never started expires and started work is marked for recovery; fixed into the request when it is made (ADR 0121 step 5). |
| `ON_DEMAND_ADMISSION_LOOKAHEAD_MINUTES` | int | `120` | 15–480 | `settings.organisation.manage` | Minutes ahead within which a start must fit before someone without an appointment is taken into the line of a pool; read at every intake (ADR 0121 step 7). |
| `TRIAL_ENTRY_WAIT_MINUTES` | int | `3` | 1–30 | `settings.organisation.manage` | Minutes after a participant followed the link of the trial call before the booking page flags that nobody entered the meeting, usually a guest in the lobby or on an app question (ADR 0076 step 2). |
| `QUEUE_WAIT_WARNING_MINUTES` | int | `8` | 2–60 | `settings.organisation.manage` | Longest wait in an own queue, in minutes, above which a warning alert is raised; one alert per crossing, ended when the wait is back under it (ADR 0061 OV-7). |
| `QUEUE_WAIT_TARGET_MINUTES` | int | `5` | 1–60 | `settings.organisation.manage` | Target for the longest wait, shown in the queue widget; not above the warning threshold (ADR 0061 OV-7). |
| `BOOKING_WAVE_MINIMUM` | int | `20` | 5–200 | `settings.organisation.manage` | New bookings of one service in 24 hours that never raise the alert on a wave of bookings, whatever is usual; keeps a small or new service quiet (ADR 0160). |
| `BOOKING_WAVE_FACTOR` | int | `3` | 2–10 | `settings.organisation.manage` | How many times the usual number of new bookings in a day a service may get before the alert on a wave of bookings is raised; usual is the median of the 28 days before (ADR 0160). |
| `PLANNER_REBOOK_DAYS` | int | `14` | 1–30 | `settings.organisation.manage` | Days after the original start after which an unanswered request to rebook lapses. |
| `PLANNER_REBOOK_REMINDER_DAYS` | int | `3` | 1–29 | `settings.organisation.manage` | Days before the lapse at which the one reminder to rebook goes (below the lapse). |
| `RESCHEDULE_PROPOSAL_CONFIRM_HOURS` | int | `48` | 4–168 | `settings.organisation.manage` | Hours a proposed new time is held for the participant to confirm; never beyond the proposed slot's change deadline (ADR 0057). |
| `RESCHEDULE_PROPOSAL_REMINDER_HOURS` | int | `12` | 0–72 | `settings.organisation.manage` | Hours before a proposal's deadline at which its one reminder goes; 0 sends none (below the confirm hours, ADR 0057). |
| `RESCHEDULE_SEARCH_DAYS` | int | `14` | 1–60 | `settings.organisation.manage` | Days before or after the original day within which the assistant proposes and suggests a new time (ADR 0057). |
| `RESCHEDULE_TIME_TOLERANCE_MINUTES` | int | `60` | 0–240 | `settings.organisation.manage` | Largest difference in time of day between the original and a proposed or suggested time; 0 allows only the same time (ADR 0057). |
| `PERSONAL_DATA_RETENTION_HOURS` | int | `24` | 1–24 | `settings.organisation.manage` | Hours after the end of the appointment, the cancellation or the lapse that personal data is deleted (ADR 0149). It cannot be longer than 24 hours or be switched off. |
| `CLOSURE_MAX_RETENTION_DAYS` | int | `90` | 30–180 | `settings.organisation.manage` | Days after the original appointment at the latest that the details of a booking on hold by a closure are deleted, also while the closure has no end (ADR 0102). It cannot be switched off. |
| `CLOSURE_MAX_NOTICE_DAYS` | int | `14` | 3–28 | `settings.organisation.manage` | Days before that maximum that the administrators are told a closure still holds details, and on what date they are deleted (ADR 0102). |
| `PHONE_DEFAULT_REGION` | enum | `NL` | AC, AD, AE, AF, AG, AI, AL, AM, AO, AR, AS, AT, AU, AW, AX, AZ, BA, BB, BD, BE, BF, BG, BH, BI, BJ, BL, BM, BN, BO, BQ, BR, BS, BT, BW, BY, BZ, CA, CC, CD, CF, CG, CH, CI, CK, CL, CM, CN, CO, CR, CU, CV, CW, CX, CY, CZ, DE, DJ, DK, DM, DO, DZ, EC, EE, EG, EH, ER, ES, ET, FI, FJ, FK, FM, FO, FR, GA, GB, GD, GE, GF, GG, GH, GI, GL, GM, GN, GP, GQ, GR, GT, GU, GW, GY, HK, HN, HR, HT, HU, ID, IE, IL, IM, IN, IO, IQ, IR, IS, IT, JE, JM, JO, JP, KE, KG, KH, KI, KM, KN, KP, KR, KW, KY, KZ, LA, LB, LC, LI, LK, LR, LS, LT, LU, LV, LY, MA, MC, MD, ME, MF, MG, MH, MK, ML, MM, MN, MO, MP, MQ, MR, MS, MT, MU, MV, MW, MX, MY, MZ, NA, NC, NE, NF, NG, NI, NL, NO, NP, NR, NU, NZ, OM, PA, PE, PF, PG, PH, PK, PL, PM, PR, PS, PT, PW, PY, QA, RE, RO, RS, RU, RW, SA, SB, SC, SD, SE, SG, SH, SI, SJ, SK, SL, SM, SN, SO, SR, SS, ST, SV, SX, SY, SZ, TA, TC, TD, TG, TH, TJ, TK, TL, TM, TN, TO, TR, TT, TV, TW, TZ, UA, UG, US, UY, UZ, VA, VC, VE, VG, VI, VN, VU, WF, WS, XK, YE, YT, ZA, ZM, ZW | `settings.organisation.manage` | Country of phone numbers typed without a country code (ADR 0055). |
| `BOOKING_CONFIRM_WINDOW_HOURS` | int | `24` | 1–72 | `settings.organisation.manage` | Hours after booking within which the participant confirms by email link (ADR 0056). |
| `BOOKING_CONFIRM_CUTOFF_HOURS` | int | `2` | 0–24 | `settings.organisation.manage` | Hours before the start by which the participant confirms at the latest (ADR 0056). |
| `BOOKING_CONFIRM_REMINDERS` | int | `1` | 0–3 | `settings.organisation.manage` | Reminders to confirm, spread evenly over the time to confirm (ADR 0056). |
| `EMBEDDED_CALL_CHAT_MAX_CHARS` | int | `1000` | 200–4000 | `settings.organisation.manage` | Longest chat message a participant may send on the call page, in characters (ADR 0123 step 7b). |
| `TEST_CALL_ECHO_SECONDS` | int | `5` | 3–10 | `settings.organisation.manage` | How long the echo test of the test call records the participant's microphone before it plays the recording back, in seconds (ADR 0136). |
| `TRIAL_CALL_HOST_EMAIL` | string | — | — | `settings.organisation.manage` | The licensed host account that holds the trial calls, apart from the appointments, on a site where participants may enter before the host (ADR 0164). Empty: each group's own host holds them. |
| `TRIAL_CALL_SITE` | string | — | — | `settings.organisation.manage` | The meeting site of TRIAL_CALL_HOST_EMAIL, a host name such as `trial.webex.com` (ADR 0164). Empty: the account's preferred site. |
| `JOIN_CLOSES_AFTER_MINUTES` | int | `5` | 0–30 | `settings.organisation.manage` | Minutes after an appointment's end that the participant's join page, call page and guest token still open the call; after that the links say the appointment is over. A direct call keeps its own window of 30 minutes, because its end is nominal. |
| `EMBEDDED_CALL_LOBBY_LATE_MINUTES` | int | `5` | 1–30 | `settings.organisation.manage` | Minutes after the start of the appointment before the waiting room of the call page says that it takes longer than usual and shows the organisation's contact details (ADR 0123 step 5e). |
| `VIDEO_UNAVAILABLE_POLICY` | enum | `refuse` | refuse, book_and_warn | `settings.organisation.manage` | What happens to a booking for a service with video while its connection is down: refuse it, or take it and warn the planners. The check itself cannot be switched off (ADR 0139). |
| `EMBEDDED_CALL_DISPLAY_NAME` | enum | `first_name` | first_name, term | `settings.organisation.manage` | What staff see as the participant's name in the call page's meeting: the first name, or the organisation's word for a participant (ADR 0123). |
| `EMBEDDED_CALL_STAFF_NAME` | enum | `screen_name` | screen_name, name, term | `settings.organisation.manage` | How the call page names the staff member to the participant: the screen name kept with their staff record (the organisation's word for staff alone when they have none), the name of their account, or the organisation's word for staff alone (ADR 0123). |
| `EMBEDDED_CALL_WEBEX_OPTION` | enum | `hidden` | hidden, on_failure, always | `settings.organisation.manage` | Whether the call page shows the participant a way into the video platform's own app (never, only when the page cannot give the call, or always). It holds for every service that has not chosen its own; a service may (Group > Settings > Video, ADR 0123 step 6a). |
| `PRIVACY_STATEMENT_URL` | url | — | https only | `settings.organisation.manage` | The address of the organisation's privacy statement: an https address with a host name (not an IP address or localhost) of at most 2,048 characters, linked from the call page's line about the external video service (ADR 0123 point 5). Empty: the page shows the line without a link. |
