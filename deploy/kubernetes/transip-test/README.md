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
