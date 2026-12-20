#!/bin/sh
# Start Caddy with one of four certificate sources (ADR 0030, ADR 0064, ADR 0070, ADR 0112), in
# this order of precedence:
#   operator files    TLS_CERT_FILE and TLS_KEY_FILE under /certs (proxy.env): Caddy serves the
#                     files and manages nothing; renewal is the operator's, and the portal's
#                     choice is ignored.
#   internal          TLS_INTERNAL=true (proxy.env): Caddy's own certificate authority issues and
#                     renews; the root certificate is copied to /internal-ca for the checks of
#                     the host and for download. The CA's key stays in /data. The portal's
#                     choice is ignored.
#   portal pair       the own certificate managed in the portal: its key made or imported on
#                     this host by web in /portal-certs (privkey.pem), the chain web places next
#                     to it (fullchain.pem) and serial, written last. A watcher reloads Caddy
#                     whenever serial changes: with the pair, or without it so ACME applies.
#   ACME (default)    TLS_DOMAIN and ACME_EMAIL; Caddy obtains and renews the certificate.
# The Caddyfile cannot branch, so the `tls` line of the https site comes from TLS_DIRECTIVE,
# which this script sets for `caddy run` and again for every `caddy reload`. Without a domain
# Caddy would serve plain HTTP on 8443, so a missing or incomplete setting stops the container.
# WEB_UPSTREAM (address:port) is where everything else goes: web's fixed address on edge, set in
# docker-compose.yml. IDP_UPSTREAM (address:port) adds the route /idp to the bundled identity
# provider (ADR 0112) at its fixed address, written by the installer; what the route lets through
# and keeps out is in idp.caddy (ADR 0126). A name is refused: this host's DNS may answer it
# while its container is down (ADR 0125 step 3); neither is optional, there is no fallback.
#
# The proxy's settings from the portal (ADR 0129 step 2) arrive as a document web writes next to
# the certificate pair (proxy-settings in /portal-certs): which of the host's trusted networks the
# proxy stops trusting, and shorter timeouts. The host's proxy.env is the floor: the portal can
# only narrow PROXY_TRUSTED_NETWORKS, shorten the PROXY_MAX_*_SECONDS and raise PROXY_MIN_WAF_MODE, and
# PROXY_PORTAL_LOCKED keeps a part to the host. The same watcher reloads Caddy when the document changes, in every
# certificate mode. A document that breaks a rule, or a reload Caddy refuses, leaves the last good
# configuration running. After every start and reload the proxy writes what it applied, and why
# not, to /proxy-status/state, which web reads for the portal; the volume is the proxy's alone.
set -eu

PORTAL_DIR=${TLS_PORTAL_DIR:-/portal-certs} # the volume's mount point (tests point it elsewhere)
INTERNAL_CA_DIR=${TLS_INTERNAL_CA_DIR:-/internal-ca}
CA_ROOT=${TLS_CA_ROOT:-/data/caddy/pki/authorities/local/root.crt}
POLL=${TLS_PORTAL_POLL_SECONDS:-10}
DOCUMENT="$PORTAL_DIR/proxy-settings" # the portal's proxy settings (ADR 0129 step 2)
STATUS_DIR=${PROXY_STATUS_DIR:-/proxy-status} # where the report for the portal goes
status_writable() { [ -d "$STATUS_DIR" ] && [ -w "$STATUS_DIR" ]; } # the report and proxy.log
CADDYFILE=/etc/caddy/Caddyfile
IDP_CADDYFILE=/etc/caddy/idp.caddy
WAF_CADDYFILE=/etc/caddy/waf.caddy

fail() { echo "$1" >&2; exit 1; }

[ -n "${TLS_DOMAIN:-}" ] || fail "TLS_DOMAIN is required"

