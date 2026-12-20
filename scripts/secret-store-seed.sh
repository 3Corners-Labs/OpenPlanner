#!/bin/sh
# Initialises and seeds the test store of ADR 0133 and ADR 0134 (step 2b). Runs inside the
# OpenBao image (`bao`, busybox `sh`), as the one-shot compose service `secret-store-seed` and,
# on the test cluster, by `kubectl exec openbao-0 -- sh /seed/seed.sh` inside the store's pod. Every step is safe to repeat.
#
# What it leaves behind:
#   - KV version 2 at `secret/` and the Transit engine at `transit/`, with the derived key
#     `openplanner-settings` (derived: every call needs the installation's context);
#   - the four policies of deploy/secret-store/policies/;
#   - fake objects for two organisations (`acme`, `demo`) and the platform (`_platform`) under
#     `openplanner/`, and fake bootstrap secrets under the separate prefix `openplanner-bootstrap/`;
#   - one token per identity: the application's reader into $FILES_DIR (the directory of
#     SECRET_STORE_FILES_DIR), the application's key token into $KEY_DIR (outside it), and the
#     operator's and the bootstrap reader's into $ADMIN_DIR, which the application never mounts.
#
# Every value written here is an obvious fake made for tests. Nothing in it opens anything real.
#
# Environment: BAO_ADDR and BAO_CACERT (the store, as for the `bao` command); POLICY_DIR, FILES_DIR,
# KEY_DIR and ADMIN_DIR (the directories above); KEY_NAME, KV_MOUNT, TOKEN_PERIOD; WAIT_SECONDS.

set -eu

POLICY_DIR=${POLICY_DIR:-/policies}
FILES_DIR=${FILES_DIR:-/run/secret-store}
KEY_DIR=${KEY_DIR:-/run/key-service}
ADMIN_DIR=${ADMIN_DIR:-/admin}
KEY_NAME=${KEY_NAME:-openplanner-settings}
KV_MOUNT=${KV_MOUNT:-secret}
TOKEN_PERIOD=${TOKEN_PERIOD:-8760h}
WAIT_SECONDS=${WAIT_SECONDS:-120}
umask 022

say() { printf 'secret-store-seed: %s\n' "$*"; }

wait_for_store() {
	waited=0
	while :; do
		rc=0
		bao status >/dev/null 2>&1 || rc=$?
		# 0 is unsealed, 2 is sealed or not initialised: the server answers. 1 is no answer.
		[ "$rc" -ne 1 ] && return 0
		waited=$((waited + 2))
		[ "$waited" -le "$WAIT_SECONDS" ] || { say "the store did not answer in ${WAIT_SECONDS}s"; exit 1; }
		sleep 2
	done
}

# Prints the value of one string key of a `-format=json` answer, whatever the layout.
json_value() {
	sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p" | head -n 1
}

initialise() {
	if bao status -format=json 2>/dev/null | grep -q '"initialized": *true'; then
		return 0
	fi
	say "initialising (one recovery key; the static seal opens the store by itself)"
	out=$(bao operator init -recovery-shares=1 -recovery-threshold=1 -format=json)
	umask 077
	printf '%s' "$out" | json_value root_token >"$ADMIN_DIR/root-token"
	printf '%s\n' "$out" >"$ADMIN_DIR/init.json"
	umask 022
}

wait_unsealed() {
	waited=0
	until bao status >/dev/null 2>&1; do
		waited=$((waited + 2))
		[ "$waited" -le "$WAIT_SECONDS" ] || { say "the store stayed sealed"; exit 1; }
		sleep 2
	done
}

enable_engines() {
	bao secrets list -format=json | grep -q "\"$KV_MOUNT/\"" || bao secrets enable -path="$KV_MOUNT" -version=2 kv >/dev/null
	bao secrets list -format=json | grep -q '"transit/"' || bao secrets enable transit >/dev/null
	bao read "transit/keys/$KEY_NAME" >/dev/null 2>&1 || bao write -f "transit/keys/$KEY_NAME" type=aes256-gcm96 derived=true >/dev/null
}

