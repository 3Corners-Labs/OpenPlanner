# 0134. Integration secrets in an external secret store, with attribute mapping

Status: proposed (2026-12-19), requested by the product owner in the conversation of
2026-12-19. Partly built: steps 0 and 1 in the pull request that adds this ADR (ADR 0119) and step 2b, the
test store; steps 2 to 7 are planned; see *Build status*. Steps 2 to 4 are planned for minor 0.8
(milestone `v0.8.0`); steps 5 to 7 (the cloud adapters) are not, each waits for an installation that
needs it and for its dependency review.

This ADR extends ADR 0008 (integration secrets sealed in the database, write-only), refined by
ADR 0042 and amended by ADR 0094, and sits next to ADR 0133 (bootstrap secrets and the settings
key). It uses ADR 0047 for where the screens live, ADR 0099 for the configuration document,
ADR 0082 for the health of a connection and ADR 0124 for the secrets the application generates
itself.

## Context

An organisation's administrator enters the secrets of its integrations in the portal: the SMTP
password or the SMS service key of a channel, the OAuth client secret of the contact-center
connection and of the Webex connection, the client secret of an identity provider, the token of
a log destination. They are sealed under `SETTINGS_ENCRYPTION_KEY`, write-only, audited
(ADR 0008). That is right for a small organisation. A larger one has a security team that says:

- a secret that belongs to us lives in our secret manager, is rotated there, and is read by
  the applications that need it; it is not typed into a portal, not copied into another
  database and not part of another application's backup;
- who may read it, and each reading, is in our manager's audit log;
- a rotation in the manager must reach the application without somebody opening a screen.

What the market offers for this is mostly one shape: a store of named objects, each a small
map of attributes, versioned, read over HTTPS with a workload identity. HashiCorp Vault and its
open-source fork OpenBao (KV version 2), AWS Secrets Manager, Azure Key Vault and Google Secret
Manager differ in the API and the login, not in that shape. Vendor products (CyberArk, Delinea,
1Password, Akeyless) either speak one of those APIs or have their own; they are adapters, not
other designs.

Two things make this more than "fetch a password":

1. **Where the secret is inside the object differs per store and per customer.** One Vault
   object may hold `client_id`, `client_secret` and `webhook_secret` of one organisation's
   contact center; another team keeps one object per secret; AWS stores a JSON text; Azure and
   Google store one value per name. The mapping from *our field* to *their object and attribute*
   is data that someone has to enter, and the part that decides which organisation may read what
   has to be enforced by us, not by trust in the person who types it.
2. **Not every secret is one a person got from somewhere.** Some we generate (a webhook secret
   that is registered at the platform, a private key whose public half we publish, an access
   token we refresh). Those cannot live only in somebody's store without a write path that this
   ADR does not build.

## Decision