# portal_serial: the fingerprint web wrote last, or nothing while the portal pair is absent.
portal_serial() {
  if [ -s "$PORTAL_DIR/serial" ] && [ -r "$PORTAL_DIR/fullchain.pem" ] \
    && [ -r "$PORTAL_DIR/privkey.pem" ]; then
    head -n 1 "$PORTAL_DIR/serial"
  fi
}

# directive_for SERIAL: the `tls` line for the portal pair, or none so ACME applies.
directive_for() {
  if [ -n "$1" ]; then
    echo "tls $PORTAL_DIR/fullchain.pem $PORTAL_DIR/privkey.pem"
  else
    echo ""
  fi
}

# publish_root: copy Caddy's root certificate (public) to the volume the checks read, once Caddy
# has made it. The authority's key is never copied.
publish_root() {
  caddy_pid=$$
  while kill -0 "$caddy_pid" 2>/dev/null; do
    if [ -s "$CA_ROOT" ]; then
      # Caddy keeps its root at mode 600; the copy is a public certificate.
      cp "$CA_ROOT" "$INTERNAL_CA_DIR/root.crt.tmp" \
        && chmod 644 "$INTERNAL_CA_DIR/root.crt.tmp" \
        && mv "$INTERNAL_CA_DIR/root.crt.tmp" "$INTERNAL_CA_DIR/root.crt"
      echo "internal CA root published to $INTERNAL_CA_DIR/root.crt"
      return 0
    fi
    sleep 2
  done
}

# upstream NAME VALUE: a numeric host and a port, four dotted numbers, a colon and a port (Caddy still refuses an
# impossible address or port). A name is refused, not just
# named: this host's DNS may answer it while its container is down, and what answers receives the
# traffic (ADR 0125 step 3, after the warning of step 2). The value goes into the Caddyfile, so
# anything else is refused too, and so is a value without a port, which Caddy would fail on later.
upstream() {
  case $2 in
    '' | *[!A-Za-z0-9.:_-]*) fail "$1 must be host:port" ;;
  esac
  # The port first, so that a numeric host with a named port gets the right message: at most one
  # colon, a host before it and digits after it.
  case $2 in
    :* | *: | *:*[!0-9]*) fail "$1 must be host:port" ;;
  esac
  upstream_host=${2%:*}
  case $upstream_host in
    *[!0-9.]*) fail "$1=$2 is a name, which this host's DNS may answer while its container is down; name its fixed address (docker-compose.yml, scripts/install.sh; ADR 0125)" ;;
    .* | *. | *..*) fail "$1 must be host:port" ;;
  esac
  case $2 in
    *:*) ;;
    *) fail "$1 must be host:port" ;;
  esac
  upstream_dots=$(printf '%s' "$upstream_host" | tr -cd '.')
  [ "${#upstream_dots}" -eq 3 ] || fail "$1 must be host:port"
}

# docker-compose.yml gives the proxy web's fixed address (ADR 0125 step 2). A checkout from
# before that sets none, and the image no longer finds web by its name (step 3, a minor after the
# release that carried step 2; ADR 0116: expand, then contract): update the checkout first.
[ -n "${WEB_UPSTREAM:-}" ] \
  || fail "WEB_UPSTREAM is required: the checkout's docker-compose.yml is older than this image; update it (docs/install.md, Upgrading)"
upstream WEB_UPSTREAM "$WEB_UPSTREAM"
export WEB_UPSTREAM

if [ -n "${IDP_UPSTREAM:-}" ]; then
  upstream IDP_UPSTREAM "$IDP_UPSTREAM"
  # The route and what it lets through live in idp.caddy (ADR 0126), which reads IDP_UPSTREAM
  # and hands the provider the visitor's address alone, as web gets it (ADR 0129).
  IDP_DIRECTIVE="import $IDP_CADDYFILE"
else
  IDP_DIRECTIVE=""
fi
export IDP_DIRECTIVE