write_policies() {
	for file in "$POLICY_DIR"/*.hcl; do
		name=$(basename "$file" .hcl)
		bao policy write "openplanner-$name" "$file" >/dev/null
	done
}

# Writes an object once; a later run keeps what is there (and its versions).
put_once() {
	path=$1
	shift
	bao kv get -mount="$KV_MOUNT" "$path" >/dev/null 2>&1 || bao kv put -mount="$KV_MOUNT" "$path" "$@" >/dev/null
}

# Reads `PATH key=value ...` lines and writes each object once. A line ends in the marker that
# gitleaks reads (`# gitleaks:allow`): every value is a fake, but a scanner cannot tell.
put_table() {
	while read -r path rest; do
		[ -n "$path" ] || continue
		rest=${rest%% #*}
		# shellcheck disable=SC2086 # the pairs hold no white space; one word each is the point
		put_once "$path" $rest
	done
}

seed_objects() {
	# Two organisations, so a test can show that one cannot read the other's objects; the
	# installation's own object (`_platform`); and the bootstrap secrets of ADR 0133 point 1 under
	# their own prefix, which the application's policy cannot read (ADR 0134 point 14).
	put_table <<'TABLE'
openplanner/acme/contact-center client_id=fake-acme-client-id client_secret=fake-acme-contact-center-secret # gitleaks:allow
openplanner/acme/channels email_secret=fake-acme-email-secret sms_secret=fake-acme-sms-secret # gitleaks:allow
openplanner/demo/contact-center client_id=fake-demo-client-id client_secret=fake-demo-contact-center-secret # gitleaks:allow
openplanner/demo/channels email_secret=fake-demo-email-secret # gitleaks:allow
openplanner/_platform/webex client_id=fake-platform-webex-id client_secret=fake-platform-webex-secret # gitleaks:allow
openplanner-bootstrap/test settings_encryption_key=fake-settings-key-test-only management_token_key=fake-management-key-test-only session_secret=fake-session-test-only oidc_client_secret=fake-oidc-test-only # gitleaks:allow
TABLE
	# An object with two versions, for a reference that pins one and for a rotation at the store.
	if ! bao kv get -mount="$KV_MOUNT" -version=2 openplanner/acme/rotating >/dev/null 2>&1; then
		bao kv put -mount="$KV_MOUNT" openplanner/acme/rotating secret=fake-rotating-one >/dev/null # gitleaks:allow
		bao kv put -mount="$KV_MOUNT" openplanner/acme/rotating secret=fake-rotating-two >/dev/null # gitleaks:allow
	fi
}

# Writes a token for one identity to one file, unless the file holds a token that still works.
# issue_token POLICY FILE MODE: the application's tokens are 0644 (it runs as another user than
# this script and only reads them from a volume it mounts read-only); the operator's and the
# bootstrap reader's stay 0600, like the root token.
issue_token() {
	policy=$1
	file=$2
	mode=$3
	# Looked up with the root token: a token of these policies may not look itself up.
	if [ -s "$file" ] && bao token lookup "$(cat "$file")" >/dev/null 2>&1; then
		chmod "$mode" "$file"
		return 0
	fi
	bao token create -policy="openplanner-$policy" -orphan -period="$TOKEN_PERIOD" \
		-display-name="openplanner-$policy" -field=token >"$file.new"
	chmod "$mode" "$file.new"
	mv "$file.new" "$file"
	say "token for openplanner-$policy written to $file"
}

mkdir -p "$FILES_DIR" "$KEY_DIR" "$ADMIN_DIR"
wait_for_store
initialise
wait_unsealed
[ -s "$ADMIN_DIR/root-token" ] || { say "the store is initialised but $ADMIN_DIR/root-token is missing: remove its volumes together and start over"; exit 1; }
BAO_TOKEN=$(cat "$ADMIN_DIR/root-token")
export BAO_TOKEN
enable_engines
write_policies
seed_objects
issue_token app-secrets "$FILES_DIR/secret-store-token" 0644
issue_token app-key "$KEY_DIR/key-service-token" 0644
issue_token operator-key "$ADMIN_DIR/operator-token" 0600
issue_token bootstrap-reader "$ADMIN_DIR/bootstrap-reader-token" 0600
say "done"
