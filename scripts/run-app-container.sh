#!/usr/bin/env sh
# Start IMAGE hardened (read-only rootfs, non-root, no capabilities) on port 8000 as
# container "app", then wait until /readyz answers. Used by every CI job that needs a
# running app. Usage: scripts/run-app-container.sh <image> [extra docker run options...]
# APP_HOST_PORT (default 8000) is the port it is published on and APP_CONTAINER (default "app") the
# container's name, for a second stack next to the first (scripts/run-bundled-idp-stack.sh), which
# also sets APP_BIND (default none: every interface) to "127.0.0.1:" to publish on the loopback only.
set -eu

port="${APP_HOST_PORT:-8000}"
name="${APP_CONTAINER:-app}"

image="$1"
shift
# Throwaway CI container: development mode (generated token key, http base URL).
docker run -d --name "$name" --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges \
  -e ENVIRONMENT=dev \
  "$@" \
  -p "${APP_BIND:-}$port:8000" "$image" >/dev/null

if [ "$(docker exec "$name" id -u)" = "0" ]; then
  echo "container runs as root" >&2
  exit 1
fi

for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$port/readyz" >/dev/null 2>&1; then
    echo "app ready"
    exit 0
  fi
  sleep 1
done
docker logs "$name" >&2
echo "app did not become ready" >&2
exit 1
