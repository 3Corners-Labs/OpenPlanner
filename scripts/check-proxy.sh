#!/usr/bin/env sh
# Start the compose stack with --profile tls against Pebble, Let's Encrypt's test ACME CA, and
# check what ADR 0030, ADR 0064 and ADR 0070 promise: a certificate is obtained without manual
# steps, port 80 redirects browser paths and refuses machine paths (/api, /webhooks) with 403,
# the proxy passes only what the app should see (TRACE, /static/, no-store on HTML), public form bodies are capped, the proxy runs as non-root; the
# standards of ADR 0086 hold (TLS 1.2 and 1.3 only with AEAD suites, HSTS of at least a year and
# none on port 80, and the app's round trip through the proxy is `ok`, or `proxy_not_trusted` with
# a wrong FORWARDED_ALLOW_IPS); a forged X-Forwarded-For/-Proto/-Host from the visitor is replaced
# by the proxy before it reaches web (ASVS V4.1.3, V15.3.4; read from the wire), and from a trusted
# edge (PROXY_TRUSTED_NETWORKS, ADR 0129) web gets the visitor's address, read right to left, even
# when the visitor added one of their own; a visitor over
# IPv6 reaches web with their own address, not one the whole of IPv6 shares (the dual-stack edge
# network of docker-compose.yml); a
# pair handed over through the portal-certs volume is served within the poll interval and ACME
# applies again when it is withdrawn; then the same proxy serves an own certificate from files and
# one issued by its internal authority (ADR 0112; the root is published, trusted by `tls-check`),
# and `tls-check` from the web container reads either certificate and judges it. The /idp route
# of ADR 0126 is proven twice: in pass 3 against a probe that answers like a hostile provider
# (only the login passes, the portal's cookies stay out, nothing in an answer acts on the whole
# origin) and in pass 5 against the Keycloak image docker-compose.yml pins (what a browser needs
# loads, the admin console and realm master do not, the console works on the loopback, the staff
# directory's calls work). Pass 6 puts the webhooks on a host of their own, with a list of networks
# (ADR 0124 point 11: POST only, at most 64 KiB, nothing logged, the portal's name refuses them).
# Pass 4 shows that every hop on the host goes to a fixed address and
# fails closed while its container is down, even when an impostor answers the container's name as
# the host's DNS could (ADR 0125 step 2).
# Used by CI and by `make proxy-check`. Needs docker with compose v2, bash, curl and openssl.
set -eu

project=openplanner-proxy-check
certs="$(mktemp -d)"
keycloak_dir="$certs/keycloak" # the realm of pass 5, rendered for this check's address
# A visitor over IPv6 (ipv6_client_check): the proxy is also published on the gateway address of
# a probe network made below, without masquerading, so a request from that address keeps it.
probe6_network=$project-ipv6
probe6_subnet=fdf2:d3f5:96ab:1::/64
probe6=fdf2:d3f5:96ab:1::1
standins="" # pass 4 layers deploy/proxy/compose.standins.yml: stand-ins for idp and idp-db
compose() {
  # Both profiles of the bundled provider: `compose down -v` (cleanup) leaves a service whose
  # profile is not active, and pass 4 starts idp-db, pass 5 Keycloak.
  # shellcheck disable=SC2086 # the overlay's option and path are two words, or none
  PEBBLE_CERTS="$certs" PROBE6_ADDRESS="$probe6" KEYCLOAK_CHECK_DIR="$keycloak_dir" docker compose \
    -p "$project" -f docker-compose.yml -f deploy/proxy/compose.pebble.yml \
    ${standins:+-f $standins} --profile tls --profile idp --profile idp-db "$@"
}
cleanup() {
  # The probe of pass 3 and the impostors of pass 4 first: a network with a container attached
  # cannot be removed.
  docker rm -f "$project-idp-probe" >/dev/null 2>&1 || true
  for name in idp idp-db web; do docker rm -f "$project-impostor-$name" >/dev/null 2>&1 || true; done
  compose down -v >/dev/null 2>&1 || true
  docker network rm "$probe6_network" >/dev/null 2>&1 || true
  rm -rf "$certs"
}
trap cleanup EXIT
docker network rm "$probe6_network" >/dev/null 2>&1 || true # left by an interrupted run
docker network create --ipv6 --subnet "$probe6_subnet" --gateway "$probe6" \
  -o com.docker.network.bridge.enable_ip_masquerade=false "$probe6_network" >/dev/null

# One source for the Pebble version: the compose overlay, which Renovate updates (ADR 0051).
pebble_image="$(sed -n 's|^ *image: *\(ghcr.io/letsencrypt/pebble:[^ ]*\)$|\1|p' deploy/proxy/compose.pebble.yml)"
[ -n "$pebble_image" ] || { echo "no Pebble image in deploy/proxy/compose.pebble.yml" >&2; exit 1; }
pebble_container="$(docker create "$pebble_image")"
docker cp "$pebble_container:/test/certs/pebble.minica.pem" "$certs/"
docker rm "$pebble_container" >/dev/null
# The proxy runs as uid 10001: mktemp -d makes a 0700 directory it could not enter on Linux.
chmod 755 "$certs"
chmod 644 "$certs/pebble.minica.pem"

resolve="--resolve booking.test:18443:127.0.0.1"
fail() { echo "proxy check failed: $1" >&2; compose logs proxy >&2; exit 1; }

# The webhook rule of ADR 0124 point 11: the assertions for every pass and pass 6.
# shellcheck source=scripts/check-proxy-webhooks.sh
. scripts/check-proxy-webhooks.sh

wait_for_proxy() {
  for _ in $(seq 1 30); do
    # shellcheck disable=SC2086
    if curl -sk $resolve -o /dev/null https://booking.test:18443/healthz; then return 0; fi
    sleep 2
  done
  fail "the proxy did not answer on 18443"
}

issuer() { # issuer: the issuer line of the served certificate
  # shellcheck disable=SC2086
  curl -skv $resolve -o /dev/null https://booking.test:18443/healthz 2>&1 | grep 'issuer:' || true
}

oversized_post() { # oversized_post: the status of a 100 kB form post, 413 when the proxy refuses it
  # The proxy answers 413 once it has read more than its limit (64 kB). The app does not read
  # the body of a post to /g/x and answers 405 at once, so when that answer reaches the proxy
  # before the proxy has read the limit, the client sees the 405: a race, not a missing limit.
  # Without the limit every attempt would see 405, so one 413 in ten attempts proves it.
  status=""
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    # shellcheck disable=SC2086
    status="$(head -c 100000 /dev/zero | curl -sk $resolve -o /dev/null -w '%{http_code}' -X POST --data-binary @- https://booking.test:18443/g/x)"
    [ "$status" = "413" ] && break
  done
  printf '%s' "$status"
}

status_of() { # status_of CURL_ARGS...: the HTTP status code of a request through the proxy
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null -w '%{http_code}' "$@"
}

head_of() { # head_of CURL_ARGS...: the response headers of a request through the proxy, without CR
  # shellcheck disable=SC2086
  curl -sk $resolve -D - -o /dev/null "$@" | tr -d '\r'
}

machine_paths_check() { # port 80 refuses machine paths without a Location header (ASVS V4.1.2)
  for path in /api/agent/v1/oauth/token /api/v1/widget/x /webhooks/x; do
    for method in GET POST; do
      head="$(curl -s -D - -o /dev/null -X "$method" -H 'Host: booking.test' "http://127.0.0.1:18080$path")"
      echo "$head" | head -n 1 | grep -q ' 403' || fail "port 80 $method $path is not refused with 403"
      ! echo "$head" | grep -qi '^location:' || fail "port 80 $method $path answers with a Location header"
    done
  done
}

