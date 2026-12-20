# The identity of whatever fills the bootstrap secrets of ADR 0133 point 1: the External Secrets
# Operator, a Vault or OpenBao Agent, or a Secrets Store CSI driver. Not the application.
#
# Read only, under their own prefix `openplanner-bootstrap/`, apart from the base path of
# `app-secrets.hcl`: an administrator can point a field at any object under `openplanner/`, so a
# bootstrap secret must never be there (ADR 0134 point 14, docs/kubernetes.md).
path "secret/data/openplanner-bootstrap/*" {
  capabilities = ["read"]
}
