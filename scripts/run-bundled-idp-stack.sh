#!/usr/bin/env bash
# The bundled identity provider's own realm, running next to the application, for the browser run
# of e2e/bundled-idp/ (ADR 0090 step 3, ADR 0095 step 5). Unlike the development stack of
# .github/actions/e2e-stack, whose users and passwords are `dev-only-*` values in the repository,
# this one starts from what an installation starts from: deploy/keycloak/realm.template.json,
# rendered by scripts/render-keycloak-realm.sh with generated secrets, so a change to the
# template that breaks the first login (the required password change, the authenticator, the
# claims the portal reads, the redirect addresses) fails here and nowhere else.
#
#   scripts/run-bundled-idp-stack.sh prepare        render the realm into the work directory (no
#                                                   Docker) and print the directory, which holds
#                                                   secrets/keycloak.env (the first password of
#                                                   `super`; the spec reads it, nothing prints it)
#   scripts/run-bundled-idp-stack.sh up APP_IMAGE   prepare, then start Keycloak and the app
#   scripts/run-bundled-idp-stack.sh image          print the Keycloak image of docker-compose.yml
#   scripts/run-bundled-idp-stack.sh down           remove both containers and the network
#
# Addresses (the realm's redirect addresses and Keycloak's public address follow them):
#   BUNDLED_IDP_E2E_APP_PORT  the portal, default 18000
#   BUNDLED_IDP_E2E_IDP_PORT  Keycloak, default 18081 (a stack of the development profile keeps
#                             8000 and 8080)
#   BUNDLED_IDP_E2E_DIR       work directory (default: a new temporary one)
#
# The containers have names of their own (bundled-idp-e2e, bundled-idp-e2e-app), so the stack of
# .github/actions/e2e-stack can run beside it. The app runs as run-app-container.sh starts it,
# with the second factor required as the installer sets it for the bundled provider
# (ADMIN_MFA_REQUIRED, ADR 0100) and the file the render script writes for web and worker
# (secrets/keycloak-app.env) as its environment, as an installation reads it, with the one address
# that differs: web reaches Keycloak by the container's name on this network, not at the fixed
# address of a compose installation (ADR 0125). Both ports are published on the loopback only.
set -euo pipefail

DIR=$(cd "$(dirname "$0")/.." && pwd)
APP_PORT=${BUNDLED_IDP_E2E_APP_PORT:-18000}
IDP_PORT=${BUNDLED_IDP_E2E_IDP_PORT:-18081}
NETWORK=openplanner-bundled-idp-e2e
IDP_CONTAINER=bundled-idp-e2e
APP_CONTAINER=bundled-idp-e2e-app

log() { echo "run-bundled-idp-stack: $*" >&2; }

down() {
  docker rm -f "$APP_CONTAINER" "$IDP_CONTAINER" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
}

# The image of docker-compose.yml's service `idp`: one pin, tracked by Renovate (ADR 0051).
keycloak_image() {
  awk '/^  idp:/ {in_idp=1} in_idp && /image:/ {print $2; exit}' "$DIR/docker-compose.yml"
}

# Render the realm as an installation does and print the work directory.
prepare() {
  local work
  work=${BUNDLED_IDP_E2E_DIR:-$(mktemp -d)}
  mkdir -p "$work/deploy/keycloak" "$work/secrets"
  chmod 700 "$work/secrets"
  cp "$DIR/deploy/keycloak/realm.template.json" "$work/deploy/keycloak/"
  # The two addresses the realm needs before it is rendered; the script keeps what is there.
  (
    umask 077
    printf 'KC_OPENPLANNER_BASE_URL=http://127.0.0.1:%s\nKC_HOSTNAME=http://127.0.0.1:%s\n' \
      "$APP_PORT" "$IDP_PORT" >"$work/secrets/keycloak.env"
  )
  bash "$DIR/scripts/render-keycloak-realm.sh" --dir "$work" >&2
  echo "$work"
}

up() {
  local image=${1:?usage: run-bundled-idp-stack.sh up APP_IMAGE} work keycloak
  keycloak=$(keycloak_image)
  [[ -n $keycloak ]] || { log "the image of service idp is not in docker-compose.yml"; exit 1; }
  work=$(prepare)

  down
  docker network create "$NETWORK" >/dev/null
  # The run parameters of docker-compose.yml's service idp (tests/scripts/test_run_bundled_idp_stack.py
  # compares them), on this network instead of the fixed address of edge.
  docker run -d --name "$IDP_CONTAINER" --network "$NETWORK" \
    --env-file "$work/secrets/keycloak.env" \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=admin \
    -e KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true \
    -e KC_HEALTH_ENABLED=true \
    -v "$work/secrets/keycloak-realm.json:/opt/keycloak/data/import/openplanner-realm.json:ro" \
    -p "127.0.0.1:$IDP_PORT:8080" \
    "$keycloak" start-dev --import-realm --http-port=8080 >/dev/null
  local discovery="http://127.0.0.1:$IDP_PORT/realms/openplanner/.well-known/openid-configuration"
  for _ in $(seq 1 90); do
    curl -fsS "$discovery" >/dev/null 2>&1 && break
    sleep 2
  done
  curl -fsS "$discovery" >/dev/null 2>&1 || {
    docker logs "$IDP_CONTAINER" >&2
    log "the bundled identity provider did not become ready"
    exit 1
  }

  # A later -e wins over the file: the discovery address follows this network.
  APP_HOST_PORT=$APP_PORT APP_BIND=127.0.0.1: APP_CONTAINER=$APP_CONTAINER \
    "$DIR/scripts/run-app-container.sh" "$image" \
    --network "$NETWORK" \
    --env-file "$work/secrets/keycloak-app.env" \
    -e ADMIN_MFA_REQUIRED=true \
    -e "OIDC_DISCOVERY_URL=http://$IDP_CONTAINER:8080/realms/openplanner/.well-known/openid-configuration" \
    -e "PUBLIC_BASE_URL=http://127.0.0.1:$APP_PORT" >&2
  docker exec "$APP_CONTAINER" alembic upgrade head >&2
  echo "$work"
}

case ${1:-} in
  prepare) prepare ;;
  up) shift; up "$@" ;;
  image) keycloak_image ;;
  down) down ;;
  *) echo "usage: run-bundled-idp-stack.sh prepare | up APP_IMAGE | image | down" >&2; exit 2 ;;
esac
