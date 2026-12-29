#!/usr/bin/env bash
# OpenPlanner host updater (ADR 0029). Run every minute by openplanner-updater.timer.
#
# Carries out the update requests a superuser makes in the admin portal. The application never
# touches Docker: it only stores requests, and this script talks to it through
# `python -m app.cli` inside the web container.
#
#   update   pull <image>:<version> -> digest -> cosign verify -> upgrade path (the new image's
#            MIN_UPGRADE_FROM, ADR 0116) -> record previous digest and
#            Alembic revision -> maintenance on -> backup -> pin digest -> up -> healthy?
#              yes: report succeeded, maintenance off
#              no:  restore backup, end all admin sessions, pin previous digest, up ->
#                   report rolled_back, maintenance off
#   restore  (within 24 h of an update) maintenance on -> backup -> alembic downgrade
#            <previous revision> -> pin previous digest -> up -> healthy?
#              yes: report succeeded, maintenance off
#              no:  restore backup, pin the newer digest again -> report rolled_back,
#                   maintenance off
#
# After an update or restore that succeeded, every other release of the application (and proxy)
# image on the host is removed: only the running one and, after an update, the previous one that
# a restore needs stay. Without this each release candidate (about 440 MB) stays behind and the
# disk fills up. Images of other repositories are never touched.
#
# Where the HTTPS proxy runs (OPENPLANNER_TLS=1 or the tls profile in .env.update; ADR 0064
# step 2) the proxy image <image>-proxy:<version> is pulled, verified, pinned
# (OPENPLANNER_PROXY_IMAGE), started and rolled back together with the application image, and
# a proxy that does not become healthy rolls the update back like an unhealthy worker. An
# installation without the proxy sees none of this.
#
# Where the installation bundles Keycloak on its own PostgreSQL (the profile idp-db in
# .env.update, ADR 0106 point 4) the rollback copy has a second part: the `pg_dump` of that
# database, kept next to the application's backup in the data volume (`backup-idp`) so it is
# private, expires with it and shows on System status. A rollback puts both back: staff accounts
# and their password hashes must match the application's data (ADR 0106 step 5c). A running
# version from before the command cannot keep it: that one update goes on without, and says so.
#
# Offline (ADR 0116 point 11): with UPDATE_SOURCE=file:///DIR in updater.env the releases come
# from release bundles in DIR (openplanner-bundle-<version>.tar) instead of the registry. Each
# run announces the newest unannounced bundle (its signed head is verified and its release index
# copied to the worker, so the portal offers the release); an update request unpacks the bundle,
# verifies its signature against the same certificate identity, loads the two images and pins
# them by tag. Never a pull, never the network. scripts/bundle-lib.sh does the work.
#
# Maintenance mode (ADR 0038) keeps participants and admins from writing what a rollback would
# lose. It is switched on before the backup, so a restored backup has it on as well. An update
# or restore that ends as `failed` after the switch leaves it on: participants see the maintenance
# page instead of a half-working system until an operator has looked. A backup that fails
# changed nothing, so maintenance is switched off again then.
#
# Before each step it reports the step (`update-progress`: pulling, verifying, backing_up,
# migrating, starting, rolling_back) so the updates page can show where it is (ADR 0048).
#
# Configuration: /etc/openplanner/updater.env (see updater.env.example). The pinned images are
# OPENPLANNER_IMAGE and OPENPLANNER_PROXY_IMAGE in $COMPOSE_DIR/.env.update (written by
# scripts/install.sh); compose commands pass `--env-file .env.update`. Backups live in the data
# volume and expire after 24 hours.
set -Eeuo pipefail

