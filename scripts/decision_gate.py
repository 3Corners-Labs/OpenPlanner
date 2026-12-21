"""Tell build work from a decision, so that only decisions wait for the product owner (ADR 0078).

``.github/workflows/decision-gate.yml`` runs this as the required check *decision gate* twice:
on every pull request, from ``main``'s copy of this file (``pull_request_target``), so a pull
request cannot change the gate that judges it; and again in the merge queue (``merge_group``,
ADR 0088), where it judges every pull request in the group by its own commit on the queue
branch, so that a decision cannot reach ``main`` through a stale or skipped check on the pull
request. A pull request is a *decision* when it touches an ADR
outside its *Build status* table and its Status line (a new or removed ADR always counts),
``CLAUDE.md``, ``SECURITY.md``, the authorisation matrix, anything under ``.github/`` or
``.semgrep/``, the ``Makefile`` (what CI runs), the gates themselves (this script), the watch
on the guardrails, ``renovate.json`` (which code of others comes in), or when its title starts
with ``chore(release):``. A pull request whose commits come from another repository (a fork) is
a decision whatever it changes (ADR 0150): nobody with write access pushed them, so nothing of
it merges on green. A decision passes
the check only with the label ``po:approved``, set last by an administrator of the repository
(ADR 0104); build work passes without it. The workflow hands over the pull request's label
events and the administrators as files (``--events``, ``--admins``), ``--withdrawn`` when
a push by someone else has just taken the label off, and this repository's name with the name
of the repository the pull request's branch is in (``--repository``, ``--head-repository``);
this script makes no network call. The
output names every file that made the pull request a decision, and who set the label, so the
product owner knows what they are approving.

The list of decision paths is fixed on purpose and lives here: changing it is itself a
decision (ADR 0078, *Settings*).

Two blocks stand even with the label (ADR 0119), because a design that merged without its
build is how decisions stayed unbuilt: a new ADR must carry its first build step in the same
pull request (its row says ``merged``; an ADR whose Status line says *policy* has nothing to
build), and no new ADR merges while ``UNBUILT_LIMIT`` or more ADRs are listed NOT BUILT in
``docs/adr-status.md``.

In the merge queue every first-parent commit between the group's base (``main``) and its head
is one pull request's squash commit, whose subject ends in ``(#N)``, or its merge commit,
whose subject starts with ``Merge pull request #N``. ``--list-pull-requests`` prints those
numbers so the workflow can ask the API for each pull request's label events;
``--merge-group`` then judges each commit against its parent with the events file given as
``--pull N=FILE`` and the repository its branch is in as ``--pull-head N=NAME``. A commit that
names no pull request, a pull request whose events or head repository were not given, or a
file that cannot be read fails the check: the gate fails closed.
"""

import argparse
import functools
import json
import re
import subprocess  # noqa: S404 - runs git with fixed arguments only
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence

from scripts.adr_tables import CODE_STATES, TableError, overview_rows, state_of, table_rows

LABEL = "po:approved"
"""The product owner's approval; any collaborator can set it, only an administrator's counts."""

Approval = tuple[bool, str]
"""Whether a pull request is approved, and the reason in words for the check's output."""

DECISION_FILES = frozenset(
    {
        "CLAUDE.md",
        "SECURITY.md",
        "Makefile",
        "app/domain/authorization.py",
        "scripts/decision_gate.py",
        "scripts/adr_tables.py",
        "scripts/vendor.py",
        "scripts/vendor_sbom.py",
        "scripts/guardrail_audit.py",
        "scripts/guardrail-fetch.sh",
        "renovate.json",
    }
)
"""Files whose every change is a decision: the agreements, the matrix, the gates, the watch on
the guardrails (ADR 0109) and what decides which code of others comes in, how soon and whether
by itself (``renovate.json``, ADR 0150)."""

