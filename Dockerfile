# syntax=docker/dockerfile:1.29@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# Base images are pinned by tag and digest; Renovate updates both.

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

# The <openplanner-booking> Web Component (ADR 0035): bundled by esbuild here, never committed. Only
# the bundle reaches the runtime image; node and node_modules stay in this stage.
FROM node:26.15.1-bookworm-slim@sha256:91800df00693b328158b9ed5ed77eb28d63afdba500fed37789eed57dc17e214 AS widget
WORKDIR /widget
COPY widget/package.json widget/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY widget/src ./src
RUN npm run build

FROM python:3.12-alpine3.25@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/srv/.venv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-alpine3.25@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc AS runtime
# Release version (ADR 0029), set by main.yml on a v*.*.* tag; anything else is no release.
ARG APP_VERSION=""
# The git commit of the build (ADR 0052), set by main.yml on every image; empty locally.
ARG APP_COMMIT=""
# ADR 0116 point 6: a database last run by an older version upgrades through this release
# first; the release PR raises it. Images before it know no stop.
ARG MIN_UPGRADE_FROM="1.0.0"
# Alpine's security updates the base tag does not carry yet, pinned: BusyBox
# (CVE-2026-38753, CVE-2026-38755, CVE-2026-124747), Kerberos (CVE-2026-155441) and SQLite
# (CVE-2026-119586; from 3.54.1-r2 also CVE-2026-154739 and CVE-2026-154740, the two findings
# that waited for a fix, ADR 0157). A later update removes the pinned version from the mirror;
# then raise or drop the line.
RUN apk add --no-cache \
      busybox=1.38.0-r13 \
      busybox-binsh=1.38.0-r13 \
      krb5-libs=1.22.5-r0 \
      sqlite-libs=3.54.1-r2 \
      ssl_client=1.38.0-r13
RUN addgroup -S -g 10001 app \
 && adduser -S -D -H -u 10001 -G app -s /sbin/nologin app
WORKDIR /srv
COPY --from=build /srv/.venv /srv/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY --from=widget /widget/dist/openplanner-booking.js ./widget/dist/openplanner-booking.js
# The manual is rendered in the portal (ADR 0033).
COPY docs/manual ./docs/manual
# The release notes of the help (app.web.release_notes), at the same place as in the repository.
COPY CHANGELOG.md ./CHANGELOG.md
# ADR 0144: the release notes for readers; the candidate's build adds stamps.json to the folder.
COPY docs/release-notes ./docs/release-notes
# The data volume (SQLite database, worker heartbeat) and the portal-certs volume (the own
# certificate handed to the proxy, ADR 0070) are the only writable paths. They are also writable
# for group 0: OpenShift's SCC restricted-v2 runs the image under a random uid that is a member
# of group 0 only (ADR 0130).
RUN mkdir /srv/data /srv/portal-certs \
 && chown app:app /srv/data /srv/portal-certs \
 && chgrp 0 /srv/data /srv/portal-certs \
 && chmod g=u /srv/data /srv/portal-certs
# Summer and winter time come from the pinned `tzdata` package (uv.lock, Renovate), not from
# whatever the base image happens to ship: an empty PYTHONTZPATH makes zoneinfo use only it.
ENV APP_VERSION=${APP_VERSION} \
    APP_COMMIT=${APP_COMMIT} \
    MIN_UPGRADE_FROM=${MIN_UPGRADE_FROM} \
    PATH=/srv/.venv/bin:$PATH \
    PYTHONPATH=/srv \
    PYTHONTZPATH="" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
VOLUME ["/srv/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-m", "app.healthcheck"]
# Access logs are off: request paths will carry management tokens (/b/{token}).
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