# edge_networks NAME VALUE: the addresses in the list NAME (ADR 0129), comma or space separated,
# as one space-separated line: PROXY_TRUSTED_NETWORKS, the reverse proxies, WAFs and load
# balancers in front whose X-Forwarded-For names the visitor, PROXY_PROTOCOL_NETWORKS, the load
# balancers at layer 4 that send the PROXY protocol, and WEBHOOK_PROXY_NETWORKS (ADR 0124 point
# 11), the sources a webhook may come from. Only addresses and CIDR ranges, at most 32, and never
# a range of length 0: it matches every address, which would let any visitor choose theirs, or
# make a list of nothing. Caddy itself refuses a malformed address.
edge_networks() {
  ranges=$(printf '%s' "$2" | tr ',\t\n' '   ')
  count=0
  for range in $ranges; do
    case $range in
      *[!0-9A-Fa-f.:/]* | /* | */*/* | */) fail "$1: $range is not an IP address or CIDR range" ;;
    esac
    case $range in
      */*)
        prefix=${range##*/}
        # A prefix length is digits, at most 3 and at most 128; anything else is no range at all.
        case $prefix in
          *[!0-9]* | ????*) fail "$1: $range is not an IP address or CIDR range" ;;
        esac
        [ "$prefix" -le 128 ] || fail "$1: $range is not an IP address or CIDR range"
        [ "$prefix" -gt 0 ] \
          || fail "$1: $range matches every address; name the networks you mean"
        ;;
    esac
    count=$((count + 1))
  done
  [ "$count" -le 32 ] || fail "$1: at most 32 entries, $count given"
  printf '%s' "$ranges" | tr -s ' ' | sed 's/^ //; s/ $//'
}

HOST_NETWORKS=$(edge_networks PROXY_TRUSTED_NETWORKS "${PROXY_TRUSTED_NETWORKS:-}")
[ -z "$HOST_NETWORKS" ] \
  || echo "visitor's address taken from X-Forwarded-For of: $HOST_NETWORKS (right to left, ADR 0129)"
# ADR 0129 step 2b: from these peers the visitor's address is the one their PROXY protocol header
# names; a header from any other address refuses the connection. The host's alone (class B): the
# portal shows it and cannot change it.
PROTOCOL_NETWORKS=$(edge_networks PROXY_PROTOCOL_NETWORKS "${PROXY_PROTOCOL_NETWORKS:-}")
[ -z "$PROTOCOL_NETWORKS" ] \
  || echo "visitor's address taken from the PROXY protocol header of: $PROTOCOL_NETWORKS (ADR 0129)"
# Caddy's proxy_protocol reads only CIDR ranges: a single address becomes its /32 or /128.
PROTOCOL_ALLOW=""
for range in $PROTOCOL_NETWORKS; do
  case $range in
    */*) ;;
    *:*) range="$range/128" ;;
    *) range="$range/32" ;;
  esac
  PROTOCOL_ALLOW="${PROTOCOL_ALLOW:+$PROTOCOL_ALLOW }$range"
done

# ADR 0124 point 11, the rule for /webhooks/* (the Caddyfile's webhook_rules). With
# WEBHOOK_PROXY_NETWORKS only calls from those networks pass; the rest is refused with a 403
# before the application sees them. It is the host's alone (class B): a protection is not
# switched off from the portal, and the application keeps its own lists per connection.
WEBHOOK_NETWORKS=$(edge_networks WEBHOOK_PROXY_NETWORKS "${WEBHOOK_PROXY_NETWORKS:-}")
if [ -n "$WEBHOOK_NETWORKS" ]; then
  echo "webhook calls admitted from: $WEBHOOK_NETWORKS only (ADR 0124)"
  export WEBHOOK_NETWORKS
elif [ -n "$(printf '%s' "${WEBHOOK_PROXY_NETWORKS:-}" | tr -d ' \t\n')" ]; then
  fail "WEBHOOK_PROXY_NETWORKS: names no address; an empty list would admit every source"
fi

# webhook_host URL: the host of WEBHOOK_BASE_URL, which must be the application's setting of the
# same name (proxy.env repeats it: the proxy never reads the application's). An https address
# with a name and nothing else (no port, no user, no path): the host goes into the Caddyfile.
webhook_host() {
  case $1 in
    https://*) ;;
    *) fail "WEBHOOK_BASE_URL must be an https address (https://hooks.example.nl)" ;;
  esac
  rest=${1#https://}
  host=${rest%%/*}
  [ "$host" = "$rest" ] || [ "${rest#*/}" = "" ] \
    || fail "WEBHOOK_BASE_URL must be a host name without a path"
  case $host in
    '' | .* | *. | *[!A-Za-z0-9.-]* | *..*) fail "WEBHOOK_BASE_URL needs a host name" ;;
    *.*) ;;
    *) fail "WEBHOOK_BASE_URL needs a host name with a dot" ;;
  esac
  printf '%s' "$host" | tr '[:upper:]' '[:lower:]'
}

