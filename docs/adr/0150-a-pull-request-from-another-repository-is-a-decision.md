# 0150. A pull request from another repository is a decision, and code of others waits for a person

Status: accepted (2026-12-21, `po:approved` on #PRNUMBER), requested by the product owner. Extends
ADR 0078 (point 1: what a decision is), ADR 0104 (the approval and its withdrawal now also guard
a fork's pull request) and ADR 0109 (the baseline records three more settings). Built (steps 0
to 2), see *Build status*: the gate, the workflow, the decision paths, the audit sections and
the baseline are in the pull request that adds this ADR; the three settings in GitHub were set
on 2026-12-21.

## Context

The repository is public since v0.4.0. Anyone can fork it and open a pull request, one fork
exists, and a party that builds on the code will send work back the same way. Installations
take their releases from this repository, so what merges here reaches them.

What a third party could and could not do, read from the repository and from GitHub's live
settings on 2026-12-21:

- **Writing to `main` is closed.** The ruleset `main` has no bypass and requires a pull
  request, the merge queue and eleven checks; two accounts can write, and the organisation
  gives nobody access by default. CI on a fork's pull request runs with a read-only token and
  no secrets. `pull_request_target` runs for the decision gate alone, from the base (ADR 0120).
- **Nothing made a person look at a fork's code.** The ruleset asks for no approving review,
  there is no `CODEOWNERS`, and the decision gate judged a pull request by its paths and its
  title, never by where it came from. A fork's pull request that touched only build-work paths
  passed the gate and would merge on green as soon as anyone with write access enabled
  auto-merge, which is the routine step for every pull request here (ADR 0078: build work
  merges on green, nobody asks). The signature on an image proves where it was built, not that
  anyone read what went into it.
- **A fork's workflows needed approval only the first time.** The setting was *first-time
  contributors*: after one merged pull request, that contributor's later pull requests start
  CI without anyone looking.
- **Pinned actions were our own rule only.** `make pins` checks the references in our files;
  GitHub itself did not require a full commit SHA, so a reference inside an action we call was
  never checked. Read on 2026-12-21: every nested reference of every action we use is pinned.
- **`renovate.json` and the watch on the guardrails were build work.** `renovate.json` decides
  which code of others comes in, how soon (`minimumReleaseAge`) and whether a pull request may
  merge by itself (`automerge`, not set today). `scripts/guardrail_audit.py` and
  `scripts/guardrail-fetch.sh` are the hourly watch of ADR 0109; a change that blinds it would
  have merged on green.
- **A vulnerability could not be reported through GitHub.** `SECURITY.md` names a contact that
  is not published yet (open point O10).

Options weighed:

- **(a) A required approving review, or `CODEOWNERS`.** Rejected, as in ADR 0104: pull
  requests are written under the product owner's own account, and GitHub refuses an approval of
  one's own pull request, so every pull request would stop. It becomes possible with a second
  maintainer.
- **(b) The gate asks who wrote the pull request and what that account may do.** One more call
  per pull request, a different answer for an app than for a person, and a rule that reads
  "the author", while the question is who pushed the commits. Rejected for (c).
- **(c) The gate looks at where the branch is.** Only an account or app with write access can
  push a branch into this repository. A pull request whose branch is here was pushed by
  someone the repository already trusts; a branch anywhere else was not. The event on the pull
  request carries the name, so the run on the pull request needs no call for it.
- **(d) A wider list of decision paths: `Dockerfile`, `uv.lock`, `scripts/install.sh`,
  `scripts/updater/`, `deploy/`.** Counted over the last 300 merges into `main`: 18, 19, 28, 14
  and 42 of them touched these paths, between 5 % and 14 % each. Every one would wait for the
  product owner, who then becomes the merge manager that ADR 0078 took away. They reach an
  installation only through a release tag (an installation checks out `vX.Y.Z`), and the
  release pull request is a decision. Rejected for now; point 4 keeps the list short, and
  adding a path later is one line and a decision.

## Decision

1. **A pull request from another repository is a decision, whatever it changes.** The gate
   compares the repository the pull request's branch is in (`head.repo.full_name`) with this
   repository, ignoring case. Any other repository, and a name that is empty or unknown (a
   deleted fork, a read that failed), makes the pull request a decision with the reason *the
   pull request comes from another repository (name)*. It passes only with `po:approved`, set
   last by an administrator (ADR 0104). The rule looks at where the commits were pushed, not at
   who opened the pull request.
2. **The merge queue judges it too.** The queue's run is the one that merges (ADR 0088). For
   every pull request in the group the workflow reads the head repository through the API and
   hands it to the gate (`--pull-head N=NAME`, next to `--repository`). A pull request whose
   head repository was not given fails the check, and a read that fails leaves the name empty,
   which counts as another repository: the gate fails closed.
3. **A push from the fork takes the approval back.** This is ADR 0104 unchanged: a push by
   anyone who is not an administrator removes the label, and that run counts no approval. The
   product owner approves what they read, not what arrives afterwards.
4. **Three more decision paths.** `renovate.json`, `scripts/guardrail_audit.py` and
   `scripts/guardrail-fetch.sh` join the fixed list in `scripts/decision_gate.py`: what decides
   which code of others comes in, and the watch on the guardrails. The baseline itself
   (`.github/guardrails.json`) already was one.
5. **Three settings in GitHub, recorded in the baseline and compared every hour.**
   - Workflows of a fork's pull request wait for a maintainer for **all external
     contributors** (`fork_pull_requests/approval_policy`).
   - Actions must be **pinned to a full commit SHA** (`actions/sha_pinning_required`): GitHub
     refuses a run that uses a reference by tag, also inside an action we call.
   - **Private vulnerability reporting** is on (`vulnerability_reporting/enabled`), and
     `SECURITY.md` names it.
   `scripts/guardrail-fetch.sh` reads the two new addresses, `scripts/guardrail_audit.py`
   compares them, and a looser value is drift (ADR 0109).
6. **A branch in this repository stays build work by its paths.** Whoever pushes someone
   else's commits into a branch here takes them over and answers for them, as for their own.
   Renovate's and the release app's pull requests are branches here, so nothing changes for
   them, except a change to `renovate.json` (point 4).

## Settings

None in the application: nothing here is read by an installation (ADR 0042 does not apply).
The three settings of point 5 are GitHub's, set by an administrator of the repository and
recorded in `.github/guardrails.json`:

| Key in the baseline | Value | Where in GitHub |
|---|---|---|
| `fork_pull_requests/approval_policy` | `all_external_contributors` | *Settings → Actions → General → Approval for running fork pull request workflows* |
| `actions/sha_pinning_required` | `true` | *Settings → Actions → General → Actions permissions* |
| `vulnerability_reporting/enabled` | `true` | *Settings → Advanced Security → Private vulnerability reporting* |

**Fixed on purpose:** the rule of point 1 and the list of decision paths live in
`scripts/decision_gate.py`; changing either is itself a decision (ADR 0078). There is no
switch that lets a fork's pull request merge on green.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #PRNUMBER | merged |
| 1 | `outside()`, `--repository`, `--head-repository` and `--pull-head N=NAME` in `scripts/decision_gate.py`; the head repository handed over in `.github/workflows/decision-gate.yml` on the pull request and in the merge queue; three more decision paths; the sections `fork_pull_requests` and `vulnerability_reporting` in `scripts/guardrail-fetch.sh`, `scripts/guardrail_audit.py` and `.github/guardrails.json`, with `sha_pinning_required` expected `true`; tests; `CONTRIBUTING.md`, `SECURITY.md`, runbook, threat model | #PRNUMBER | merged |
| 2 | The three settings of point 5 set in GitHub and read back, by Claude Code on the product owner's instruction in the conversation | – | built (2026-12-21) |

## Consequences

- An outside contributor's pull request shows a red *decision gate* until the product owner
  has read it and set the label, and again after every push. `CONTRIBUTING.md` says so, so
  nobody waits without knowing why.
- The product owner reads every pull request from a fork. Today that is rare; when it becomes
  a stream, a second maintainer and option (a) are the next step.
- Not covered, and named so nobody reads more into this: an account or a session with write
  access that pushes harmful code into a branch here (the paths of ADR 0078 and point 4 still
  wait for the label; other code does not); the application code of our own pull requests;
  and a dependency that turns harmful after its three days (`minimumReleaseAge`, hashes,
  `pip-audit` and the licence list are what stands there).
- A change to `renovate.json` waits for the label: 6 of the last 300 merges.
- An update of an action whose own references are not pinned to a SHA fails at the start of
  its run, on that update's pull request and not on `main`. The answer is to keep the old
  version until the action pins, or to replace it.
- Between setting the three settings and the merge of this pull request, the hourly audit
  reports `actions/sha_pinning_required` as drift against `main`'s old baseline. The issue
  closes itself on the first run after the merge.
- GitHub's documentation does not say which permission reads the two new addresses. If the
  audit app's token is refused, the hourly report names the section as unreadable, and it is
  then listed under `known_unseen` with its reason, as ADR 0109 and ADR 0120 did for what a
  read-only token cannot see; an administrator's `--full` run reads it either way.
