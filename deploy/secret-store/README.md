# A secret store of our own for tests (ADR 0134 step 2b, ADR 0133 step 2b)

OpenBao (the open-source fork of Vault, MPL-2.0) as a **separate service** under the compose
profile `secret-store`, so that the Vault KV v2 adapter and the resolver of ADR 0134, the Transit
adapter of ADR 0133 and the end-to-end run of the screens test against a real store. It is not a
Python dependency, not part of the production shape and not a production store: one node, file
storage, no audit device, a static seal whose key sits in a volume next to it. The test cluster
runs the same store (`deploy/kubernetes/transip-test/README.md`).

| File | What |
|---|---|
| `openbao.hcl` | The server: one-node raft storage, HTTPS only, a static seal so a restart needs no person, no UI |
| `policies/app-secrets.hcl` | The running application: read under `openplanner/` in the KV mount `secret`, nothing else (ADR 0134 point 14) |
| `policies/app-key.hcl` | The running application's second identity: decrypt with the one settings key and read its version (ADR 0133 point 5) |
| `policies/operator-key.hcl` | The operator on the host's command line: wrap a data key, rewrap it, read the key's version; no decrypt (ADR 0133 points 3 to 5) |
| `policies/bootstrap-reader.hcl` | Whatever fills the bootstrap secrets (External Secrets Operator, an agent): read under `openplanner-bootstrap/` (ADR 0133 point 1) |
| `compose.app.yml` | The application's side: `web` and `worker` join the store's network and mount the two token volumes read-only |
| `../../scripts/secret-store-seed.sh` | Initialises the store and seeds it; run inside the OpenBao image |
| `../../scripts/secret_store_tls.py` | Makes the certificate and the seal key; run inside the application image |
| `../../scripts/secret-store-test.sh` | The smoke test: start, check, remove |

The policies are the policy text of the runbook (ADR 0133 point 5, ADR 0134 point 14); they are
what the seed script loads, so the text and the test cannot drift apart.

## Run it

```sh
scripts/secret-store-test.sh            # start in a project of its own, check, remove
scripts/secret-store-test.sh up         # start and seed, leave it running
scripts/secret-store-test.sh check      # read one object and one Transit key, check what is refused
scripts/secret-store-test.sh down       # remove the project and its volumes
```

Or by hand, with the application next to it:

```sh
docker compose -f docker-compose.yml -f deploy/secret-store/compose.app.yml \
  --profile secret-store up -d
```

Three steps run in order: `secret-store-tls` makes a certificate authority (its key is not kept),
the store's certificate and the seal key; `secret-store` runs OpenBao; `secret-store-seed`
initialises it and writes the policies, objects and tokens. The script needs Docker with Compose
and curl, uses the network for the image pull only, and prints `skipped` and exits 0 when Docker
is absent or does not answer.

## What is in it

| Where | What |
|---|---|
| `secret/openplanner/acme/…`, `secret/openplanner/demo/…` | Fake integration objects of two organisations, with different values, so a test can show that one organisation's base path does not reach the other's. `acme/rotating` has two versions, for a pinned reference |
| `secret/openplanner/_platform/webex` | A fake object of the installation itself (`{scope}` is `_platform`, ADR 0134 point 4) |
| `secret/openplanner-bootstrap/test` | Fake bootstrap secrets, under a **separate prefix** that the application's policy cannot read (ADR 0134 point 14) |
| `transit/keys/openplanner-settings` | The key encryption key, `derived=true`: every call needs the installation's `context` (ADR 0133 point 5) |

Every value is an obvious fake written by the seed script; nothing in the repository holds a
secret. What the store's side enforces is the policy; **which organisation may reach which object
is decided by the path the application composes** (ADR 0134 point 4), so the contract tests of
step 2 try the traversal and the other organisation's base against this store.

## Who holds which token

| Token file | Policy | Where | Mounted into the application |
|---|---|---|---|
| `secret-store-token`, `secret-store-ca.pem` | `app-secrets` | volume `secret-store-files`, `/run/secret-store` = `SECRET_STORE_FILES_DIR` | yes, read-only |
| `key-service-token` | `app-key` | volume `secret-store-key-files`, `/run/key-service` (`KEY_SERVICE_TOKEN_FILE`) | yes, read-only, a directory of its own |
| `operator-token`, `bootstrap-reader-token`, `root-token`, `init.json` | `operator-key`, `bootstrap-reader`, root | volume `secret-store-admin`, `/admin` | never |

The key's token is kept out of `SECRET_STORE_FILES_DIR` on purpose: the portal's superuser names
a login file by its name inside that directory (ADR 0134 point 4), and must not be able to name
the one that opens the settings key. The token files are world-readable inside their volumes
because the application runs as another user than the one that writes them; they are test
tokens, valid for a year, in volumes only these containers mount.

## Addresses

The store is at `https://172.31.240.34:8200` on the network `secret-store` (`172.31.240.32/28`),
a fixed address that the certificate names, never at a name (ADR 0125 step 2); on the host at
`https://127.0.0.1:8200` (the smoke test uses `SECRET_STORE_PORT`, default 18200). A host that
runs the full set of the stack needs this third free range next to the two of `docs/install.md`.

## Start over

`docker compose --profile secret-store down --volumes` (or `scripts/secret-store-test.sh down`)
removes the data, the certificate and the seal key together. Remove them together: the data only
the seal key of that moment opens.

## Limits of a test store

- The certificate and the token files are valid for a year (365 days, a one-year token period).
  After that, remove the volumes and start over.
- The seed step can be run again at any time. It keeps the objects, and issues a new token only
  where the file holds none that still works; tokens it replaced stay valid until their period
  ends, because nothing revokes them.
- On the test cluster the two token directories of the pod are `emptyDir`s: after a pod restart
  they are empty, so run the seed step again and copy the tokens into their Secrets again
  (`deploy/kubernetes/transip-test/README.md`, step 4).
- The seal key's format is raw bytes, as the OpenBao documentation creates it
  (`openssl rand -out FILE 32`); the first live run is what confirms it.
