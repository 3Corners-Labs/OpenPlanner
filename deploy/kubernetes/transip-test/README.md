# A test cluster on TransIP with public webhooks (kick-start)

The files for the first OpenPlanner test cluster on TransIP's managed Kubernetes (ADR 0114 step
3a, ADR 0124 step 5a): an ingress controller with the PROXY protocol, certificates from
cert-manager, the portal on an internal host and only `/webhooks/*` public on a host of its own.

The order, the checks and what is still open are in `docs/kubernetes.md`, *A test cluster on
TransIP with public webhooks*. Nothing here holds a secret or an address of a real installation:
replace every `example.nl` name and every documentation address (`192.0.2.0/24`) first.

| File | What |
|---|---|
| `values/traefik.yaml` | Helm values for the Traefik chart: the TransIP load balancer with the PROXY protocol, no access log, port 80 only for the redirect and the ACME challenge |
| `manifests/cluster-issuers.yaml` | cert-manager issuers for Let's Encrypt (staging first) |
| `manifests/certificates.yaml` | The certificates of the portal host and the webhook host |
| `manifests/plain-http.yaml` | `/webhooks/*` and `/api/*` over plain http refused with 403, never redirected |
| `manifests/middlewares.yaml` | Traefik middlewares: the body-size limit for webhooks, the contact center's published source addresses, the portal's own networks |
| `values/openplanner.yaml` | Helm values for `deploy/helm/openplanner` on this cluster |
| `manifests/mailpit.yaml` | Mailpit for the release scenarios (ADR 0147): a ClusterIP Service without an ingress, SMTP from the OpenPlanner pods only, the API from a scenario run only, at most 500 messages |
| `manifests/release-scenarios.yaml` | The reports volume of the release scenarios and a NetworkPolicy that admits nothing to a run |
| `manifests/release-scenarios/job.yaml` | The template of one run; not applied with `manifests/`, filled in and created by `release-scenarios.sh` |
| `release-scenarios.sh` | `run`, `report` and `logs` of the release scenarios; set-up and use in `docs/release-scenarios.md` |

## A test store for secrets (ADR 0134 step 2b, ADR 0133 step 2b)

`secret-store/openbao.yaml` runs OpenBao (MPL-2.0) next to OpenPlanner as a store of our own for
tests: KV version 2 for the integration secrets of ADR 0134, the Transit engine for the settings
key of ADR 0133, fake data for two organisations. It is a separate service, not part of the chart
and not applied with `manifests/`; the same store runs on a developer's machine as the compose
profile `secret-store` (`deploy/secret-store/README.md`). One replica with raft storage and a
static seal: a test store, never a production one. **What the application can do with it is not
built yet**: the adapter and the resolver are ADR 0134 step 2, and the chart cannot mount the two
token Secrets until its volume options exist (ADR 0133 step 2). Until then the store is for the
contract tests and for trying the policies with `kubectl exec`.

| File | What |
|---|---|
| `secret-store/openbao.yaml` | cert-manager's own CA and the store's certificate, the Service, the StatefulSet (one replica, a 1 Gi claim for the data and a small one for the admin tokens), and a NetworkPolicy that admits only the OpenPlanner pods (`app.kubernetes.io/name: openplanner`) on port 8200 and gives the store no egress |

Order, after *Order* in `docs/kubernetes.md` step 4 (the namespace and cert-manager exist):

1. The seal key, the one thing that opens the store, and the three ConfigMaps from the files of
   `deploy/secret-store/` (the same files as the compose profile):

   ```sh
   kubectl -n openplanner create secret generic openbao-seal \
     --from-literal=seal.key="$(head -c 32 /dev/urandom | base64 | head -c 32)"
   kubectl -n openplanner create configmap openbao-config --from-file=deploy/secret-store/openbao.hcl
   kubectl -n openplanner create configmap openbao-seed --from-file=seed.sh=scripts/secret-store-seed.sh
   kubectl -n openplanner create configmap openbao-policies --from-file=deploy/secret-store/policies
   ```

   The seal key must be 32 bytes read as they are; the command makes 32 printable characters.
2. `kubectl apply -f deploy/kubernetes/transip-test/secret-store/openbao.yaml`; wait for the
   `openbao-tls` certificate to be `Ready` and `openbao-0` to be `Running`. Check that the user
   is the one the file names (`kubectl -n openplanner exec openbao-0 -- id` says `uid=100`,
   `gid=1000`); otherwise correct `runAsUser`, `runAsGroup` and `fsGroup`.
3. Initialise and seed it, from inside the pod (nothing leaves the cluster; safe to run again):

   ```sh
   kubectl -n openplanner exec openbao-0 -- sh /seed/seed.sh
   ```

   It writes the root token and the operator's tokens to `/admin` on the second claim, and the
   application's two tokens to two directories of the pod.
4. Hand the application's identities to Secrets (the files of ADR 0134 point 4 and of ADR 0133
   point 5, one Secret each so the key's token is never in the directory that a store connection
   can name):

   ```sh
   kubectl -n openplanner create secret generic openplanner-secret-store \
     --from-literal=secret-store-token="$(kubectl -n openplanner exec openbao-0 -- cat /run/secret-store/secret-store-token)" \
     --from-literal=secret-store-ca.pem="$(kubectl -n openplanner get secret openbao-tls -o jsonpath='{.data.ca\.crt}' | base64 -d)"
   kubectl -n openplanner create secret generic openplanner-key-service \
     --from-literal=key-service-token="$(kubectl -n openplanner exec openbao-0 -- cat /run/key-service/key-service-token)"
   ```

   The first goes to `SECRET_STORE_FILES_DIR` (`/run/secret-store`) and the second to
   `KEY_SERVICE_TOKEN_FILE`'s directory, when the chart can mount them. A store connection's
   address is `https://openbao.openplanner.svc:8200`; its base path template is
   `openplanner/{scope}` and its mount `secret`.

The store's policies are the files in `deploy/secret-store/policies/`; the runbook text of ADR
0133 point 5 and ADR 0134 point 14 is the same text. The root token is on the admin claim
(`/admin/root-token`), for a person, never for the application. To start over, delete the
StatefulSet, its two claims and the `openbao-seal` Secret together: the data claim holds what only
that seal key opens.

