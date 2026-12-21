#!/usr/bin/env bash
# The release scenarios on the test cluster (ADR 0147; docs/release-scenarios.md).
#
#   release-scenarios.sh run      start a run against the version the installation runs, follow
#                                 its log, and exit with its result (non-zero when a scenario failed)
#   release-scenarios.sh report   copy the latest Allure site from the reports volume to
#                                 ./release-report (or $REPORT_OUT) and say how to open it
#   release-scenarios.sh logs     the log of the latest run
#
# The version and the commit come from the running image (`python -m app.cli version`): neither
# /api/v1/instance nor /readyz says them. The commit must be a full one, so the Job can fetch the
# suite at exactly that commit; RELEASE_COMMIT overrides it (a local build without one).
# Needs kubectl with a context on the test cluster; NAMESPACE (default openplanner) and
# DEPLOYMENT (default openplanner, the Helm release) name where the installation runs.
set -euo pipefail

NAMESPACE="${NAMESPACE:-openplanner}"
DEPLOYMENT="${DEPLOYMENT:-openplanner}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="$HERE/manifests/release-scenarios/job.yaml"
LABEL="app.kubernetes.io/name=release-scenarios"
IMAGE="$(sed -n 's/^ *image: \(mcr.microsoft.com\/playwright:[^ ]*\).*/\1/p' "$TEMPLATE")"
# How long a run may take (the Job's own activeDeadlineSeconds), and the margin `run` allows on
# top for a pod that waits for a node before it starts.
DEADLINE="$(sed -n 's/^ *activeDeadlineSeconds: *\([0-9][0-9]*\).*/\1/p' "$TEMPLATE")"
START_MARGIN=300
# One `run` at a time: two would book the same services and count the same agenda rows. Creating
# this ConfigMap is the lock (the API server refuses a second one with AlreadyExists, so two
# invocations can never both hold it); it is deleted when the invocation that made it ends.
LOCK="release-scenarios-lock"
HOLDS_LOCK=""
# The report pod of this invocation, deleted on exit whatever happens (a global, so the trap
# still sees it after report() returns).
REPORT_POD=""
# Where `run` keeps kubectl's last error while it waits.
ERRORS=""
cleanup() {
  [ -z "$ERRORS" ] || rm -f "$ERRORS"
  [ -z "$REPORT_POD" ] || k delete pod "$REPORT_POD" --wait=false >/dev/null 2>&1 || true
  [ -z "$HOLDS_LOCK" ] || k delete configmap "$LOCK" --wait=false >/dev/null 2>&1 || true
}
trap cleanup EXIT

k() { kubectl -n "$NAMESPACE" "$@"; }

fail() {
  echo "release-scenarios: $*" >&2
  exit 2
}

latest_job() {
  k get jobs -l "$LABEL" --sort-by=.metadata.creationTimestamp -o name | tail -n 1
}

# The runs that have not finished, also those whose invocation ended before its Job did.
active_jobs() {
  k get jobs -l "$LABEL" -o jsonpath='{range .items[?(@.status.active)]}{.metadata.name}{"\n"}{end}'
}