# A host of its own (not the portal's name): it serves /webhooks/* and nothing else, and the
# portal's name answers /webhooks/* with 404, so the portal can stay on an internal name while
# only the webhook name faces the internet (ADR 0124 point 11). Otherwise the one name serves both.
WEBHOOK_HOST=""
if [ -n "${WEBHOOK_BASE_URL:-}" ]; then
  WEBHOOK_HOST=$(webhook_host "$WEBHOOK_BASE_URL")
  [ "$WEBHOOK_HOST" != "$(printf '%s' "$TLS_DOMAIN" | tr '[:upper:]' '[:lower:]')" ] || WEBHOOK_HOST=""
fi
if [ -n "$WEBHOOK_HOST" ]; then
  echo "webhooks served on their own name $WEBHOOK_HOST; $TLS_DOMAIN answers /webhooks/* with 404 (ADR 0124)"
  WEBHOOK_SITE_DIRECTIVE="import /etc/caddy/webhooks-site.caddy"
  WEBHOOK_MAIN_RULE="error 404"
  HTTP_SITE_ADDRESSES="http://$TLS_DOMAIN:8080, http://$WEBHOOK_HOST:8080"
else
  WEBHOOK_SITE_DIRECTIVE=""
  WEBHOOK_MAIN_RULE="import webhook_rules"
  HTTP_SITE_ADDRESSES="http://$TLS_DOMAIN:8080"
fi
export WEBHOOK_HOST WEBHOOK_SITE_DIRECTIVE WEBHOOK_MAIN_RULE HTTP_SITE_ADDRESSES

# seconds VALUE MIN: whether VALUE is a whole number of seconds from MIN to 3600.
seconds() {
  case $1 in '' | *[!0-9]*) return 1 ;; esac
  [ "$1" -ge "$2" ] && [ "$1" -le 3600 ]
}

# host_seconds NAME VALUE MIN: refuse to start unless the host's longest timeout is whole seconds.
host_seconds() {
  seconds "$2" "$3" || fail "$1 must be whole seconds from $3 to 3600"
}

# The longest each timeout may be: the host's floor, which the portal can only shorten. The
# minimums are those of the portal's bounds (app/domain/settings_registry.py; a test ties them).
MAX_READ_HEADER=${PROXY_MAX_READ_HEADER_SECONDS:-10}
MAX_READ_BODY=${PROXY_MAX_READ_BODY_SECONDS:-30}
MAX_WRITE=${PROXY_MAX_WRITE_SECONDS:-60}
MAX_IDLE=${PROXY_MAX_IDLE_SECONDS:-120}
host_seconds PROXY_MAX_READ_HEADER_SECONDS "$MAX_READ_HEADER" 2
host_seconds PROXY_MAX_READ_BODY_SECONDS "$MAX_READ_BODY" 10
host_seconds PROXY_MAX_WRITE_SECONDS "$MAX_WRITE" 10
host_seconds PROXY_MAX_IDLE_SECONDS "$MAX_IDLE" 10

