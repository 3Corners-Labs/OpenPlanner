#!/bin/sh
# Smoke test of the test store of ADR 0133 and ADR 0134 (step 2b): starts the compose profile
# `secret-store` in a project of its own, reads one object and opens one Transit key over HTTPS
# with the identities of deploy/secret-store/policies/, checks what each identity may not do, and
# removes the project again. Needs Docker with Compose and curl; the image pull is the only use of
# the network. Without a working Docker it prints why and exits 0 (skipped).
#
#   scripts/secret-store-test.sh            start, check, remove
#   scripts/secret-store-test.sh up         start and seed, leave it running
#   scripts/secret-store-test.sh check      check a running store
#   scripts/secret-store-test.sh down       remove the project and its volumes
#
# The image build gets the proxy of the Docker daemon as build arguments, when the daemon has one.
#
# Environment: SECRET_STORE_PORT (host port on the loopback, default 18200), DOCKER_WAIT_SECONDS
# (how long `docker info` may take before the run is skipped, default 60: Docker Desktop can need
# 20 s and more), KEEP=1 (do not remove
# after the default run). The project name is fixed, so a sibling stack of this checkout is never
# touched: `down` removes only this one. The store also has a fixed network and a fixed port, so
# two runs cannot share a host: `all` and `up` refuse to start while the project still has a
# container, instead of letting one run remove the other's store at its exit.

set -eu

cd "$(dirname "$0")/.."
PORT=${SECRET_STORE_PORT:-18200}
DOCKER_WAIT_SECONDS=${DOCKER_WAIT_SECONDS:-60}
COMPOSE_PROJECT_NAME=openplanner-secret-store-test
export COMPOSE_PROJECT_NAME SECRET_STORE_PORT="$PORT"
URL="https://127.0.0.1:$PORT"
WORK=
FAILED=0

cleanup() {
	[ -z "$WORK" ] || rm -rf "$WORK"
}
trap cleanup EXIT

compose() {
	docker compose -f docker-compose.yml -f deploy/secret-store/compose.app.yml --profile secret-store "$@"
}

skip() {
	printf 'secret-store-test: skipped, %s\n' "$*"
	exit 0
}

require_docker() {
	command -v docker >/dev/null 2>&1 || skip "docker is not installed"
	command -v curl >/dev/null 2>&1 || skip "curl is not installed"
	if command -v timeout >/dev/null 2>&1; then
		timeout "$DOCKER_WAIT_SECONDS" docker info >/dev/null 2>&1 || skip "the Docker daemon does not answer"
	else
		docker info >/dev/null 2>&1 || skip "the Docker daemon does not answer"
	fi
	docker compose version >/dev/null 2>&1 || skip "docker compose is not installed"
}

# The content of one file of a volume of the project, read through the seed service's mounts.
volume_file() {
	compose run --rm -T --no-deps --entrypoint cat secret-store-seed "$1" 2>/dev/null
}

# Refuses to start next to a run of this project that is still up (or was left up with KEEP=1).
refuse_a_second_run() {
	if [ -n "$(compose ps --all --quiet 2>/dev/null)" ]; then
		echo "secret-store-test: the project $COMPOSE_PROJECT_NAME is already up; run '$0 down' first" >&2
		exit 1
	fi
}

# with_scheme ADDRESS: Docker reports a proxy without a scheme; the tools in the build want one.
with_scheme() {
	case $1 in
	*://*) printf '%s\n' "$1" ;;
	*) printf 'http://%s\n' "$1" ;;
	esac
}