CONFIG=${OPENPLANNER_UPDATER_CONFIG:-/etc/openplanner/updater.env}
# shellcheck source=/dev/null
. "$CONFIG"
: "${COMPOSE_DIR:?COMPOSE_DIR is not set}"
: "${UPDATE_IMAGE:?UPDATE_IMAGE is not set}"
: "${CERT_IDENTITY_REGEXP:?CERT_IDENTITY_REGEXP is not set}"
# The proxy image is released next to the application image under the same name plus -proxy.
UPDATE_PROXY_IMAGE=${UPDATE_PROXY_IMAGE:-$UPDATE_IMAGE-proxy}
HEALTH_TIMEOUT=${HEALTH_TIMEOUT:-300}
READY_URL=${READY_URL:-http://127.0.0.1:8000/readyz}
STATE_DIR=${STATE_DIR:-/var/lib/openplanner-updater}
PIN_FILE="$COMPOSE_DIR/.env.update"
STATE_FILE="$STATE_DIR/previous.env"
OIDC_ISSUER=https://token.actions.githubusercontent.com
# ADR 0116 point 11: bundles in a directory instead of the registry; the library is installed
# next to this script by scripts/install.sh, owned by root, never read from the checkout.
UPDATE_SOURCE=${UPDATE_SOURCE:-}
BUNDLE_LIB=${OPENPLANNER_BUNDLE_LIB:-/usr/local/sbin/openplanner-bundle-lib.sh}
if [[ -n $UPDATE_SOURCE ]]; then
  [[ $UPDATE_SOURCE =~ ^file:///[A-Za-z0-9._/-]+$ ]] || { echo "UPDATE_SOURCE must be file:///DIRECTORY" >&2; exit 1; }
  BUNDLE_DIR=${UPDATE_SOURCE#file://}
  # shellcheck source=scripts/bundle-lib.sh
  . "$BUNDLE_LIB"
fi

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
compose() { docker compose --project-directory "$COMPOSE_DIR" --env-file "$PIN_FILE" "$@"; }
app() { compose exec -T web python -m app.cli "$@"; }
# One-off command in a fresh web container with the pinned image (web and worker stopped).
offline() { compose run --rm --no-deps -T web "$@"; }
pinned() { sed -n 's/^OPENPLANNER_IMAGE=//p' "$PIN_FILE"; }
pinned_proxy() { sed -n 's/^OPENPLANNER_PROXY_IMAGE=//p' "$PIN_FILE"; }
# Whether the HTTPS proxy is part of this installation: the installer records the choice
# (ADR 0064); an older pin file only has the profile.
tls_on() {
  [[ $(sed -n 's/^OPENPLANNER_TLS=//p' "$PIN_FILE") == 1 ]] \
    || grep -qw tls <<<"$(sed -n 's/^COMPOSE_PROFILES=//p' "$PIN_FILE")"
}
# Whether the bundled provider runs on its own PostgreSQL (ADR 0106 point 4): the installer
# records the profile in the pin file. Its dump is part of the rollback copy.
idp_db_on() { grep -qx idp-db <<<"$(sed -n 's/^COMPOSE_PROFILES=//p' "$PIN_FILE" | tr ',' '\n')"; }
# The services an update or restore (re)starts: set in main, once the pin file is known.
SERVICES=(web worker)
PROXY=0
IDP_DB=0
# 1 once this request's rollback copy holds the provider's dump.
IDP_KEPT=0
# Everything that comes out of the container is data, never shell: it is checked against these
# patterns before use, and the state file is read with sed, never sourced.
VERSION_RE='^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(-rc\.[0-9]{1,4})?$'
REVISION_RE='^[0-9A-Za-z_]{1,32}$'
STOP_RE='^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$'
IMAGE_RE='^[a-z0-9./_-]+(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]{64})?$'
state() { sed -n "s/^$1=//p" "$STATE_FILE"; }
# Replaces only the image pins: the installer keeps COMPOSE_PROFILES, OPENPLANNER_TLS and
# OPENPLANNER_MODE in this file.
pin_key() { # pin_key KEY VALUE: an empty value removes the key
  {
    grep -v "^$1=" "$PIN_FILE" || true
    [[ -z $2 ]] || printf '%s=%s\n' "$1" "$2"
  } >"$PIN_FILE.tmp" && mv "$PIN_FILE.tmp" "$PIN_FILE"
}
pin() { # pin IMAGE [PROXY_IMAGE]: with the proxy, an empty PROXY_IMAGE unpins it (local build)
  pin_key OPENPLANNER_IMAGE "$1"
  ((!PROXY)) || pin_key OPENPLANNER_PROXY_IMAGE "${2:-}"
}

report() { # report ID STATUS [REASON]; never fails the script (the old version may lack it)
  if app update-report "$@" >/dev/null; then
    log "request $1: $2 ${3:-}"
  else
    log "request $1: $2 ${3:-} (could not be recorded in the portal)"
  fi
}

step() { # step ID STEP; never fails the script (a version before ADR 0048 lacks the command)
  app update-progress "$@" >/dev/null 2>&1 || true
  log "request $1: $2"
}

maintenance() { # maintenance on|off; never fails the script (a version before ADR 0038 lacks it)
  if app maintenance "$1" --reason "${2:-update}" --by host-updater >/dev/null; then
    log "maintenance $1"
  else
    log "maintenance $1: could not be switched"
  fi
}

container_healthy() { # container_healthy SERVICE: the service's container reports healthy
  local container
  container=$(compose ps -q "$1")
  [[ -n $container && $(docker inspect -f '{{.State.Health.Status}}' "$container") == healthy ]]
}

# A READY_URL on https (web serves TLS to its proxy, ADR 0091) names the loopback, which the
# certificate does not: check that web answers, not the certificate.
ready() { if [[ $READY_URL == https://* ]]; then curl -fsSk -o /dev/null "$READY_URL"; else curl -fsS -o /dev/null "$READY_URL"; fi; }

healthy() { # web answers /readyz; the worker, and the proxy where it runs, report healthy
  # Check before looking at the deadline: SECONDS may tick past it before the first check.
  local deadline=$((SECONDS + HEALTH_TIMEOUT))
  while true; do
    if ready && container_healthy worker \
      && { ((!PROXY)) || container_healthy proxy; }; then
      return 0
    fi
    ((SECONDS < deadline)) || return 1
    sleep 5
  done
}

switch_to() { # switch_to IMAGE [PROXY_IMAGE]: pin and (re)start web, worker and the proxy
  pin "$1" "${2:-}"
  compose up -d "${SERVICES[@]}"
}

keep_idp() { # keep_idp BACKUP: the provider's dump into the backup; fails when it cannot
  IDP_KEPT=0
  ((IDP_DB)) || return 0
  # An unknown command makes argparse exit 2 even for --help: the running version predates it.
  if ! app backup-idp --help >/dev/null 2>&1; then
    log "this version cannot keep the identity provider's dump; this update has none (ADR 0106 step 5c)"
    return 0
  fi
  compose exec -T idp-db pg_dump --clean --if-exists --no-owner --no-privileges \
    -U keycloak keycloak | app backup-idp "$1" >/dev/null || return 1
  IDP_KEPT=1
}

restore_idp() { # restore_idp BACKUP: put the provider's dump back (Keycloak stopped meanwhile)
  ((IDP_KEPT)) || return 0
  compose stop idp
  offline python -m app.cli restore-idp "$1" \
    | compose exec -T idp-db psql -q -v ON_ERROR_STOP=1 --single-transaction \
      -U keycloak keycloak >/dev/null || { compose up -d idp; return 1; }
  compose up -d idp
}

end_sessions() { # a restored database may bring back sessions that ended after the backup
  # (ADR 0098 point 10). Never fails the script: a rollback must still bring the portal back,
  # and a version before ADR 0098 step 2 lacks the command; the log says so.
  if offline python -m app.cli sessions end-all --reason restore >/dev/null; then
    log "sessions ended after the restore"
  else
    log "sessions could not be ended after the restore: run sessions end-all --reason restore"
  fi
}

put_back() { # put_back BACKUP IMAGE [PROXY_IMAGE]: restore the backup, run the images again
  local backup=$1 image=$2 proxy_image=${3:-}
  compose stop web worker
  # The restore runs with the pinned (newer) image, which knows `restore-db`; if that image is
  # too broken to run at all, the one we return to tries.
  if ! offline python -m app.cli restore-db "$backup"; then
    pin "$image" "$proxy_image"
    offline python -m app.cli restore-db "$backup" || return 1
  fi
  restore_idp "$backup" || return 1
  end_sessions
  switch_to "$image" "$proxy_image"
  healthy
}

resolve() { # resolve IMAGE VERSION: pull the release image and print its digest reference
  # From a bundle the image was loaded, and verified with the bundle, by bundle_fetch: its pin
  # is the tag.
  if [[ -n $UPDATE_SOURCE ]]; then
    printf '%s:%s\n' "$1" "$2"
    return 0
  fi
  docker pull -q "$1:$2" >/dev/null 2>&1 || return 1
  local digests
  digests=$(docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$1:$2") || return 1
  grep -m1 "^$1@sha256:" <<<"$digests"
}

verified() { # verified DIGEST: signed by this repository's release workflow (ADR 0006)
  [[ -z $UPDATE_SOURCE ]] || return 0 # bundle_fetch verified the whole bundle
  cosign verify "$1" \
    --certificate-identity-regexp "$CERT_IDENTITY_REGEXP" \
    --certificate-oidc-issuer "$OIDC_ISSUER" >/dev/null 2>&1
}

prune_images() { # remove our releases that neither run nor are kept for a restore
  # Never fails the script: the update itself has succeeded. `docker rmi` without -f refuses
  # an image a container still uses, which is the safety net if the pins and the host disagree.
  # Only the proxy's repository where the proxy runs: an installation without it never touches
  # that image (ADR 0064 step 2).
  local keep repositories=("$UPDATE_IMAGE") repository reference name
  keep=" $(pinned) $(pinned_proxy) "
  ((!PROXY)) || repositories+=("$UPDATE_PROXY_IMAGE")
  if [[ -f $STATE_FILE ]]; then
    keep+="$(state PREVIOUS_IMAGE) $(state PREVIOUS_PROXY_IMAGE) "
  fi
  # Images of a bundle are pinned by tag, so their tag is the name to keep.
  for repository in "${repositories[@]}"; do
    docker image ls --format '{{.Repository}}@{{.Digest}} {{.Repository}}:{{.Tag}}' \
      "$repository" 2>/dev/null \
      | while read -r reference name; do
        [[ $keep == *" $reference "* || $keep == *" $name "* ]] && continue
        # An image without a tag is removed by its digest.
        [[ $name == "$repository:<none>" ]] && name=$reference
        # Data from docker, never shell: only a well-formed reference of this repository.
        [[ $name =~ $IMAGE_RE && $name == "$repository"[:@]* ]] || continue
        docker rmi "$name" >/dev/null 2>&1 || log "could not remove $name"
      done \
      || log "could not list the images of $repository"
  done
}

bundle_fetch() { # bundle_fetch ID VERSION: unpack, verify and load the bundle; reports a refusal
  local code=0 stage="$STATE_DIR/bundle-$2"
  bundle_stage "$(bundle_file "$BUNDLE_DIR" "$2")" "$stage" "$CERT_IDENTITY_REGEXP" "$2" || code=$?
  if ((code == 0)); then
    bundle_load "$stage" "$UPDATE_IMAGE" "$UPDATE_PROXY_IMAGE" "$PROXY" || code=3
  fi
  if ((code == 0)); then
    bundle_publish_index "$stage" || log "could not copy the release index"
  fi
  rm -rf "$stage"
  case $code in
    0) return 0 ;;
    2) report "$1" failed image_not_found ;;
    3) report "$1" failed updater_error ;;
    *) report "$1" failed signature_invalid ;;
  esac
  return 1
}

# Announce the newest bundle in the source directory that is newer than every release announced
# before: its signed head is verified and its release index goes to the worker. An older bundle
# never replaces the index (a replay would bring back old support lines), and one that failed is
# not read again until its size changes (a web container that is down is retried, not rejected).
bundle_announce_newest() {
  local file version newest size stage="$STATE_DIR/bundle-announce"
  newest=$(find "$STATE_DIR" -maxdepth 1 -name 'announced-*' 2>/dev/null | sed 's|.*/announced-||' | sort -V | tail -n 1) || true
  while IFS= read -r file; do
    version=${file##*/openplanner-bundle-}
    version=${version%.tar}
    [[ $version =~ $STOP_RE ]] || continue
    if [[ -n $newest ]]; then
      [[ $version != "$newest" && $(printf '%s\n%s\n' "$newest" "$version" | sort -V | tail -n 1) == "$version" ]] || break
    fi
    size=$(wc -c <"$file" 2>/dev/null | tr -d ' ') || continue  # gone or unreadable: next one
    [[ $(cat "$STATE_DIR/rejected-$version" 2>/dev/null || true) != "$size" ]] || continue
    if bundle_announce "$file" "$stage" "$CERT_IDENTITY_REGEXP" \
      && [[ $(bundle_value "$stage" VERSION) == "$version" ]]; then
      # Verified. A web container that is down is a reason to try again next run, not to reject.
      if bundle_publish_index "$stage"; then
        : >"$STATE_DIR/announced-$version"
        log "announced release $version from its bundle"
      else
        log "the bundle for $version is verified, but the web container did not take its release index; trying again"
      fi
      break
    fi
    printf '%s' "$size" >"$STATE_DIR/rejected-$version"
    log "the bundle for $version could not be announced (not signed, or altered); it is read again when its size changes"
  done < <(find "$BUNDLE_DIR" -maxdepth 1 -name 'openplanner-bundle-*.tar' 2>/dev/null | sort -rV)
  rm -rf "$stage"
}

do_update() { # do_update ID TARGET FROM
  local id=$1 target=$2 from=$3 previous previous_proxy digest proxy_digest='' revision stop
  local backup="request-$1"
  previous=$(pinned)
  previous_proxy=$(pinned_proxy)
  step "$id" pulling
  if [[ -n $UPDATE_SOURCE ]]; then
    bundle_fetch "$id" "$target" || return 0
  fi
  if ! digest=$(resolve "$UPDATE_IMAGE" "$target") \
    || { ((PROXY)) && ! proxy_digest=$(resolve "$UPDATE_PROXY_IMAGE" "$target"); }; then
    report "$id" failed image_not_found
    return
  fi
  step "$id" verifying
  if ! verified "$digest" || { ((PROXY)) && ! verified "$proxy_digest"; }; then
    report "$id" failed signature_invalid
    return
  fi
  # ADR 0116 point 6: the new image's MIN_UPGRADE_FROM, read from its configuration (nothing
  # of it runs yet); the running application says whether this database is new enough.
  stop=$(docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$digest" 2>/dev/null \
    | sed -n 's/^MIN_UPGRADE_FROM=//p')
  # A stop applies only to a target above it (the stop itself is where older databases go
  # first), so a running version from before the check is never asked for a command it does
  # not have on the way to the stop.
  if [[ -n $stop ]] && { ! [[ $stop =~ $STOP_RE ]] \
    || { [[ $stop != "${target%%-*}" ]] \
      && [[ $(printf '%s\n%s\n' "$stop" "${target%%-*}" | sort -V | head -n 1) == "$stop" ]] \
      && ! app upgrade-path-check --image-version "$target" --stop "$stop" >/dev/null; }; }; then
    report "$id" failed upgrade_path_required
    return
  fi
  step "$id" backing_up
  revision=$(compose exec -T web alembic current 2>/dev/null | awk 'NR==1 {print $1}')
  if ! [[ $revision =~ $REVISION_RE && $previous =~ $IMAGE_RE ]] \
    || ! [[ -z $previous_proxy || $previous_proxy =~ $IMAGE_RE ]]; then
    report "$id" failed backup_failed
    return
  fi
  maintenance on update
  if ! app backup-db "$backup" >/dev/null || ! keep_idp "$backup"; then
    report "$id" failed backup_failed
    maintenance off
    return
  fi
  printf 'PREVIOUS_IMAGE=%s\nPREVIOUS_REVISION=%s\nPREVIOUS_VERSION=%s\nNEWER_IMAGE=%s\n' \
    "$previous" "$revision" "$from" "$digest" >"$STATE_FILE"
  printf 'PREVIOUS_PROXY_IMAGE=%s\nNEWER_PROXY_IMAGE=%s\n' "$previous_proxy" "$proxy_digest" \
    >>"$STATE_FILE"
  log "request $id: $from -> $target ($digest${proxy_digest:+, proxy $proxy_digest})"
  step "$id" starting
  switch_to "$digest" "$proxy_digest"
  if healthy; then
    report "$id" succeeded
    maintenance off
    prune_images
    return
  fi
  log "request $id: $target did not become healthy; rolling back"
  step "$id" rolling_back
  if put_back "$backup" "$previous" "$previous_proxy"; then
    report "$id" rolled_back health_check_failed
    maintenance off
  else
    report "$id" failed restore_failed
  fi
  rm -f "$STATE_FILE"
}

do_restore() { # do_restore ID TARGET
  local id=$1 target=$2 backup="request-$1-restore"
  local PREVIOUS_IMAGE PREVIOUS_REVISION PREVIOUS_VERSION NEWER_IMAGE
  local PREVIOUS_PROXY_IMAGE NEWER_PROXY_IMAGE
  if [[ ! -f $STATE_FILE ]]; then
    report "$id" failed updater_error
    return
  fi
  PREVIOUS_IMAGE=$(state PREVIOUS_IMAGE)
  PREVIOUS_REVISION=$(state PREVIOUS_REVISION)
  PREVIOUS_VERSION=$(state PREVIOUS_VERSION)
  NEWER_IMAGE=$(state NEWER_IMAGE)
  # Empty before ADR 0064 step 2, or when the previous version ran a locally built proxy.
  PREVIOUS_PROXY_IMAGE=$(state PREVIOUS_PROXY_IMAGE)
  NEWER_PROXY_IMAGE=$(state NEWER_PROXY_IMAGE)
  if [[ $PREVIOUS_VERSION != "$target" ]] \
    || ! [[ $PREVIOUS_IMAGE =~ $IMAGE_RE && $NEWER_IMAGE =~ $IMAGE_RE ]] \
    || ! [[ -z $PREVIOUS_PROXY_IMAGE || $PREVIOUS_PROXY_IMAGE =~ $IMAGE_RE ]] \
    || ! [[ -z $NEWER_PROXY_IMAGE || $NEWER_PROXY_IMAGE =~ $IMAGE_RE ]] \
    || ! [[ $PREVIOUS_REVISION =~ $REVISION_RE ]]; then
    report "$id" failed updater_error
    return
  fi
  step "$id" backing_up
  maintenance on restore
  if ! app backup-db "$backup" >/dev/null || ! keep_idp "$backup"; then
    report "$id" failed backup_failed
    maintenance off
    return
  fi
  step "$id" migrating
  compose stop web worker
  # The newer image knows its own migrations, so it takes the schema down.
  if ! offline alembic downgrade "$PREVIOUS_REVISION"; then
    switch_to "$NEWER_IMAGE" "$NEWER_PROXY_IMAGE"
    report "$id" failed migration_failed
    return
  fi
  log "request $id: back to $target ($PREVIOUS_IMAGE${PREVIOUS_PROXY_IMAGE:+, proxy $PREVIOUS_PROXY_IMAGE})"
  switch_to "$PREVIOUS_IMAGE" "$PREVIOUS_PROXY_IMAGE"
  # web was stopped for the downgrade, so the version we return to records this step.
  step "$id" starting
  if healthy; then
    report "$id" succeeded
    maintenance off
    rm -f "$STATE_FILE"
    prune_images
    return
  fi
  log "request $id: $target did not become healthy; returning to the newer version"
  step "$id" rolling_back
  pin "$NEWER_IMAGE" "$NEWER_PROXY_IMAGE"
  if put_back "$backup" "$NEWER_IMAGE" "$NEWER_PROXY_IMAGE"; then
    report "$id" rolled_back health_check_failed
    maintenance off
  else
    report "$id" failed restore_failed
  fi
}

main() {
  mkdir -p "$STATE_DIR"
  exec 9>"$STATE_DIR/lock"
  flock -n 9 || exit 0 # an update is still running
  if [[ ! -f $PIN_FILE ]]; then
    log "missing $PIN_FILE: pin the running image first (docs/runbook.md, Updates)"
    exit 1
  fi
  if tls_on; then
    PROXY=1
    SERVICES+=(proxy)
  fi
  if idp_db_on; then IDP_DB=1; fi
  app backup-db --prune >/dev/null || log "could not prune old backups"
  local claim id action target from
  claim=$(app update-claim) || { log "could not ask for requests"; exit 1; }
  if [[ -z $claim ]]; then
    # Nothing waits for the updater: the time to read the source directory (ADR 0116 point 11).
    [[ -z $UPDATE_SOURCE ]] || bundle_announce_newest
    exit 0
  fi
  read -r id action target from <<<"$claim"
  if ! [[ $id =~ ^[0-9]{1,9}$ ]]; then
    log "unexpected claim from the container; ignored"
    exit 1
  fi
  if ! [[ $target =~ $VERSION_RE && $from =~ $VERSION_RE ]]; then
    report "$id" failed updater_error
    exit 1
  fi
  trap 'report "$id" failed updater_error' ERR
  case $action in
    update) do_update "$id" "$target" "$from" ;;
    restore) do_restore "$id" "$target" ;;
    *) report "$id" failed updater_error ;;
  esac
}

main "$@"