https_edge_checks() { # what the proxy lets through on 443: TRACE, static directory, caching of HTML
  [ "$(status_of -X TRACE https://booking.test:18443/g/x)" = "405" ] || fail "TRACE is not answered with 405"
  [ "$(status_of https://booking.test:18443/static/)" = "404" ] || fail "/static/ lists or serves a directory"
  for path in /b/x /admin/login; do # /admin itself only redirects; the login page is its HTML
    head_of "https://booking.test:18443$path" | grep -qi '^cache-control:.*no-store' \
      || fail "$path is not marked Cache-Control: no-store"
  done
}

tls_negotiated() { # tls_negotiated OPENSSL_ARGS...: "TLSv1.3 <cipher>", or "(NONE) ..." when refused
  # `New, TLSv1.3, Cipher is TLS_AES_256_GCM_SHA384` is printed by OpenSSL and LibreSSL alike; a
  # refused handshake prints `New, (NONE), Cipher is (NONE)`. SECLEVEL=0 lets the client offer
  # TLS 1.0/1.1 at all, so a refusal is the server's.
  openssl s_client -connect 127.0.0.1:18443 -servername booking.test -cipher 'ALL:@SECLEVEL=0' \
    "$@" </dev/null 2>&1 | sed -n 's/^New, \([^,]*\), Cipher is \(.*\)$/\1 \2/p' | head -n 1
}

tls_version_checks() { # NCSC TLS guidelines (ADR 0086): TLS 1.2 and 1.3 only, AEAD suites
  for flag in -tls1 -tls1_1; do
    openssl s_client -help 2>&1 | grep -q -- "$flag" \
      || fail "this openssl cannot offer $flag, so a refusal could not be told from a missing client"
    refused="$(tls_negotiated "$flag")"
    case "$refused" in "(NONE)"*|"") ;; *) fail "the proxy accepted $flag ($refused)" ;; esac
  done
  # The positive controls: the same client works on 1.2 and 1.3, so the refusals above are real.
  tls12="$(tls_negotiated -tls1_2)"
  tls13="$(tls_negotiated -tls1_3)"
  case "$tls12" in TLSv1.2*) ;; *) fail "TLS 1.2 is not accepted ($tls12)" ;; esac
  case "$tls13" in TLSv1.3*) ;; *) fail "TLS 1.3 is not accepted ($tls13)" ;; esac
  # TLS 1.3 suites are all AEAD; for 1.2 the negotiated suite must be GCM or ChaCha20-Poly1305.
  echo "$tls12" | grep -Eq 'GCM|CHACHA20' || fail "TLS 1.2 negotiated a suite that is not AEAD ($tls12)"
}

hsts_checks() { # Forum Standaardisatie, RFC 6797: HSTS of a year or more on HTTPS, never on HTTP
  header="$(head_of https://booking.test:18443/healthz | grep -i '^strict-transport-security:' || true)"
  [ -n "$header" ] || fail "no Strict-Transport-Security header on a proxied response"
  max_age="$(echo "$header" | sed -n 's/.*[mM]ax-[aA]ge=\([0-9]*\).*/\1/p')"
  [ -n "$max_age" ] && [ "$max_age" -ge 31536000 ] || fail "HSTS max-age is below one year ($header)"
  echo "$header" | grep -qi 'includeSubDomains' || fail "HSTS lacks includeSubDomains ($header)"
  # RFC 6797 section 7.2: a host must not send the header over plain HTTP.
  ! curl -s -D - -o /dev/null -H 'Host: booking.test' 'http://127.0.0.1:18080/g/x' \
    | grep -qi '^strict-transport-security:' || fail "port 80 sends Strict-Transport-Security"
}

trust_root() { # trust_root SOURCE: put the CA that signs the served chain in web's /tmp/trusted-ca.pem
  # SOURCE "pebble": the root of the test CA, from Pebble's management API (its own TLS is the
  # minica); otherwise a certificate file in /pebble that is its own trust anchor (self-signed).
  compose exec -T web python -c "
import ssl, sys, urllib.request
source = sys.argv[1]
if source == 'pebble':
    context = ssl.create_default_context(cafile='/pebble/pebble.minica.pem')
    pem = urllib.request.urlopen('https://pebble:15000/roots/0', context=context).read()
else:
    pem = open('/pebble/' + source, 'rb').read()
open('/tmp/trusted-ca.pem', 'wb').write(pem)
" "$1"
}

round_trip() { # round_trip FINDING SOURCE: web asks the public address through the proxy (ADR 0086)
  trust_root "$2"
  set +e
  report="$(compose exec -T -e PUBLIC_BASE_URL=https://booking.test:8443 web \
    python -m app.cli address-check --ca-file /tmp/trusted-ca.pem)"
  code=$?
  set -e
  echo "$report" | sed 's/^/  address-check: /'
  echo "$report" | grep -Eq "^public +https://booking.test:8443 +$1( |\$)" \
    || fail "address-check did not find '$1'"
  if [ "$1" = "ok" ]; then
    [ "$code" = "0" ] || fail "address-check should exit 0 through the proxy (exit $code)"
    echo "$report" | grep -q 'scheme=https  forwarded=honoured' \
      || fail "the app did not see https with the forwarded headers honoured"
  else
    [ "$code" = "1" ] || fail "address-check should exit 1 on a finding (exit $code)"
  fi
}

# Reads the X-Forwarded-* lines that cross the web container's network interface, nothing else
# (no path, no cookie, no token is printed). Runs in web's own network namespace.
sniffer_code='
import socket, sys, time
raw = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.ntohs(3))
raw.settimeout(1)
print("ready", flush=True)
end = time.time() + int(sys.argv[1])
while time.time() < end:
    try:
        packet = raw.recv(65535)
    except socket.timeout:
        continue
    for line in packet.split(b"\r\n"):
        if line.lower().startswith(b"x-forwarded-"):
            print(line.decode("latin-1"), flush=True)
'

on_the_wire() { # on_the_wire REQUEST: the X-Forwarded-* lines web is given while REQUEST runs
  # The only place that shows what web is given is the wire between proxy and web: a sniffer in
  # web's network namespace prints the X-Forwarded-* lines, so the app needs no hook and no
  # address is ever stored or logged.
  web="$(compose ps -q web)"
  image="$(docker inspect -f '{{.Config.Image}}' "$web")"
  sniffer="$(docker run -d --rm --network "container:$web" --cap-add NET_RAW --user 0 \
    --entrypoint python "$image" -I -c "$sniffer_code" 30)"
  for _ in $(seq 1 30); do
    docker logs "$sniffer" 2>&1 | grep -q '^ready$' && break
    sleep 1
  done
  "$1" >&2
  sleep 2
  docker logs "$sniffer" 2>&1 | tr -d '\r'
  docker stop "$sniffer" >/dev/null 2>&1 || true
}

forged_request() { # the visitor claims another address, scheme and host
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null -H 'X-Forwarded-For: 203.0.113.7' -H 'X-Forwarded-Proto: http' \
    -H 'X-Forwarded-Host: forged.example' https://booking.test:18443/healthz
}

forged_header_check() { # a forged X-Forwarded-* is replaced at the edge (ASVS V4.1.3, V15.3.4)
  # The visitor claims to be 203.0.113.7 (a documentation address, RFC 5737), to have used http
  # and to be asking for another host. Caddy has no trusted_proxies, so it must replace all
  # three; the sniffer shows what web is given.
  seen="$(on_the_wire forged_request)"
  echo "$seen" | sed 's/^/  on the wire to web: /'
  forwarded_for="$(echo "$seen" | grep -i '^x-forwarded-for:' || true)"
  [ -n "$forwarded_for" ] || fail "the sniffer saw no proxied request, so the forged header could not be judged"
  ! echo "$seen" | grep -q '203\.0\.113\.7' || fail "web receives the X-Forwarded-For the visitor forged"
  [ "$(echo "$forwarded_for" | wc -l)" = "1" ] || fail "web receives more than one X-Forwarded-For line: $forwarded_for"
  ! echo "$forwarded_for" | grep -q ',' \
    || fail "the proxy kept the visitor's value next to its own (not a single address): $forwarded_for"
  echo "$seen" | grep -qi '^x-forwarded-proto: https$' || fail "web does not receive X-Forwarded-Proto: https from the proxy"
  ! echo "$seen" | grep -qi 'forged.example' || fail "web receives the X-Forwarded-Host the visitor forged"
}