# is_loopback ADDRESS: true for a proxy on the host's own loopback address, which a build container
# cannot reach (inside it, 127.0.0.1 is the container itself).
is_loopback() {
	host=${1#*://}
	host=${host##*@} # the user and password, which may hold an @ themselves
	host=${host%%/*}
	case $host in
	"["*) host=${host%%]*}] ;; # [::1]:3128 is [::1]
	*) host=${host%%:*} ;;
	esac
	host=$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')
	case $host in
	localhost | localhost.localdomain | "[::1]") return 0 ;;
	*[!0-9.]*) return 1 ;; # a name such as 127.0.0.1.example.com is not an address
	127.*) return 0 ;;
	*) return 1 ;;
	esac
}

start() {
	# The proxy the Docker daemon itself uses (Docker Desktop's proxy settings) goes into the build as
	# build arguments. A build step does not inherit it, and where the only way out is that proxy (a
	# host behind a filtering network) `uv sync` in the Dockerfile times out on its first download.
	# The script itself prints none of the values (Docker shows a proxy password as xxxxx, so a proxy
	# that needs one fails with an authentication error). A proxy on the host's own loopback address
	# does not work from inside a build. With no proxy on the daemon the build stays as it was. The
	# arguments live in the positional parameters, which keeps a value such as `*.local` from being
	# split or expanded by the shell.
	proxies=$(docker info --format '{{.HTTPProxy}}|{{.HTTPSProxy}}|{{.NoProxy}}' 2>/dev/null || true)
	http_url=${proxies%%|*}
	rest=${proxies#*|}
	https_url=${rest%%|*}
	no_proxy=${rest#*|}
	set --
	[ -z "$http_url" ] || is_loopback "$http_url" || set -- "$@" --build-arg "HTTP_PROXY=$(with_scheme "$http_url")"
	[ -z "$https_url" ] || is_loopback "$https_url" || set -- "$@" --build-arg "HTTPS_PROXY=$(with_scheme "$https_url")"
	[ -z "$no_proxy" ] || set -- "$@" --build-arg "NO_PROXY=$no_proxy"
	# Quiet when the build works; the whole build output when it does not.
	if ! build_log=$(compose build "$@" secret-store-tls 2>&1); then
		printf '%s\n' "$build_log" >&2
		echo "secret-store-test: the image build failed (output above)" >&2
		exit 1
	fi
	compose run --rm -T secret-store-seed
}

report() {
	# report NAME EXPECTED ACTUAL
	if [ "$2" = "$3" ]; then
		printf 'ok    %s\n' "$1"
	else
		printf 'FAIL  %s (expected %s, got %s)\n' "$1" "$2" "$3"
		FAILED=$((FAILED + 1))
	fi
}

# api TOKEN METHOD PATH [BODY]: prints the HTTP status, and leaves the answer in $WORK/body.
api() {
	token=$1
	method=$2
	path=$3
	body=${4:-}
	if [ -n "$body" ]; then
		curl -sS -o "$WORK/body" -w '%{http_code}' --cacert "$WORK/ca.pem" -X "$method" \
			-H "X-Vault-Token: $token" -H 'Content-Type: application/json' -d "$body" "$URL/v1/$path"
	else
		curl -sS -o "$WORK/body" -w '%{http_code}' --cacert "$WORK/ca.pem" -X "$method" \
			-H "X-Vault-Token: $token" "$URL/v1/$path"
	fi
}

# field NAME: the string value of that name in the last answer (the last one, if several).
field() {
	sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" "$WORK/body" | head -n 1
}

check() {
	WORK=$(mktemp -d)
	volume_file /run/secret-store/secret-store-ca.pem >"$WORK/ca.pem"
	app=$(volume_file /run/secret-store/secret-store-token)
	appkey=$(volume_file /run/key-service/key-service-token)
	operator=$(volume_file /admin/operator-token)
	[ -s "$WORK/ca.pem" ] && [ -n "$app" ] && [ -n "$appkey" ] && [ -n "$operator" ] || {
		echo "secret-store-test: the files of the seed step are missing; run \`up\` first" >&2
		exit 1
	}

	# One object, over HTTPS, with the application's token and the CA from its files directory.
	report "app reads openplanner/acme/contact-center" 200 "$(api "$app" GET secret/data/openplanner/acme/contact-center)"
	report "  its client_secret is the fake one" fake-acme-contact-center-secret "$(field client_secret)"
	report "app reads openplanner/demo/contact-center" 200 "$(api "$app" GET secret/data/openplanner/demo/contact-center)"
	report "  and it is the other organisation's" fake-demo-contact-center-secret "$(field client_secret)"
	report "app reads version 1 of a rotating object" 200 "$(api "$app" GET 'secret/data/openplanner/acme/rotating?version=1')"
	report "  version 1 is the first value" fake-rotating-one "$(field secret)"
	report "app reads the platform's objects" 200 "$(api "$app" GET secret/data/openplanner/_platform/webex)"
	# What the application's reader may not do.
	report "app cannot read the bootstrap prefix" 403 "$(api "$app" GET secret/data/openplanner-bootstrap/test)"
	report "app cannot list the base" 403 "$(api "$app" LIST secret/metadata/openplanner)"
	report "app cannot write under the base" 403 "$(api "$app" POST secret/data/openplanner/acme/new '{"data":{"a":"b"}}')"
	report "app cannot use transit" 403 "$(api "$app" POST transit/decrypt/openplanner-settings '{"ciphertext":"x"}')"

	# One Transit decrypt: wrapped by the operator, opened by the application's key identity. The
	# JSON bodies are built before the calls: the `sh` of macOS (bash 3.2) garbles a body with
	# escaped quotes inside "$(...)".
	context=$(printf 'installation-one' | base64 | tr -d '\n')
	other=$(printf 'installation-two' | base64 | tr -d '\n')
	context_body="{\"context\":\"$context\"}"
	report "operator wraps a data key" 200 "$(api "$operator" POST transit/datakey/wrapped/openplanner-settings "$context_body")"
	wrapped=$(field ciphertext)
	[ -n "$wrapped" ] || report "  the wrapped key is returned" present absent
	open_body="{\"ciphertext\":\"$wrapped\",\"context\":\"$context\"}"
	other_body="{\"ciphertext\":\"$wrapped\",\"context\":\"$other\"}"
	report "app key identity opens it with the context" 200 "$(api "$appkey" POST transit/decrypt/openplanner-settings "$open_body")"
	opened=$(field plaintext)
	report "  the plain data key is 32 bytes" 44 "${#opened}"
	report "  another installation's context does not open it" 400 "$(api "$appkey" POST transit/decrypt/openplanner-settings "$other_body")"
	report "operator rewraps it" 200 "$(api "$operator" POST transit/rewrap/openplanner-settings "$open_body")"
	report "operator reads the key's version" 200 "$(api "$operator" GET transit/keys/openplanner-settings)"
	# What the key identities may not do.
	report "operator cannot decrypt" 403 "$(api "$operator" POST transit/decrypt/openplanner-settings "$open_body")"
	report "app key identity reads the key's version" 200 "$(api "$appkey" GET transit/keys/openplanner-settings)"
	report "app key identity cannot read another key's version" 403 "$(api "$appkey" GET transit/keys/some-other-key)"
	report "app key identity cannot rotate the key" 403 "$(api "$appkey" POST transit/keys/openplanner-settings/rotate)"
	report "app key identity cannot wrap" 403 "$(api "$appkey" POST transit/datakey/wrapped/openplanner-settings "$context_body")"
	report "app key identity cannot rewrap" 403 "$(api "$appkey" POST transit/rewrap/openplanner-settings "$open_body")"
	report "app key identity cannot read a secret" 403 "$(api "$appkey" GET secret/data/openplanner/acme/contact-center)"
	report "operator cannot rotate the key" 403 "$(api "$operator" POST transit/keys/openplanner-settings/rotate)"

	if [ "$FAILED" -ne 0 ]; then
		printf 'secret-store-test: %s check(s) failed\n' "$FAILED"
		exit 1
	fi
	echo "secret-store-test: all checks passed"
}

down() {
	compose down --volumes --remove-orphans
}

action=${1:-all}
require_docker
case "$action" in
up)
	refuse_a_second_run
	start
	;;
check) check ;;
down) down ;;
all)
	refuse_a_second_run
	[ "${KEEP:-0}" = 1 ] || trap 'cleanup; down' EXIT
	start
	check
	;;
*)
	echo "usage: $0 [all|up|check|down]" >&2
	exit 2
	;;
esac
