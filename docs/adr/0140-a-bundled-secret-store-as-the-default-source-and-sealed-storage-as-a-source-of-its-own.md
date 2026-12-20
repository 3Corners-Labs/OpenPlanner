# 0140. A bundled secret store as the default source, and sealed storage as a source of its own

Status: proposed (2026-12-20), requested by the product owner in the conversation of
2026-12-20. Partly built: steps 0 and 1 in the pull request that adds this ADR (ADR 0119);
steps 2 to 7 are planned; see *Build status*.

This ADR builds on ADR 0134 (integration secrets read from an external secret store) and
ADR 0133 (bootstrap secrets and the settings key), and follows the pattern of ADR 0090 and
ADR 0106 (the bundled identity provider). It changes ADR 0008 only in where its sealed storage
sits in the model: it stays, as one source among others. ADR 0034 (log destinations) already has
the same shape for logging and is not changed.

## Context

Authentication is delegated by design: OpenPlanner holds no password, a bundled Keycloak is the
default identity provider, and an organisation that has its own provider points the login there
(ADR 0013, 0083, 0090, 0106). The product owner wants the same for secrets: OpenBao ships with
OpenPlanner as the default secret store, the portal is the interface to it, and a customer with a
secret server of their own moves the flow there, as with the identity provider.

The pattern carries over, and it is the right one for the code: the application always reads a
secret through one port and one resolver (ADR 0134 point 3 and 7), and what is behind it is
configuration. Four things are different from the identity provider, and this ADR is written
around them instead of around the likeness:

1. **A bundled store on the host of the data gives no separation of custody.** The seal key of
   the store sits next to the store's data, as `SETTINGS_ENCRYPTION_KEY` sits next to the
   database today. Against the loss of the host, or of a backup that holds both, it protects
   about as much as the sealed storage of ADR 0008. The gain is elsewhere (point 9).
2. **The application cannot reach "holds no secrets".** It always holds the login of the store
   and the bootstrap keys (session secret, management token key; ADR 0133 layer 1).
3. **The store is in the path of every mail, message and call dispatch.** An outage stops them
   once the cache runs out; sealed storage has no such dependency.
4. **A customer's store is theirs.** ADR 0134 never writes to it. A bundled store is ours, so
   the portal may write to it, and that is the one thing that must not leak into the customer
   case.

Not decided here, and kept out on purpose: a management screen over OpenBao itself (it has its
own console, kept on the host as the one of the bundled Keycloak is, ADR 0126 point 3), a store
cluster, and any change to ADR 0133 layer 2 (the settings key in a key service).

## Decision

1. **A secret field has one source, and sealed storage is one.** The sources are `local` (the
   secret typed in the portal and sealed in the database, ADR 0008), `bundled` (the store that
   ships with the installation) and a customer's store (a connection the superuser made, ADR 0134
   point 4). The domain models `local` as a store connection of kind `local` (name `local`,
   reserved, no address, no path); the others are connections to a store. ADR 0134 point 1 stands:
   never two sources for one field, and switching deletes what is left behind in the old one
   where we own it (points 6 and 8).
2. **One resolver, which serves `local` itself.** The resolver of ADR 0134 point 7 is the only
   place that decides where a secret comes from. For a field whose source is `local` it calls the
   sealed reader that exists today; for any other it reads through the `SecretStore` port. A
   service never asks the database or a store itself. `local` is therefore not read through the
   port (a sealed value has no object path), and the path rule refuses it.
3. **The bundled store is OpenBao, preconfigured the way the bundled Keycloak is.** It is the
   compose profile of ADR 0134 step 2b and the matching chart option, from a pinned image
   (ADR 0051). The host installer (ADR 0050) gains `--secret-store bundled|local|own`.
   - `bundled` is the default in the modes `test` and `lab`. `production` stays `local` until
     step 7, which is its own decision after the store has run live and its backup has been
     restored once.
   - The installer generates the store's seal key and two tokens (point 5), writes them to
     `secrets/secret-store.env` (mode 600, next to `keycloak.env`), seeds the policies, and
     prints where the file is, never a value.
4. **The connection `bundled` is made by the installation, not by the superuser.** It exists
   when `SECRET_STORE_BUNDLED_ADDRESS` is set. The portal shows it and cannot change its address,
   mount, base path or login. Its base path is `openplanner/{scope}` (ADR 0134 point 4). It is
   available to every organisation, which the superuser can narrow, since the scope in the path
   keeps organisations apart.
5. **The login of the bundled store is kept out of the portal's reach.** Its tokens are read from
   `SECRET_STORE_BUNDLED_TOKEN_FILE` and `SECRET_STORE_BUNDLED_WRITE_TOKEN_FILE` (class A, as
   `_FILE` variables, ADR 0042 section 9), never from `SECRET_STORE_FILES_DIR`, and the address is
   class B. A portal superuser then cannot send them to another host by making a connection of
   their own (the hole ADR 0134 point 4 closes for customer stores). The tokens have two
   identities: a *read* identity that `web` and `worker` both hold, and a *write* identity that
   only `web` holds and only the save action of point 6 uses. The policy of the read identity is
   the one of ADR 0134 point 14; the write identity may create and update, under
   `openplanner/` only.
