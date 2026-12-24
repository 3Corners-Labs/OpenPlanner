#!/usr/bin/env bash
# Build the public website in CI, the one recipe for every run that builds it (ADR 0087,
# ADR 0154): the job `site` of main.yml (every merge to main, every release tag) and the
# hand-started workflow site.yml (publish from main between releases).
#
# Usage: scripts/site-ci-build.sh <dist directory> <commit>
#
# It fetches the releases for the page's fallback list, downloads the newest recorded
# walkthrough, and builds the site into <dist directory>. Needs `gh` with GH_TOKEN, `jq`, `uv`
# with the locked environment, GITHUB_REPOSITORY and RUNNER_TEMP.
set -euo pipefail

dist="${1:?usage: site-ci-build.sh <dist directory> <commit>}"
commit="${2:?usage: site-ci-build.sh <dist directory> <commit>}"
tmp="${RUNNER_TEMP:?RUNNER_TEMP is not set}"

# The newest hundred releases are mostly candidates; the latest stable release is asked for on
# its own so it is on the page however many candidates came after it. The page's script
# refreshes the list from GitHub in the browser (ADR 0110); this is its fallback.
gh api "repos/$GITHUB_REPOSITORY/releases?per_page=100" > "$tmp/all.json"
# No stable release yet is a 404 and leaves the list as it is; any other failure (a rate limit,
# the network) stops the build, so the page never quietly lacks its latest release.
if ! gh api "repos/$GITHUB_REPOSITORY/releases/latest" > "$tmp/latest.json" 2> "$tmp/latest.err"; then
  if grep -q "HTTP 404" "$tmp/latest.err"; then
    echo '{}' > "$tmp/latest.json"
  else
    cat "$tmp/latest.err" >&2
    exit 1
  fi
fi
jq -s '.[0] + (if .[1].tag_name then [.[1]] else [] end)' "$tmp/all.json" "$tmp/latest.json" > "$tmp/releases.json"

# The newest release that carries the recorded walkthrough (tour.yml).
tag="$(jq -r '[.[] | select(any(.assets[]; .name == "tour.webm"))][0].tag_name // empty' "$tmp/releases.json")"
if [ -n "$tag" ]; then
  gh release download "$tag" --dir site/static/media --pattern 'tour*' --clobber
else
  echo "::notice::no release carries a recording yet; the page says it is coming"
fi

# The build reads nothing from GitHub, so it runs without the token.
env -u GH_TOKEN uv run python -m scripts.build_site --out "$dist" --releases "$tmp/releases.json" --commit "$commit"
