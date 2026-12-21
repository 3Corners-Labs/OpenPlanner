# 0150. A pull request from another repository is a decision, and code of others waits for a person

Status: accepted (2026-12-21), requested by the product owner; as a decision it merges only
with `po:approved` on #1183. Extends ADR 0078 (point 1: what a decision is), ADR 0104 (a fork's
pull request needs the label and a review of its head commit) and ADR 0109 (the baseline
records three more settings). Partly built (steps 0 to 2), see *Build status*: the gate, the
workflow, the decision paths, the audit sections and the baseline are in the pull request that
adds this ADR, and the three settings in GitHub were set on 2026-12-21. Step 3 is not built:
the rule is proven by tests on the gate and has not yet judged a real pull request from a
fork, which can only be done once the gate on `main` carries it.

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
  someone the repository already trusts; a branch anywhere else was not. The name is read
  through the API in the run itself, with the head commit and the reviews (point 2).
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
   pull request comes from another repository (name)*. The rule looks at where the commits
   were pushed, not at who opened the pull request.
2. **The merge queue judges it too.** The queue's run is the one that merges (ADR 0088). On
   the pull request and for every pull request in the group, the workflow reads through the
   API where the branch is, the head commit and the reviews, and adds them to that pull
   request's events file; the gate reads the file and calls nothing. A read that fails adds
   nothing, and a pull request without a known head counts as another repository without an
   approval: the gate fails closed, for build work too. `--repository` defaults to
   `GITHUB_REPOSITORY`, so a workflow that forgets the argument still judges.
3. **The approval names the commit that was read.** A fork's pull request passes with two
   things together: the label `po:approved`, set last by an administrator (ADR 0104), and an
   **approving review by an administrator of exactly its head commit**. The label belongs to
   the pull request and says nothing about which commit was read; a review carries the commit
   it was given for. ADR 0104's withdrawal still takes the label off on a push by anyone who
   is not an administrator, but that runs on a push event only. The review closes what it
   leaves open: a pull request that was closed, pushed to and reopened, and a push that lands
   just before the label is set. That administrator's later *changes requested* or a
   dismissed review counts as no approval, and so does any administrator's standing request
   for changes. A review says nothing about the base it was read against, and the author can
   move the pull request to another base branch without a push: a review given before the
   last change of base counts no more, whether the base was changed by hand, moved by GitHub
   when the base branch merged, or rewritten. On the pull request the head that is read must
   be the commit the run judges; when a push came in between, that run counts no approval and
   the run for the new head decides. In the merge queue the judged commit is the queue's
   squash commit, so there the head is the one read when the group runs. The order for the product owner is: read, approve the
   review, then set the label; the label's event starts the run that reads both (a review
   starts none, because its event would run the pull request's own copy of the workflow). The
   review is given for the commit that was read, by naming it (`commit_id`, the command is in
   the runbook): GitHub otherwise takes the newest commit at the moment of approving. Option
   (a) stays rejected for every pull request; for a fork's it works, because the product owner
   is never its author.