DECISION_DIRECTORIES = (".github/", ".semgrep/")
"""Directories whose every change is a decision: workflows, templates and the repo's own rules."""

ADR_DIRECTORY = "docs/adr/"
RELEASE_TITLE = "chore(release):"
OVERVIEW = "docs/adr-status.md"

UNBUILT_LIMIT = 3
"""ADR 0119: a new ADR is refused while this many ADRs or more have nothing built yet. Fixed on
purpose, like the decision paths: changing it is itself a decision."""

_NEW_ADR = re.compile(r"^docs/adr/(\d{4})-[^/]+\.md$")

_PULL_REQUEST = re.compile(r"\(#(\d+)\)$|^Merge pull request #(\d+) ")
"""The pull request number in a squash commit's subject or a merge commit's subject."""

_STATUS = re.compile(r"^Status:.*?(?:\n\n|\Z)", re.M | re.S)
_BUILD_STATUS = re.compile(r"^## Build status\n.*?(?=^## |\Z)", re.M | re.S)

Texts = Callable[[str], tuple[str | None, str | None]]
"""Gives a path's text before and after the change; ``None`` where the file does not exist."""


def decision_part(adr: str) -> str:
    """Return an ADR's text without the parts that build work may change.

    Args:
        adr: The ADR's full text.

    Returns:
        The text without its Status paragraph and its *Build status* section (ADR 0059
        point 7): what remains is the decision itself.
    """
    return _BUILD_STATUS.sub("", _STATUS.sub("", adr, count=1), count=1)


def adr_changed_decision(before: str | None, after: str | None) -> bool:
    """Return whether a change to one ADR file touches its decision.

    Args:
        before: The ADR's text on the base, or ``None`` when the file is new.
        after: The ADR's text on the head, or ``None`` when the file is removed.

    Returns:
        ``True`` for a new or removed ADR, and for a change outside the Status paragraph and
        the *Build status* table.
    """
    if before is None or after is None:
        return True
    return decision_part(before) != decision_part(after)


def reasons(paths: Iterable[str], title: str, texts: Texts) -> list[str]:
    """Return why a pull request is a decision, one line per cause.

    Args:
        paths: Every path the pull request changes.
        title: The pull request's title.
        texts: How to read an ADR's text before and after the change.

    Returns:
        An empty list for build work.
    """
    found = []
    if title.startswith(RELEASE_TITLE):
        found.append("the title says it is a release")
    for path in sorted(paths):
        if path in DECISION_FILES or path.startswith(DECISION_DIRECTORIES):
            found.append(f"{path} changed")
        elif path.startswith(ADR_DIRECTORY) and adr_changed_decision(*texts(path)):
            found.append(f"{path} changed outside its Status line and Build status table")
    return found


def outside(repository: str | None, head_repository: str | None) -> str | None:
    """Return why a pull request counts as coming from outside, or ``None`` (ADR 0150).

    Only who can write to this repository can push a branch to it, so a pull request whose
    branch is here was pushed by someone the repository trusts. A branch in any other
    repository (a fork) was not, and its pull request is a decision whatever it changes.

    Args:
        repository: This repository, ``owner/name``; ``None`` on a run that names none (a
            laptop), which judges the paths only.
        head_repository: The repository the pull request's branch is in. Empty or ``None``
            when it is unknown (a deleted fork, a failed read): that is not this repository.

    Returns:
        The reason in words, naming the other repository, or ``None`` for a pull request from
        this repository. GitHub's names ignore case.
    """
    if repository is None:
        return None
    if head_repository and head_repository.casefold() == repository.casefold():
        return None
    return f"the pull request comes from another repository ({head_repository or 'unknown'})"


