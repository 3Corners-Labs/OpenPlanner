# OpenBao as the test store of ADR 0133 and ADR 0134 (step 2b). Not dev mode: it is initialised,
# has real policies, serves HTTPS only and keeps its data on a volume. It is still a test store:
# one node, file storage, no audit device, a static seal key that sits next to it. Never a
# production store (docs/dependencies.md, deploy/secret-store/README.md).

ui            = false
disable_mlock = true # no IPC_LOCK in the container; there is no swap to leak to on a test host

storage "file" {
  path = "/openbao/file"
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