trusted_request() { # an edge in front hands on the visitor 203.0.113.7
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null -H 'X-Forwarded-For: 203.0.113.7' https://booking.test:18443/healthz
}

chained_request() { # the visitor wrote 198.51.100.66 themselves; the edge added their address
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null -H 'X-Forwarded-For: 198.51.100.66, 203.0.113.7' \
    https://booking.test:18443/healthz
}

protocol_request() { # a load balancer at layer 4 hands on the visitor 203.0.113.9 (PROXY protocol v1)
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null --haproxy-protocol --haproxy-clientip 203.0.113.9 \
    -H 'X-Forwarded-For: 198.51.100.66' https://booking.test:18443/healthz
}

protocol_plain() { # the same request without the PROXY protocol header, the visitor's own XFF
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null -H 'X-Forwarded-For: 198.51.100.66' https://booking.test:18443/healthz
}

protocol_refused() { # the PROXY protocol header from a peer that is not named: no answer at all
  # The control first: without the header the proxy answers, so a failure below is the refusal
  # and not a proxy that is down.
  # shellcheck disable=SC2086
  curl -sk $resolve -o /dev/null -f https://booking.test:18443/healthz \
    || fail "the proxy does not answer a plain request, so the refusal could not be judged"
  # shellcheck disable=SC2086
  if curl -sk $resolve -o /dev/null --haproxy-protocol --haproxy-clientip 203.0.113.9 \
    https://booking.test:18443/healthz; then
    fail "a PROXY protocol header from a peer the host does not name was accepted"
  fi
}

proxy_protocol_check() { # ADR 0129 step 2b: from a named balancer the header names the visitor
  # This host plays the balancer, as in trusted_edge_check (whose $peer it takes): the proxy reads
  # the PROXY protocol from exactly the address it sees this host as. A balancer that sends no header is served as
  # itself (Caddy's policy for a named peer); X-Forwarded-For from it is not trusted. Then the
  # header from a peer the host does not name is refused (fallback_policy reject), and the proxy
  # is started again without the PROXY protocol.
  export PROXY_PROTOCOL_NETWORKS="$1"
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
  seen="$(on_the_wire protocol_request)"
  echo "$seen" | sed 's/^/  from a balancer with the PROXY protocol, to web: /'
  forwarded_for="$(echo "$seen" | grep -i '^x-forwarded-for:' || true)"
  [ "$(echo "$forwarded_for" | tr '[:upper:]' '[:lower:]')" = "x-forwarded-for: 203.0.113.9" ] \
    || fail "from a balancer with the PROXY protocol web does not get the header's address alone: $forwarded_for"
  seen="$(on_the_wire protocol_plain)"
  echo "$seen" | sed 's/^/  from the same balancer without the header, to web: /'
  forwarded_for="$(echo "$seen" | grep -i '^x-forwarded-for:' || true)"
  [ "$(echo "$forwarded_for" | tr '[:upper:]' '[:lower:]')" = "x-forwarded-for: $1" ] \
    || fail "a named balancer without the header is not served as itself (XFF trusted?): $forwarded_for"
  # not a pin: a documentation address (RFC 5737) that is not this host
  export PROXY_PROTOCOL_NETWORKS=192.0.2.250
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
  protocol_refused
  echo "  a PROXY protocol header from a peer the host does not name: refused"
  unset PROXY_PROTOCOL_NETWORKS
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
}

proxy_document() { # proxy_document PYTHON_EXPRESSION: write the portal's proxy document as web does
  compose exec -T web python -c "
from pathlib import Path
from app.adapters.proxy_volume import FileProxyVolume
from app.domain.proxy_settings import render_document
FileProxyVolume(Path('/srv/portal-certs'), Path('/srv/proxy-status')).write_document($1)"
}

proxy_report() { # proxy_report: the proxy's report, as web reads it from the proxy-status volume
  compose exec -T web python -c "
from pathlib import Path
from app.adapters.proxy_volume import FileProxyVolume
print(FileProxyVolume(Path('/srv/portal-certs'), Path('/srv/proxy-status')).read_report() or '')"
}

portal_narrows_the_edge() { # portal_narrows_the_edge PEER: ADR 0129 step 2a, through the volume
  # The portal stops trusting the edge: within the poll interval the proxy reloads without it,
  # so the visitor's forged address is replaced by the peer's again, and it reports so to web.
  proxy_document "render_document({'proxy_untrusted_networks': '$1'})"
  for _ in $(seq 1 20); do
    proxy_report | grep -q '^trusted_networks=$' && break
    sleep 1
  done
  report="$(proxy_report)"
  echo "$report" | grep -q '^result=applied$' || fail "the proxy did not apply the portal's document ($report)"
  echo "$report" | grep -q '^trusted_networks=$' || fail "the proxy still trusts the edge the portal dropped"
  seen="$(on_the_wire trusted_request)"
  echo "$seen" | sed 's/^/  after the portal dropped the edge, to web: /'
  echo "$seen" | grep -qi "^x-forwarded-for: $1\$" \
    || fail "after the portal dropped the edge, web did not get exactly the peer address"
  # A document with Caddyfile syntax is refused and the last good configuration stays.
  proxy_document "'version=1\\nserial=ab\\nuntrusted_networks=$1; respond 200\\n'"
  for _ in $(seq 1 20); do
    proxy_report | grep -q '^result=refused$' && break
    sleep 1
  done
  proxy_report | grep -q '^reason=untrusted_networks$' || fail "the proxy did not refuse a tampered document"
  proxy_document "render_document({})"
}

trusted_edge_check() { # ADR 0129: from a trusted edge, web gets the visitor's address and only it
  # This host plays the edge: the proxy trusts exactly the address it sees this host as, which the
  # forged request shows on the wire. The proxy is started again without it afterwards.
  peer="$(on_the_wire forged_request | grep -i '^x-forwarded-for:' | sed 's/^[^:]*: *//' | head -n 1)"
  [ -n "$peer" ] || fail "the sniffer did not show the address the proxy sees this host as"
  export PROXY_TRUSTED_NETWORKS="$peer"
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
  seen="$(on_the_wire trusted_request)"
  echo "$seen" | sed 's/^/  from a trusted edge, to web: /'
  echo "$seen" | grep -qi '^x-forwarded-for: 203\.0\.113\.7$' \
    || fail "from a trusted edge web does not get the visitor's address alone"
  seen="$(on_the_wire chained_request)"
  echo "$seen" | sed 's/^/  a visitor who added an address, to web: /'
  echo "$seen" | grep -qi '^x-forwarded-for: 203\.0\.113\.7$' \
    || fail "a visitor who adds an address in front of the edge's chooses their own (not read right to left)"
  portal_narrows_the_edge "$peer"
  unset PROXY_TRUSTED_NETWORKS
  compose up -d --force-recreate --wait proxy
  wait_for_proxy
}

