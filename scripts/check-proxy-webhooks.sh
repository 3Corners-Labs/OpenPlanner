# shellcheck shell=sh disable=SC2154 # resolve and peer are the sourcing script's
# Sourced by scripts/check-proxy.sh (it defines compose, fail, resolve, status_of and peer): what
# the bundled proxy does with /webhooks/* (ADR 0124 point 11). webhook_rule_checks runs in every
# pass; webhook_host_pass is pass 6, the webhooks on a host of their own with a list of networks.
# An answer the proxy made itself is told from one it passed on by its headers: it says
# `Server: Caddy` and has no `Via`, while what reverse_proxy hands on carries the upstream's Server
# and `Via: 1.0 Caddy`. (The security headers cannot tell them apart: the application sends the
# same ones, tied by a test.) Its answers carry the deny-by-default headers of the portal's own. A path no connection owns
# keeps the application out of the way.

made_by_proxy() { # made_by_proxy HEAD: whether the answer is the proxy's own, not passed on
  echo "$1" | grep -qi '^server: Caddy' && ! echo "$1" | grep -qi '^via:'
}

proxy_answered() { # proxy_answered HEAD: the proxy's own answer, with the deny-by-default headers
  made_by_proxy "$1" && echo "$1" | grep -qi "^content-security-policy: default-src 'none'"
}

in_logs() { # in_logs MARKER: how many lines of the proxy's two logs hold MARKER (ADR 0129 step 3)
  seen="$(compose logs proxy 2>&1 | grep -c "$1" || true)"
  # shellcheck disable=SC2016 # the Python is for the container's shell, not this one
  in_file="$(compose exec -T web python -c "
from pathlib import Path
from app.adapters.proxy_log import FileProxyLog
print(sum('$1' in line for line in FileProxyLog(Path('/srv/proxy-status')).tail(500)))")"
  echo $((seen + in_file))
}

webhook_rule_checks() { # webhook_rule_checks HOST: POST only, at most 64 KiB, nothing logged
  host=$1
  marker=checkproxywebhookbody0123
  for method in GET PUT DELETE; do
    # shellcheck disable=SC2086
    head="$(curl -sk $resolve --resolve "$host:18443:127.0.0.1" -D - -o /dev/null -X "$method" "https://$host:18443/webhooks/nothing" | tr -d '\r')"
    echo "$head" | head -n 1 | grep -q ' 405' || fail "$method /webhooks/ on $host is not refused with 405"
    proxy_answered "$head" || fail "the 405 of $method /webhooks/ on $host is not the proxy's"
  done
  head=""
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    # shellcheck disable=SC2086
    head="$(head -c 70000 /dev/zero | curl -sk $resolve --resolve "$host:18443:127.0.0.1" -D - -o /dev/null -X POST --data-binary @- "https://$host:18443/webhooks/nothing" | tr -d '\r')"
    echo "$head" | head -n 1 | grep -q ' 413' && break
  done
  echo "$head" | head -n 1 | grep -q ' 413' || fail "a webhook body over 64 KiB is not refused by the proxy"
  proxy_answered "$head" || fail "the 413 for a webhook body over 64 KiB is not the proxy's"
  # shellcheck disable=SC2086
  curl -sk $resolve --resolve "$host:18443:127.0.0.1" -o /dev/null -X POST -d "{\"$marker\":1}" "https://$host:18443/webhooks/nothing" || true
  [ "$(in_logs "$marker")" = "0" ] || fail "a webhook body reached a log of the proxy"
}

hooks="--resolve hooks.booking.test:18443:127.0.0.1"
hooks_head() { # hooks_head CURL_ARGS...: the answer of the webhook host, headers first, without CR
  # shellcheck disable=SC2086
  curl -sk $hooks -D - -o /dev/null "$@" | tr -d '\r'
}

wait_for_hooks() { # the certificate of the second name is obtained on first use
  for _ in $(seq 1 15); do
    hooks_head https://hooks.booking.test:18443/ | head -n 1 | grep -q ' 404' && return 0
    sleep 2
  done
  fail "the webhook host did not answer"
}