1. **A secret field has one source: sealed or referenced.** For each eligible field (point 8)
   the administrator chooses *Enter the secret* (today's behaviour, write-only, sealed) or *Read
   from a secret store* (a reference). Never both: saving a reference deletes the sealed value
   of that field, and going back to *Enter the secret* needs the secret typed again. A
   reference is not a secret: it is shown in full, audited with its content, and exported as it
   is (point 10).
2. **A reference is a store connection, an object and an attribute.** `SecretReference` holds
   the connection's name, the object name (the part the administrator types), the attribute
   inside the object, and optionally a version. The full address at the store is composed by
   us from the connection's mount and base path template (point 4), never typed in full.
3. **One port, one adapter per store.** `SecretStore` in `app/domain/ports.py` reads one
   *object*, hands back the attributes that were asked for as `Secret` values (the others are
   dropped at once) and reports why it could not, as a reason code: `not_found`, `forbidden`,
   `unreachable`, `malformed`. The domain picks the attribute (point 5); the adapter knows
   nothing of our fields. The kinds, in order of building:
   - `vault_kv2`: HashiCorp Vault and OpenBao, KV version 2, through `guarded_request`
     (`app/adapters/outbound.py`), the one outbound guard of the product (point 13). No
     dependency. The first and, until a customer asks for another, the only one.
   - `aws_secrets_manager`, `azure_key_vault`, `gcp_secret_manager`: each needs a signing or
     token library for its workload identity. Each is its own step with its review in
     `docs/dependencies.md` (licence in the allowed list, maintained, the de-facto library),
     and the kind appears in the enum when its adapter is built, not before.
   - Anything else is an adapter on request. A Kubernetes Secret is not a kind: that is
     ADR 0133, which needs no application code.
4. **Store connections belong to the installation and are made by the superuser.** A connection
   (a record, edited under `integrations.manage`, which is locked to the superuser, ADR 0039)
   has a name, a kind, an address, a mount, an optional CA file, a login method and a
   **base path template**. The template may contain one placeholder, `{scope}`: the
   organisation's slug, or `_platform` for a field of the installation itself (`_` cannot
   occur in a slug, so no organisation can be called that). Example: `openplanner/{scope}`.
   - An organisation's administrator can choose among the connections the superuser has made
     available to the organisation, and types only the object name under the composed base. They
     cannot enter an address, and cannot leave the base: the object name is lower-case words
     separated by `-`, `_` and `.`, with `/` for at most three levels, no `..`, no empty
     segment, no encoding, at most 128 characters. Another organisation's objects are not
     addressable, because their slug is not in this organisation's base.
   - A connection holds **no credential**. How the process logs in is workload identity: the
     Kubernetes auth method with a role name, a token file that the store's agent keeps fresh,
     or a file with an AppRole secret. Nothing that opens the store is typed in the portal or
     sealed in our database. A kind that has no such login does not get an adapter.
   - **The superuser of the portal is not the host.** A file of the login is named by its
     *file name only* (no separator, no `..`), and is looked up in one directory that the host
     sets, `SECRET_STORE_FILES_DIR` (class B), as a regular file whose resolved path stays
     inside it; the bootstrap secrets (ADR 0133) are never mounted there. Otherwise a portal
     superuser could name a bootstrap secret file as the token file and their own host as the
     address, and read a class A secret the portal is designed never to show (ADR 0042
     section 9). The same holds for a CA file. Changing a connection's address is an audited
     change, and the screen says that the login of the process (a token, or the pod's
     service-account token for the Kubernetes method) is sent to that address.
   - The address is checked by the rule for every address an administrator types
     (`parse_https_origin` in `app/domain/networks.py`: `https`, a host name or IPv4 address,
     an optional port, no credentials, query, fragment, white space or backslash) and is the
     origin alone. A private address is allowed, because the superuser chooses it and a store is
     usually inside the network; the screen says that the address is trusted.
   - Which organisations may use a connection is part of the record: *all* or a list. A new
     connection is available to none until the superuser says otherwise.
5. **Attribute mapping is one reference per field.** Each field of an integration has its own
   `SecretReference`: object, attribute, version. What the administrator sees as a *mapping
   table* for one object (`client_secret` → `oauth_secret`, `webhook_secret` → `hook`) is those
   references grouped by object and version, so an object that serves several fields is read
   once. Several objects may serve one organisation, and a field has one reference. Each
   field has a default attribute named after it, offered in the screen, so the common case is
   typing the object name only.
   - A store whose objects are one value (Azure, Google) maps the field to the attribute
     named `value`, the one name those adapters return.
   - An attribute that is missing or blank is `attribute_missing` for that field, with the
     field's name, never the object's content. A value that is not text is `malformed`, raised
     by the adapter.
   - A value loses one line break at its end, as a secret file does (ADR 0042 section 9), because
     a value stored from a file or a shell nearly always has one; nothing else is trimmed.
   - That no field is referenced twice across the references of an installation is the check of
     the service that saves them (step 2).
6. **A reference is saved only after a successful test read.** *Test* reads the objects once and
   reports, per field, `ok`, `not_found`, `forbidden`, `attribute_missing`, `unreachable` or
   `malformed` (`read_references` answers per field, and the resolver of point 7 raises on the
   first refusal where the test read reports them all); it never shows a value, and never the store's own error text
   (that text can contain paths and secrets). Saving needs the test to have passed within the
   same request. The integration's own check (ADR 0082) then runs as it does for a typed
   secret.
7. **Resolved at use, cached briefly, closed on failure.** A single resolver in `app/adapters/`
   sits between the readers of sealed records and the rest of the code, so a service that needs
   a secret asks one place and does not know where it comes from. It reads the object when the
   secret is used (a mail is sent, a token refreshed, a call dispatched) and keeps the result
   in memory only.
   - The cache holds a value for `secret_store_cache_seconds`. Its key is the connection, the
     composed path (the scope is in it) and the version, never anything less, so one
     organisation's entry cannot serve another. An entry goes when its reference, its
     connection or the connection's list of organisations changes.
   - When the store **cannot be reached** (`unreachable` only), the last good value serves for at
     most `secret_store_stale_seconds` while the integration's health says why. `forbidden` and
     `not_found` never serve a stale value: a secret that was revoked or deleted stops working
     at once. After the stale time the integration is `not ready` with the reason code and the
     jobs retry as they do for any provider that is down.
   - At every resolution the connection must still be available to the field's organisation, and
     the scope comes from the organisation that owns the field on the server, never from input.
   - Nothing is written to disk, to the database, to a log, to a job payload or to an audit
     event. A rotation at the store reaches the application within the cache time; a pinned
     version never changes by itself.
