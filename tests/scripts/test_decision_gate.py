"""Build work passes the decision gate, a decision waits for the label (ADR 0078).

The gate judges a pull request, and again every pull request in a merge group by its own
commit on the queue branch (ADR 0088), so a decision cannot reach ``main`` without the label.
The label counts only when an administrator set it last (ADR 0104). A pull request from another
repository is a decision whatever it changes, and needs an administrator's approving review of
its head commit next to the label (ADR 0150).
"""

import json
import py_compile
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.decision_gate import (
    LABEL,
    UNBUILT_LIMIT,
    adr_changed_decision,
    approval,
    blocks,
    decision_part,
    first_step_built,
    head_of,
    is_policy,
    main,
    outside,
    parse_pull,
    pull_request_number,
    reasons,
    review_approval,
    unbuilt,
)
from tests.support.fake_programs import fake_program, script_path
from tests.support.git_repository import Git, commit_all


def with_first_step(text: str) -> str:
    """Return an ADR whose pull request also builds its first step (ADR 0119)."""
    return text.replace(
        "| 0 | ADR proposed | #1 | in PR |",
        "| 0 | ADR proposed | #6 | merged |\n| 1 | The rule, built | #6 | merged |",
    )


ADMIN = "owner"
"""An administrator of the repository in these tests."""

HERE = "acme/openplanner"
"""This repository in these tests."""

FORK = "someone/openplanner"
"""Another repository: a fork that a pull request comes from."""

READ = "1" * 40
"""The head commit of a pull request, as the workflow reads it from the API."""


@pytest.fixture(autouse=True)
def _no_repository_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI sets ``GITHUB_REPOSITORY``; a test names the repository itself or judges paths only."""
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "decision-gate.yml"

ADR = """# 0099. An example

Status: proposed (2026-10-31), requested by the product owner.
Partly built; see the table.

## Context

Why.

## Decision

1. The rule.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed | #1 | in PR |

## Consequences

What follows.
"""


def test_the_decision_part_leaves_out_the_status_line_and_the_build_table() -> None:
    part = decision_part(ADR)

    assert "Status:" not in part
    assert "Partly built" not in part
    assert "| 0 | ADR proposed" not in part
    assert "1. The rule." in part
    assert "What follows." in part


def test_a_build_pr_may_change_the_status_line_and_the_build_table() -> None:
    built = ADR.replace("Partly built; see the table.", "Built.").replace(
        "| 0 | ADR proposed | #1 | in PR |",
        "| 0 | ADR proposed | #1 | merged |\n| 1 | x | #2 | merged |",
    )

    assert adr_changed_decision(ADR, built) is False


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (ADR, ADR.replace("1. The rule.", "1. Another rule.")),
        (ADR, ADR.replace("Why.", "Why not.")),
        (None, ADR),
        (ADR, None),
    ],
)
def test_a_change_to_the_decision_itself_or_a_new_or_removed_adr_is_a_decision(
    before: str | None, after: str | None
) -> None:
    assert adr_changed_decision(before, after) is True


def test_build_work_has_no_reasons() -> None:
    paths = ["app/domain/booking.py", "tests/domain/test_booking.py", "docs/adr-status.md"]

    assert reasons(paths, "feat(domain): x", lambda _: (None, None)) == []


@pytest.mark.parametrize("path", ["scripts/check_sbom_denylist.py", "scripts/sbom_denylist.json"])
def test_the_deny_list_of_image_modules_and_its_check_are_a_decision(path: str) -> None:
    assert reasons([path], "fix(proxy): x", lambda _: (None, None)) != []


def test_every_decision_path_and_the_release_title_are_named() -> None:
    paths = [
        "CLAUDE.md",
        ".github/workflows/ci.yml",
        ".semgrep/no-print.yml",
        "Makefile",
        "app/domain/authorization.py",
        "scripts/release-audit.sh",
        "scripts/vendor.py",
        "scripts/vendor_sbom.py",
        "docs/adr/0099-example.md",
        "app/domain/booking.py",
        "pyproject.toml",
        "renovate.json",
        "scripts/guardrail_audit.py",
        "scripts/guardrail-fetch.sh",
        "scripts/report_issue.py",
        "scripts/__init__.py",
        ".gitattributes",
        "scripts/.gitattributes",
        "scripts/install.sh",
        "uv.lock",
    ]
    texts = {"docs/adr/0099-example.md": (ADR, ADR.replace("1. The rule.", "2."))}

    found = reasons(paths, "chore(release): v0.4.0", lambda p: texts.get(p, (None, None)))

    assert found == [
        "the title says it is a release",
        ".gitattributes changed",
        ".github/workflows/ci.yml changed",
        ".semgrep/no-print.yml changed",
        "CLAUDE.md changed",
        "Makefile changed",
        "app/domain/authorization.py changed",
        "docs/adr/0099-example.md changed outside its Status line and Build status table",
        "renovate.json changed",
        "scripts/.gitattributes changed",
        "scripts/__init__.py changed",
        "scripts/guardrail-fetch.sh changed",
        "scripts/guardrail_audit.py changed",
        "scripts/report_issue.py changed",
        "scripts/vendor.py changed",
        "scripts/vendor_sbom.py changed",
    ]


def labelled(by: str, label: str = LABEL, event: str = "labeled") -> dict[str, str]:
    """One label event as the workflow writes it."""
    return {"event": event, "actor": by, "label": label}


def events_file(path: Path, *events: dict[str, str]) -> str:
    """Write label events as JSON lines, the workflow's format, and return the path."""
    path.write_text("".join(json.dumps(event) + "\n" for event in events))
    return str(path)


@pytest.fixture
def admins(tmp_path: Path) -> list[str]:
    """The ``--admins`` arguments: a file with one administrator per line."""
    path = tmp_path / "admins"
    path.write_text(f"{ADMIN}\n")
    return ["--admins", str(path)]


