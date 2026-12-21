#!/usr/bin/env bash
# Reads the live guardrails of the repository and its organisation into one JSON file per
# section, for scripts/guardrail_audit.py (ADR 0109). Needs gh with a token that has
# Administration: read on the repository and the organisation (the audit app in CI, an
# administrator's own login on a laptop). A section that cannot be read is left out, and the
# audit reports it as unreadable.
#
# A read-only app sees less through REST than an administrator: the merge settings come back
# null, a ruleset's bypass actors empty and the collaborator list empty (first audit run,
# 2026-11-02). Those three are read a second way: the merge settings and bypass actors through
# GraphQL, the collaborators as each known user's own role plus the organisation's owners.
# What still cannot be seen stays null, and the audit reports it as unreadable, not as drift.
#
# Two sections need more than the app has (ADR 0120): the Actions event policies, which GitHub
# serves only to Administration: write (the app's read fails, and the baseline lists them as
# known unseen), and the decision gate's runs, read with RUNS_TOKEN when it is set.
#
# Usage: scripts/guardrail-fetch.sh OUT_DIR [OWNER/REPO]
set -uo pipefail

out="${1:?usage: guardrail-fetch.sh OUT_DIR [OWNER/REPO]}"
repo="${2:-${GITHUB_REPOSITORY:?set GITHUB_REPOSITORY or pass OWNER/REPO}}"
org="${repo%%/*}"
baseline="${GUARDRAILS_BASELINE:-$(dirname "$0")/../.github/guardrails.json}"
mkdir -p "$out"

# One section: run the command, keep its output only when it succeeded.
section() {
  local name=$1; shift
  if "$@" > "$out/$name.json.tmp" 2> "$out/$name.err"; then
    mv "$out/$name.json.tmp" "$out/$name.json"
    rm -f "$out/$name.err"
  else
    rm -f "$out/$name.json.tmp"
    echo "::warning::cannot read $name: $(head -c 200 "$out/$name.err")"
  fi
}

# GraphQL's view of the repository: merge settings and every ruleset's bypass actors.
graphql() {
  # shellcheck disable=SC2016 # the $ are GraphQL variables, passed with -F
  gh api graphql -F owner="$org" -F name="${repo#*/}" -f query='
    query($owner: String!, $name: String!) {
      repository(owner: $owner, name: $name) {
        mergeCommitAllowed rebaseMergeAllowed squashMergeAllowed deleteBranchOnMerge autoMergeAllowed
        rulesets(first: 50) { nodes { name bypassActors(first: 50) { nodes {
          bypassMode repositoryRoleDatabaseId actor { __typename ... on App { databaseId } }
        } } } }
      }
    }' --jq .data.repository
}

