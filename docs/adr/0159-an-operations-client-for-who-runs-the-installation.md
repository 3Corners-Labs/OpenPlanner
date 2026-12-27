# 0159. An operations client: who runs an installation manages it through the API, without participant data

Status: accepted (2026-12-27), requested by the product owner in the conversation of 2026-12-27.
Partly built: steps 0 to 3; steps 4 to 6 planned. Extends ADR 0023 (machine API); uses ADR 0042
(settings), ADR 0049 (roles), ADR 0095 (staff in the bundled identity provider), ADR 0116
(updates) and ADR 0158 (a leaked credential).

## Context

Someone who runs several installations for others wants to deliver and watch them by script: is
this one healthy, which version runs, create the organisation that was asked for and invite its
first administrator. Today each of these needs a person with the superuser role in the portal.

The machine API has three gaps for this:

- A client is registered in the portal by a superuser, so a fresh installation has none and the
  first one is always handwork.
- A client belongs to one organisation. A fresh installation has no organisation yet.
- The one scope for the whole installation, `configuration:transfer`, can change everything a
  superuser can. That is far more than "is it healthy" needs, and whoever can change the login can
  let themselves in.

The boundary that must hold: no call of this client returns participant data, and it cannot give
anybody access to an organisation that is in use.

## Decision

1. **One operations client per installation, declared by the host.** The host sets
   `OPERATIONS_CLIENT_SECRET` (or `OPERATIONS_CLIENT_SECRET_FILE`) and
   `OPERATIONS_CLIENT_NETWORKS`. At start-up the application registers the client under the fixed,
   public id `opc_installation-operations`. It belongs to no organisation. The database keeps the
   SHA-256 of the secret only, and tokens work as for every client (ADR 0023).
2. **The environment decides, at every start.** Another secret replaces the hash and revokes the
   tokens; other networks do the same; no secret removes the client. The same values change nothing.
3. **Networks are required.** Without allowed networks, or with one that allows every address
   (`0.0.0.0/0`, `::/0`, their halves together, or an IPv6 range that holds every IPv4 address),
   the application refuses to start. The client exists before any person
   looks at the installation, so it starts with the stricter rule of ADR 0158 step 3.
4. **The portal keeps the last word.** The superuser sees the client under *API clients* and can
   switch it off, on again, and revoke its tokens. A restart never switches it on again. Its secret,
   networks and rights belong to the host, so the portal refuses to change, rotate or delete it
   (`api_client_host_managed`).
5. **The emergency stop stays the superuser's.** `AGENT_API_ENABLED` must be on to reach the client.
   With it off the client is declared but unreachable, and the installation starts as usual: that
   variable is the host's emergency stop. The portal's
   switch *API on* is off in a new installation, which would make the first call handwork again.
   So registering the client turns that switch on, only when nobody has ever saved it. After that
   it is the superuser's. Clients that a superuser registered before that moment work from then on
   too.
6. **Two scopes, for this client only.** `installation:status` and `organisations:manage`, both at
   level *global*. The portal and the configuration document cannot give them to another client,
   and this client can hold no other scope. So it can read no team, no usage figure and no
   configuration.
7. **Status, step 2.** `GET /installation` returns the version, update, migrations, worker, job
   queue, update back-ups, certificate, storage and maintenance, plus a verdict `ok` or `attention`
   with codes. Counts, codes, versions and times only: no name, address, host name, team or
   organisation. It checks nothing itself and reads what the checks stored.
   - It reports the *update back-ups* that the application makes itself. A back-up that the host
     makes is invisible to the application, so the answer does not claim anything about it.
8. **Create an organisation, step 3.** `PUT /organisations/{organisation}` with a name and a default
   language. It is idempotent: `201` when it was created, `200` when it exists with the same name and
   language, `409 slug_taken` when it exists with other values. It never changes an existing
   organisation.
