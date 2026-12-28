# syntax=docker/dockerfile:1.28@sha256:bb22d9815c728170f72750f4e5b0d672e06176142e1d602c7e66c050100b7e5b
# TLS-terminating reverse proxy (ADR 0030): Caddy with certificates from a public ACME CA.
# Base images are pinned by tag and digest; Renovate updates both.
# The release binary of the official image lags behind Go security fixes, so Caddy is rebuilt
# with a pinned Go toolchain (GOTOOLCHAIN, fetched and checksum-verified like any module) and
# patched dependencies. Raise GOTOOLCHAIN when trivy reports the Go stdlib; drop it once the
# builder image ships that Go or later. A patched version that Caddy's own go.mod does not carry
# yet is required in waflog/go.mod, and Go's minimal version selection raises the whole build
# to it; a --replace pins one exactly and would also hold back a newer version the graph needs,
# so it is only for a module the build must hold at one version. These requirements are
# indirect, and Renovate leaves indirect Go requirements alone unless renovate.json enables
# them, so check this list against the scanners when you raise Caddy. A version leaves this
# list once Caddy's own go.mod carries it or later; go mod tidy keeps the line in go.mod:
#   github.com/smallstep/certificates v0.31.0 and go.step.sm/crypto v0.96.1 (waflog/go.mod):
#     they no longer import github.com/go-jose/go-jose/v3, which has no fixed release for
#     GO-2026-6810 to GO-2026-6813 (CVE-2026-116585, -116586, -116587); Caddy's main branch moved
#     in commits 31f9f0cb and e3716ae1, with no change to Caddy's code,
#   golang.org/x/net v0.65.0 (waflog/go.mod; CVE-2026-78661, CVE-2026-97044, CVE-2026-97047),
#   github.com/go-jose/go-jose/v4 v4.1.9 (waflog/go.mod; CVE-2026-116587 from v4.1.6),
#   github.com/klauspost/compress v1.20.2 (replace; CVE-2026-116591, zstd decoder).
# The build fails when the binary still contains go-jose/v3 (the check after xcaddy build).
# The build fetches modules from proxy.golang.org and verifies them against sum.golang.org,
# which now and then fails with a transient HTTP/2 stream error. The build is therefore tried
# up to 3 times (waits of 10 s and 30 s); the module cache is a BuildKit cache mount, so a retry
# only fetches what is still missing. Checksum verification stays on: never set GOSUMDB=off,
# GONOSUMDB, GONOSUMCHECK or GOFLAGS=-insecure here.
FROM caddy:2.11.9-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS build
# Go 1.27.5 fixes the stdlib CVEs trivy reports for 1.27.3 (CVE-2026-97044, -97047, -97048,
# -97049, -97053).
ENV GOTOOLCHAIN=go1.27.5
# The WAF (ADR 0129 step 4): OWASP Coraza and the OWASP Core Rule Set come in through the
# proxy's own module waflog, whose go.mod pins both (Renovate's gomod manager proposes every
# release, ADR 0051). The module also holds the log encoder that keeps the request's URI, the
# matched data and every header out of the WAF's log lines. Its tests run here, with gofmt and
# go vet: an image whose encoder fails them is never built.
COPY waflog /src/waflog
COPY waf.caddy waf-exclusions.conf /src/
WORKDIR /src/waflog
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    attempt=1; \
    until go mod download; do \
      if [ "$attempt" -ge 3 ]; then echo "go mod download failed after $attempt attempts" >&2; exit 1; fi; \
      delay=10; if [ "$attempt" -eq 2 ]; then delay=30; fi; \
      echo "go mod download attempt $attempt failed; retrying in ${delay}s" >&2; \
      sleep "$delay"; attempt=$((attempt + 1)); \
    done \
 && unformatted=$(gofmt -l .) \
 && if [ -n "$unformatted" ]; then echo "gofmt: $unformatted" >&2; exit 1; fi \
 && go vet ./... && go test ./...
RUN --mount=type=cache,target=/go/pkg/mod \
    attempt=1; \
    until xcaddy build v2.11.9 \
        --with github.com/3Corners-Labs/OpenPlanner/deploy/proxy/waflog=/src/waflog \
        --replace github.com/klauspost/compress=github.com/klauspost/compress@v1.20.2 \
        --output /out/caddy; do \
      if [ "$attempt" -ge 3 ]; then echo "xcaddy build failed after $attempt attempts" >&2; exit 1; fi; \
      delay=10; if [ "$attempt" -eq 2 ]; then delay=30; fi; \
      echo "xcaddy build attempt $attempt failed; retrying in ${delay}s" >&2; \
      sleep "$delay"; attempt=$((attempt + 1)); \
    done \
 && go version -m /out/caddy > /out/buildinfo.txt \
 && if grep -F 'github.com/go-jose/go-jose/v3' /out/buildinfo.txt; then \
      echo "go-jose/v3 is in the binary: it has no fixed release (waflog/go.mod)" >&2; exit 1; \
    fi

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# Alpine's security updates the base tag does not carry yet, pinned: BusyBox
# (CVE-2026-140044, fixed from r32 on Alpine 3.24), OpenSSL
# (CVE-2026-107494, CVE-2026-124709) and zlib (1.4-r0: Alpine's record of CVE-2026-4738, which
# is in contrib/infback9, code libz does not contain; the pin clears the scanners' critical).
# A later update removes the pinned version from the mirror; then raise or drop the line.
# curl is not used (the health check uses busybox wget) and carries its own CVEs.
# /internal-ca receives the public root of the internal authority (ADR 0112); /proxy-status the
# proxy's report of the portal's settings it applied, which web reads (ADR 0129 step 2).
# Caddy runs as uid 10001 on unprivileged ports (8080/8443, published as 80/443). The file
# capability on the binary is removed: with cap_drop ALL and no-new-privileges the kernel
# refuses to exec a binary that asks for a capability it cannot get.
COPY --from=build /out/caddy /usr/bin/caddy
RUN apk add --no-cache busybox=1.37.0-r35 ssl_client=1.37.0-r35 \
        libcrypto3=3.5.10-r0 libssl3=3.5.10-r0 zlib=1.4-r0 \
 && setcap -r /usr/bin/caddy \
 && apk del --no-cache curl libcurl brotli-libs \
 && mkdir -p /internal-ca /proxy-status \
 && chown -R 10001:10001 /data /config /internal-ca /proxy-status
COPY Caddyfile /etc/caddy/Caddyfile
# The /idp route of the bundled identity provider (ADR 0126); imported only with IDP_UPSTREAM.
COPY idp.caddy /etc/caddy/idp.caddy
# The WAF's handler and its exclusions (ADR 0129 step 4); imported only when its mode is not off.
COPY waf.caddy /etc/caddy/waf.caddy
COPY waf-exclusions.conf /etc/caddy/waf-exclusions.conf
COPY webhooks-site.caddy /etc/caddy/webhooks-site.caddy
COPY --chmod=755 entrypoint.sh /usr/local/bin/entrypoint.sh
USER 10001:10001
EXPOSE 8080 8443
# The entrypoint checks the settings (a domain, and a mailbox or an own certificate; ADR 0064)
# and refuses to start otherwise: without them Caddy would serve plain HTTP on 8443.
CMD ["/usr/local/bin/entrypoint.sh"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:2019/config/"]
