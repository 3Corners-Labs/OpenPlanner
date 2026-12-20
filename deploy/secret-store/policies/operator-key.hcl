# The operator, from the host's command line (ADR 0133 points 3, 4 and 5): `key-wrap` and
# `key-rewrap`. Never held by `web` or `worker`.
#
# `datakey/wrapped` returns a data key only encrypted (the plain key is never shown to anybody);
# `rewrap` moves a stored wrapped key to the newest version of the KEK without showing the plain
# key either. Reading the key's metadata gives the KEK version for the *Key rotation* panel
# (ADR 0133 point 7). No decrypt here: the operator cannot open the key they wrap.
#
# Rotating the KEK (`transit/keys/openplanner-settings/rotate`) is a service operation of the
# key's owner and is not granted: the smoke test and the runbook name who does it.
path "transit/datakey/wrapped/openplanner-settings" {
  capabilities = ["update"]
}

path "transit/rewrap/openplanner-settings" {
  capabilities = ["update"]
}

path "transit/keys/openplanner-settings" {
  capabilities = ["read"]
}
