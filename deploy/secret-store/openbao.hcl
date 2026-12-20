# OpenBao as the test store of ADR 0133 and ADR 0134 (step 2b). Not dev mode: it is initialised,
# has real policies, serves HTTPS only and keeps its data on a volume. It is still a test store:
# one node, raft storage, no audit device, a static seal key that sits next to it. Never a
# production store (docs/dependencies.md, deploy/secret-store/README.md).

ui = false

# The tokens of the seed step are periodic with a period of a year; without this the system
# maximum (768 h) caps them (found by the first live run).
max_lease_ttl = "8760h"

# OpenBao 2.7 has no `file` storage and no mlock setting any more; integrated storage (raft) with
# one node is the smallest store left. Raft wants both addresses even for one node; they are
# never used for a peer, so the loopback does for the compose service and the pod alike.
api_addr     = "https://127.0.0.1:8200"
cluster_addr = "https://127.0.0.1:8201"

storage "raft" {
  path    = "/openbao/file"
  node_id = "test-store"
}

listener "tcp" {
  address         = "0.0.0.0:8200"
  tls_cert_file   = "/openbao/tls/server.pem"
  tls_key_file    = "/openbao/tls/server-key.pem"
  tls_min_version = "tls12"
}

# Unseals itself at every start, so a restarted container or pod works without a person. The key
# is made by the one-shot TLS step on the volume only this service reads.
seal "static" {
  current_key_id = "test"
  current_key    = "file:///openbao/tls/seal.key"
}