def test_an_administrators_label_is_an_approval() -> None:
    assert approval([labelled(ADMIN)], {ADMIN}) == (
        True,
        f"the label {LABEL} was set by {ADMIN}, an administrator",
    )


def test_a_label_from_anyone_else_is_no_approval() -> None:
    approved, why = approval([labelled("writer")], {ADMIN})

    assert not approved
    assert "set by writer, who is not an administrator" in why


def test_the_latest_label_event_counts() -> None:
    assert not approval([labelled(ADMIN), labelled("bot", event="unlabeled")], {ADMIN})[0]
    assert not approval([labelled(ADMIN), labelled("writer")], {ADMIN})[0]
    assert approval([labelled("writer"), labelled(ADMIN)], {ADMIN})[0]


def test_other_labels_and_no_events_are_no_approval() -> None:
    assert approval([labelled(ADMIN, label="ci:full")], {ADMIN}) == (
        False,
        f"the label {LABEL} is missing",
    )
    assert not approval([], {ADMIN})[0]
    assert not approval([labelled(ADMIN)], set())[0]


@pytest.fixture
def adr(git: Git, tmp_path: Path) -> Path:
    """The repository holds one ADR and one source file on ``main``; work happens on ``work``."""
    path = tmp_path / "docs" / "adr" / "0099-example.md"
    path.parent.mkdir(parents=True)
    path.write_text(ADR)
    (tmp_path / "app.py").write_text("x = 1\n")
    commit_all(git, "base")
    git("switch", "-q", "-c", "work")
    return path