webhook_host_pass() { # pass 6: booking.test is the portal's name, hooks.booking.test the webhooks'
  # The list names a network this host is not in, so every call is refused with a 403 before the
  # application sees it; then it names this host's address (the proxy sees it as $peer, as in
  # trusted_edge_check) and the calls pass.
  export PROXY_WEBHOOK_BASE_URL=https://hooks.booking.test PROXY_WEBHOOK_NETWORKS=203.0.113.0/24
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
  wait_for_hooks
  head="$(hooks_head -X POST -d '{}' https://hooks.booking.test:18443/webhooks/webex)"
  echo "$head" | head -n 1 | grep -q ' 403' || fail "a call from outside WEBHOOK_PROXY_NETWORKS is not refused with 403"
  proxy_answered "$head" || fail "the 403 for a call from outside the list is not the proxy's"
  for path in / /admin/login /api/v1/instance; do
    head="$(hooks_head "https://hooks.booking.test:18443$path")"
    echo "$head" | head -n 1 | grep -q ' 404' || fail "the webhook host answers $path (not 404)"
    proxy_answered "$head" || fail "the webhook host's 404 for $path is not the proxy's"
  done
  # The two names share one listener: the portal must not be reachable by asking for its name over
  # the webhook name's handshake, nor the webhooks by the reverse (strict_sni_host).
  head="$(hooks_head -H 'Host: booking.test:18443' https://hooks.booking.test:18443/admin/login)"
  echo "$head" | head -n 1 | grep -q ' 421' || fail "the portal's name is served over the webhook name's handshake"
  made_by_proxy "$head" || fail "the 421 for the portal's name over the webhook handshake is not the proxy's"
  head="$(head_of -H 'Host: hooks.booking.test:18443' https://booking.test:18443/webhooks/webex)"
  echo "$head" | head -n 1 | grep -q ' 421' || fail "the webhook name is served over the portal's handshake"
  made_by_proxy "$head" || fail "the 421 for the webhook name over the portal's handshake is not the proxy's"
  head="$(head_of -X POST -d '{}' https://booking.test:18443/webhooks/webex)"
  echo "$head" | head -n 1 | grep -q ' 404' || fail "the portal's name still serves /webhooks/* beside a host of its own"
  proxy_answered "$head" || fail "the portal's 404 for /webhooks/* is not the proxy's"
  [ "$(status_of https://booking.test:18443/healthz)" = "200" ] || fail "the portal's name no longer serves the portal"
  head="$(curl -s -D - -o /dev/null -X POST -H 'Host: hooks.booking.test' http://127.0.0.1:18080/webhooks/webex | tr -d '\r')"
  echo "$head" | head -n 1 | grep -q ' 403' || fail "port 80 of the webhook host does not refuse /webhooks/* with 403"
  made_by_proxy "$head" || fail "the 403 on port 80 of the webhook host is not the proxy's"
  ! echo "$head" | grep -qi '^location:' || fail "port 80 of the webhook host answers with a Location header"
  export PROXY_WEBHOOK_NETWORKS="$peer"
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
  wait_for_hooks
  head="$(hooks_head -X POST -d '{}' https://hooks.booking.test:18443/webhooks/webex)"
  [ -n "$(echo "$head" | head -n 1)" ] || fail "a call from inside WEBHOOK_PROXY_NETWORKS got no answer"
  ! proxy_answered "$head" || fail "a call from inside WEBHOOK_PROXY_NETWORKS is answered by the proxy, not passed on"
  webhook_rule_checks hooks.booking.test
  unset PROXY_WEBHOOK_BASE_URL PROXY_WEBHOOK_NETWORKS
  echo "pass 6 ok: webhooks on a host of their own: the portal's name refuses them and cannot be asked for over the webhook name, the webhook host serves nothing else, calls from outside the list are refused before the application, POST only, 64 KiB, no body in a log"
}
