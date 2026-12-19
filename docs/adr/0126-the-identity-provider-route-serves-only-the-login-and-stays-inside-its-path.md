# 0126. The identity provider's route serves only the login and stays inside its path

Status: accepted (2026-11-14), found by the security review of PR #834 (ADR 0125); built,
checked against the code and the test host on 2026-12-19 (closed; see `docs/adr-status.md`).
Amends ADR 0112 point 4 (the `/idp` route passed every path, every cookie and every answer) and
restores what ADR 0090 point 3 and ADR 0106 point 4 promised: the provider's admin console on the
host only. Steps 0 and 1 merged (#845, with #880 correcting the installer's message about the
console's address); step 2 done on docker01 on 2026-12-19. The product owner accepted the
restrictions that remain with one origin (*Consequences*, point 5) on 2026-12-20.

## Context

ADR 0112 point 4 serves the bundled Keycloak under `/idp` on the portal's own host name and
certificate: `handle /idp/*` with `reverse_proxy` to the provider (`IDP_UPSTREAM`), for every
path, with every header in both directions. Measured on Keycloak 26.8.1 behind the bundled proxy (2026-11-14):

1. **The admin console is public.** `https://<host>/idp/admin/master/console/` and realm
   `master` answer 200 through the proxy, and the admin REST API answers 401 (reachable).
   Realm `master` holds `admin`, who rules every realm, with a password and no second factor.
   The runbook (*Bundled identity provider*), the threat model (the bundled provider's row),
   ADR 0090 point 3 and ADR 0106 point 4 all say the console is on the host's loopback only;
   the runbook's own `/idp` section documents the public console. Keycloak's guide
   *Configuring a reverse proxy* lists `/admin/` and `/realms/master/` as "only internally"
   and `/realms/` and `/resources/` as the paths to expose.
2. **The portal's cookies reach the provider.** On https every cookie of the portal has the
   `__Host-` prefix and therefore `Path=/` (`app/web/cookies.py`): the admin session
   `__Host-op_admin` (ADR 0098), `__Host-op_link`, `__Host-op_req`, `__Host-op_display`, and
   `lang` (`app/web/locale.py`). The browser sends all of them to `/idp/*`, and the proxy
   handed them to Keycloak, which has no use for them. A session cookie is a credential.
3. **The provider's answers act on the portal's origin.** A path is no boundary in a browser:
   a page under `/idp` is the same origin as `/admin`. The portal's guard against forged
   requests is Fetch Metadata without a token (`app/web/protection.py`), and a request from a
   page under `/idp` is `same-origin`. Measured in Chromium, Firefox and WebKit: a script on
   Keycloak's login page reads a portal page with the admin's cookies (`fetch`) and posts a
   form to `/admin/…`. An answer can also set what a browser applies to the whole origin or
   host: a cookie with `Path=/` (a new `__Host-op_admin` replaces the portal's session), HSTS
   `max-age=0`, `Service-Worker-Allowed: /`, `Clear-Site-Data`, `NEL` and `Report-To` (reports
   about the portal's own requests, whose paths carry management tokens, to an address of the
   answer's choosing), `Alt-Svc`, `Accept-CH`.
4. **What Keycloak offers for the console.** `KC_HOSTNAME_ADMIN` does not do it: Keycloak's
   hostname guide says it does not prevent access to the admin REST API through the frontend
   address, and measured on 26.8.1 the login form of realm `master` still posts to the
   frontend address (`https://<host>/idp/realms/master/login-actions/…`), so a console on the
   admin address cannot log in once the frontend refuses realm `master`. A realm's own
   frontend URL (the realm attribute `frontendUrl`) does: with it on realm `master` the
   console served on the loopback names only the loopback for its code, its login and its API,
   and realm `openplanner` keeps its public address and issuer.
5. **What must keep working.** The login back channel and the staff directory (ADR 0095) call
   the provider on the internal network (`http://<its address>:8080/idp/...`, a fixed address
   since ADR 0125 step 2), never through the proxy; `kcadm.sh` runs inside the container. The account console stays public: ADR 0100 point 7 sends staff
   there to change their password and second factor.

## Decision

1. **Only the login is public under `/idp`.** The proxy passes `/idp/realms/openplanner/*`
   (the login, its OIDC endpoints and the account console) and `/idp/resources/*` (their
   assets) to the provider and answers 404 itself for every other path under `/idp`: the
   admin console and its REST API (`/idp/admin`), realm `master`, the welcome page, metrics
   and health. Caddy matches the decoded, cleaned path but forwards the raw one, so a path that
   is a public one only once decoded or resolved (an encoded slash, dot or backslash, a dot
   segment, a `;`) is refused as well. `deploy/proxy/idp.caddy` holds the route; `entrypoint.sh`
   imports it when `IDP_UPSTREAM` is set. `/.well-known/` (RFC 8414) is not passed: no client of the
   installation reads it; the portal reads the realm's OIDC document on the internal network.
2. **The admin console is on the host's loopback.** Realm `master`'s frontend URL is the
   loopback address the compose service publishes, `http://127.0.0.1:8080/idp`. The installer
   sets it after the start, with the realm's mail server (ADR 0112 point 6), when the provider
   is behind the proxy; it sets nothing while any port of the container is published beyond the
   loopback (realm `master` would be on the network there over plain http), and says so. On a host set up by hand one command in the runbook sets it. Both go through
   `deploy/keycloak/kcadm-as-admin.sh`, mounted read-only into the container: the one place that
   logs `kcadm.sh` in as `admin`, with the container's own password, so no secret is an
   argument on the host. The console is opened on the host, or from elsewhere through an SSH
   tunnel to that port; `kcadm.sh` inside the container works with or without it.
   `KC_HOSTNAME_ADMIN` is not used (context point 4).
3. **None of the portal's cookies reaches the provider.** On the route the proxy removes
   from the `Cookie` header every `__Host-` cookie (every cookie of the portal on https; never
   one of the provider's, whose path is under `/idp/`) and `lang`.
4. **An answer from the provider acts on `/idp` only.** On the route the proxy:
   - confines every cookie the provider sets to `/idp/` and this host: a `Path` outside
     `/idp/` becomes `/idp/` (the browser then refuses a `__Host-` name, so no answer can
     replace the portal's session) and `Domain` is dropped;
   - drops `Service-Worker-Allowed`, `Clear-Site-Data`, `Alt-Svc`, `NEL`, `Report-To`,
     `Reporting-Endpoints`, `Accept-CH` and `Critical-CH`, and sets HSTS and `Permissions-Policy`
     to the portal's own values (`app/api/security_headers.py`, `app/web/security_policy.py`): a
     grant for camera or microphone belongs to the origin, and the call page asks for both (ADR
     0123), so a page under `/idp` may not use one in a browser that honours the header
     (Chromium-based; Firefox and Safari ignore it, see *Consequences*);
   - sets `Cross-Origin-Opener-Policy: same-origin-allow-popups`, never the portal's
     `same-origin`, so a portal window opened from a provider page lands in a browsing context
     group of its own and the page cannot reach into it;
   - keeps Keycloak's own framing rule (`X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`),
     an exception to `DENY` on every response: Keycloak's account console frames Keycloak's own
     pages, every page of the portal refuses to be framed, and no page of the portal frames one
     of Keycloak's;
   - adds a policy next to the provider's own `Content-Security-Policy` (a browser enforces
     both): `connect-src` and `form-action` only under `/idp/`, and `worker-src 'none'`. A
     browser ignores the path after a redirect, so the login's return to `/admin/callback`
     stays allowed;
   - refuses with 403, before the provider sees it, a request that fetches a service worker
     script (`Service-Worker` request header);
   - gives every answer its own handlers make (its refusals under `/idp`, a body over its limit,
     a 502 while a container restarts) the portal's own deny-by-default headers (`handle_errors`
     in `deploy/proxy/Caddyfile`): such an empty page is a page of the portal's origin without
     the added policy, which a script could otherwise frame or open and act from.
5. **One origin stays (ADR 0112).** A host name of its own for the provider would give it its
   own origin, and the portal's Fetch Metadata check would then refuse its requests without
   any of point 4. Not chosen now: it needs a second name and certificate on every
   installation, and a lab without public DNS has one name. Points 1 to 4 close what was
   found; what remains is in *Consequences*. Revisit when a production installation runs the
   bundled provider, which ADR 0125 step 2 no longer warns against.
6. **Proven against the proxy and against Keycloak.** `scripts/check-proxy.sh` pass 3 puts a
   probe behind the route that sends every header of point 4 and reports what reached it;
   pass 5 runs the Keycloak image pinned in `docker-compose.yml` behind the proxy: the login
   page, every asset it names and the account console load, the console and realm `master`
   answer 404 through the proxy and 200 on the loopback, the console on the loopback names
   only the loopback, and the staff directory's calls on the internal network work. A
   Keycloak update (Renovate) runs the same pass.

## Settings

None, after checking. Every value below is a fixed security rule or follows from the layout:

**Fixed on purpose:**

- The public paths (`/idp/realms/openplanner/*`, `/idp/resources/*`): the realm name is fixed
  by the template (ADR 0090), and a setting would let a host publish the console again.
- The refused detours (an encoded slash, dot or backslash, a dot segment, a `;` in the path) and
  the headers of the proxy's own answers (the portal's `SECURITY_HEADERS`, tied by a test).
- The removed cookies (`__Host-*`, `lang`), the dropped headers, the HSTS and
  `Permissions-Policy` values, the `Cross-Origin-Opener-Policy` value and the added policy:
  security rules; tests tie the HSTS and `Permissions-Policy` values and the cookie names to the
  application's own.
- The console's loopback address: the port the compose service `idp` publishes on the loopback
  (`127.0.0.1`, else `[::1]`), read by the installer from `docker port`; any binding beyond the
  loopback refuses it.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR | #845 | merged |
| 1 | `deploy/proxy/idp.caddy` (public paths, cookies, answers, service worker) imported by the entrypoint; `deploy/keycloak/kcadm-as-admin.sh` mounted into the container; the installer sets realm `master`'s frontend URL to the loopback (`idp_console`); `scripts/check-proxy.sh` pass 3 (probe) and pass 5 (Keycloak, at the address of pass 4's stand-in, ADR 0125); runbook, threat model and data flow corrected; ADR 0112's Status line | #845 | merged |
| 2 | docker01 takes the release with step 1: realm `master`'s frontend URL set with the runbook's command, `idp` published on the loopback only (no port 8780); checked from outside (`/idp/admin/` 404, the login works) and on the loopback (the console's login page names only the loopback) | – (an operational step on the test host, 2026-12-19, release v0.7.0-rc.6) | merged |

## Consequences

- The console is not reachable through the proxy any more. Operators open it on the host or
  through an SSH tunnel (runbook). On a host that predates step 1, the console on the loopback
  cannot log in until the command of point 2 has run; `kcadm.sh` works throughout.
- Keycloak's pages run under the added policy. A later Keycloak that fetches outside `/idp/`
  or starts a worker would be blocked there; pass 5 shows a broken login page at the Renovate
  pull request, and the experiment of 2026-11-14 (login with a second factor and the account
  console in three engines, no violation) is the record for 26.8.1.
- What remains with one origin:
  - a script on a provider page can still make the browser load a portal address by navigation
    or as an image, so a `GET` that has an effect (an audited download) runs in the admin's
    name, without the script reading the result;
  - it can write a cookie for the whole origin with `document.cookie`, which point 4 cannot
    reach: a `__Host-op_admin` too, while the browser holds none (after a logout, or once a full
    cookie jar dropped it). The portal reads only values it signed, so a planted one is at most a
    session of the attacker's own (a login CSRF);
  - it can read and write the origin's storage (`localStorage`, `sessionStorage`, IndexedDB,
    Cache Storage); the portal keeps only a `sessionStorage` flag there today;
  - the portal's `script-src 'self'` admits every script under `/idp/resources/`, a gadget for an
    injection in a portal page;
  - the provider's own scripts are not restricted (its themes use inline scripts), and it can
    show any page under `/idp`;
  - in Firefox and Safari, which ignore `Permissions-Policy`, and in a window such a script
    opens, it can still use the camera or microphone grant the origin holds from the call page
    (ADR 0123), or ask for one under the portal's name;
  - two kinds of same-origin page still lack the deny-by-default headers, so such a script could
    frame one and act from it: what Go's HTTP server answers before Caddy's handlers run (a 431
    for a header block over 1 MB, a 400 for a request it cannot parse), and the portal's own 500
    for an exception nothing handles (`SecurityHeadersMiddleware` sits inside Starlette's error
    middleware; a follow-up outside this decision).

  A host name of its own (point 5) removes all of them. The product owner accepts them with this
  decision, or decides on that host name instead.
- What ADR 0125 counts as caught by whatever answers the name `idp` while its container is down,
  on a host the installer has not yet moved to the fixed addresses of its step 2, shrinks:
  through the proxy it no longer gets the portal's cookies, and the directory's secret no longer
  reaches the admin REST API over the public route. The threat model says so; the runbook's
  recovery, for an outage before that move, keeps the whole list; ADR 0125 itself stays as
  recorded.
- Caddy logs an error that `handle_errors` handled at debug level, below what the proxy logs.
  A 502 therefore no longer writes the request's URI to the proxy's log: while web restarts, a
  management link's token (`/b/<token>`; measured on 2026-11-15 without the block, at error
  level), and while the identity provider restarts, a Keycloak action token from an invitation
  or a reset mail (`/idp/realms/openplanner/login-actions/action-token?key=…`). The proxy's log
  then says nothing about such a 502; the logs of web, the updater or the provider say why the
  container was down. One line at the default level still carries the URI and the request's
  headers, `Referer` among them, from before this decision: `reverse_proxy` warns when an
  answer breaks off after its headers (the browser leaves, the upstream dies mid-body). Long
  enough to break off are Keycloak's action-token pages; the maintenance page on a management
  link's sub-paths (`/b/<token>/proposal`, `/b/<token>/test`; `/b/<token>` itself stays open and
  answers an empty redirect) and on the one-time display link (`/display/start/<token>`); the
  page after a 429 on either; and an asset fetched from such a portal page, whose `Referer`
  holds the page's address (Keycloak's own pages send none). Read in Caddy's source by the
  review, not reproduced; a log filter that drops the URI and `Referer` would close it, a
  follow-up outside this decision.
- Keycloak gets the visitor's address alone and no `X-Forwarded-Port` (ADR 0129's rule, shared
  with web's route). A port the visitor writes into `Host` still reaches it inside
  `X-Forwarded-Host`, since Caddy's host matcher ignores the port: it moves only the
  back-channel endpoints in that visitor's own discovery answer, which nothing of the portal
  uses. Accepted; pinning `X-Forwarded-Host` would drop a public port other than 443.
- A reverse proxy of the operator's own in front of the bundled provider must do the same; the
  runbook lists what.
- Updated with this decision: `docs/runbook.md`, `docs/threat-model.md`, `docs/dataflow.md`,
  `docs/kubernetes.md` (the ingress's logs), CLAUDE.md's security baseline and the
  security-review skill's list of safeguards (the framing exception of point 4), ADR 0112's
  Status line and its row in `docs/adr-status.md`, which still called step 6 open.