# One request to the proxy from the address given as the first argument, port 18444. Only the
# proxy's answer matters here, not its certificate.
ipv6_client_code='
import socket, ssl, sys
context = ssl.create_default_context()
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE
with socket.create_connection((sys.argv[1], 18444), timeout=10) as raw:
    with context.wrap_socket(raw, server_hostname="booking.test") as tls:
        tls.sendall(b"GET /healthz HTTP/1.1\r\nHost: booking.test\r\nConnection: close\r\n\r\n")
        tls.recv(64)
'

ipv6_request() { # a request from the probe address, made in the host's network namespace
  # From a container on the host network, so that on Docker Desktop too the request comes from
  # the machine that runs Docker, where the probe network's gateway address lives.
  docker run --rm --network host --entrypoint python "$image" -I -c "$ipv6_client_code" "$probe6" \
    || echo "the request over IPv6 to [$probe6]:18444 failed"
}

ipv6_client_check() { # a visitor over IPv6 keeps their address (docker-compose.yml, network edge)
  # The request comes from the probe network's gateway address to the port published there.
  # Docker must forward it to the proxy with NAT, so the proxy sees that address and puts it in
  # X-Forwarded-For. Docker's userland proxy (an edge network without IPv6, ip6tables off, Docker
  # Engine before 27) opens a new connection from the edge bridge instead, and every visitor over
  # IPv6 would share that one address in the rate limits.
  seen="$(on_the_wire ipv6_request)"
  echo "$seen" | sed 's/^/  on the wire to web, a visitor over IPv6: /'
  forwarded_for="$(echo "$seen" | grep -i '^x-forwarded-for:' | sed 's/^[^:]*: *//' || true)"
  [ -n "$forwarded_for" ] || fail "no request over IPv6 reached web, so the visitor's address could not be judged"
  [ "$forwarded_for" = "$probe6" ] \
    || fail "a visitor over IPv6 at $probe6 reaches web as $forwarded_for: Docker's userland proxy hides the address (edge network without IPv6, or ip6tables off)"
}

proxy_log_check() { # ADR 0129 step 3: the proxy's own lines on its volume, JSON, never a request
  # A request whose path looks like a management link: it must not reach proxy.log in any form.
  # shellcheck disable=SC2086
  code="$(curl -sk $resolve -o /dev/null -w '%{http_code}' 'https://booking.test:18443/m/checkproxytoken0123' || true)"
  [ -n "$code" ] && [ "$code" != "000" ] \
    || fail "the probe for proxy.log did not reach the proxy, so the log could not be judged"
  verdict="$(compose exec -T web python -c "
import json
from pathlib import Path
from app.adapters.proxy_log import FileProxyLog
lines = FileProxyLog(Path('/srv/proxy-status')).tail(500)
if not lines:
    print('none')
elif any('checkproxytoken0123' in line for line in lines):
    print('request')
else:
    try:
        print(len([json.loads(line) for line in lines]))
    except ValueError:
        print('json')")"
  case $verdict in
    none) fail "the proxy wrote no lines to proxy.log on the proxy-status volume" ;;
    request) fail "a request path reached the proxy's own log (ADR 0129: no access log)" ;;
    json) fail "a line in proxy.log is no JSON object" ;;
  esac
  echo "  proxy.log: $verdict lines of JSON, no request in them"
}

waf_mode_is() { # waf_mode_is MODE: wait until the proxy reports it runs the WAF in MODE
  for _ in $(seq 1 20); do
    proxy_report | grep -q "^waf_mode=$1\$" && return 0
    sleep 1
  done
  fail "the proxy does not run the WAF in $1 mode ($(proxy_report | grep '^waf_mode'))"
}

waf_check() { # ADR 0129 step 4: findings reduced in both modes, refused in block, webhooks left out
  # An injection in a request whose path looks like a management link: detect lets it through,
  # block refuses it, and neither the path nor the payload may reach the proxy's logs.
  attack='https://booking.test:18443/b/checkproxywaftoken0123?q=1%27%20UNION%20SELECT%20password%20FROM%20staff--'
  waf_mode_is detect
  [ "$(status_of "$attack")" != "403" ] || fail "the WAF refused a request in detect mode"
  proxy_document "render_document({'proxy_waf_mode': 'block'})"
  waf_mode_is block
  [ "$(status_of "$attack")" = "403" ] || fail "the WAF did not refuse an injection in block mode"
  # The webhook gate answers for itself (a 404 or 403 of its own), so whether the WAF looked is
  # read from the log: a finding with the path class webhook below.
  status_of -X POST -H 'Content-Type: application/json' --data '{"q":"<script>alert(1)</script>"}' \
    https://booking.test:18443/webhooks/checkproxy >/dev/null
  proxy_document "render_document({})"
  waf_mode_is detect
  verdict="$(compose exec -T web python -c "
from pathlib import Path
from app.adapters.proxy_log import FileProxyLog
lines = FileProxyLog(Path('/srv/proxy-status')).tail(500)
if any(word in line for line in lines for word in ('checkproxywaftoken0123', 'UNION')):
    print('request')
elif any('\"path_class\":\"webhook\"' in line for line in lines):
    print('webhook')
elif not any('\"WAF finding\"' in line and '\"attack\":\"sqli\"' in line
             and '\"path_class\":\"booking-management\"' in line for line in lines):
    print('none')
else:
    print('ok')")"
  case $verdict in
    request) fail "a WAF finding carried the request's path or payload into proxy.log" ;;
    webhook) fail "the WAF inspected a webhook, which only its signature check judges" ;;
    none) fail "the WAF wrote no reduced sqli finding for the request to /b/ to proxy.log" ;;
    ok) ;;
    # Nothing printed (web not running, an import that failed) is no pass either.
    *) fail "the WAF check could not read proxy.log (${verdict:-no answer from web})" ;;
  esac
  compose logs proxy 2>&1 | grep -q 'checkproxywaftoken0123\|UNION' \
    && fail "a WAF finding carried the request's path or payload to the proxy's stderr"
  echo "  WAF: detect passes, block refuses with 403, webhooks left out, findings reduced"
}

edge_checks() { # redirect, machine paths, body limit, non-root, standards: the same in every pass
  redirect="$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' -H 'Host: booking.test' 'http://127.0.0.1:18080/g/x?a=1')"
  [ "$redirect" = "308 https://booking.test/g/x?a=1" ] || fail "port 80 does not redirect ($redirect)"
  machine_paths_check
  https_edge_checks
  status="$(oversized_post)"
  [ "$status" = "413" ] || fail "oversized form body not refused ($status)"
  [ "$(compose exec -T proxy id -u)" != "0" ] || fail "proxy runs as root"
  tls_version_checks
  hsts_checks
  forged_header_check
  proxy_log_check
  waf_check
  webhook_rule_checks booking.test
}

# The provider of pass 3 (ADR 0126): it answers every request with 200 and the Cookie,
# X-Forwarded-For (ADR 0129) and X-Forwarded-Port headers it was given, sets every header an
# answer must not get through to the browser, and prints each path it serves. It runs in web's
# image on the edge network at a fixed address (idp_probe_address), also known to web as idp-probe.
idp_probe_code='
import http.server, json
FORGED = [
    ("Set-Cookie", "__Host-op_admin=forged; Path=/; Path=/; Secure; HttpOnly"),
    ("Set-Cookie", "tossed=1; Path =/admin; Domain = booking.test"),
    ("Set-Cookie", "KC_PROBE=1; Path=/idp/realms/openplanner/; Secure"),
    ("Strict-Transport-Security", "max-age=0"),
    ("Permissions-Policy", "camera=*, microphone=*, display-capture=*"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Content-Security-Policy", "frame-ancestors https://booking.test"),
    ("Service-Worker-Allowed", "/"),
    ("Clear-Site-Data", json.dumps("cookies")),
    ("Alt-Svc", "h2=\":9443\""),
    ("NEL", json.dumps({"report_to": "probe", "max_age": 86400})),
    ("Report-To", json.dumps({"group": "probe", "max_age": 86400, "endpoints": [{"url": "https://probe.invalid/"}]})),
    ("Reporting-Endpoints", "probe=\"https://probe.invalid/\""),
    ("Accept-CH", "Sec-CH-UA-Model"),
    ("Critical-CH", "Sec-CH-UA-Model"),
]


class Probe(http.server.BaseHTTPRequestHandler):
    def answer(self):
        print(self.path, flush=True)
        fields = {"cookie": "Cookie", "forwarded_for": "X-Forwarded-For", "forwarded_port": "X-Forwarded-Port"}
        body = json.dumps({key: self.headers.get_all(name) or [] for key, name in fields.items()}).encode()
        self.send_response(200)
        for name, value in FORGED:
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = answer

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("", 8080), Probe).serve_forever()
'