6. **Typing a secret writes to the bundled store, and to no other.** On an installation with the
   connection `bundled`, *Enter the secret* on an eligible field keeps the secret in the bundled
   store and says so in the control ("kept in the bundled secret store" or "sealed in the
   database", in the words of ADR 0135). Writing is write-only, as ADR 0008 and ADR 0135 have it:
   - one object per field under the default names (`DEFAULT_OBJECT`), written with
     check-and-set, so two saves cannot overwrite each other unseen;
   - the order is write, test read (ADR 0134 point 6), then one database transaction that saves
     the reference and deletes a sealed value the field had. A failure after the write leaves an
     object nobody refers to; it is harmless and the runbook says how to remove it;
   - the value passes through the memory of the request only: never a log, a job payload, an
     audit event or an error text; the audit event holds the field, connection, object,
     attribute and version;
   - the path is composed by `StoreConnection.path_for` exactly as for reading, with the scope
     from the owner on the server, so one organisation cannot write into another's base;
   - a **customer's store is never written**, by this save or by anything else (ADR 0134).
7. **A customer's store gets a list, not a writer.** The superuser's platform card shows, per
   organisation that may use the connection, what the store must hold: the object path and the
   attribute of each field, with the version if pinned, from `required_secrets`
   (`app/domain/secret_manifest.py`). It is composed by the same path rule as the reading, so the
   list and the resolver cannot disagree. Each line has a *Test* that reports `ok`,
   `not_found`, `forbidden`, `attribute_missing`, `unreachable` or `malformed`, never a value.
8. **Moving between sources, each step audited and none of them silent.**
   - *`local` to `bundled`*: an action per organisation. The server reads the sealed value,
     writes it as in point 6, test-reads it, and in one transaction switches the reference and
     deletes the sealed value. Switching the installation's default does not touch what is
     already sealed.
   - *`bundled` to a customer's store*: the superuser connects the store; the organisation's
     fields are listed (point 7); the customer's team fills the store; when *Test* passes for
     every field of the organisation, one *Switch* action changes all its references to the
     customer's connection, keeping object names and attributes unless they are edited first.
     No value is copied: a copy would be a write to a customer's store.
   - After a switch the objects stay in the bundled store until the superuser runs *Remove from
     the bundled store* (audited, deletes the objects of that scope with the write identity).
     The screen says that these secrets have been in our store and that the third party that
     issued them is the place to rotate them if the organisation's policy asks for it.
   - *From a customer's store to `bundled` or `local`*: the secret is typed again, as today.
9. **What the bundled default is for, and what it is not.** It gives one code path and one
   screen for every source; a real store for the end-to-end tests and the adapter's contract
   tests; the store's own audit log of who read what, which sealed storage cannot give; versions
   and check-and-set on every change; secrets that are not in the application's database or in a
   backup of it alone; and the path to the customer's store of point 8. It is **not** a stronger
   custody than sealed storage, and nothing in the product, manual or sales text says so. ADR
   0133 layer 2 (the settings key in a key service) is not served by the bundled store by
   default, because a key held next to the data separates nothing; the bundled store may serve it
   in a lab only.
10. **Backup, restore and the package.**
    - The store's data volume, its seal key and its tokens belong to the installation's backup
      and are taken in the same run as the database (runbook, step 5). A restore of one without
      the other shows up as `not_found` on the fields that point at missing objects; after any
      restore System status runs *Test* for every referenced field and lists the failures.
    - The configuration package (ADR 0089, 0099) carries, for a field whose source is
      `bundled`, **the value**, under the passphrase that seals every other secret in it: the
      bundled store is our own data and "install, import, try" must keep working (ADR 0090
      point 5). The import writes it into the bundled store as in point 6. For a customer's store
      the package carries the reference only (ADR 0134 point 10). A package with bundled values
      imported on an installation without a bundled store settles those fields as `local` (sealed),
      and says so in the import report.
11. **The outage rules are ADR 0134 point 7, unchanged.** The cache and the stale time apply to
    the bundled store as to any other. The application does not wait for the store at start:
    secrets are resolved at use. System status shows, for the bundled store, whether it is
    reachable and unsealed, and the counters and last reason of ADR 0134 point 9. A `local` field
    does not depend on the store.
12. **Production.** The production target is on-premises (OpenShift, with a VM and Compose as
    the second shape), where an organisation's own store is the usual choice and the bundled
    store is a single replica with a volume and no high availability. An organisation that needs
    more connects its own store (point 8). The default of `production` does not change before
    step 7.
13. **A dependency in the product sense only.** OpenBao is MPL-2.0 and runs as a separate
    service; nothing of it enters Python, the licence list of `scripts/check-licenses.sh` is
    untouched, and we do not modify its source. It is in `docs/dependencies.md` (step 2b) with its
    maintenance check, pinned by tag and digest and tracked by Renovate.

**Alternatives considered:**
- *Bundle OpenBao and drop sealed storage.* Rejected: a small installation would need one more
  service and its own seal key to keep working, the circle "the store's key is a secret we keep
  somewhere" would be moved, not closed, and ADR 0008 works.
- *A screen in the portal that manages OpenBao fully* (mounts, policies, tokens, other
  applications' objects). Rejected: it duplicates its console, and a customer with their own store
  never wants it. The portal enters and lists what OpenPlanner itself needs.
- *Keep the bundled store a test service only (ADR 0134 step 2b as it is).* A valid choice and the
  state until step 2 of this ADR. What this ADR adds is the default, the write path, the move and
  the package; none of it should ship before the adapter and a live run of the bundled profile.
- *Copy values from the bundled store into a customer's store at cut-over.* Rejected: it is a
  write to a store that is theirs, with a credential we would have to hold.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `SECRET_STORE_BUNDLED_ADDRESS` | B deployment | empty | an `https` origin, or empty | — | Point 4: set by the installer; empty means there is no bundled store and no connection `bundled`. Tied to the host, and not editable in the portal, so the tokens below cannot be sent elsewhere |
| `SECRET_STORE_BUNDLED_TOKEN_FILE` | A bootstrap | none | an absolute path | — | Point 5: the read identity, a `_FILE` secret (ADR 0042 section 9); a credential the portal must neither show nor redirect |
| `SECRET_STORE_BUNDLED_WRITE_TOKEN_FILE` | A bootstrap | none | an absolute path | — | Point 5: the write identity, held by `web` only |
| `SECRET_STORE_BUNDLED_CA_FILE` | B deployment | empty | an absolute path, or empty | — | The CA of the bundled store's certificate, which the installer generates |

The installer option `--secret-store` is an installer choice (ADR 0050), not a setting. The
cache, stale and timeout settings and `secret_stores_enabled` are those of ADR 0134 and apply to
the bundled store as they are; this ADR adds none of class C or D, because the bundled store is a
connection and its behaviour is the one the superuser already tunes for every store. Each setting
above gets its entry in `app/domain/settings_registry.py` in step 2.

**Fixed on purpose:** the reserved names `local` and `bundled`, one object per field under the
default names, check-and-set on every write, writing only to the bundled store, and that the
bundled address and its tokens are never a portal setting (a protection, not a setting).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #PR | merged |
| 1 | The domain, in the same PR as this ADR (ADR 0119): the source `local` as a connection of its own (`SecretStoreKind.LOCAL`, `StoreConnection.local`, the reserved name, no path), `StoreConnection.path_of` as the one place a reference becomes a path, the default object of each field (`DEFAULT_OBJECT`), and the list of what a store must hold (`app/domain/secret_manifest.py`: `suggested_references`, `required_secrets`), with tests | #PR | merged |
| 2 | The bundled profile on by default in `test` and `lab`: `--secret-store` in the installer, `secrets/secret-store.env`, the seal key, the two identities and their policies, the connection `bundled` made from `SECRET_STORE_BUNDLED_*` with their registry entries, the chart option, `docs/install.md`; needs ADR 0134 step 2 (adapter, tables, resolver) and step 2b (the profile of PR #1022) | | planned |
| 3 | The resolver serves `local` as a source; the control on each field says where the secret is kept; *Move to the bundled store*; the list for a customer's store on the platform *Koppelingen* card with *Test*; manual topics (`nl`, `en`), `docs/admin-map.md`, `docs/authorization.md`; needs ADR 0134 step 3 | | planned |
| 4 | The write path to the bundled store (the write identity, check-and-set, order of write, test read and transaction), its audit event and abuse-case tests | | planned |
| 5 | Backup and package: the store's volume, seal key and tokens in the backup runbook, a restore test, the bundled values in the configuration package and their import, System status for the bundled store, `docs/dataflow.md`, `docs/threat-model.md` | | planned |
| 6 | The cut-over to a customer's store: *Switch* per organisation, *Test all*, *Remove from the bundled store*, the runbook | | planned |
| 7 | The default of `production` becomes `bundled`: a PR of its own after a live run of the profile, a restored backup and the product owner's approval | | planned |

## Consequences

- One reading path for every source, with the model, the screen and the resolver treating
  `local`, the bundled store and a customer's store alike; small installations without the extra
  service keep working.
- The custody of a bundled installation is the one it has today, said plainly. The real
  separation comes from the customer's own store, which the move of point 8 makes a routine
  action instead of a project.
- Two systems must now be restored together. The backup runbook, a restore test and the *Test*
  after a restore carry that, and the package keeps working across installations.
- A write path exists for the first time: a token that can create and update objects, held by
  `web` only, behind a path rule that is the same as the reading's. The threat model gains the
  abuse cases of points 5, 6 and 8 (a redirected token, a write into another organisation's base,
  a lost check-and-set, a half-finished move), each with a test in step 4.
- Not decided here: HA for the bundled store, an auto-unseal against a key service of the
  customer's, writing a generated secret (ADR 0134), and a bundled store for logs.