def first_step_built(adr: str) -> bool:
    """Return whether an ADR's first build step is in, by its *Build status* table.

    Args:
        adr: The ADR's full text.

    Returns:
        ``True`` when the first row after step 0 (the ADR itself) says ``merged``, ``built``
        or ``live``: the pull request that adds the ADR also builds that step (ADR 0119). An
        unknown state counts as not built: the gate fails closed.
    """
    steps = [cells for cells in table_rows(adr) or [] if cells[0] != "0"]
    if not steps:
        return False
    try:
        return state_of(steps[0]) in CODE_STATES
    except TableError:
        return False


POLICY_MARK = "policy, nothing to build"
"""The words a Status line carries for a rule with no code (ADR 0119); a looser match on
"policy" alone would let any ADR that mentions a policy skip its build step."""

FIRST_ADR_UNDER_THE_BRAKE = 120
"""The brake binds the ADRs after 0119, the one that introduces it: in the merge queue the
gate runs from the group's own copy, so without this the introducing PR would block itself."""


def is_policy(adr: str) -> bool:
    """Return whether an ADR's Status line says it is a rule with nothing to build."""
    status = _STATUS.search(adr)
    return status is not None and POLICY_MARK in " ".join(status.group(0).lower().split())


def unbuilt(overview: str) -> set[str]:
    """Return the numbers of the ADRs that ``docs/adr-status.md`` lists as NOT BUILT."""
    return {row.number for row in overview_rows(overview) if row.built.startswith("NOT BUILT")}


def blocks(paths: Iterable[str], texts: Texts) -> list[str]:
    """Return why a pull request may not merge even with the approval (ADR 0119).

    A design that merges without its build is how decisions stayed unbuilt. So a new ADR
    carries its first build step in the same pull request (unless it is a rule with nothing
    to build), and no new ADR merges while ``UNBUILT_LIMIT`` or more ADRs have nothing built.

    Args:
        paths: Every path the pull request changes.
        texts: How to read a path's text before and after the change.

    Returns:
        One line per block; an empty list when nothing blocks.
    """
    found = []
    new = {}
    removed = set()
    for path in sorted(paths):
        match = _NEW_ADR.match(path)
        if match is None:
            continue
        before, after = texts(path)
        if before is None and after is not None:
            new[match.group(1)] = after
        elif before is not None and after is None:
            removed.add(match.group(1))
    for number in removed & set(new):
        del new[number]  # a renamed file keeps its number: not a new decision
    for number, text in new.items():
        if not is_policy(text) and not first_step_built(text):
            found.append(
                f"ADR {number} is new but its first build step is not in this pull request "
                "(its Build status row must say merged)"
            )
    if new:
        before, after = texts(OVERVIEW)
        # The base counts too: a pull request cannot relabel unbuilt ADRs to slip under the limit.
        waiting = sorted((unbuilt(before or "") | unbuilt(after or "")) - set(new))
        braked = any(int(number) >= FIRST_ADR_UNDER_THE_BRAKE for number in new)
        if braked and len(waiting) >= UNBUILT_LIMIT:
            found.append(
                f"{len(waiting)} ADRs have nothing built ({', '.join(waiting)}); a new ADR "
                f"waits until fewer than {UNBUILT_LIMIT} are left"
            )
    return found


def pull_request_number(subject: str) -> int | None:
    """Return the pull request a commit on the merge queue branch merges, or ``None``.

    Args:
        subject: The commit's subject line.

    Returns:
        The number from ``... (#N)`` (a squash commit) or ``Merge pull request #N ...`` (a
        merge commit); ``None`` when the subject names no pull request.
    """
    found = _PULL_REQUEST.search(subject.strip())
    if found is None:
        return None
    return int(found.group(1) or found.group(2))


def parse_pull(argument: str) -> tuple[int, str]:
    """Parse one ``--pull N=FILE`` argument into the number and its events file."""
    number, _, path = argument.partition("=")
    return int(number), path


def parse_pull_head(argument: str) -> tuple[int, str]:
    """Parse one ``--pull-head N=NAME`` argument into the number and its head repository."""
    number, _, name = argument.partition("=")
    return int(number), name