# Asks the probe directly, from web, which headers it sends: the control for their absence later.
probe_direct_code='
import urllib.request
answer = urllib.request.urlopen("http://idp-probe:8080/idp/realms/openplanner/x")
for name, value in answer.headers.items():
    print(name + ": " + value)
'

# The staff directory (ADR 0095) as web builds it: its own settings, given the values the render
# script wrote for web (secrets/keycloak-app.env), and its own adapter. Prints whether one listing
# works, nothing else.
directory_code='
import asyncio
from app.adapters.keycloak_directory import directory_from_settings
from app.config import Settings
directory = directory_from_settings(Settings())
assert directory is not None, "keycloak-app.env holds no directory settings"
print("reachable" if asyncio.run(directory.reachable()) else "unreachable")
'

# The headers the route drops, read from where they are written (deploy/proxy/idp.caddy).
dropped_headers="$(sed -n 's/^[[:space:]]*header_down -\([^[:space:]]*\)$/\1/p' deploy/proxy/idp.caddy)"

# A fixed address below .8, which docker-compose.yml keeps for its own (.2 to .4) and this script
# for Pebble (.5): the proxy refuses a name in IDP_UPSTREAM (ADR 0125 step 3).
# not a pin: a fixed IPv4 address, not a version
idp_probe_address=172.31.240.6

start_idp_probe() { # the provider of pass 3, on the edge network at $idp_probe_address:8080
  image="$(docker inspect -f '{{.Config.Image}}' "$(compose ps -q web)")"
  docker rm -f "$project-idp-probe" >/dev/null 2>&1 || true
  docker run -d --rm --name "$project-idp-probe" --network "${project}_edge" --ip "$idp_probe_address" \
    --network-alias idp-probe \
    --entrypoint python "$image" -I -c "$idp_probe_code" >/dev/null
}

values_of() { # values_of NAME: the values of one header of $head, a line each, whatever its case
  echo "$head" | grep -i "^$1:" | sed 's/^[^:]*: *//'
}

# The portal's deny-by-default headers (app/api/security_headers.py).
security_names='content-security-policy strict-transport-security x-content-type-options x-frame-options referrer-policy permissions-policy cross-origin-opener-policy cross-origin-embedder-policy cross-origin-resource-policy'

security_of() { # security_of: the portal's security headers of $head, a "name: value" line each
  for name in $security_names; do printf '%s: %s\n' "$name" "$(values_of "$name")"; done
}

probe_saw() { # probe_saw PATTERN: whether a path matching the extended regex reached the probe
  docker logs "$project-idp-probe" 2>&1 | grep -E -q "$1"
}

idp_route_checks() { # pass 3: the route of ADR 0126 in front of a provider that tries everything
  base=https://booking.test:18443
  for path in /idp/realms/openplanner/protocol/openid-connect/auth /idp/resources/x/login.css; do
    [ "$(status_of "$base$path")" = "200" ] || fail "$path does not reach the provider"
  done
  # The probe answers 200 to anything, so a 404 is the proxy's own refusal.
  for path in /idp /idp/ /idp/admin/ /idp/admin/master/console/ /idp/admin/realms/openplanner/users \
    /idp/realms/master/ /idp/realms/master/protocol/openid-connect/token /idp/metrics /idp/health \
    /IDP/admin/ /idp/realms/openplanner/../../admin/ /idp/realms/openplanner/%2e%2e/%2e%2e/admin/; do
    [ "$(status_of --path-as-is "$base$path")" = "404" ] || fail "the proxy passes $path to the provider"
  done
  ! probe_saw '^/(idp|IDP)/?$|^/(idp|IDP)/(admin|realms/master|metrics|health)' \
    || fail "a path the proxy should refuse reached the provider"
  [ "$(status_of -H 'Service-Worker: script' "$base/idp/resources/sw.js")" = "403" ] \
    || fail "a service worker's script is fetched from the provider"
  ! probe_saw '^/idp/resources/sw\.js' || fail "the fetch of a service worker's script reached the provider"
  # Detours that mean a public path only once Caddy has decoded or resolved them.
  for path in '/idp/admin/..%2Frealms/openplanner/x' '/idp/realms/master/account/..%2F..%2Fopenplanner%2Fx' \
    '/idp/realms/openplanner/x;y' '/idp/realms/openplanner/..;/..;/admin/' '/idp/resources/..%5c..%5cadmin/'; do
    [ "$(status_of --path-as-is "$base$path")" = "404" ] || fail "the proxy passes the detour $path"
  done
  ! probe_saw '%2[Ff]|%5[cC]|;' || fail "a detour reached the provider"
  # shellcheck disable=SC2086
  given="$(curl -sk $resolve -H 'Cookie: __Host-op_admin=s1; KC_RESTART=k1; lang=nl; __Host-op_link=s2; AUTH_SESSION_ID=a1' \
    -H 'X-Forwarded-For: 203.0.113.9' -H 'X-Forwarded-Port: 4444' \
    "$base/idp/realms/openplanner/x")"
  echo "  the provider was given: $given"
  for kept in KC_RESTART=k1 AUTH_SESSION_ID=a1; do
    echo "$given" | grep -q "$kept" || fail "the provider's own cookie $kept does not reach it ($given)"
  done
  ! echo "$given" | grep -q -e '__Host-' -e 'lang=' || fail "a cookie of the portal reaches the provider ($given)"
  # ADR 0129: the provider gets one address, the visitor's, never one the visitor wrote.
  echo "$given" | grep -q '"forwarded_for": \["[^",]*"\]' || fail "the provider is not given exactly one address ($given)"
  ! echo "$given" | grep -q '203\.0\.113\.9' || fail "the provider is given the address the visitor forged ($given)"
  echo "$given" | grep -q '"forwarded_port": \[\]' || fail "the provider is given the port the visitor forged ($given)"
  direct="$(compose exec -T web python -I -c "$probe_direct_code" | tr -d '\r')"
  head="$(head_of "$base/healthz")"
  portal_hsts="$(values_of strict-transport-security)"
  portal_permissions="$(values_of permissions-policy)"
  portal_security="$(security_of)"
  ! echo "$portal_security" | grep -q ': $' \
    || fail "the portal lacks one of its own security headers, so nothing on /idp has a value to equal: $portal_security"
  # The proxy's own answers are pages of the portal's origin: the portal's headers, so a script
  # on a provider page can neither frame nor open one and act from there.
  head="$(head_of "$base/idp/admin/")"
  [ "$(security_of)" = "$portal_security" ] || fail "the proxy's own 404 under /idp lacks the portal's headers: $(security_of)"
  head="$(head_of -H 'Service-Worker: script' "$base/idp/resources/sw.js")"
  [ "$(security_of)" = "$portal_security" ] || fail "the proxy's own 403 under /idp lacks the portal's headers: $(security_of)"
  head="$(head_of "$base/idp/realms/openplanner/x")"
  [ -n "$dropped_headers" ] || fail "no dropped header found in deploy/proxy/idp.caddy"
  for header in $dropped_headers; do
    echo "$direct" | grep -qi "^$header:" || fail "the probe sends no $header, so its absence would prove nothing"
    ! echo "$head" | grep -qi "^$header:" || fail "the proxy passes $header from the provider"
  done
  cookies="$(values_of set-cookie)"
  [ "$(echo "$cookies" | grep -c .)" = "3" ] || fail "the provider's three cookies do not all arrive ($cookies)"
  # Every Path attribute as a browser reads it (it uses the last), not only the first.
  outside="$(echo "$cookies" | tr ';' '\n' | sed -n 's/^[[:space:]]*[Pp][Aa][Tt][Hh][[:space:]]*=[[:space:]]*//p' \
    | grep -v -e '^/idp/' -e '^/idp[[:space:]]*$' || true)"
  [ -z "$outside" ] || fail "a cookie of the provider keeps a path outside /idp/ ($cookies)"
  ! echo "$cookies" | grep -qi 'domain *=' || fail "a cookie of the provider keeps its Domain ($cookies)"
  [ "$(values_of strict-transport-security)" = "$portal_hsts" ] || fail "HSTS on /idp is not the portal's own"
  [ "$(values_of permissions-policy)" = "$portal_permissions" ] \
    || fail "the Permissions-Policy on /idp is not the portal's own, so a page there may use the origin's camera"
  [ "$(values_of cross-origin-opener-policy)" = "same-origin-allow-popups" ] \
    || fail "the opener policy on /idp is not same-origin-allow-popups alone"
  values_of content-security-policy | grep -qx 'frame-ancestors https://booking.test' \
    || fail "the provider's own policy does not arrive next to the added one"
  values_of content-security-policy \
    | grep -qx "connect-src https://booking.test:\\*/idp/; form-action https://booking.test:\\*/idp/; worker-src 'none'" \
    || fail "the policy the proxy adds on /idp is missing"
}

