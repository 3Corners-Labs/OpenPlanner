# The running application, reading the integration secrets of ADR 0134 (point 14).
#
# Read only, under the base path of OpenPlanner's objects and nowhere else: `openplanner/` in the
# KV version 2 mount `secret`. The organisation's slug (or `_platform`) is the next path segment,
# so one rule covers every organisation; which organisation may reach which objects is decided by
# the path the application composes (ADR 0134 point 4), not by this policy. Nothing else may live
# under `openplanner/`, because an administrator can point any field at any object within the base.
#
# No list, no write, no delete, no metadata, no other mount. (Tokens of the test store also carry
# the store's own `default` policy: look up, renew and revoke the token itself, nothing else.) The bootstrap secrets of ADR 0133
# live under `openplanner-bootstrap/`, which this identity cannot read.
#
# Used with: a token file named inside SECRET_STORE_FILES_DIR (ADR 0134 point 4), or the
# Kubernetes auth method with a role bound to the application's service account.
path "secret/data/openplanner/*" {
  capabilities = ["read"]
}