# The WAF (ADR 0129 step 4): off, detect (findings logged, nothing refused) or block. The host's
# PROXY_MIN_WAF_MODE is the floor; the portal can raise it to block, never lower it (ADR 0042).
WAF_FLOOR=${PROXY_MIN_WAF_MODE:-detect}
case $WAF_FLOOR in
  off | detect | block) ;;
  *) fail "PROXY_MIN_WAF_MODE must be off, detect or block" ;;
esac

# waf_rank MODE: the mode's strength, so the stronger of two can be taken.
waf_rank() {
  case $1 in
    block) echo 2 ;;
    detect) echo 1 ;;
    *) echo 0 ;;
  esac
}

# What the host keeps to itself: the proxy then ignores the portal's value for it.
LOCKED=$(printf '%s' "${PROXY_PORTAL_LOCKED:-}" | tr ',\t\n' '   ')
for lock in $LOCKED; do
  case $lock in
    networks | timeouts | waf | all) ;;
    *) fail "PROXY_PORTAL_LOCKED: $lock is not networks, timeouts, waf or all" ;;
  esac
done

# locked PART: whether the host locks PART (networks, timeouts or waf) of the portal's settings.
locked() {
  for lock in $LOCKED; do
    if [ "$lock" = "$1" ] || [ "$lock" = all ]; then return 0; fi
  done
  return 1
}

# document_serial: the serial of the portal's document (hex only), or nothing without one.
document_serial() {
  if [ -f "$DOCUMENT" ]; then
    sed -n 's/^serial=\([0-9a-f]*\)$/\1/p' "$DOCUMENT" | head -n 1
  fi
}

# read_document: the portal's values as d_*; returns 1 with REFUSED naming the line that breaks a
# rule. Only known lines with plain values pass, so nothing in the document reaches the Caddyfile
# but numbers and addresses. A line this image does not know (a later step's) is ignored.
read_document() {
  d_untrusted="" d_read_header="" d_read_body="" d_write="" d_idle="" d_waf="" REFUSED=""
  [ -f "$DOCUMENT" ] || return 0
  version="" serial=""
  while IFS= read -r line || [ -n "$line" ]; do
    case $line in
      '' | '#'*) continue ;;
      *=*) ;;
      *) REFUSED=format && return 1 ;;
    esac
    key=${line%%=*}
    value=${line#*=}
    case $key in
      version) version=$value ;;
      serial) serial=$value ;;
      untrusted_networks)
        case $value in *[!0-9A-Fa-f.:/\ ]*) REFUSED=$key && return 1 ;; esac
        d_untrusted=$value
        ;;
      read_header_timeout) seconds "$value" 2 || { REFUSED=$key && return 1; } && d_read_header=$value ;;
      read_body_timeout) seconds "$value" 10 || { REFUSED=$key && return 1; } && d_read_body=$value ;;
      write_timeout) seconds "$value" 10 || { REFUSED=$key && return 1; } && d_write=$value ;;
      idle_timeout) seconds "$value" 10 || { REFUSED=$key && return 1; } && d_idle=$value ;;
      # The portal can only raise the WAF's mode, so off is no value it can send.
      waf_mode)
        case $value in detect | block) d_waf=$value ;; *) REFUSED=$key && return 1 ;; esac
        ;;
      *) echo "proxy settings: $key is not known to this image; ignored" >&2 ;;
    esac
  done <"$DOCUMENT"
  [ "$version" = 1 ] || { REFUSED=version && return 1; }
  case $serial in '' | *[!0-9a-f]*) REFUSED=serial && return 1 ;; esac
}

# load_document: make the portal's document the candidate (c_*); returns 1 when it is refused.
load_document() {
  SEEN=$(document_serial)
  if read_document; then
    c_untrusted=$d_untrusted c_read_header=$d_read_header c_read_body=$d_read_body
    c_write=$d_write c_idle=$d_idle c_waf=$d_waf
    return 0
  fi
  echo "proxy settings from the portal refused ($REFUSED); the last good ones stay" >&2
  return 1
}