8. **Which fields are eligible.** A closed list, `SecretField`, declared once in the domain
   and tied to the record name its writer seals under by `secret_record_name` in
   `app/adapters/db/record_names.py`, which a test checks for every field:
   - eligible, because a person receives them from a third party: the secret of a channel
     (`channel.email.secret`, `channel.sms.secret`), the OAuth client secret of the contact-center
     connection and of the Webex connection (`contact_center.client_secret`,
     `webex.client_secret`), the client secret of an identity provider
     (`idp.client_secret`), the secret of a log destination (`log_destination.secret`);
   - not eligible, because we generate or obtain them: webhook secrets (ADR 0124), refresh
     and access tokens, an identity provider's `private_key_jwt` keys, management tokens and
     every bootstrap secret (ADR 0133). They stay sealed, or in the environment. Writing a
     generated secret back to the store is not decided here.
   A field is added to the list with the code that reads it, never by configuration.
9. **Authorisation and audit.** Choosing, changing or removing a reference needs
   `integrations.manage` for the organisation (the permission of the connection itself,
   ADR 0032 point 9); making or changing a store connection needs it at platform level. Every
   change writes an audit event with the field, the connection's name, the object name, the
   attribute and the version, and never a value. A reading is not an audit event (one per
   mail would drown the log, and the store's own log is the record of who read what); System
   status shows, per connection, the number of reads and failures and the last success and
   last reason code.
10. **No copy in our database, and the package carries the reference.** A reference is a row of
    non-secret columns (migration, reversible). A backup of the database holds references, not
    values. The configuration document (ADR 0099) carries a reference as plain fields, with the
    connection by name; an import that finds no connection of that name, or one that is not available to
    that organisation, refuses that field with its name. `rekey` and the counters of ADR 0094 are unaffected: a referenced field has no
    sealed value.
11. **Where the screens live (ADR 0047).** Nothing new at the top: the connections are a card on
    platform *Overview → Koppelingen*, and the choice of source is a control on each field of
    the integration's own card on organisation *Overview → Koppelingen* (ADR 0131). The manual
    topic of each screen is updated in the PR that changes it, in `nl` and `en`.
12. **Off until chosen.** `secret_stores_enabled` (class C, default off) hides the cards and
    the source control and makes the resolver refuse a reference. It is a feature switch, not a
    protection: sealed secrets work the same either way.

13. **Rules for every adapter, each with a test in step 2.** Requests go through
    `guarded_request`, which does not follow redirects (the store's token would go to the
    target), checks the address and reads the answer up to a size cap; it is extended there
    with a per-call cap (64 KiB for a store, counted while streaming) and with a way to allow a
    private address for a trusted connection without allowing plain `http`, and it gains a CA
    file and a header only if the adapter needs them. The token goes to the configured
    address and nowhere else. A failure is raised as `SecretStoreError(...) from None`, with
    the reason code only: the HTTP client's exception carries the URL and the store's
    `errors` text can carry a path or a secret.
14. **What the store's policy must be.** The base path of a connection holds OpenPlanner's
    objects only, and the process's policy on it is read-only; the runbook gives the policy.
    Within an organisation's base an administrator can point any field at any object, so
    nothing else may live there.

**Alternatives considered:**
- *The External Secrets Operator for these too.* It fills a Kubernetes Secret for a fixed list
  of names that an operator wrote in a manifest. A secret that an organisation's administrator
  chooses at run time, per organisation, cannot be a manifest, and the application would need
  rights on the cluster's Secrets. That is why it is layer 1 (ADR 0133) and this is layer 3.
- *Per-organisation store connections with credentials typed by the organisation.* Rejected for
  now: an organisation would point the platform at an address of its choosing with a credential
  we have to seal, which is the case point 4 avoids. A customer that needs its own store can be
  a connection the superuser makes available to that organisation only.
- *Typing the full path at the store.* Rejected: the isolation between organisations would then
  be a promise of the person typing instead of a property of the composed path.
- *Dynamic secrets (a database engine's leases, short-lived cloud credentials).* Out of scope:
  nothing the application connects to hands out secrets that way today.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `secret_stores_enabled` | C platform | false | true/false | `settings.platform.manage` | Point 12: shows the screens, lets the resolver follow a reference |
| `secret_store_cache_seconds` | C platform | 300 | 0–3600 | `settings.platform.manage` | Point 7; 0 reads at every use |
| `secret_store_stale_seconds` | C platform | 900 | 0–3600 | `settings.platform.manage` | Point 7; how long the last good value serves when the store cannot be reached; 0 serves none |
| `SECRET_STORE_FILES_DIR` | B deployment | `/run/secret-store` | an absolute path | — | Point 4: where the login files of the connections are looked up; tied to the host, and what keeps the portal's superuser from naming a bootstrap file |
| `secret_store_timeout_seconds` | C platform | 5 | 1–30 | `settings.platform.manage` | One read at a store |

A store connection (address, mount, base path template, login method and its file path or
role, CA file, which organisations) is data of the connection record under `integrations.manage`
at platform level, like the Webex connection of ADR 0131, not a setting.

**Fixed on purpose:** that the address is `https`, that redirects are not followed, that TLS
verification is on, the object-name grammar and its length (an input rule, as
`MAX_SECRET_LENGTH` is), the cap on an answer from a store (64 KiB, an input rule, point 13)
and the list of eligible fields (a property of the code that reads them).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #971 | merged |
| 1 | The domain, with no adapter yet: `SecretReference`, `StoreConnection`, `SecretField` and the path composition with its checks (`app/domain/secret_references.py`), the reading per field (`app/domain/secret_resolution.py`), the `SecretStore` port, `parse_https_origin` as the one address rule (`app/domain/networks.py`, now also used by the SMS address), `secret_record_name` and the two record-name builders that moved there (`app/adapters/db/record_names.py`), a fake store in `tests/fakes/`, and the tests that carry the abuse cases of points 4 and 5 (traversal, another organisation's base, a malformed address, a missing attribute). In the same PR as this ADR | #971 | merged |
| 2 | The Vault and OpenBao adapter through `guarded_request` (point 13), the tables for connections and references (migration), the resolver in front of the sealed readers, `secret_stores_enabled`, the C settings and `SECRET_STORE_FILES_DIR` with their registry entries, the test read, the check that no field is referenced twice, the abuse-case tests that need the adapter (redirect, oversize answer, store error text, a login file outside the directory, a stale value after `forbidden`, a cache entry of another organisation) | | planned |
| 2b | A store of our own for tests (product owner, 2026-12-19): OpenBao (MPL-2.0, a separate service, not a dependency) under the compose profile `secret-store` with a seed script, the same on the test cluster, so that the adapter's contract tests, the end-to-end run of the screens and ADR 0133's Transit adapter run against a real store: the config, four policies and the compose override in `deploy/secret-store/`, the seed, certificate and smoke scripts in `scripts/`, the cluster manifest in `deploy/kubernetes/transip-test/secret-store/`, `tests/deploy/test_secret_store_profile.py`; the licence and the maintenance check in `docs/dependencies.md` | #1022 | merged |
| 3 | The screens: the connection card on platform *Koppelingen*, the source control on the fields of the integration cards, the manual topics (`nl`, `en`), the entries in `docs/admin-map.md` and `docs/authorization.md` | | planned |
| 4 | System status counters per connection, the health reason on the integration (ADR 0082), the configuration document (ADR 0099) carries references, `docs/dataflow.md`, `docs/threat-model.md`, `docs/cryptography.md`, the runbook | | planned |
| 5 | AWS Secrets Manager (dependency review first) | | planned |
| 6 | Azure Key Vault (dependency review first) | | planned |
| 7 | Google Secret Manager (dependency review first) | | planned |

## Consequences

- An organisation that must keep its secrets in its own manager can do so for every secret a
  person receives from a third party, without a secret in our database or backup; the ones we
  generate stay sealed, and the screen says which is which.
- A store outage makes integrations unavailable once the stale time ends; a typed secret has no
  such dependency. That is the price of the choice and the screen says so next to it.
- The resolver is a second home for "where does a secret come from" next to the sealed readers.
  It is the only one: a service never asks the database or the store itself, and a second
  reader would be a defect (ADR 0005).
- New outbound traffic: one address per connection, `https`, from `web` and `worker`. The
  threat model gains the abuse cases of points 4 to 7 and `docs/dataflow.md` the store as a
  recipient of nothing and a source of secrets only.
- Dependencies: none for `vault_kv2`; one per further kind, each in its own PR.
- Not decided here: writing a generated secret back to a store, per-organisation connections
  with their own credentials, dynamic secrets, and the key of ADR 0133.
