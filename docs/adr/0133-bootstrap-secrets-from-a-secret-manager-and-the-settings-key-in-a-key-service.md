# 0133. Bootstrap secrets from a secret manager, and the settings key held in a key service

Status: proposed (2026-12-19), requested by the product owner in the conversation of
2026-12-19 ("ok met 1 en 2"). Partly built: steps 0 and 1 in the pull request that adds this
ADR (ADR 0119) and step 2b, the test store; steps 2, 3, 4 and 5 are planned; see *Build status*. Steps 3 and 4
are planned for minor 0.8 (milestone `v0.8.0`), with ADR 0134 steps 2 to 4 and ADR 0140 steps 2
to 6, which share the test store and the screens with them. Amended on 2026-12-21 (product
owner): point 5, the rights of the running pod.

This ADR extends:
- ADR 0042 §9, `_FILE` for every bootstrap secret;
- ADR 0094, the cryptographic inventory and key rotation without loss;
- ADR 0008, the integration secrets sealed under `SETTINGS_ENCRYPTION_KEY`.

The integration secrets themselves (what an organisation's administrator types in the portal)
are not touched here; their external store is ADR 0134.

## Context

Customers with a central security team run a secret manager (HashiCorp Vault or its open-source
fork OpenBao, a cloud provider's service, a vendor product) and want two things of an
application:

1. **The few secrets the application needs before anything else** (`SETTINGS_ENCRYPTION_KEY`,
   `MANAGEMENT_TOKEN_KEY`, `SESSION_SECRET`, `OIDC_CLIENT_SECRET`, ADR 0042 class A) come from
   that manager, not from a file somebody created by hand on the host, and are rotated there.
2. **The key that protects the data at rest** is not a long-lived value that sits in a pod's
   Secret, a backup of the host or a shell history. It stays in a key service whose own audit
   log shows each use, and rotating it does not touch the data.

The code already supports half of the first wish: every class A and B secret may be a file
(`X_FILE`, ADR 0042 §9), and the chart takes an existing Kubernetes Secret and mounts it as
files (`existingSecret`, `secretKeys`). What is missing is a documented, tested way to fill
that Secret or those files from a secret manager, and nothing at all exists for the second wish:
`SETTINGS_ENCRYPTION_KEY` is a plain value that the process reads, stretches with HKDF-SHA256
into the AES key and keeps (`app/adapters/crypto.py`). ADR 0094 made its rotation lossless
(a key id per sealed value, `…_PREVIOUS`, `rekey`) but the key itself is still in the
environment.

Which layer solves what:

| Layer | Solves | Needs code |
|---|---|---|
| 1. A secret manager fills the files | Where the four bootstrap secrets come from, who rotates them | No (documentation, an example, a chart option) |
| 2. A key service wraps the settings key | The key at rest is never a long-lived plain value; each unwrap is audited at the service; rotating the key encryption key re-wraps one small value and re-seals nothing | Yes (a port and one adapter) |
| 3. The integration secrets in an external store | Nothing an organisation's administrator types is kept in our database | ADR 0134 |

## Decision

1. **A secret manager delivers bootstrap secrets as files; no application change.** The
   supported ways are those that end in a file the process can read, in the order the chart
   and the compose files can use them today:
   - **Kubernetes and OpenShift:** the External Secrets Operator fills the Secret that
     `existingSecret` names (`ExternalSecret` with a `SecretStore` or `ClusterSecretStore`); the
     chart mounts it as it does a hand-made Secret. This works with Vault and OpenBao, AWS
     Secrets Manager, Azure Key Vault, Google Secret Manager and the other providers the
     operator supports, without a line of ours per provider.
   - **Compose on a host:** the secret manager's agent (Vault or OpenBao Agent) or SOPS with age
     renders `secrets/secrets.env` or one file per secret; the compose file points `X_FILE`
     at them.
   - **A pod mounted directly** (Secrets Store CSI driver, Vault Agent injector) needs two
     chart options that do not exist yet (extra volumes, pod annotations, and an
     `existingSecret` that may be empty): step 2.
   No product is required, and none is preferred over another in the code. The Kubernetes way
   is described in `docs/kubernetes.md` (step 1) and the compose ways land with step 2, each
   with the points that are easy to get wrong: the value is the file's content without a trailing newline, the file mode and group
   follow ADR 0042 §9, and **a changed secret reaches the process only at its next start**, so a
   rotation ends with a rolling restart of `web` and `worker` (an operator that restarts on a
   changed Secret may do it).
2. **The settings key can be a wrapped data key that a key service opens at start.**
   `SETTINGS_KEY_PROVIDER` chooses how `SETTINGS_ENCRYPTION_KEY` is obtained:
   - `env` (default): the value of `SETTINGS_ENCRYPTION_KEY` or its `_FILE`, as today;
   - `transit`: the value of `SETTINGS_ENCRYPTION_KEY_WRAPPED` (or its `_FILE`) is a data key
     encrypted by a key encryption key (KEK) that never leaves the key service. At start `web`
     and `worker` send it to the service's *decrypt* operation and keep the result in memory
     only. The result is exactly what `SETTINGS_ENCRYPTION_KEY` is today, so it goes through the
     same HKDF into the same `SecretBox`: sealed values, key ids, `rekey` and the configuration
     package are untouched.
   - **`transit` is the HashiCorp Vault and OpenBao Transit engine** (one HTTP API, spoken with
     `httpx`; no SDK). Other key services (AWS KMS, Azure Key Vault, Google Cloud KMS, a PKCS#11
     module) are further kinds behind the same port and each needs its own decision on the
     dependency it brings (point 9); none is built now.
3. **The wrapped key is made by the key service, so nobody sees the plain one.**
   `python -m app.cli key-wrap` asks the service for a *wrapped* data key (Transit
   `datakey/wrapped`: random bytes, returned only encrypted) and prints that ciphertext for the
   operator to store as `SETTINGS_ENCRYPTION_KEY_WRAPPED`. A wrapped key is not a secret in
   itself: without the KEK it is noise, so it may sit in a values file or a Secret. It does
   belong in the backup instructions, together with the name of the KEK.
4. **Two rotations, two procedures, neither loses data.**
   - **Rotating the KEK** (a service operation, for example Transit's `rotate`): old versions
     stay able to decrypt, so nothing stops. `python -m app.cli key-rewrap` re-wraps the
     stored value under the newest KEK version (Transit `rewrap`), after which the old KEK
     version may be disabled. No sealed value is touched.
   - **Rotating the data key itself** is ADR 0094 point 3 with wrapped values: `key-wrap` makes
     a new wrapped key, the old one becomes `SETTINGS_ENCRYPTION_KEY_PREVIOUS_WRAPPED`, and
     `rekey` and the System status counters work as they do there.
5. **How the process logs in to the key service is workload identity, not a typed secret.**
   Two methods: a token file kept fresh by the service's agent (`KEY_SERVICE_TOKEN_FILE`), and
   the Kubernetes auth method (the pod's service-account token against a named role). A static
   token in an environment variable is refused. Requests go through `guarded_request`
   (`app/adapters/outbound.py`, as ADR 0134 point 13): no redirect is followed, the answer
   has a size cap, and the token goes to the configured address only.
   - **The running pod may only decrypt** with the one named key, and read that key's metadata
     (*amended 2026-12-21, product owner*: `read` on `transit/keys/<key>`, so that point 7 can show
     the service's newest KEK version, which drives the `key-rewrap` hint, without an operator token; the metadata holds no key material, and the pod
     still may not encrypt, wrap, rewrap or rotate). `key-wrap` and `key-rewrap` are
     operator work from the host's command line and use a separate identity with *datakey*
     and *rewrap*; the runbook gives both policies.
   - **The wrapped key is bound to the installation** with Transit's `context`
     (`KEY_SERVICE_CONTEXT`): a wrapped key taken from another installation that shares the KEK
     does not decrypt here.
6. **Fail closed at start, keep working after.** If the service cannot be reached or refuses,
   the process waits up to `KEY_SERVICE_START_WAIT_SECONDS`, then stops with a clear message
   (the key service, the key name and a reason code, never the wrapped value). Once the key is
   in memory the application does not call the service again until it restarts, so a service
   outage later does not stop sealing or opening; it only stops a restart. The runbook says
   so, because it decides how available the key service must be.
7. **System status says what protects the key.** *Key rotation* (ADR 0094 point 3) gains the
   provider, the key name, the KEK version the stored value was wrapped under and the time of
   the last successful unwrap. A wrapped value under an older KEK version than the service's
   newest shows as a hint to run `key-rewrap`. No value, no token, no address with
   credentials.
8. **Scope: the settings key only.** `MANAGEMENT_TOKEN_KEY` (ADR 0094 point 4) and
   `SESSION_SECRET` (rotation: ADR 0098) stay layer 1; the settings key is the one that protects
   stored data. The port is written so another key can follow without a change to it.
9. **Dependencies.** The Transit adapter uses `httpx` and adds no dependency. A key service
   that needs an SDK (a cloud provider's signing or token library) is a separate step with its
   review in `docs/dependencies.md` and a licence check, as CLAUDE.md asks; the application
   never gains a second HTTP client.
10. **The bootstrap rule stays.** These are class A settings: environment or `_FILE`, never the
    database or the portal, because they are needed before the database can be read. Turning
    the provider back to `env` is a deliberate host change with `rekey`'s rules; it is never a
    portal switch. TLS verification of the key service cannot be turned off; its CA comes from
    `KEY_SERVICE_CA_FILE`.

**Alternatives considered:**
- *Read the plain key from the secret manager's KV engine* (layer 1 only). Simple, and enough for
  many installations, but the key is then a long-lived plain value in a Secret, a file in the pod
  and the manager's KV history. Layer 2 is for those who must not have that.
- *Envelope encryption of each secret by the key service* (a Transit call per read). Rejected:
  every mail, SMS and token refresh would depend on the key service being up, and the volume
  would be ours to size. One unwrap at start gives the audit trail and the rotation without that
  dependency.
- *Keep the wrapped key in the database.* Rejected: the process needs the key before it can
  trust the database, and a restore onto a new host would have to read the database first to
  find the value that opens it. It is class A, as the key it wraps is.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `SETTINGS_KEY_PROVIDER` | A bootstrap | `env` | `env`, `transit` | — | Needed before the database can be read |
| `SETTINGS_ENCRYPTION_KEY_WRAPPED` | A bootstrap | empty | Transit ciphertext | — | Env or `_FILE`; set with `transit`; not a secret by itself |
| `SETTINGS_ENCRYPTION_KEY_PREVIOUS_WRAPPED` | A bootstrap | empty | Transit ciphertext | — | Only during a rotation of the data key |
| `KEY_SERVICE_URL` | A bootstrap | empty | `https` URL, no credentials, no query | — | The key service's address |
| `KEY_SERVICE_KEY_NAME` | A bootstrap | empty | 1–128 characters | — | The KEK's name at the service |
| `KEY_SERVICE_AUTH` | A bootstrap | `token-file` | `token-file`, `kubernetes` | — | How the process logs in (point 5) |
| `KEY_SERVICE_TOKEN_FILE` | A bootstrap | empty | a path | — | Kept fresh by the service's agent |
| `KEY_SERVICE_ROLE` | A bootstrap | empty | 1–128 characters | — | The Kubernetes auth role |
| `KEY_SERVICE_CA_FILE` | A bootstrap | empty | a path | — | CA bundle for the service's certificate |
| `KEY_SERVICE_CONTEXT` | A bootstrap | empty | 0–128 characters | — | Transit `context` that binds the wrapped key to this installation (point 5) |
| `KEY_SERVICE_TIMEOUT_SECONDS` | B deployment | 5 | 1–30 | — | One call; tied to the host's network |
| `KEY_SERVICE_START_WAIT_SECONDS` | B deployment | 60 | 0–600 | — | Start-up waits this long for the service (point 6) |

All of these are A or B because the key is needed before the database and the portal exist
(ADR 0042). None is a switch that weakens a protection: `env` is today's behaviour, and a
host operator who sets it has the host.

**Fixed on purpose:** the HKDF label and the key-id length (crypto parameters, ADR 0094), that
TLS verification of the key service is always on, and that a static token in an environment
variable is refused (point 5).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #971 | merged |
| 1 | Layer 1 described for the chart as it is (nothing in the chart changes): `docs/kubernetes.md` *Secrets from a secret manager* (External Secrets Operator into `existingSecret`, the points that go wrong, the restart), the runbook *Rotating secrets* (rotation with a secret manager), `docs/cryptography.md` (where each bootstrap secret may come from). In the same PR as this ADR | #971 | merged |
| 2 | Chart options for a pod mounted directly: extra volumes, pod annotations, `existingSecret` optional (Secrets Store CSI driver, Vault Agent injector); compose example for Vault Agent and SOPS | | planned |
| 2b | The test store of ADR 0134 step 2b (OpenBao with the Transit engine enabled and a derived key `openplanner-settings` seeded, the application's decrypt identity and the operator's wrap and rewrap identity as policies in `deploy/secret-store/policies/`) is what step 3 and step 4 are tested against | #1022 | merged |
| 3 | The key port and the Transit adapter: `SETTINGS_KEY_PROVIDER=transit`, the settings and their registry entries, start-up wait and failure, a fake key service in `tests/fakes/` | | planned |
| 4 | `key-wrap` and `key-rewrap`, the *Key rotation* panel on System status, runbook and `docs/cryptography.md`, the policy text | | planned |
| 5 | Another key service, only when an installation needs it (each with its own dependency review) | | planned |

## Consequences

- An installation that already runs a secret manager can adopt layer 1 today, on the chart as it
  is, through the External Secrets Operator.
- Layer 2 changes how a process starts, so it is the careful part: a wrong key service setting
  stops `web` and `worker`, which is what a missing key does today. The failure message names
  the setting, never a value.
- `docs/cryptography.md` gains the KEK and the wrapped key as entries (owner, rotation,
  destruction); `docs/threat-model.md` gains the abuse case *the key service is unreachable
  at start* and *a token with more rights than decrypt on one key*, each with a test in step 3.
- No migration. No change to the sealed values, to `rekey` or to the configuration package.
- Not decided here: the integration secrets in an external store (ADR 0134), and keeping
  `MANAGEMENT_TOKEN_KEY` or `SESSION_SECRET` in a key service (point 8).