# keep_candidate: the candidate ran; it is now the last good configuration.
keep_candidate() {
  g_untrusted=$c_untrusted g_read_header=$c_read_header g_read_body=$c_read_body
  g_write=$c_write g_idle=$c_idle g_waf=$c_waf APPLIED=$SEEN
}

# use_good: the last good configuration becomes the candidate again, and is rendered.
use_good() {
  c_untrusted=$g_untrusted c_read_header=$g_read_header c_read_body=$g_read_body
  c_write=$g_write c_idle=$g_idle c_waf=$g_waf
  render
}

# render: export what the Caddyfile reads for the candidate, within the host's floor.
render() {
  EFFECTIVE_NETWORKS=$HOST_NETWORKS
  if [ -n "$c_untrusted" ] && ! locked networks; then
    EFFECTIVE_NETWORKS=""
    for entry in $HOST_NETWORKS; do
      keep=yes
      for gone in $c_untrusted; do
        if [ "$entry" = "$gone" ]; then keep=no; fi
      done
      if [ "$keep" = yes ]; then EFFECTIVE_NETWORKS="$EFFECTIVE_NETWORKS $entry"; fi
    done
    EFFECTIVE_NETWORKS=${EFFECTIVE_NETWORKS# }
  fi
  if [ -n "$EFFECTIVE_NETWORKS" ]; then
    TRUSTED_PROXIES_DIRECTIVE="trusted_proxies static $EFFECTIVE_NETWORKS
		trusted_proxies_strict"
  else
    TRUSTED_PROXIES_DIRECTIVE=""
  fi
  # Each timeout: the host's longest, or the portal's when it is shorter and not locked.
  R_READ_HEADER=$MAX_READ_HEADER R_READ_BODY=$MAX_READ_BODY R_WRITE=$MAX_WRITE R_IDLE=$MAX_IDLE
  if ! locked timeouts; then
    if [ -n "$c_read_header" ] && [ "$c_read_header" -lt "$MAX_READ_HEADER" ]; then R_READ_HEADER=$c_read_header; fi
    if [ -n "$c_read_body" ] && [ "$c_read_body" -lt "$MAX_READ_BODY" ]; then R_READ_BODY=$c_read_body; fi
    if [ -n "$c_write" ] && [ "$c_write" -lt "$MAX_WRITE" ]; then R_WRITE=$c_write; fi
    if [ -n "$c_idle" ] && [ "$c_idle" -lt "$MAX_IDLE" ]; then R_IDLE=$c_idle; fi
  fi
  # The PROXY protocol header comes before the request's headers: it gets the same time.
  if [ -n "$PROTOCOL_NETWORKS" ]; then
    PROXY_PROTOCOL_DIRECTIVE="listener_wrappers {
			proxy_protocol {
				timeout ${R_READ_HEADER}s
				allow $PROTOCOL_ALLOW
				fallback_policy reject
			}
			tls
		}"
  else
    PROXY_PROTOCOL_DIRECTIVE=""
  fi
  READ_HEADER_TIMEOUT="${R_READ_HEADER}s" READ_BODY_TIMEOUT="${R_READ_BODY}s"
  WRITE_TIMEOUT="${R_WRITE}s" IDLE_TIMEOUT="${R_IDLE}s"
  # The WAF's mode: the host's floor, or the portal's when it is stronger and not locked.
  R_WAF=$WAF_FLOOR
  if [ -n "$c_waf" ] && ! locked waf && [ "$(waf_rank "$c_waf")" -gt "$(waf_rank "$WAF_FLOOR")" ]; then
    R_WAF=$c_waf
  fi
  case $R_WAF in
    block) WAF_DIRECTIVE="import $WAF_CADDYFILE On" ;;
    detect) WAF_DIRECTIVE="import $WAF_CADDYFILE DetectionOnly" ;;
    *) WAF_DIRECTIVE="" ;;
  esac
  export TRUSTED_PROXIES_DIRECTIVE PROXY_PROTOCOL_DIRECTIVE READ_HEADER_TIMEOUT READ_BODY_TIMEOUT WRITE_TIMEOUT IDLE_TIMEOUT WAF_DIRECTIVE
}