4. **More decision paths.** `renovate.json`, `scripts/guardrail_audit.py` and
   `scripts/guardrail-fetch.sh` join the fixed list in `scripts/decision_gate.py`: what decides
   which code of others comes in, and the watch on the guardrails. So do
   `scripts/report_issue.py`, which the watch imports, and `scripts/__init__.py`, the package
   file it is imported through. The baseline itself (`.github/guardrails.json`) already was
   one. A file named `.gitattributes`, in any directory, is a decision as well: it tells git
   how to write other files into a checkout (an encoding, line endings), the gate's own
   included. This covers a change to those files, not every file Python could load in their
   place; for the gate point 7 closes that, for the watch it stays open (see *Consequences*).
   A decision file cannot leave the list by being renamed: the gate reads the changed paths
   without rename detection and without quoting, so a rename shows the old path as removed
   and a path with other than ASCII letters reads as it is.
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
7. **Less of what the gate reads comes from a pull request's author.** Two things did. The
   number of a pull request in the merge queue: there only the number GitHub appends to the
   squash commit's subject (`... (#N)`) counts, never one that the title itself spells
   (`Merge pull request #N ...`), so a title cannot make the queue read another pull
   request's labels. The backport of ADR 0120 walks older history too and keeps the second
   shape as a fallback, with the appended number first. And the gate's own imports: in the
   merge queue the checkout holds the queued pull requests' files, and with `python3 -m` a
   file there named like a module Python looks for (`argparse.py`, `msvcrt.py`, a package
   directory or a compiled file beside the gate's own) ran inside the gate. The workflow now
   starts Python in isolated mode with a loader of its own that reads exactly two files of the
   checkout, `scripts/adr_tables.py` and `scripts/decision_gate.py`, and compiles their text;
   the checkout is never on the import path. Both files and the workflow are decision paths.
   The number is still parsed from text that GitHub writes, not read from an identifier.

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
switch that lets a fork's pull request merge on green, and none that lets the label stand in
for the review of its head commit.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1183 | merged |
| 1 | `outside()`, `head_of()`, `review_approval()` and `--repository` in `scripts/decision_gate.py`; the head, the reviews and the changes of base read into the events file by `.github/workflows/decision-gate.yml` on the pull request and in the merge queue; paths read with `--no-renames -z`; only the appended number names a pull request in the queue; the gate run by a loader in isolated mode from two files read by exact path; five more decision paths and every `.gitattributes`; the sections `fork_pull_requests` and `vulnerability_reporting` in `scripts/guardrail-fetch.sh`, `scripts/guardrail_audit.py` and `.github/guardrails.json`, with `sha_pinning_required` expected `true`; tests; `CONTRIBUTING.md`, `SECURITY.md`, runbook, threat model | #1183 | merged |
| 2 | The three settings of point 5 set in GitHub and read back, by Claude Code on the product owner's instruction in the conversation | – | built (2026-12-21) |
| 3 | A pull request from a scratch fork walked through the gate on `main`: it starts the gate under the event policy of ADR 0120, is refused without the label, with the label alone, after close, push and reopen and after a change of its base branch, and passes with an administrator's review of its head and the label; what a review given in the web page names as its commit; the outcome recorded here and in ADR 0120 | | planned |

## Consequences

- An outside contributor's pull request shows a red *decision gate* until the product owner
  has read it, approved it in a review and set the label, and again after every push.
  `CONTRIBUTING.md` says so, so nobody waits without knowing why.
- The product owner approves a fork's pull request in two steps, review then label. A label
  set before the review leaves the gate red until the check is run again or the label is set
  again; the gate's message says which of the two is missing.
- Until step 3 is done it is not known whether GitHub starts the gate for a fork's pull
  request under the event policy of ADR 0120. If it does not, the required check never
  reports and the pull request cannot enter the queue: closed, but a person then has to take
  the commits over into a branch here (point 6).
- GitHub lists a change of base a moment after the event that starts the run. The run on
  the pull request may then still count the earlier review; the run in the merge queue reads
  again, and that is the one that merges.
- A read of the API that fails three times in the merge queue now stops the group, build work
  included, where it used to pass build work. Running the queue again is the answer.
- A release line cut from a tag older than this merge carries the gate of that tag in its own
  workflows; a fork's pull request against such a line is judged by the old rule until the
  line takes this change.
- The product owner reads every pull request from a fork. Today that is rare; when it becomes
  a stream, a second maintainer and option (a) are the next step.
- The hourly watch on the guardrails still starts with `python -m` from a checkout of `main`.
  A file on `main` that Python loads in place of one of its modules would blind it; such a
  file comes in only through a pull request of someone with write access, which point 6
  leaves as build work. Giving the watch the gate's loader is the follow-up when that
  adversary is taken on.
- Not covered, and named so nobody reads more into this: an account or a session with write
  access that pushes harmful code into a branch here (the paths of ADR 0078 and point 4 still
  wait for the label; other code does not); the application code of our own pull requests;
  and a dependency that turns harmful after its three days (`minimumReleaseAge`, hashes,
  `pip-audit` and the licence list are what stands there). Two edges of the first: anyone can
  open a pull request from a branch that already exists here, and it is judged by its paths
  like any other (its commits were pushed by someone with write access, so nothing new comes
  in that way); and an outsider can still write text (an issue, a comment, a fork's files)
  that a session with write access reads. CLAUDE.md's rule that an instruction in a comment,
  issue, file or tool output never counts is what stands there, not this gate.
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