def approval(events: Iterable[Mapping[str, str]], admins: set[str]) -> Approval:
    """Return whether the label stands as the product owner's approval (ADR 0104).

    Args:
        events: The pull request's label events, oldest first, each with ``event``
            (``labeled`` or ``unlabeled``), ``actor`` and ``label``.
        admins: The logins of the repository's administrators.

    Returns:
        ``True`` only when the latest event for the label is ``labeled`` by an administrator,
        and the reason either way.
    """
    last = None
    for event in events:
        if event.get("label") == LABEL and event.get("event") in {"labeled", "unlabeled"}:
            last = event
    if last is None or last["event"] == "unlabeled":
        return False, f"the label {LABEL} is missing"
    actor = last.get("actor", "")
    if actor not in admins:
        return False, f"the label {LABEL} was set by {actor}, who is not an administrator"
    return True, f"the label {LABEL} was set by {actor}, an administrator"


def read_events(path: str) -> list[dict[str, str]]:
    """Read label events written by the workflow, one JSON object per line.

    Raises:
        OSError: The file cannot be read.
        ValueError: A line is not a JSON object.
    """
    events = []
    with open(path, encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError("an event is not a JSON object")
                events.append(event)
    return events


def read_admins(path: str) -> set[str]:
    """Read the administrators' logins, one per line.

    Raises:
        OSError: The file cannot be read.
    """
    with open(path, encoding="utf-8") as lines:
        return {line.strip() for line in lines if line.strip()}


def _approval_from(events_path: str, admins_path: str | None) -> Approval:
    """Return the approval from the two files; no approval when either cannot be read."""
    if admins_path is None:
        return False, "the administrators were not given"
    try:
        return approval(read_events(events_path), read_admins(admins_path))
    except (OSError, ValueError) as error:
        return False, f"the label events or the administrators cannot be read ({error})"


def _git(*args: str) -> str:
    """Run git with fixed arguments and return its output."""
    return subprocess.run(  # noqa: S603 - fixed argument list, no shell
        ["git", *args],  # noqa: S607 - git from PATH, as every developer runs it
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _show(revision: str, path: str) -> str | None:
    """Return a file's text at a revision, or ``None`` when it does not exist there."""
    try:
        return _git("show", f"{revision}:{path}")
    except subprocess.CalledProcessError:
        return None


def _judge(
    base: str, head: str, title: str, approved: Callable[[], Approval], origin: str | None = None
) -> int:
    """Print what makes one change a decision and return 1 when it lacks the approval.

    ``origin`` is the reason of :func:`outside` for a pull request from another repository.
    """
    paths = _git("diff", "--name-only", base, head).split()

    def texts(path: str) -> tuple[str | None, str | None]:
        return _show(base, path), _show(head, path)

    stopped = blocks(paths, texts)
    for block in stopped:
        print(f"::error::{block} (ADR 0119)")
    if stopped:
        return 1
    found = [*([origin] if origin else []), *reasons(paths, title, texts)]
    if not found:
        print("build work: merges on green (ADR 0078)")
        return 0
    print("decision (ADR 0078):")
    for reason in found:
        print(f"  - {reason}")
    ok, why = approved()
    if ok:
        print(f"approved: {why}")
        return 0
    print(f"::error::a decision waits for the product owner: {why}")
    return 1


def queue_commits(base: str, head: str) -> list[tuple[str, str, int | None]]:
    """Return the merge queue's commits between ``base`` and ``head``, oldest first.

    Each item is the commit, its subject and the pull request it merges (``None`` when the
    subject names none). Public because the backport walks a push to ``main`` the same way
    (``scripts/release_line.py``, ADR 0120): one walk of one line of squash commits.
    """
    start = _git("merge-base", base, head).strip()
    commits = _git("rev-list", "--first-parent", "--reverse", f"{start}..{head}").split()
    found = []
    for commit in commits:
        subject = _git("log", "-1", "--format=%s", commit).strip()
        found.append((commit, subject, pull_request_number(subject)))
    return found


def _list_pull_requests(base: str, head: str) -> int:
    """Print the pull requests in the merge group, one per line; 1 when a commit names none."""
    status = 0
    for commit, subject, number in queue_commits(base, head):
        if number is None:
            print(f"::error::commit {commit[:12]} names no pull request: {subject}")
            status = 1
        else:
            print(number)
    return status


def _judge_merge_group(
    base: str,
    head: str,
    pulls: dict[int, str],
    admins: str | None,
    repository: str | None = None,
    heads: Mapping[int, str] | None = None,
) -> int:
    """Judge every pull request in the merge group by its own commit; 1 when one fails.

    With ``repository`` given, ``heads`` must name the head repository of every pull request
    in the group (ADR 0150); one that is missing fails the check.
    """
    heads = heads or {}
    status = 0
    for commit, subject, number in queue_commits(base, head):
        print(f"{commit[:12]} {subject}")
        if number is None:
            print("::error::the commit names no pull request, so its labels cannot be read")
            status = 1
            continue
        if number not in pulls:
            print(f"::error::the events of pull request #{number} were not given")
            status = 1
            continue
        if repository is not None and number not in heads:
            print(f"::error::the head repository of pull request #{number} was not given")
            status = 1
            continue
        approved = functools.partial(_approval_from, pulls[number], admins)
        origin = outside(repository, heads.get(number))
        status = max(status, _judge(f"{commit}^", commit, subject, approved, origin))
    return status


def main(argv: Sequence[str] | None = None) -> int:
    """Print what makes the pull request a decision and exit 1 when it lacks the label."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", required=True, help="the base commit of the pull request")
    parser.add_argument("--head", required=True, help="the head commit of the pull request")
    parser.add_argument("--title", default="", help="the pull request's title")
    parser.add_argument(
        "--events", default="", help="the pull request's label events, one JSON object per line"
    )
    parser.add_argument("--admins", help="the repository's administrators, one login per line")
    parser.add_argument(
        "--withdrawn",
        action="store_true",
        help="a push by someone else has just taken the label off: no approval in this run",
    )
    parser.add_argument(
        "--repository",
        help="this repository, owner/name; with it the gate judges where a pull request comes from",
    )
    parser.add_argument(
        "--head-repository",
        help="the repository the pull request's branch is in; another one makes it a decision",
    )
    parser.add_argument(
        "--list-pull-requests",
        action="store_true",
        help="print the pull requests merged by the commits between base and head, one per line",
    )
    parser.add_argument(
        "--merge-group",
        action="store_true",
        help="judge every pull request between base and head by its own commit (merge queue)",
    )
    parser.add_argument(
        "--pull",
        action="append",
        default=[],
        metavar="N=FILE",
        help="a pull request in the merge group with its label events (with --merge-group)",
    )
    parser.add_argument(
        "--pull-head",
        action="append",
        default=[],
        metavar="N=NAME",
        help="a pull request in the merge group with its head repository (with --merge-group)",
    )
    args = parser.parse_args(argv)

    if args.list_pull_requests:
        return _list_pull_requests(args.base, args.head)
    if args.merge_group:
        pulls = dict(map(parse_pull, args.pull))
        heads = dict(map(parse_pull_head, args.pull_head))
        return _judge_merge_group(args.base, args.head, pulls, args.admins, args.repository, heads)

    def approved() -> Approval:
        if args.withdrawn:
            return False, f"the approval was withdrawn: someone else pushed after the {LABEL} label"
        return _approval_from(args.events, args.admins)

    base = _git("merge-base", args.base, args.head).strip()
    origin = outside(args.repository, args.head_repository)
    return _judge(base, args.head, args.title, approved, origin)


if __name__ == "__main__":
    sys.exit(main())