keycloak_up() { # pass 5: the bundled provider of docker-compose.yml, with a realm for this check
  mkdir -p "$keycloak_dir/deploy/keycloak"
  cp deploy/keycloak/realm.template.json "$keycloak_dir/deploy/keycloak/"
  printf 'PUBLIC_BASE_URL=https://booking.test:18443\n' >"$keycloak_dir/.env"
  bash scripts/render-keycloak-realm.sh --dir "$keycloak_dir" >/dev/null 2>&1 || fail "the check's realm could not be rendered"
  # Pass 4's stand-in gives way; its idp-db stays, since Keycloak in development mode has its own.
  compose up -d --no-deps idp
  for _ in $(seq 1 60); do
    curl -sf -o /dev/null http://127.0.0.1:18090/idp/realms/openplanner/.well-known/openid-configuration && return 0
    sleep 2
  done
  compose logs idp >&2
  fail "the bundled identity provider did not start"
}

assets_load() { # assets_load HTML WHAT: every asset under /idp/ that a page names loads through the route
  assets="$(echo "$1" | grep -o -E '(href|src)="/idp/[^"]*"' | sed -E 's/^(href|src)="//; s/"$//' | sort -u)"
  [ -n "$assets" ] || fail "$2 names no asset under /idp/"
  for asset in $assets; do
    [ "$(status_of "https://booking.test:18443$asset")" = "200" ] || fail "$2 needs $asset, which does not load through the route"
  done
}

keycloak_checks() { # pass 5: what a browser needs passes the route, the admin console does not
  base=https://booking.test:18443
  loopback=http://127.0.0.1:18090
  pkce='response_type=code&scope=openid&state=s&nonce=n&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM&code_challenge_method=S256'
  # shellcheck disable=SC2086
  issuer="$(curl -sk $resolve "$base/idp/realms/openplanner/.well-known/openid-configuration" \
    | sed -n 's/.*"issuer":"\([^"]*\)".*/\1/p')"
  [ "$issuer" = "$base/idp/realms/openplanner" ] || fail "the login's discovery document does not pass the route ($issuer)"
  # shellcheck disable=SC2086
  page="$(curl -sk $resolve "$base/idp/realms/openplanner/protocol/openid-connect/auth?client_id=openplanner-admin&$pkce&redirect_uri=https%3A%2F%2Fbooking.test%3A18443%2Fadmin%2Fcallback")"
  echo "$page" | grep -q "action=\"$base/idp/realms/openplanner/login-actions/authenticate" \
    || fail "the login page does not pass the route"
  assets_load "$page" "the login page"
  # shellcheck disable=SC2086
  assets_load "$(curl -sk $resolve "$base/idp/realms/openplanner/account/")" "the account console"
  for path in /idp/admin/master/console/ /idp/realms/master/.well-known/openid-configuration; do
    [ "$(status_of "$base$path")" = "404" ] || fail "$path passes the route"
    [ "$(curl -s -o /dev/null -w '%{http_code}' "$loopback$path")" = "200" ] \
      || fail "$path is not served on the loopback either, so its 404 proves nothing"
  done
  [ "$(status_of "$base/idp/admin/realms/openplanner/users")" = "404" ] || fail "the admin REST API passes the route"
  # Detours through a public path. The console would answer 200 and the REST API 401 (asking for
  # a token): either means the detour reached them.
  for path in '/idp/realms/openplanner/..;/..;/admin/master/console/' '/idp/resources/..;/admin/master/console/' \
    '/idp/realms/openplanner/%2e%2e/%2e%2e/admin/master/console/' \
    '/idp/realms/openplanner/..;/..;/admin/realms/openplanner/users' '/idp/resources/..;/admin/realms/openplanner/users' \
    '/idp/realms/openplanner/%2e%2e/%2e%2e/admin/realms/openplanner/users' \
    '/idp/admin/..%2Frealms/openplanner/x' '/idp/admin/realms/openplanner/users/..%2F..%2F..%2F..%2Frealms/openplanner/x'; do
    status="$(status_of --path-as-is "$base$path")"
    case $status in 200 | 401 | 403) fail "$path reaches the admin console or its API through the route ($status)" ;; esac
  done
  # The console on the loopback (ADR 0126 point 2). Until realm master's frontend URL is the
  # loopback, Keycloak serves the console's login for the public address, where the route refuses
  # it; afterwards for the loopback. Set as the installer and the runbook set it.
  master="$loopback/idp/realms/master/protocol/openid-connect/auth?client_id=security-admin-console&$pkce&redirect_uri="
  curl -s "${master}https%3A%2F%2Fbooking.test%3A18443%2Fidp%2Fadmin%2Fmaster%2Fconsole%2F" \
    | grep -q "action=\"$base/idp/realms/master/login-actions/" \
    || fail "realm master's login form did not name the public address before the change, so the next check proves nothing"
  compose exec -T idp sh /opt/openplanner/kcadm-as-admin.sh update realms/master \
    -s attributes.frontendUrl=http://127.0.0.1:18090/idp </dev/null \
    || fail "realm master did not take the loopback as its frontend URL"
  curl -s "${master}http%3A%2F%2F127.0.0.1%3A18090%2Fidp%2Fadmin%2Fmaster%2Fconsole%2F" \
    | grep -q "action=\"$loopback/idp/realms/master/login-actions/" \
    || fail "realm master's login form does not stay on the loopback"
  compose exec -T idp sh /opt/openplanner/kcadm-as-admin.sh get realms/master --fields realm </dev/null \
    | grep -q '"realm" : "master"' || fail "kcadm.sh no longer works once realm master's frontend URL is the loopback"
  console="$(curl -s "$loopback/idp/admin/master/console/")"
  echo "$console" | grep -q "\"adminBaseUrl\": \"$loopback/idp\"" || fail "the console does not call its API on the loopback"
  ! echo "$console" | grep -q 'booking.test' || fail "the console on the loopback names the public address"
  app="$keycloak_dir/secrets/keycloak-app.env"
  [ "$(compose exec -T -e KEYCLOAK_ADMIN_URL="$(sed -n 's/^KEYCLOAK_ADMIN_URL=//p' "$app")" \
    -e KEYCLOAK_DIRECTORY_CLIENT_ID="$(sed -n 's/^KEYCLOAK_DIRECTORY_CLIENT_ID=//p' "$app")" \
    -e KEYCLOAK_DIRECTORY_CLIENT_SECRET="$(sed -n 's/^KEYCLOAK_DIRECTORY_CLIENT_SECRET=//p' "$app")" \
    web python -c "$directory_code" | tr -d '\r')" = "reachable" ] \
    || fail "the staff directory cannot use the provider on the internal network"
}

tls_check() { # tls_check EXPECTED_FINDING EXPECTED_ISSUER_FRAGMENT: run the CLI from web
  set +e
  report="$(compose exec -T web python -m app.cli tls-check --host booking.test --port 8443)"
  code=$?
  set -e
  echo "$report" | sed 's/^/  tls-check: /'
  [ "$code" = "1" ] || fail "tls-check should exit 1 on an untrusted certificate (exit $code)"
  echo "$report" | grep -q "^finding  *$1" || fail "tls-check did not find '$1'"
  echo "$report" | grep -q "^issuer  *.*$2" || fail "tls-check did not read the issuer '$2'"
  echo "$report" | grep -Eq '^valid until .*\([0-9]+ days\)' || fail "tls-check did not report the days left"
}

# A stand-in or an impostor of pass 4: answers every request with its name and prints one line
# per request, never a path, a header or a body, so the script can count what reached it.
responder_code='
import http.server
import sys

name, port = sys.argv[1], int(sys.argv[2])


class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = name.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        print("request", flush=True)

    do_POST = do_GET

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", port), Answer).serve_forever()
'

# What a container gets from a URL: the body, or `refused` (and why, on stderr) when nothing
# answers within ten seconds.
fetch_code='
import sys
import urllib.request

try:
    print(urllib.request.urlopen(sys.argv[1], timeout=10).read().decode())
except OSError as error:
    print("refused")
    print(f"  {sys.argv[1]}: {error}", file=sys.stderr)
'

fetch() { # fetch SERVICE URL: what SERVICE gets from URL, `refused` when nothing answers
  if [ "$1" = proxy ]; then # Caddy's image has no Python; busybox wget does the same
    compose exec -T proxy wget -q -O - -T 10 "$2" || echo refused
  else
    compose exec -T "$1" python -I -c "$fetch_code" "$2"
  fi
}

proxied() { # proxied PATH: the body of a request through the proxy, a space, its status
  # shellcheck disable=SC2086
  curl -sk $resolve -w ' %{http_code}' "https://booking.test:18443$1"
}

requests() { # requests NAME: how many requests the impostor for NAME has answered
  docker logs "$project-impostor-$1" 2>/dev/null | grep -c '^request$' || true
}

impostor() { # impostor NAME NETWORK PORT CLIENT...: stop container NAME, let another answer NAME
  # on NETWORK as this host's DNS could, and make each CLIENT reach it by that name first (the
  # control: with nobody answering, a refusal would prove nothing). What it answered so far is
  # kept for `untouched`. Without the image's own health check, which asks 127.0.0.1:8000.
  impostor_name=$1 impostor_url="http://$1:$3/"
  docker stop "$(compose ps -q "$1")" >/dev/null
  docker run -d --rm --no-healthcheck --name "$project-impostor-$1" --network "${project}_$2" \
    --network-alias "$1" -v "$certs:/pebble:ro" --entrypoint python "$image" \
    -I /pebble/responder.py "impostor $1" "$3" >/dev/null
  shift 3
  [ $# -gt 0 ] || fail "impostor $impostor_name names no client, so nothing would prove the name first"
  for client in "$@"; do
    tries=0
    until [ "$(fetch "$client" "$impostor_url" 2>/dev/null)" = "impostor $impostor_name" ]; do
      tries=$((tries + 1))
      [ "$tries" -lt 15 ] || fail "nothing answers $impostor_url for $client, so a refusal would prove nothing"
      sleep 1
    done
  done
  requests "$impostor_name" >"$certs/seen-$impostor_name"
}

untouched() { # untouched NAME: the impostor for NAME answered nothing since its controls
  [ "$(requests "$1")" = "$(cat "$certs/seen-$1")" ] || fail "the impostor for $1 received a hop meant for $1"
}

# Pass 1: ACME against Pebble.
compose up -d --build --wait proxy
wait_for_proxy
issuer | grep -q 'Pebble' || fail "no certificate from the ACME CA ($(issuer))"
edge_checks
ipv6_client_check
trusted_edge_check
proxy_protocol_check "$peer"
round_trip ok pebble
tls_check untrusted Pebble
echo "pass 1 ok: certificate obtained over ACME, redirect, body limit, non-root, TLS versions, HSTS, a visitor's IPv6 address, a trusted edge, the PROXY protocol, round trip, tls-check"

# A proxy address the app does not trust: the app must say so, not report ok (ADR 0086 point 2).
# In a subshell: an assignment in front of a shell function would outlive the call.
(CHECK_FORWARDED_ALLOW_IPS=10.255.255.1 && export CHECK_FORWARDED_ALLOW_IPS && compose up -d --force-recreate --wait web)
round_trip proxy_not_trusted pebble
compose up -d --force-recreate --wait web
round_trip ok pebble
echo "pass 1a ok: a wrong FORWARDED_ALLOW_IPS is found as proxy_not_trusted, the right one as ok"

self_signed() { # self_signed NAME ORGANISATION: a 30-day EC pair for booking.test in $certs
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 \
    -subj "/O=$2/CN=booking.test" -addext "subjectAltName=DNS:booking.test" \
    -keyout "$certs/$1.key" -out "$certs/$1.crt" >/dev/null 2>&1
}

wait_for_issuer() { # wait_for_issuer FRAGMENT: the watcher polls every 10 s (ADR 0070)
  for _ in $(seq 1 20); do
    if issuer | grep -q "$1"; then return 0; fi
    sleep 2
  done
  fail "the proxy did not switch to '$1' ($(issuer))"
}

# Pass 1b: the own certificate managed in the portal reaches the proxy through the
# portal-certs volume (ADR 0070): web keeps the key there and adds fullchain.pem and serial.
self_signed portal "OpenPlanner portal check"
# Through web's own adapter, as the portal does it: the volume belongs to uid 10001 and the key is
# written mode 600 by that user (`docker cp` would leave root-owned files the app cannot manage).
portal_volume() { # portal_volume PYTHON_STATEMENTS: run them with a FileCertificateVolume as `volume`
  compose exec -T -e KEY="$(cat "$certs/portal.key")" -e CHAIN="$(cat "$certs/portal.crt")" web python -c "
import os
from pathlib import Path
from app.adapters.certificate_volume import FileCertificateVolume
volume = FileCertificateVolume(Path('/srv/portal-certs'))
$1"
}
portal_volume "volume.import_key(os.environ['KEY'] + chr(10)); volume.publish(os.environ['CHAIN'] + chr(10), 'portal-1')"
wait_for_issuer 'OpenPlanner portal check'
edge_checks
round_trip ok portal.crt
tls_check untrusted "OpenPlanner portal check"
portal_volume "volume.withdraw()"
wait_for_issuer 'Pebble'
echo "pass 1b ok: portal certificate served from the volume and withdrawn again, tls-check"

# Pass 2: an own certificate served from files (ADR 0064), mounted at /pebble like the CA.
self_signed own "OpenPlanner own CA check"
chmod 644 "$certs/own.key" "$certs/own.crt" # the proxy's uid must read them (test only)
export PROXY_CERT_FILE=/pebble/own.crt PROXY_KEY_FILE=/pebble/own.key
compose up -d --force-recreate --wait proxy
wait_for_proxy
issuer | grep -q 'OpenPlanner own CA check' || fail "the own certificate is not served ($(issuer))"
edge_checks
round_trip ok own.crt
tls_check untrusted "OpenPlanner own CA check"
echo "pass 2 ok: own certificate from files, redirect, body limit, non-root, TLS versions, HSTS, round trip, tls-check"

# Pass 3: Caddy's internal authority (ADR 0112). No ACME, no mailbox; the public root is
# published to the internal-ca volume and the app's checks trust it. The /idp route of ADR 0126
# leads to a probe that answers like a hostile provider.
unset PROXY_CERT_FILE PROXY_KEY_FILE
start_idp_probe
export PROXY_INTERNAL=true PROXY_IDP_UPSTREAM="$idp_probe_address:8080"
compose up -d --force-recreate --wait proxy
wait_for_proxy
issuer | grep -q 'Caddy Local Authority' || fail "the internal authority did not issue the certificate ($(issuer))"
for _ in $(seq 1 15); do
  compose exec -T proxy test -s /internal-ca/root.crt && break
  sleep 2
done
compose exec -T proxy test -s /internal-ca/root.crt || fail "the root certificate was not published"
compose exec -T proxy sh -c 'grep -q "BEGIN CERTIFICATE" /internal-ca/root.crt' || fail "the published root is no certificate"
compose exec -T proxy sh -c 'grep -q "PRIVATE KEY" /internal-ca/root.crt' && fail "the published root holds a private key"
report="$(compose exec -T web python -m app.cli tls-check --host booking.test --port 8443)" \
  || fail "tls-check does not trust the internal root ($report)"
echo "$report" | sed 's/^/  tls-check: /'
echo "$report" | grep -q "^finding  *ok" || fail "tls-check did not find 'ok' for the internal certificate"
idp_route_checks
# shellcheck disable=SC2086
[ "$(curl -sk $resolve -o /dev/null -w '%{http_code}' https://booking.test:18443/healthz)" = "200" ] \
  || fail "the app is not served next to /idp/"
edge_checks
docker rm -f "$project-idp-probe" >/dev/null
echo "pass 3 ok: internal authority, root published without a key, tls-check ok, /idp passes only the login and keeps the portal's cookies and the whole origin out of the provider's reach, redirect, body limit, non-root, TLS versions, HSTS"

# Pass 4: every hop on the host goes to a fixed address, never to a name (ADR 0125 step 2).
# Stand-ins answer at the addresses docker-compose.yml gives the bundled identity provider and its
# database (compose.standins.yml, layered in this pass only). The login, the staff directory and
# the database host are what the render script writes, the /idp route what the installer writes
# (IDP_UPSTREAM), the route to web what docker-compose.yml hands the proxy (WEB_UPSTREAM). Then
# each container is stopped and an impostor answers its name on that network, as the host's DNS
# could: the name reaches the impostor (the control, so a refusal means something), the hop fails,
# and the impostor sees none of it.
printf '%s' "$responder_code" >"$certs/responder.py"
chmod 644 "$certs/responder.py"
render="$certs/render"
mkdir -p "$render/deploy/keycloak"
cp deploy/keycloak/realm.template.json "$render/deploy/keycloak/"
printf 'PUBLIC_BASE_URL=https://booking.test\n' >"$render/.env"
bash scripts/render-keycloak-realm.sh --dir "$render" --database postgres >/dev/null 2>&1 \
  || fail "the realm could not be rendered"
login="$(sed -n 's/^OIDC_DISCOVERY_URL=//p' "$render/secrets/keycloak-app.env")"
directory="$(sed -n 's/^KEYCLOAK_ADMIN_URL=//p' "$render/secrets/keycloak-app.env")"
database="http://$(sed -n 's/^KC_DB_URL_HOST=//p' "$render/secrets/keycloak.env"):5432/"
# The route the installer writes: the address both share (scripts/fixed-addresses.sh).
# shellcheck source=scripts/fixed-addresses.sh
. scripts/fixed-addresses.sh
export PROXY_IDP_UPSTREAM="$BUNDLED_IDP_ADDRESS:$BUNDLED_IDP_PORT"
standins=deploy/proxy/compose.standins.yml
[ -n "$login" ] && [ -n "$directory" ] || fail "the render script named no address"
# The worker too: no other pass starts it, and it reads the staff directory.
compose up -d --wait idp-db idp worker
compose up -d --force-recreate --wait proxy
wait_for_proxy
image="$(docker inspect -f '{{.Config.Image}}' "$(compose ps -q web)")"
idp_path=/idp/realms/openplanner/.well-known/openid-configuration

[ "$(fetch web "$login")" = "stand-in idp" ] || fail "web does not reach the login at its address ($login)"
[ "$(fetch worker "$directory")" = "stand-in idp" ] \
  || fail "the worker does not reach the staff directory at its address ($directory)"
[ "$(fetch idp "$database")" = "stand-in idp-db" ] \
  || fail "the identity provider does not reach its database at its address ($database)"
[ "$(proxied "$idp_path")" = "stand-in idp 200" ] || fail "/idp does not reach $PROXY_IDP_UPSTREAM"
[ "$(status_of https://booking.test:18443/healthz)" = "200" ] || fail "the proxy does not reach web"

impostor idp-db idp-store 5432 idp
[ "$(fetch idp "$database")" = "refused" ] || fail "Keycloak's database hop reached something while idp-db was down"
untouched idp-db

impostor idp edge 8080 web proxy worker
[ "$(fetch web "$login")" = "refused" ] || fail "web's login reached something while idp was down"
[ "$(fetch web "$directory")" = "refused" ] || fail "web's staff directory reached something while idp was down"
[ "$(fetch worker "$directory")" = "refused" ] || fail "the worker's staff directory reached something while idp was down"
[ "$(proxied "$idp_path")" = " 502" ] || fail "/idp answered while idp was down"
untouched idp

impostor web edge 8000 proxy
[ "$(proxied /healthz)" = " 502" ] || fail "the proxy reached something while web was down"
untouched web

for name in idp idp-db web; do docker rm -f "$project-impostor-$name" >/dev/null; done
compose up -d --wait web idp-db idp
echo "pass 4 ok: login, staff directory, database, /idp and web at fixed addresses; each fails closed while its container is down, and an impostor answering its name gets nothing"

# Pass 5: the bundled identity provider itself behind the route (ADR 0126), the Keycloak image and
# service docker-compose.yml define, in place of pass 4's stand-in and at the same address. A
# Keycloak update (Renovate) runs it too.
standins=""
keycloak_up
keycloak_checks
compose stop idp >/dev/null 2>&1
echo "pass 5 ok: the bundled Keycloak's login, assets and account console pass the route; its admin console, REST API and realm master do not; the console works on the loopback; the staff directory works on the internal network"
unset PROXY_INTERNAL PROXY_IDP_UPSTREAM

webhook_host_pass # pass 6 (scripts/check-proxy-webhooks.sh)

# A half-configured own certificate must stop the container, never serve plain HTTP.
export PROXY_CERT_FILE=/pebble/own.crt
unset PROXY_KEY_FILE
compose up -d --force-recreate proxy >/dev/null 2>&1 || true
sleep 3
compose logs proxy 2>&1 | grep -q 'TLS_CERT_FILE and TLS_KEY_FILE go together' \
  || fail "a certificate without its key did not stop the proxy"
echo "proxy check passed"