# Each ruleset; bypass actors from GraphQL when REST hides them, null when neither shows them
# in full (the audit app's token gets the actors from GraphQL with their bypass mode as null).
rulesets() {
  local ids graph
  ids=$(gh api "repos/$repo/rulesets" --jq '.[].id') || return 1
  graph=$(graphql 2>/dev/null || echo '{}')
  for id in $ids; do gh api "repos/$repo/rulesets/$id" || return 1; done | jq -s --argjson g "$graph" '
    map(. as $r
      | ([$g.rulesets.nodes[]? | select(.name == $r.name) | .bypassActors.nodes] | first) as $via
      | if (($r.bypass_actors // []) | length) > 0 then .
        elif $via != null and any($via[]; .bypassMode == null) then .bypass_actors = null
        elif $via != null and ($via | length) > 0 then .bypass_actors = [$via[] | {
            actor_type: (if .actor.__typename == "App" then "Integration" else "RepositoryRole" end),
            actor_id: (.actor.databaseId // .repositoryRoleDatabaseId),
            bypass_mode: (.bypassMode | ascii_downcase)}]
        elif $via != null then .bypass_actors = []
        else .bypass_actors = null end)'
}

# The repository; merge settings from GraphQL when REST leaves them null.
repository() {
  local rest graph
  rest=$(gh api "repos/$repo") || return 1
  graph=$(graphql 2>/dev/null || echo '{}')
  jq -n --argjson r "$rest" --argjson g "$graph" '$r
    | .allow_merge_commit //= $g.mergeCommitAllowed
    | .allow_rebase_merge //= $g.rebaseMergeAllowed
    | .allow_squash_merge //= $g.squashMergeAllowed
    | .delete_branch_on_merge //= $g.deleteBranchOnMerge
    | .allow_auto_merge //= $g.autoMergeAllowed'
}

# Users with more than read access. The list comes back empty for an app, so then each user of
# the baseline is asked for their own role, and the organisation's owners (admin everywhere)
# are added; an empty answer stays empty and the audit reports it as unreadable.
collaborators() {
  local listed
  listed=$(gh api --paginate "repos/$repo/collaborators?affiliation=all" \
    --jq '[.[] | {login, role_name}]' | jq -s 'add // []') || return 1
  if [ "$(jq length <<< "$listed")" -gt 0 ]; then echo "$listed"; return 0; fi
  {
    jq -r '.collaborators // {} | keys[]' "$baseline" 2>/dev/null | while read -r login; do
      gh api "repos/$repo/collaborators/$login/permission" --jq "{login: \"$login\", role_name}" \
        2>/dev/null || true
    done
    gh api --paginate "orgs/$org/members?role=admin" --jq '.[] | {login, role_name: "admin"}' \
      2>/dev/null || true
  } | jq -s 'map(select(.role_name != "read" and .role_name != "none" and .role_name != null))
              | unique_by(.login)'
}

# The latest runs of the decision gate, for the runs GitHub did not start (ADR 0120). Read
# with RUNS_TOKEN (the workflow's own token, `actions: read`) when it is set, because the audit
# app has no Actions permission; on a laptop it is unset and gh uses the administrator's login.
gate_runs() {
  GH_TOKEN="${RUNS_TOKEN:-${GH_TOKEN:-}}" gh api \
    "repos/$repo/actions/workflows/decision-gate.yml/runs?per_page=100" \
    --jq '[.workflow_runs[] | {id, event, conclusion, created_at, html_url}]'
}

environments() {
  local names
  names=$(gh api "repos/$repo/environments" --jq '.environments[].name') || return 1
  for name in $names; do
    gh api "repos/$repo/environments/$name" --jq '{name, deployment_branch_policy}' || return 1
    gh api "repos/$repo/environments/$name/deployment-branch-policies" \
      --jq "{name: \"$name\", branches: [.branch_policies[] | {name, type}]}" || return 1
  done | jq -s 'group_by(.name) | map(add)'
}

section rulesets rulesets
section repository repository
section actions_workflow gh api "repos/$repo/actions/permissions/workflow"
section actions gh api "repos/$repo/actions/permissions"
# ADR 0150: whose pull requests from a fork wait for a maintainer before their workflows run,
# and whether a vulnerability can be reported privately. Each has its own address.
section actions_fork_approval gh api "repos/$repo/actions/permissions/fork-pr-contributor-approval"
section vulnerability_reporting gh api "repos/$repo/private-vulnerability-reporting"
# The Actions event policies that apply to the repository, the organisation's and the
# enterprise's included (ADR 0120). GitHub serves them only to Administration: write, so the
# audit app's read fails and the section stays unread; an administrator's login reads them.
# The list leaves each policy's `conditions` and `rules` null (read on 2026-12-19), so every
# policy is read again from the address the list gives for it (`_links.self.href`), the
# organisation's and the enterprise's included.
policies() {
  local list href
  list=$(gh api "repos/$repo/actions/policies?has_parents=true&per_page=100" --jq '.policies') \
    || return 1
  for href in $(jq -r '.[]._links.self.href' <<<"$list"); do
    gh api "${href#https://api.github.com/}" || return 1
  done | jq -s '.'
}
section actions_policies policies
section gate_runs gate_runs
section environments environments
section collaborators collaborators
section organisation gh api "orgs/$org"
section installations gh api --paginate "orgs/$org/installations" --jq '.installations'
section bypasses gh api --paginate "repos/$repo/rulesets/rule-suites?rule_suite_result=bypass&time_period=day" \
  --jq '[.[] | {actor_name, ref, pushed_at, result}]'
ls "$out"
