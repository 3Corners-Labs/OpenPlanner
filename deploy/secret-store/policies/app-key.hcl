# The running application, opening the wrapped settings key at start (ADR 0133 point 5).
#
# Decrypt with the one named key, and read its metadata (the newest KEK version, for System status
# and the *Key rotation* panel, ADR 0133 point 7; product owner, 2026-12-21). Nothing else: no
# encrypt, no data key, no rewrap, no rotation, no key management. A token with more rights than
# this on the key is an abuse case of the threat model (ADR 0133, consequences). The KEK is `openplanner-settings`; the key is created with
# `derived=true`, so every call also needs the installation's `context` (KEY_SERVICE_CONTEXT),
# which binds a wrapped key to one installation.
#
# This identity is not the one of `app-secrets.hcl`: its token file lives outside
# SECRET_STORE_FILES_DIR, so the portal's superuser cannot name it as the login of a connection.
path "transit/decrypt/openplanner-settings" {
  capabilities = ["update"]
}

path "transit/keys/openplanner-settings" {
  capabilities = ["read"]
}