run() {
  local about version commit base run_id manifest job
  k get secret release-scenarios >/dev/null || fail "the Secret release-scenarios is missing (docs/release-scenarios.md)"
  k create configmap "$LOCK" --from-literal=started="$(date -u +%Y-%m-%dT%H:%M:%SZ)" >/dev/null 2>&1 ||
    fail "another run holds the lock (configmap $LOCK); wait for it, or delete the configmap if that run was killed"
  HOLDS_LOCK=1
  [ -z "$(active_jobs)" ] || fail "a run is still going ($(active_jobs | tr '\n' ' ')); wait for it or delete it"
  [[ "$DEADLINE" =~ ^[0-9]+$ ]] || fail "no activeDeadlineSeconds in $TEMPLATE"
  about="$(k exec "deploy/$DEPLOYMENT" -c web -- python -m app.cli version)"
  version="$(printf '%s\n' "$about" | sed -n 's/^version //p')"
  commit="${RELEASE_COMMIT:-$(printf '%s\n' "$about" | sed -n 's/^commit //p')}"
  base="$(k exec "deploy/$DEPLOYMENT" -c web -- printenv PUBLIC_BASE_URL)"
  run_id="$(date -u +%Y%m%d-%H%M%S)"

  [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || fail "the installation reports no full commit ('$commit'); set RELEASE_COMMIT"
  [[ "$version" =~ ^[0-9A-Za-z.+-]{1,64}$ ]] || fail "unexpected version '$version'"
  [[ "$base" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || fail "unexpected PUBLIC_BASE_URL '$base'"

  manifest="$(sed -e "s|__RUN_ID__|$run_id|g" -e "s|__COMMIT__|$commit|g" \
    -e "s|__VERSION__|$version|g" -e "s|__BASE_URL__|$base|g" "$TEMPLATE")"
  job="$(printf '%s\n' "$manifest" | k create -f - -o name)"
  echo "started $job: version $version, commit $commit"

  # Follow the log once the pod runs, then read the Job's own verdict. The Job ends itself after
  # activeDeadlineSeconds; a Job that was deleted, or a pod that never got a node, ends the wait
  # at that deadline plus the start margin.
  # Only NotFound means the Job is gone; any other error of kubectl (a dropped connection, a
  # timeout of the API server) is retried until the deadline.
  local ends=$((SECONDS + DEADLINE + START_MARGIN)) status succeeded failed
  ERRORS="$(mktemp "${TMPDIR:-/tmp}/release-scenarios.XXXXXX")"
  k wait --for=condition=Ready pod -l "batch.kubernetes.io/job-name=${job#job.batch/}" --timeout="${START_MARGIN}s" >/dev/null || true
  k logs -f "$job" || true
  while ((SECONDS < ends)); do
    if ! status="$(k get "$job" -o jsonpath='{.status.succeeded}/{.status.failed}' 2>"$ERRORS")"; then
      grep -q NotFound "$ERRORS" && fail "$job is gone"
      echo "release-scenarios: kubectl could not read $job, trying again: $(head -n 1 "$ERRORS")" >&2
      sleep 5
      continue
    fi
    succeeded="${status%%/*}"
    failed="${status#*/}"
    if [ "$succeeded" = "1" ]; then
      echo "passed: $job"
      return 0
    fi
    if [ -n "$failed" ]; then
      echo "failed: $job (release-scenarios.sh report for the report)" >&2
      return 1
    fi
    sleep 5
  done
  fail "$job has no verdict after $((DEADLINE + START_MARGIN)) s; see kubectl -n $NAMESPACE describe $job"
}

report() {
  local out="${REPORT_OUT:-./release-report}" pod
  [ ! -e "$out" ] || fail "$out exists; remove it or set REPORT_OUT"
  # A name of its own per invocation, so a pod an interrupted run left behind is never in the way.
  pod="release-scenarios-report-$(date -u +%Y%m%d%H%M%S)"
  REPORT_POD="$pod"
  # A short-lived pod with the volume read-only; the Job's image has tar for `kubectl cp`.
  k run "$pod" --image="$IMAGE" --restart=Never --labels="$LABEL" \
    --overrides="$(cat <<JSON
{"spec": {"automountServiceAccountToken": false,
  "securityContext": {"runAsNonRoot": true, "runAsUser": 1001, "runAsGroup": 1001, "seccompProfile": {"type": "RuntimeDefault"}},
  "containers": [{"name": "$pod", "image": "$IMAGE", "command": ["sleep", "600"],
    "securityContext": {"allowPrivilegeEscalation": false, "readOnlyRootFilesystem": true, "capabilities": {"drop": ["ALL"]}},
    "resources": {"requests": {"cpu": "10m", "memory": "32Mi"}, "limits": {"memory": "128Mi"}},
    "volumeMounts": [{"name": "reports", "mountPath": "/reports", "readOnly": true}]}],
  "volumes": [{"name": "reports", "persistentVolumeClaim": {"claimName": "release-scenarios-reports", "readOnly": true}}]}}
JSON
)" >/dev/null
  k wait --for=condition=Ready "pod/$pod" --timeout=180s >/dev/null
  k cp "$pod:/reports/site" "$out" >/dev/null
  echo "the latest report is in $out; open it with: (cd e2e && npx allure open $(cd "$out" && pwd))"
}

logs() {
  local job
  job="$(latest_job)"
  [ -n "$job" ] || fail "no run yet"
  k logs "$job"
}

case "${1:-}" in
  run) run ;;
  report) report ;;
  logs) logs ;;
  *) echo "usage: $0 run|report|logs" >&2; exit 2 ;;
esac
