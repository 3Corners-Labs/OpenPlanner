# syntax=docker/dockerfile:1.28@sha256:bb22d9815c728170f72750f4e5b0d672e06176142e1d602c7e66c050100b7e5b
# Base images are pinned by tag; Renovate pins and updates their digests.

FROM ghcr.io/astral-sh/uv:0.13.6 AS uv

# The <openplanner-booking> Web Component (ADR 0035): bundled by esbuild here, never committed. Only
# the bundle reaches the runtime image; node and node_modules stay in this stage.
FROM node:26.15.1-bookworm-slim@sha256:91800df00693b328158b9ed5ed77eb28d63afdba500fed37789eed57dc17e214 AS widget
WORKDIR /widget
COPY widget/package.json widget/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY widget/src ./src
RUN npm run build

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/srv/.venv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS runtime
# Release version (ADR 0029), set by main.yml on a v*.*.* tag; anything else is no release.
ARG APP_VERSION=""
# The git commit of the build (ADR 0052), set by main.yml on every image; empty locally.
ARG APP_COMMIT=""
# ADR 0116 point 6: a database last run by an older version upgrades through this release
# first; the release PR raises it. Images before it know no stop.
ARG MIN_UPGRADE_FROM="1.0.0"
# Debian's security updates that the base tag (last built 2026-11-24) does not carry yet, all HIGH:
# OpenSSL CVE-2026-84782, glibc CVE-2026-136270, util-linux CVE-2026-53613, PAM CVE-2025-6020,
# shadow CVE-2026-150246, zstd CVE-2026-124851, zlib CVE-2026-85091.
# Remove a line once the python:3.12-slim-bookworm image carries that version or a later one.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bsdutils=1:2.38.1-5+deb12u4 \
      libblkid1=2.38.1-5+deb12u4 \
      libc-bin=2.36-9+deb12u15 \
      libc6=2.36-9+deb12u15 \
      libmount1=2.38.1-5+deb12u4 \
      libpam-modules=1.5.2-6+deb12u3 \
      libpam-modules-bin=1.5.2-6+deb12u3 \
      libpam-runtime=1.5.2-6+deb12u3 \
      libpam0g=1.5.2-6+deb12u3 \
      libsmartcols1=2.38.1-5+deb12u4 \
      libssl3=3.0.22-1~deb12u2 \
      libuuid1=2.38.1-5+deb12u4 \
      libzstd1=1.5.4+dfsg2-5+deb12u1 \
      login=1:4.13.1+dfsg1-0+deb12u1 \
      mount=2.38.1-5+deb12u4 \
      passwd=1:4.13.1+dfsg1-0+deb12u1 \
      util-linux=2.38.1-5+deb12u4 \
      util-linux-extra=2.38.1-5+deb12u4 \
      zlib1g=1:1.2.13.dfsg-1+deb12u1 \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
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