# report RESULT REASON: what the proxy runs with, and why not the portal's, for the portal.
report() {
  status_writable || return 0
  locks=""
  if locked networks; then locks="networks"; fi
  if locked timeouts; then locks="${locks:+$locks }timeouts"; fi
  if locked waf; then locks="${locks:+$locks }waf"; fi
  {
    echo "version=1"
    echo "written_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "result=$1"
    echo "reason=$2"
    echo "seen=$SEEN"
    echo "applied=$APPLIED"
    echo "host_networks=$HOST_NETWORKS"
    echo "trusted_networks=$EFFECTIVE_NETWORKS"
    echo "proxy_protocol_networks=$PROTOCOL_NETWORKS"
    echo "locked=$locks"
    echo "read_header_timeout=$R_READ_HEADER"
    echo "read_header_timeout_max=$MAX_READ_HEADER"
    echo "read_body_timeout=$R_READ_BODY"
    echo "read_body_timeout_max=$MAX_READ_BODY"
    echo "write_timeout=$R_WRITE"
    echo "write_timeout_max=$MAX_WRITE"
    echo "idle_timeout=$R_IDLE"
    echo "idle_timeout_max=$MAX_IDLE"
    echo "waf_mode=$R_WAF"
    echo "waf_mode_floor=$WAF_FLOOR"
  } >"$STATUS_DIR/state.tmp" && mv "$STATUS_DIR/state.tmp" "$STATUS_DIR/state"
  case $1 in
    applied) log_line info entrypoint "the proxy settings from the portal were applied" ;;
    refused) log_line warn proxy.refused "the proxy settings from the portal were refused ($2); the last good ones stay" ;;
    reload_failed) log_line error entrypoint "Caddy refused the new configuration; the last good one stays" ;;
    *) log_line info entrypoint "the proxy started with the host's settings" ;;
  esac
}