def test_the_gate_passes_build_work_in_a_real_repository(
    git: Git, adr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    adr.write_text(ADR.replace("| in PR |", "| merged |"))
    commit_all(git, "feat: build")

    assert main(["--base", "main", "--head", "work", "--title", "feat: build"]) == 0
    assert "build work" in capsys.readouterr().out


def test_the_gate_stops_a_decision_until_an_administrator_sets_the_label(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adr.write_text(ADR.replace("1. The rule.", "1. A new rule."))
    commit_all(git, "docs(adr): change")
    arguments = ["--base", "main", "--head", "work", "--title", "docs(adr): change", *admins]

    assert (
        main([*arguments, "--events", events_file(tmp_path / "e", labelled(ADMIN, "ci:full"))]) == 1
    )
    out = capsys.readouterr().out
    assert "docs/adr/0099-example.md changed outside" in out
    assert "::error::" in out

    assert main([*arguments, "--events", events_file(tmp_path / "e", labelled("writer"))]) == 1
    assert "set by writer, who is not an administrator" in capsys.readouterr().out

    assert main([*arguments, "--events", events_file(tmp_path / "e", labelled(ADMIN))]) == 0
    assert "approved" in capsys.readouterr().out


def test_a_push_by_someone_else_withdraws_the_approval(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The workflow takes the label off; this run must not count it, whatever the events say."""
    adr.write_text(ADR.replace("1. The rule.", "1. A new rule."))
    commit_all(git, "docs(adr): change")
    events = events_file(tmp_path / "e", labelled(ADMIN))

    assert (
        main(["--base", "main", "--head", "work", *admins, "--events", events, "--withdrawn"]) == 1
    )
    assert "withdrawn" in capsys.readouterr().out


def test_the_gate_fails_closed_when_events_or_administrators_are_missing(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adr.write_text(ADR.replace("1. The rule.", "1. A new rule."))
    commit_all(git, "docs(adr): change")
    events = events_file(tmp_path / "e", labelled(ADMIN))
    arguments = ["--base", "main", "--head", "work"]

    assert main([*arguments, *admins, "--events", str(tmp_path / "absent")]) == 1
    assert "cannot be read" in capsys.readouterr().out
    assert main([*arguments, "--admins", str(tmp_path / "absent"), "--events", events]) == 1
    assert "cannot be read" in capsys.readouterr().out
    assert main([*arguments, "--events", events]) == 1


def test_build_work_needs_no_events(git: Git, adr: Path) -> None:
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build")

    assert main(["--base", "main", "--head", "work"]) == 0


@pytest.mark.parametrize(
    ("subject", "number"),
    [
        ("feat(logging): the TRACE level (ADR 0085 step 1) (#266)", 266),
        ("Merge pull request #263 from 3Corners-Labs/logging-syslog", 263),
        ("Merge pull request #5 from acme/build (#6)", 6),
        ("fix: a title that ends in (#5) (#6)", 6),
        ("docs: a change (#12)\n", 12),
        ("feat: something without a number", None),
        ("fix: issue #12 mentioned in passing", None),
    ],
)
def test_the_pull_request_number_comes_from_the_queue_commits_subject(
    subject: str, number: int | None
) -> None:
    assert pull_request_number(subject) == number


def test_in_the_queue_only_the_number_github_appends_names_a_pull_request() -> None:
    """The queue squashes; a subject that only starts like a merge commit is a title."""
    assert pull_request_number("Merge pull request #5 from acme/build", squashed_only=True) is None
    assert pull_request_number("Merge pull request #5 from a (#6)", squashed_only=True) == 6


def test_a_pull_argument_carries_the_number_and_its_events_file() -> None:
    assert parse_pull("266=events-266") == (266, "events-266")
    assert parse_pull("267=") == (267, "")


@pytest.fixture
def queue(git: Git, adr: Path) -> Path:
    """The merge queue branch ``queue``: ``main`` plus one squash commit per pull request.

    Pull request 5 is build work; pull request 6 adds an ADR (a decision) without the label.
    """
    git("switch", "-q", "-c", "queue", "main")
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build (#5)")
    new = adr.with_name("0100-new.md")
    new.write_text(with_first_step(ADR.replace("0099", "0100")))
    commit_all(git, "docs(adr): a new decision (#6)")
    return new


def test_the_gate_lists_the_pull_requests_in_the_merge_group(
    git: Git, queue: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--base", "main", "--head", "queue", "--list-pull-requests"]) == 0
    assert capsys.readouterr().out.split() == ["5", "6"]


def test_a_merge_group_with_a_new_adr_fails_without_the_label(
    git: Git, queue: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    none = events_file(tmp_path / "none")
    arguments = [
        "--base",
        "main",
        "--head",
        "queue",
        "--merge-group",
        *admins,
        "--pull",
        f"5={none}",
    ]

    assert (
        main(
            [*arguments, "--pull", f"6={events_file(tmp_path / 'e6', labelled(ADMIN, 'ci:full'))}"]
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "build work" in out
    assert "docs/adr/0100-new.md changed outside" in out
    assert f"::error::a decision waits for the product owner: the label {LABEL} is missing" in out

    assert (
        main([*arguments, "--pull", f"6={events_file(tmp_path / 'e6', labelled('writer'))}"]) == 1
    )
    assert "not an administrator" in capsys.readouterr().out

    assert main([*arguments, "--pull", f"6={events_file(tmp_path / 'e6', labelled(ADMIN))}"]) == 0
    assert "approved" in capsys.readouterr().out


def test_the_label_on_one_pull_request_does_not_cover_another_in_the_group(
    git: Git, queue: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each pull request is judged by its own commit, so the group's labels never pool."""
    arguments = ["--base", "main", "--head", "queue", "--merge-group", *admins]
    five = events_file(tmp_path / "e5", labelled(ADMIN))

    assert (
        main([*arguments, "--pull", f"5={five}", "--pull", f"6={events_file(tmp_path / 'e6')}"])
        == 1
    )
    assert "::error::" in capsys.readouterr().out


def test_the_gate_fails_closed_when_a_pull_requests_events_are_missing(
    git: Git, queue: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--base", "main", "--head", "queue", "--merge-group", *admins]

    assert main([*arguments, "--pull", f"5={events_file(tmp_path / 'e5')}"]) == 1
    assert "events of pull request #6 were not given" in capsys.readouterr().out
    assert main([*arguments, "--pull", "5=", "--pull", f"6={tmp_path / 'absent'}"]) == 1
    assert "cannot be read" in capsys.readouterr().out


def test_the_gate_fails_closed_on_a_queue_commit_that_names_no_pull_request(
    git: Git, queue: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (queue.parents[2] / "app.py").write_text("x = 3\n")
    commit_all(git, "feat: a commit from nowhere")

    assert main(["--base", "main", "--head", "queue", "--list-pull-requests"]) == 1
    assert "names no pull request" in capsys.readouterr().out
    assert main(["--base", "main", "--head", "queue", "--merge-group", "--pull", "5="]) == 1


def test_a_merge_group_of_build_work_passes_without_labels(
    git: Git, adr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git("switch", "-q", "-c", "queue", "main")
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build (#5)")

    assert main(["--base", "main", "--head", "queue", "--merge-group", "--pull", "5="]) == 0
    assert "build work" in capsys.readouterr().out


def test_the_workflow_runs_the_gate_in_the_merge_queue_too() -> None:
    """A skipped required check counts as passed; the job must run on ``merge_group``."""
    text = WORKFLOW.read_text()

    assert re.search(r"^  merge_group:", text, re.M)
    assert re.search(r"^  pull_request_target:", text, re.M)
    assert "edited" in text, "a change of the base branch changes the diff; rerun on edited"
    gate = text[text.index("  gate:\n") :]
    assert "\n    if: github.event_name == 'pull_request_target'" not in gate, "job-level skip"
    assert "--merge-group" in text
    assert "--list-pull-requests" in text
    assert "github.event.merge_group.base_sha" in text


def test_the_script_comes_from_the_same_commit_as_the_workflow() -> None:
    """ADR 0104 point 7: the script comes from the commit the workflow comes from (``github.sha``).

    On 2026-11-02 the queue ran the new workflow (``--admins``) against ``main``'s old script
    and refused #414 with "unrecognized arguments".
    """
    text = WORKFLOW.read_text()

    assert "ref: ${{ github.sha }}" in text
    assert "ref: ${{ github.event.pull_request.base.sha" not in text, (
        "a pull request opened before a gate change has an older base; on 2026-11-02 #374 ran "
        "the new workflow against that base's old script"
    )
    assert "pull-requests: read" in text


def test_the_workflow_reads_who_set_the_label_and_withdraws_it_after_a_foreign_push() -> None:
    """ADR 0104: the gate gets the label events and the administrators, never the bare labels."""
    text = WORKFLOW.read_text()

    assert "--labels" not in text, "the bare label list is no approval"
    assert "/issues/$1/events" in text
    assert "/collaborators/${login}/permission" in text
    assert "/collaborators/${SENDER}/permission" in text
    assert ".permissions.admin" not in text, "GITHUB_TOKEN gets an empty collaborator list (#442)"
    assert "github.event.action == 'synchronize'" in text
    assert "github.event.sender.login" in text
    assert "--withdrawn" in text
    assert "-X DELETE" in text
    assert "po%3Aapproved" in text
    assert "pull-requests: write" in text
    assert "needs: withdraw" in text
    assert "if: ${{ !cancelled() }}" in text, "a skipped gate counts as a passed check"
    assert "needs.withdraw.result == 'failure' && '--withdrawn'" in text


def test_nothing_cancels_a_withdrawal() -> None:
    """A later event (an edited title) must not cancel the run that takes the label off."""
    text = WORKFLOW.read_text()
    withdraw = text[text.index("  withdraw:\n") : text.index("  gate:\n")]

    assert not re.search(r"^concurrency:", text, re.M), "a workflow-level group cancels it"
    assert "concurrency" not in withdraw
    assert "actions/checkout" not in withdraw, "the job with write access runs no code"
    assert "--events" in text
    assert "--admins" in text
    assert 'label-events.sh" "$NUMBER"' in text
    assert 'label-events.sh" "$number"' in text


def test_no_event_cancels_the_gate() -> None:
    """The run of the newest event reports the required check; nothing may cancel it.

    On 2026-12-30 a push and a second event on #1303 and #1314 started two runs in the same
    second. The push's gate waited for its withdrawal job, entered the pull request's
    concurrency group last and cancelled the other run's gate. That run was the newest, so its
    cancelled *decision gate* was the required check and the pull request stayed blocked with
    everything green and ``po:approved`` set, until someone re-ran it by hand.
    """
    text = WORKFLOW.read_text()
    gate = text[text.index("  gate:\n") :]

    assert not re.search(r"^\s+concurrency:", gate, re.M), "an older run cancels the newest"
    assert "cancel-in-progress" not in text


# --- ADR 0119: a design merges with its build, and a brake on unbuilt ADRs -----------------


def overview(*unbuilt_numbers: str) -> str:
    """Return a ``docs/adr-status.md`` listing the given ADRs as NOT BUILT and one as BUILT."""
    rows = [f"| {n} | T | NOT BUILT | e | everything |" for n in unbuilt_numbers]
    return "\n".join(
        [
            "| ADR | Title | Built? | Evidence | What is missing |",
            *rows,
            "| 0001 | T | BUILT | e | – |",
        ]
    )


def test_the_first_build_step_counts_only_when_it_is_in() -> None:
    assert not first_step_built(ADR)
    assert first_step_built(with_first_step(ADR))
    assert not first_step_built(
        with_first_step(ADR).replace("built | #6 | merged", "built | | planned")
    )
    assert not first_step_built(ADR.split("## Build status")[0])


def test_a_policy_adr_needs_no_build_step() -> None:
    assert is_policy(ADR.replace("Status: proposed", "Status: accepted; policy, nothing to build;"))
    assert not is_policy(ADR)
    assert not is_policy(ADR.replace("Status: proposed", "Status: proposed; amends the CSP policy"))


def test_the_overview_gives_the_unbuilt_adrs() -> None:
    assert unbuilt(overview("0032", "0045")) == {"0032", "0045"}
    assert unbuilt("| 0002 | T | NOT BUILT (policy part: document only) | e | x |") == {"0002"}


def test_a_new_adr_without_its_first_step_is_blocked_even_when_approved() -> None:
    path = "docs/adr/0120-new.md"
    texts = {path: (None, ADR), "docs/adr-status.md": (None, overview())}
    found = blocks([path], lambda p: texts.get(p, (None, None)))

    assert found == [
        "ADR 0120 is new but its first build step is not in this pull request "
        "(its Build status row must say merged)"
    ]


def test_a_new_adr_with_its_first_step_or_as_policy_passes() -> None:
    path = "docs/adr/0120-new.md"
    for text in (
        with_first_step(ADR),
        ADR.replace("Status: proposed", "Status: policy, nothing to build"),
    ):
        texts = {path: (None, text), "docs/adr-status.md": (None, overview("0032"))}
        assert blocks([path], lambda p, t=texts: t.get(p, (None, None))) == []


def test_no_new_adr_while_too_many_have_nothing_built() -> None:
    path = "docs/adr/0120-new.md"
    waiting = tuple(f"00{n:02d}" for n in range(10, 10 + UNBUILT_LIMIT))
    texts = {
        path: (None, with_first_step(ADR)),
        "docs/adr-status.md": (None, overview(*waiting, "0120")),
    }
    found = blocks([path], lambda p: texts.get(p, (None, None)))

    assert len(found) == 1
    assert f"{UNBUILT_LIMIT} ADRs have nothing built" in found[0]
    assert "0120" not in found[0].split("(")[1]


def test_changing_an_existing_adr_is_never_blocked() -> None:
    path = "docs/adr/0099-example.md"
    texts = {
        path: (ADR, ADR.replace("1. The rule.", "2.")),
        "docs/adr-status.md": (None, overview("1", "2", "3")),
    }

    assert blocks([path], lambda p: texts.get(p, (None, None))) == []


def test_the_gate_blocks_a_new_adr_without_its_build_in_a_real_repository(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adr.with_name("0100-new.md").write_text(ADR.replace("0099", "0100"))
    commit_all(git, "docs(adr): design only")
    events = events_file(tmp_path / "e", labelled(ADMIN))

    assert main(["--base", "main", "--head", "work", *admins, "--events", events]) == 1
    assert "must say merged) (ADR 0119)" in capsys.readouterr().out


def test_a_renamed_adr_is_not_a_new_decision() -> None:
    old, new = "docs/adr/0099-exmaple.md", "docs/adr/0099-example.md"
    texts = {old: (ADR, None), new: (None, ADR), "docs/adr-status.md": (None, overview())}

    assert blocks([old, new], lambda p: texts.get(p, (None, None))) == []


def test_relabelling_unbuilt_adrs_in_the_same_pull_request_does_not_loosen_the_brake() -> None:
    path = "docs/adr/0120-new.md"
    waiting = tuple(f"00{n:02d}" for n in range(10, 10 + UNBUILT_LIMIT))
    texts = {
        path: (None, with_first_step(ADR)),
        "docs/adr-status.md": (overview(*waiting), overview()),
    }

    assert len(blocks([path], lambda p: texts.get(p, (None, None)))) == 1


def test_the_adr_that_introduces_the_brake_is_not_held_by_it() -> None:
    """In the merge queue the gate runs from the PR's own copy; ADR 0119 must pass it."""
    path = "docs/adr/0119-new.md"
    waiting = tuple(f"00{n:02d}" for n in range(10, 10 + UNBUILT_LIMIT))
    texts = {path: (None, with_first_step(ADR)), "docs/adr-status.md": (None, overview(*waiting))}

    assert blocks([path], lambda p: texts.get(p, (None, None))) == []


# --- ADR 0150: a pull request from another repository is a decision ------------------------


def head(repository: str, commit: str = READ) -> dict[str, str]:
    """Where a pull request's branch is and its head commit, as the workflow writes it."""
    return {"event": "head", "repository": repository, "commit": commit}


def reviewed(
    by: str, commit: str = READ, state: str = "APPROVED", at: str = "2026-01-02T10:00:00Z"
) -> dict[str, str]:
    """One submitted review as the workflow writes it."""
    return {"event": "reviewed", "actor": by, "state": state, "commit": commit, "at": at}


def rebased(at: str = "2026-01-03T10:00:00Z") -> dict[str, str]:
    """A change of the pull request's base branch as the workflow writes it."""
    return {"event": "base_ref_changed", "actor": "someone", "at": at}


def test_only_a_pull_request_from_this_repository_is_from_inside() -> None:
    assert outside(HERE, HERE) is None
    assert outside(HERE, "Acme/OpenPlanner") is None, "GitHub's names ignore case"
    assert outside(HERE, FORK) == f"the pull request comes from another repository ({FORK})"
    assert outside(HERE, "") == "the pull request comes from another repository (unknown)", (
        "a deleted fork has no name: it is not this repository"
    )


def test_the_head_is_the_last_one_the_workflow_wrote() -> None:
    assert head_of([labelled(ADMIN), head(FORK, "a"), reviewed(ADMIN), head(HERE, "b")]) == (
        HERE,
        "b",
    )
    assert head_of([labelled(ADMIN)]) == ("", ""), "no head: unknown"
    assert head_of([{"event": "head"}]) == ("", "")


def test_only_an_administrators_approval_of_the_head_commit_counts() -> None:
    assert review_approval([reviewed(ADMIN)], {ADMIN}, READ) == (
        True,
        f"{ADMIN}, an administrator, approved commit {READ[:12]} in a review",
    )
    assert not review_approval([reviewed("writer")], {ADMIN}, READ)[0]
    assert not review_approval([reviewed(ADMIN, "2" * 40)], {ADMIN}, READ)[0], "another commit"
    assert not review_approval([reviewed(ADMIN)], {ADMIN}, "")[0], "the head is unknown"
    assert not review_approval([], {ADMIN}, READ)[0]
    assert not review_approval([labelled(ADMIN)], {ADMIN}, READ)[0], "a label is no review"


def test_an_administrators_latest_decisive_review_counts() -> None:
    changes = reviewed(ADMIN, state="CHANGES_REQUESTED")
    dismissed = reviewed(ADMIN, state="DISMISSED")
    comment = reviewed(ADMIN, state="COMMENTED")

    assert not review_approval([reviewed(ADMIN), changes], {ADMIN}, READ)[0]
    assert not review_approval([reviewed(ADMIN), dismissed], {ADMIN}, READ)[0], (
        "GitHub dismisses a stale review on a push"
    )
    assert review_approval([changes, reviewed(ADMIN)], {ADMIN}, READ)[0]
    assert review_approval([reviewed(ADMIN), comment], {ADMIN}, READ)[0], (
        "a comment decides nothing"
    )
    other = reviewed("other", state="CHANGES_REQUESTED")
    assert review_approval([reviewed(ADMIN), other], {ADMIN}, READ)[0], "not an administrator"
    assert review_approval([reviewed(ADMIN), other], {ADMIN, "other"}, READ) == (
        False,
        "other, an administrator, asked for changes in a review",
    )


def test_a_review_from_before_a_change_of_base_counts_no_more() -> None:
    """The review names the head, not the base it was read against; the author can move it."""
    later = reviewed(ADMIN, at="2026-01-04T10:00:00Z")

    ok, why = review_approval([reviewed(ADMIN), rebased()], {ADMIN}, READ)
    assert not ok
    assert "since its base branch was changed" in why
    assert review_approval([reviewed(ADMIN), rebased(), later], {ADMIN}, READ)[0]
    assert review_approval([rebased("2026-01-01T10:00:00Z"), reviewed(ADMIN)], {ADMIN}, READ)[0]
    undated = {"event": "base_ref_changed"}
    assert not review_approval([undated, later], {ADMIN}, READ)[0], "a change without a time"
    same = rebased("2026-01-02T10:00:00Z")
    assert not review_approval([reviewed(ADMIN), same], {ADMIN}, READ)[0], "in the same second"
    early = rebased("2026-01-01T10:00:00Z")
    assert not review_approval([early, reviewed(ADMIN), rebased()], {ADMIN}, READ)[0], (
        "the last change counts"
    )
    for kind in ("automatic_base_change_succeeded", "base_ref_force_pushed"):
        moved = {**rebased(), "event": kind}
        assert not review_approval([reviewed(ADMIN), moved], {ADMIN}, READ)[0], kind
    assert not review_approval([rebased(), reviewed(ADMIN, at="")], {ADMIN}, READ)[0]


def test_build_work_from_another_repository_waits_for_the_label_and_a_review_of_its_head(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build")
    arguments = ["--base", "main", "--head", "work", "--title", "feat: build", *admins]
    arguments += ["--repository", HERE, "--events"]
    tip = git("rev-parse", "work").strip()

    def events(*found: dict[str, str]) -> str:
        return events_file(tmp_path / "events", *found)

    assert main([*arguments, events(head(HERE))]) == 0
    assert "build work" in capsys.readouterr().out

    assert main([*arguments, events(head(FORK, tip))]) == 1
    out = capsys.readouterr().out
    assert f"the pull request comes from another repository ({FORK})" in out
    assert f"::error::a decision waits for the product owner: the label {LABEL} is missing" in out

    assert main([*arguments, events(head(FORK, tip), reviewed(ADMIN, tip))]) == 1, (
        "a review without the label"
    )
    assert f"the label {LABEL} is missing" in capsys.readouterr().out

    assert main([*arguments, events(head(FORK, tip), labelled(ADMIN))]) == 1, (
        "the label without a review"
    )
    assert f"no administrator has approved the head commit {tip[:12]}" in capsys.readouterr().out

    assert (
        main([*arguments, events(head(FORK, tip), labelled("writer"), reviewed(ADMIN, tip))]) == 1
    )
    assert "not an administrator" in capsys.readouterr().out
    assert (
        main([*arguments, events(head(FORK, tip), labelled(ADMIN), reviewed("writer", tip))]) == 1
    )

    assert main([*arguments, events(head(FORK, tip), labelled(ADMIN), reviewed(ADMIN, tip))]) == 0
    out = capsys.readouterr().out
    assert f"approved: the label {LABEL} was set by {ADMIN}, an administrator; {ADMIN}" in out
    assert f"approved commit {tip[:12]} in a review" in out


def test_an_approval_does_not_carry_over_to_a_later_head(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Closed, pushed to and reopened, or pushed to right before the label: no event withdraws
    the label then, but the review names the commit that was read."""
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build")
    arguments = ["--base", "main", "--head", "work", *admins, "--repository", HERE, "--events"]
    tip = git("rev-parse", "work").strip()
    stale = events_file(tmp_path / "e", head(FORK, tip), labelled(ADMIN), reviewed(ADMIN, READ))

    assert main([*arguments, stale]) == 1
    assert f"no administrator has approved the head commit {tip[:12]}" in capsys.readouterr().out
    assert main([*arguments, stale, "--withdrawn"]) == 1
    assert "withdrawn" in capsys.readouterr().out, "a push from the fork also takes the label off"


def test_a_review_of_a_newer_head_does_not_approve_the_commit_this_run_judges(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A push between the event and the read of the head: this run judges the older commit,
    so an approval of the newer one says nothing about what it looked at."""
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build")
    arguments = ["--base", "main", "--head", "work", *admins, "--repository", HERE, "--events"]
    moved = events_file(tmp_path / "e", head(FORK), labelled(ADMIN), reviewed(ADMIN))

    assert main([*arguments, moved]) == 1
    out = capsys.readouterr().out
    assert f"the pull request's head is now {READ[:12]}" in out
    assert "the run for the new head decides" in out


def test_the_gate_fails_closed_when_it_cannot_tell_where_a_pull_request_comes_from(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build")
    arguments = ["--base", "main", "--head", "work", *admins, "--repository", HERE]

    assert main(arguments) == 1, "no events file"
    assert "another repository (unknown)" in capsys.readouterr().out
    assert main([*arguments, "--events", events_file(tmp_path / "none")]) == 1, "no head in it"
    assert main([*arguments, "--events", events_file(tmp_path / "empty", head(""))]) == 1
    assert "another repository (unknown)" in capsys.readouterr().out
    unknown = events_file(tmp_path / "u", head(FORK, ""), labelled(ADMIN), reviewed(ADMIN, ""))
    assert main([*arguments, "--events", unknown]) == 1
    assert "head commit is unknown" in capsys.readouterr().out
    approved = events_file(tmp_path / "a", head(FORK), labelled(ADMIN), reviewed(ADMIN))
    arguments = ["--base", "main", "--head", "work", "--repository", HERE, "--events", approved]
    assert main(arguments) == 1, "no administrators file"
    assert "administrators were not given" in capsys.readouterr().out


def test_the_repository_comes_from_the_environment_when_it_is_not_named(
    git: Git, adr: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A workflow that forgets ``--repository`` still judges where a pull request comes from."""
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build")

    assert main(["--base", "main", "--head", "work"]) == 0, "a laptop judges the paths only"
    monkeypatch.setenv("GITHUB_REPOSITORY", HERE)
    assert main(["--base", "main", "--head", "work"]) == 1
    assert "another repository (unknown)" in capsys.readouterr().out


def test_a_pull_request_from_another_repository_is_judged_in_the_merge_group_too(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The queue's run is the one that merges: build work from a fork needs its approval there."""
    git("switch", "-q", "-c", "queue", "main")
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "feat: build (#5)")
    (adr.parents[2] / "app.py").write_text("x = 3\n")
    commit_all(git, "fix: from a fork (#6)")
    arguments = ["--base", "main", "--head", "queue", "--merge-group", *admins]
    arguments += ["--repository", HERE, "--pull", f"5={events_file(tmp_path / 'e5', head(HERE))}"]

    def six(*found: dict[str, str]) -> list[str]:
        return ["--pull", f"6={events_file(tmp_path / 'e6', *found)}"]

    assert main([*arguments, *six(head(FORK))]) == 1
    out = capsys.readouterr().out
    assert "build work" in out, "pull request 5 comes from this repository"
    assert f"another repository ({FORK})" in out
    assert "::error::a decision waits for the product owner" in out

    assert main([*arguments, *six(head(FORK), labelled(ADMIN))]) == 1, "no review of the head"
    assert main([*arguments, *six(head(FORK), labelled(ADMIN), reviewed(ADMIN, "2" * 40))]) == 1
    assert main([*arguments, *six(head(FORK), labelled(ADMIN), reviewed(ADMIN))]) == 0
    assert main([*arguments, *six(head(HERE))]) == 0
    capsys.readouterr()

    assert main([*arguments, *six()]) == 1, "the read of the head failed"
    assert "another repository (unknown)" in capsys.readouterr().out


def test_a_title_cannot_name_another_pull_request_in_the_merge_group(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A title is its author's to choose; the number GitHub appends says whose commit it is."""
    git("switch", "-q", "-c", "queue", "main")
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "Merge pull request #5 from acme/build (#6)")
    arguments = ["--base", "main", "--head", "queue", *admins, "--repository", HERE]

    assert main([*arguments, "--list-pull-requests"]) == 0
    assert capsys.readouterr().out.split() == ["6"]
    five = f"5={events_file(tmp_path / 'e5', head(HERE))}"
    six = f"6={events_file(tmp_path / 'e6', head(FORK))}"
    assert main([*arguments, "--merge-group", "--pull", five, "--pull", six]) == 1
    assert f"another repository ({FORK})" in capsys.readouterr().out


def test_a_renamed_decision_file_is_still_a_decision(
    git: Git, adr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With rename detection git names the new path only, and the old one is the decision."""
    root = adr.parents[2]
    (root / "renovate.json").write_text('{"minimumReleaseAge": "3 days"}\n')
    commit_all(git, "base with renovate")
    git("branch", "-f", "main", "work")
    git("mv", "renovate.json", "renovate.json5")
    commit_all(git, "chore: rename")

    assert main(["--base", "main", "--head", "work"]) == 1
    assert "renovate.json changed" in capsys.readouterr().out


def test_a_path_with_other_than_ascii_letters_is_read_as_it_is(
    git: Git, adr: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Git quotes such a name unless asked not to, and a quoted name starts with a quote."""
    workflows = adr.parents[2] / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "é and a space.yml").write_text("on: push\n")
    commit_all(git, "ci: a workflow")

    assert main(["--base", "main", "--head", "work"]) == 1
    assert ".github/workflows/é and a space.yml changed" in capsys.readouterr().out


def test_a_subject_that_only_starts_like_a_merge_commit_names_nobody_in_the_queue(
    git: Git, adr: Path, admins: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git("switch", "-q", "-c", "queue", "main")
    (adr.parents[2] / "app.py").write_text("x = 2\n")
    commit_all(git, "Merge pull request #5 from acme/build")
    arguments = ["--base", "main", "--head", "queue", *admins, "--repository", HERE]
    five = f"5={events_file(tmp_path / 'e5', head(HERE))}"

    assert main([*arguments, "--list-pull-requests"]) == 1
    assert main([*arguments, "--merge-group", "--pull", five]) == 1
    assert "names no pull request" in capsys.readouterr().out


# --- the workflow's own scripts, run as the runner runs them ----------------------------------


def helper(name: str) -> str:
    """The text the workflow writes to ``$RUNNER_TEMP/<name>`` before it runs the gate."""
    lines = WORKFLOW.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if f'cat > "$RUNNER_TEMP/{name}" <<' in line)
    indent = len(lines[start]) - len(lines[start].lstrip())
    marker = lines[start].split("<<")[1].strip("'")
    end = next(i for i in range(start + 1, len(lines)) if lines[i].strip() == marker)
    return "".join(line[indent:] + "\n" for line in lines[start + 1 : end])


FAKE_GH = r"""
q=""; prev=""; path=""
for a in "$@"; do
  [ "$prev" = "--jq" ] && q="$a"
  case "$a" in repos/*) path="$a" ;; esac
  prev="$a"
done
file="$FAKE_API/$(printf '%s' "$path" | tr '/' '_').json"
[ -f "$file" ] || exit 1
jq -r "$q" "$file"
[ ! -f "$file.fails" ]
"""
"""Answers ``gh api <path> --jq <filter>`` from the file named after the path; fails without
one, and after its answer when a file ``<name>.fails`` lies beside it (a later page failed)."""


@pytest.fixture
def runner(tmp_path: Path) -> dict[str, str]:
    """The environment of a workflow step: the helpers written, ``gh`` answering from files."""
    temp, api, fakes = tmp_path / "runner", tmp_path / "api", tmp_path / "bin"
    for directory in (temp, api, fakes):
        directory.mkdir()
    for name in ("label-events.sh", "origin.sh", "admins.sh", "gate.sh", "gate.py"):
        (temp / name).write_text(helper(name))
    fake_program(fakes, "gh", FAKE_GH)
    fake_program(fakes, "sleep", "exit 0")
    fake_program(fakes, "python3", f'exec "{sys.executable}" "$@"')
    return {
        "PATH": script_path(fakes),
        "RUNNER_TEMP": str(temp),
        "FAKE_API": str(api),
        "GITHUB_REPOSITORY": HERE,
    }


def answer(runner: dict[str, str], path: str, body: object) -> Path:
    """Let the fake ``gh`` answer ``repos/<this repository>/<path>`` with ``body``."""
    name = f"repos/{HERE}/{path}".replace("/", "_") + ".json"
    file = Path(runner["FAKE_API"]) / name
    file.write_text(json.dumps(body))
    return file


def run(runner: dict[str, str], name: str, *args: str, cwd: Path | None = None) -> str:
    """Run one of the workflow's helpers with ``bash``, as the job does; return its output."""
    script = str(Path(runner["RUNNER_TEMP"]) / name)
    done = subprocess.run(  # noqa: S603 - the workflow's own script, fixed arguments
        ["/bin/bash", script, *args],
        env=runner,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout + done.stderr


def lines_of(path: Path) -> list[dict[str, str]]:
    """The events in a file the helpers wrote."""
    return [json.loads(line) for line in path.read_text().splitlines()]


PULL = {
    "head": {"repo": {"full_name": FORK}, "sha": READ},
    "base": {"repo": {"full_name": HERE}, "sha": "b" * 40},
}
REVIEWS = [
    {"user": {"login": "owner"}, "state": "APPROVED", "commit_id": "2" * 40, "submitted_at": "t1"},
    {"user": None, "state": "COMMENTED", "commit_id": None, "submitted_at": "t2"},
]


def test_the_workflow_reads_the_head_and_each_reviews_own_commit(
    runner: dict[str, str], tmp_path: Path
) -> None:
    """The fork's name and head, not the base's; a review names the commit it was given for."""
    answer(runner, "pulls/7", PULL)
    answer(runner, "pulls/7/reviews", REVIEWS)
    events = tmp_path / "events"
    events.write_text(json.dumps(labelled("owner")) + "\n")

    run(runner, "origin.sh", "7", str(events))

    assert lines_of(events) == [
        labelled("owner"),
        {"event": "head", "repository": FORK, "commit": READ},
        {
            "event": "reviewed",
            "actor": "owner",
            "state": "APPROVED",
            "commit": "2" * 40,
            "at": "t1",
        },
        {"event": "reviewed", "actor": None, "state": "COMMENTED", "commit": None, "at": "t2"},
    ]


@pytest.mark.parametrize("missing", ["pulls/7", "pulls/7/reviews"])
def test_a_read_that_fails_adds_nothing_so_the_gate_stays_shut(
    runner: dict[str, str], tmp_path: Path, missing: str
) -> None:
    answer(runner, "pulls/7", PULL)
    answer(runner, "pulls/7/reviews", REVIEWS)
    answer(runner, missing, {}).unlink()
    events = tmp_path / "events"
    events.write_text("")

    out = run(runner, "origin.sh", "7", str(events))

    assert events.read_text() == ""
    assert "::warning::where #7 comes from cannot be read" in out
    assert head_of(lines_of(events)) == ("", ""), "unknown: another repository, no approval"


def test_a_deleted_fork_has_no_name(runner: dict[str, str], tmp_path: Path) -> None:
    answer(runner, "pulls/7", {**PULL, "head": {"repo": None, "sha": READ}})
    answer(runner, "pulls/7/reviews", [])
    events = tmp_path / "events"
    events.write_text("")

    run(runner, "origin.sh", "7", str(events))

    assert head_of(lines_of(events)) == ("", READ)


def test_the_workflow_reads_the_label_events_and_the_changes_of_base(
    runner: dict[str, str], tmp_path: Path
) -> None:
    answer(
        runner,
        "issues/7/events",
        [
            {"event": "labeled", "actor": {"login": "owner"}, "label": {"name": LABEL}},
            {"event": "closed", "actor": {"login": "someone"}},
            {"event": "base_ref_changed", "actor": {"login": "someone"}, "created_at": "t3"},
            {"event": "automatic_base_change_succeeded", "actor": None, "created_at": "t4"},
            {"event": "base_ref_force_pushed", "actor": {"login": "writer"}, "created_at": "t5"},
        ],
    )
    events = tmp_path / "events"

    run(runner, "label-events.sh", "7", str(events))

    assert lines_of(events) == [
        {"event": "labeled", "actor": "owner", "label": LABEL, "at": None},
        {"event": "base_ref_changed", "actor": "someone", "label": None, "at": "t3"},
        {"event": "automatic_base_change_succeeded", "actor": None, "label": None, "at": "t4"},
        {"event": "base_ref_force_pushed", "actor": "writer", "label": None, "at": "t5"},
    ]


def test_label_events_read_in_part_count_as_none(runner: dict[str, str], tmp_path: Path) -> None:
    """A first page with the label and a failed second page must not leave the label standing."""
    listed = [{"event": "labeled", "actor": {"login": "owner"}, "label": {"name": LABEL}}]
    answer(runner, "issues/7/events", listed).with_suffix(".json.fails").touch()
    events = tmp_path / "events"

    out = run(runner, "label-events.sh", "7", str(events))

    assert events.read_text() == ""
    assert "::warning::the label events of #7 cannot be read" in out


def test_only_an_administrator_of_the_repository_is_written_as_one(
    runner: dict[str, str], tmp_path: Path
) -> None:
    """A writer's label and a writer's review both name a login; only ``admin`` counts."""
    answer(runner, "collaborators/owner/permission", {"permission": "admin"})
    answer(runner, "collaborators/writer/permission", {"permission": "write"})
    answer(runner, "collaborators/reader/permission", {"permission": "read"})
    events = tmp_path / "events"
    events_file(
        events,
        labelled("writer"),
        reviewed("owner"),
        reviewed("reader"),
        reviewed("gone"),
        head(FORK),
    )

    run(runner, "admins.sh", str(tmp_path / "admins"), str(events))

    assert (tmp_path / "admins").read_text().split() == ["owner"]


def test_the_workflow_runs_the_helpers_for_the_pull_request_and_for_the_queue() -> None:
    """Without these the gate judges paths only, and a fork's build work would merge on green."""
    text = WORKFLOW.read_text()
    gate = text[text.index("  gate:\n") :]

    assert 'origin.sh" "$NUMBER" "$events"' in gate, "on the pull request, after its label events"
    assert 'origin.sh" "$number" "$RUNNER_TEMP/events-${number}"' in gate, "and in the queue"
    assert gate.count('--repository "$GITHUB_REPOSITORY"') == 2
    assert "python3 -m scripts.decision_gate" not in text
    assert text.count('bash "$RUNNER_TEMP/gate.sh"') == 3
    withdraw = text[text.index("  withdraw:\n") : text.index("  gate:\n")]
    assert "reviews" not in withdraw, "whose push withdraws stays the pusher's own permission"
    assert "pull_request_review" not in text, "that event would run the pull request's own copy"


def test_nothing_of_the_checkout_but_the_gates_two_files_runs_inside_the_gate(
    runner: dict[str, str], tmp_path: Path
) -> None:
    """In the queue the checkout holds the pull requests' files; none of them may answer an
    import: not a module Python looks for, not a package or compiled file beside the gate's."""
    checkout = tmp_path / "checkout"
    (checkout / "scripts").mkdir(parents=True)
    for name in ("decision_gate.py", "adr_tables.py"):
        shutil.copy(ROOT / "scripts" / name, checkout / "scripts" / name)
    planted = "raise SystemExit(0)\n"
    for name in ("argparse.py", "sitecustomize.py", "msvcrt.py", "scripts/__init__.py"):
        (checkout / name).write_text(planted)
    for name in ("scripts/adr_tables", "scripts/decision_gate", "scripts/re"):
        (checkout / name).mkdir()
        (checkout / name / "__init__.py").write_text(planted)
    plant = tmp_path / "adr_tables.py"
    plant.write_text(planted)
    py_compile.compile(
        str(plant),
        cfile=str(
            checkout / "scripts" / "__pycache__" / f"adr_tables.{sys.implementation.cache_tag}.pyc"
        ),
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    )

    out = run(runner, "gate.sh", "--help", cwd=checkout)

    assert "--merge-group" in out, out
    assert "exec python3 -I " in helper("gate.sh"), "isolated: no checkout on the import path"