9. **Invite the first administrator, step 3.** `PUT /organisations/{organisation}/administrator`
   with first name, last name and email address. The person gets the role `org_admin` in that
   organisation and the ordinary invitation (ADR 0095).
   - **Only in an empty organisation:** no team, nobody in the directory with a role in it, nobody
     who ever logged in with one. Otherwise `409 organisation_in_use`. Without this rule the client
     could make itself an administrator of a working organisation and read its participants.
   - Idempotent: the same address again answers with the state, `invited` or `active`, and sends
     nothing. `"resend": true` sends the invitation again to who has not logged in yet.
   - The account and its role are made in one call to the identity provider, so an attempt never
     leaves an account without a role. An attempt that stopped before the mail is finished with
     `"resend": true`. An account that exists already without a role here is never given one, not
     even an unused one: its password may be somebody else's. The answer is `staff_address_in_use`.
   - The address and names are in the body only, never in a URL, a log, the audit log or an answer.
   - It needs the bundled identity provider. With another provider the administrator is made there,
     and the call answers `503 staff_directory_unavailable`.
10. **Everything is audited** under the client id: a registration and each change of it by the host
    (actor `host`), each token, each organisation, each invitation, and each attempt on an
    organisation or address that is in use.
11. **No commercial terms.** The API knows no plan, price, order or payment state. A caller keeps
    those itself.
12. **Versioned with the rest of `/api/agent/v1`.** Fields and codes may be added; removing or
    renaming one needs an ADR.

Considered and not chosen: a command that prints a secret once (its output has to be fetched from
the container, which needs more rights on the host than handing in a secret), and
`private_key_jwt` instead of a secret (better, because the installation then holds no secret at
all; it can be added later next to the secret for every client at once).

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `operations_client_secret` | A bootstrap | none | `ops_` and 43 to 200 characters | host | Needed before anyone can log in. Also as `OPERATIONS_CLIENT_SECRET_FILE`. |
| `operations_client_networks` | B deployment | empty | 1 to 20 networks when the secret is set; not every address | host | Tied to the host: from where the installation is managed. |

**Fixed on purpose:** the client id (a public name; one per installation), the two scopes, that
networks are required, the rule of the empty organisation, and the secret's lifetime of 365 days
from its first start, the longest that the portal offers. After that no token is issued until the
host sets another secret; `GET /installation` tells the date.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1277 | merged |
| 1 | The operations client, registered at start-up | #1277 | merged |
| 2 | `GET /installation` | #1277 | merged |
| 3 | Create an organisation and invite its first administrator | #1277 | merged |
| 4 | Limits and usage: how many organisations and teams an installation allows, and the counts | | planned |
| 5 | Suspend and end an organisation | | planned |
| 6 | Request an update or a restore | | planned |

## Consequences

- An installation can be delivered without a person in the portal, up to the invitation.
- Who holds the secret can create organisations and invite people into empty ones. It cannot read
  or change one that is in use. The networks and the answer of ADR 0158 limit a leaked secret.
- **Whoever is invited first stays administrator when the organisation fills.** So who runs the
  installation can, through this API, plant an administrator of its own in an organisation that is
  still empty, and that person reads the participants later. The API prevents this only once the
  organisation is in use. It does leave traces: the invitation is in the audit log, the person is
  in the organisation's staff list, and the real administrator's invitation answers
  `organisation_in_use`. A new organisation checks its staff list before it opens for bookings.
- "One first administrator" also holds for two calls at the same moment, by a lock inside the one
  `web` process (ADR 0114). More than one `web` (ADR 0143 step 4) needs a lock that they share;
  that step's review of process-local state takes this lock along.
- There is no limit yet on invitations and new organisations besides the call limit per client.
  That belongs to step 4.
- The rule protects against this API, not against the host itself: who runs the server can read its
  database.
- An organisation that a superuser already gave a team gets its first administrator from the
  superuser.
- `api_clients.organisation_id` becomes nullable (migration 0136, reversible: going down removes
  the client, which the next start of a newer version registers again). The previous version does
  not see a client without an organisation and leaves it alone.
- `GET /me` answers `organisation: null` for this client only.
- No new dependency. `docs/agent-api.md`, `docs/authorization.md`, `docs/settings.md`,
  `docs/threat-model.md`, `docs/dataflow.md`, `docs/kubernetes.md`, the runbook and the manual page
  *API clients* describe it.