# log_line LEVEL LOGGER MESSAGE: one JSON line in proxy.log on the proxy's volume, next to
# Caddy's own (ADR 0129 step 3); OpenPlanner's worker forwards it, masked, to the system and
# security logs. MESSAGE is this script's own text; control characters, quotes and backslashes
# are taken out or escaped, so the line stays one JSON object.
log_line() {
  status_writable || return 0
  text=$(printf '%s' "$3" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g')
  # A line that cannot be written is lost, never the start or the watcher (set -e).
  { printf '{"level":"%s","ts":%s,"logger":"%s","msg":"%s"}\n' "$1" "$(date +%s)" "$2" "$text" \
    >>"$STATUS_DIR/proxy.log"; } 2>/dev/null || true
}

# watch CERT: every POLL seconds, reload Caddy when the portal's document or (unless CERT is -)
# the portal certificate's serial changed; ends with Caddy (the process this shell becomes with
# `exec` below keeps its PID). A refused document or a failed reload keeps the last good.
watch() {
  applied_cert=$1
  caddy_pid=$$
  while sleep "$POLL"; do
    kill -0 "$caddy_pid" 2>/dev/null || exit 0
    cert_changed=no
    if [ "$applied_cert" != - ]; then
      current=$(portal_serial)
      if [ "$current" != "$applied_cert" ]; then cert_changed=yes; fi
    fi
    candidate=no
    if [ "$(document_serial)" != "$SEEN" ]; then
      if load_document; then candidate=yes; else report refused "$REFUSED"; fi
    fi
    [ "$cert_changed" = yes ] || [ "$candidate" = yes ] || continue
    if [ "$candidate" = yes ]; then render; else use_good; fi
    if [ "$cert_changed" = yes ]; then
      TLS_DIRECTIVE=$(directive_for "$current")
      export TLS_DIRECTIVE
    fi
    if caddy reload --config "$CADDYFILE" --adapter caddyfile; then
      if [ "$cert_changed" = yes ]; then
        applied_cert=$current
        if [ -n "$current" ]; then
          echo "portal certificate $current applied; renewal is the portal's"
        else
          echo "portal certificate withdrawn; back to ACME"
        fi
      fi
      if [ "$candidate" = yes ]; then
        keep_candidate
        report applied ""
        echo "proxy settings from the portal applied: trusted ${EFFECTIVE_NETWORKS:-none}"
      fi
    else
      if [ "$cert_changed" = yes ]; then
        echo "reload for the portal certificate failed; the previous one stays" >&2
      fi
      if [ "$candidate" = yes ]; then
        echo "reload for the proxy settings failed; the last good ones stay" >&2
        use_good
        report reload_failed ""
      fi
    fi
  done
}

# The portal's settings at start: a refused document starts with the host's own (nothing is
# good yet but the host's), and the report says why.
g_untrusted="" g_read_header="" g_read_body="" g_write="" g_idle="" g_waf=""
SEEN="" APPLIED="" RESULT=none REASON=""
if [ -f "$DOCUMENT" ]; then
  if load_document; then
    keep_candidate
    RESULT=applied
  else
    RESULT=refused REASON=$REFUSED
  fi
fi
use_good
status_writable \
  || echo "warning: $STATUS_DIR is not writable by uid 10001; the portal sees no report (volume proxy-status, docker-compose.yml)" >&2
# ADR 0129 step 3: Caddy's own lines also go, as JSON, to proxy.log on that volume.
if status_writable; then
  PROXY_LOG_DIRECTIVE="log openplanner {
		output file $STATUS_DIR/proxy.log {
			roll_size 1MiB
			roll_keep 2
		}
		format waf_finding
		level INFO
		exclude http.log.access
	}"
else
  PROXY_LOG_DIRECTIVE=""
fi
export PROXY_LOG_DIRECTIVE
report "$RESULT" "$REASON"

if [ -n "${TLS_CERT_FILE:-}" ] || [ -n "${TLS_KEY_FILE:-}" ]; then
  [ -n "${TLS_CERT_FILE:-}" ] && [ -n "${TLS_KEY_FILE:-}" ] \
    || fail "TLS_CERT_FILE and TLS_KEY_FILE go together"
  for file in "$TLS_CERT_FILE" "$TLS_KEY_FILE"; do
    [ -r "$file" ] || fail "$file is missing or not readable by uid 10001"
  done
  export TLS_DIRECTIVE="tls $TLS_CERT_FILE $TLS_KEY_FILE"
  echo "own certificate from $TLS_CERT_FILE: renewal is yours; restart the proxy after replacing it"
  watch - &
elif [ "${TLS_INTERNAL:-}" = true ]; then
  [ -w "$INTERNAL_CA_DIR" ] || fail "$INTERNAL_CA_DIR is not writable by uid 10001 (volume internal-ca)"
  export TLS_DIRECTIVE="tls internal"
  publish_root &
  echo "internal certificate authority: browsers trust it once its root is installed (ADR 0112)"
  watch - &
else
  [ -n "${ACME_EMAIL:-}" ] \
    || fail "ACME_EMAIL is required (or TLS_CERT_FILE and TLS_KEY_FILE for an own certificate)"
  serial=$(portal_serial)
  TLS_DIRECTIVE=$(directive_for "$serial")
  export TLS_DIRECTIVE
  [ -z "$serial" ] || echo "portal certificate $serial from $PORTAL_DIR; renewal is the portal's"
  watch "$serial" &
fi
exec caddy run --config "$CADDYFILE" --adapter caddyfile
