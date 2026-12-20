"""The release notes script: the pull request's rule, the candidates from git, the release."""

import json
from datetime import date
from pathlib import Path

import pytest

from app.domain.release_notes import Stamp
from app.domain.updates import Version
from scripts.release_notes import (
    NOTES,
    changed_notes,
    freeze,
    main,
    needs_note,
    notes_of,
    stamps,
    stamps_from,
    waiting,
    waived,
)
from tests.support.git_repository import Git, commit_all

UNRELEASED = NOTES / "unreleased"


def _note(kind: str = "fixed", text: str = "Fixed.") -> str:
    return f'[[note]]\nkind = "{kind}"\nnl = "NL {text}"\nen = "{text}"\n'


def _write(root: Path, name: str, text: str) -> None:
    path = root / UNRELEASED / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def cycle(git: Git, tmp_path: Path) -> Path:
    """A repository at v0.6.0 with two candidates of 0.7.0 and one merge after them.

    ``first.toml`` came with rc.1, ``second.toml`` in a commit without a tag of its own that
    rc.2 carried first, ``third.toml`` after the last tag.
    """
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n\n## 0.6.0\n")
    commit_all(git, "chore(release): v0.6.0 (#10)")
    git("tag", "-a", "v0.6.0", "-m", "v0.6.0")
    _write(tmp_path, "first.toml", _note("new", "First."))
    commit_all(git, "feat: the first (#11)")
    git("tag", "-a", "v0.7.0-rc.1", "-m", "candidate")
    _write(tmp_path, "second.toml", _note("fixed", "Second."))
    commit_all(git, "fix: the second (#12)")
    (tmp_path / "other.txt").write_text("x\n")
    commit_all(git, "docs: something else (#13)")
    git("tag", "-a", "v0.7.0-rc.2", "-m", "candidate")
    _write(tmp_path, "third.toml", _note("security", "Third."))
    commit_all(git, "security: the third")
    return tmp_path


# The pull request's rule.


@pytest.mark.parametrize(
    "title",
    [
        "feat: a thing",
        "feat(admin): a thing (ADR 0001 step 2)",
        "fix(booking)!: a fault",
        "security: tighter",
        "perf(api): faster",
        "feat!: a breaking thing",
    ],
)
def test_a_change_to_what_an_installation_does_needs_a_note(title: str) -> None:
    assert needs_note(title)


@pytest.mark.parametrize(
    "title",
    [
        "docs: a text",
        "chore(deps): update x",
        "fix(deps): update dependency marked to v18",
        "test: more",
        "refactor(admin): tidy",
        "chore(release): v0.7.0",
        "ci: faster",
        "feature: not a type",
        "a feat: in the middle",
        "",
    ],
)
def test_anything_else_needs_none(title: str) -> None:
    assert not needs_note(title)


def test_a_description_waives_the_note_only_with_a_reason() -> None:
    assert waived("## What\n\nRelease note: none (a fix to the CI job only)\n")
    assert waived("release note: none, tests only")
    assert not waived("Release note: none")
    assert not waived("Release note: none\n(reason on the next line)")
    assert not waived("Release note: nonexistent")
    assert not waived("")


def test_the_check_reads_every_file_and_holds_the_rule(
    cycle: Path, git: Git, capsys: pytest.CaptureFixture[str]
) -> None:
    waived_pull = cycle / "waived.json"
    waived_pull.write_text(
        json.dumps({"title": "feat: a thing", "body": "Release note: none (CI only)"})
    )
    bare = cycle / "bare.json"
    bare.write_text(json.dumps({"title": "feat: a thing", "body": None}))

    assert main(["check"]) == 0
    # The last commit added third.toml: seen from its parent, the pull request has its note.
    assert changed_notes("HEAD^1") == ["docs/release-notes/unreleased/third.toml"]
    assert main(["check", "--base", "HEAD^1", "--title", "security: the third"]) == 0
    # From HEAD itself nothing changed: a feat without a note is refused, a docs change is not.
    assert main(["check", "--base", "HEAD", "--title", "docs: a text"]) == 0
    assert main(["check", "--base", "HEAD", "--title", "feat: a thing"]) == 1
    assert "has no release note" in capsys.readouterr().err
    # The pull request as the API gives it: its title, and its description for the waiver.
    assert main(["check", "--base", "HEAD", "--pull", str(bare)]) == 1
    assert "`feat: a thing` changes" in capsys.readouterr().err
    assert main(["check", "--base", "HEAD", "--pull", str(waived_pull)]) == 0
    bare.write_text("[]")
    assert main(["check", "--base", "HEAD", "--pull", str(bare)]) == 1
    # Without a base (the merge queue, main) only the files are read.
    assert main(["check", "--title", "feat: a thing"]) == 0

    _write(cycle, "broken.toml", 'kind = "fixed"\n')
    capsys.readouterr()
    assert main(["check"]) == 1
    assert "::error::broken.toml: unknown key: kind" in capsys.readouterr().err


def test_a_new_note_file_counts_and_a_reworded_or_other_file_does_not(
    cycle: Path, git: Git
) -> None:
    """A file is filed under the candidate that first carried it, so only a new file counts."""
    _write(cycle, "first.toml", _note("new", "First, reworded."))
    (cycle / NOTES / "README.md").write_text("# notes\n")
    commit_all(git, "fix: reword")
    assert changed_notes("HEAD^1") == []

    _write(cycle, "fourth.toml", _note("fixed", "Fourth."))
    commit_all(git, "fix: the fourth")
    assert changed_notes("HEAD^1") == ["docs/release-notes/unreleased/fourth.toml"]


# The candidates, from git.


def test_a_file_belongs_to_the_first_tag_at_or_after_its_commit(cycle: Path) -> None:
    assert stamps() == {
        "first.toml": Stamp(Version(0, 7, 0, 1), date.today(), 11),
        "second.toml": Stamp(Version(0, 7, 0, 2), date.today(), 12),
    }


def test_what_merged_after_the_last_tag_belongs_to_the_candidate_being_built(cycle: Path) -> None:
    found = stamps(Version(0, 7, 0, 3))

    assert found["third.toml"] == Stamp(Version(0, 7, 0, 3), date.today(), None)
    assert found["first.toml"].version == Version(0, 7, 0, 1)
    assert len(found) == 3


def test_a_tag_on_a_commit_that_adds_no_file_still_counts(git: Git, tmp_path: Path) -> None:
    """Most candidates are tagged on a merge that only changes files: the tag still counts."""
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n")
    commit_all(git, "chore(release): v0.6.0 (#10)")
    git("tag", "-a", "v0.6.0", "-m", "v0.6.0")
    _write(tmp_path, "first.toml", _note())
    commit_all(git, "fix: the first (#11)")
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\nReworded.\n")
    commit_all(git, "docs: reword (#12)")
    git("tag", "-a", "v0.7.0-rc.1", "-m", "candidate")
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\nReworded again.\n")
    commit_all(git, "docs: reword again (#13)")
    git("tag", "-a", "v0.7.0-rc.2", "-m", "candidate")

    assert stamps() == {"first.toml": Stamp(Version(0, 7, 0, 1), date.today(), 11)}
    assert [note.en for note in notes_of(Version(0, 7, 0, 1))] == ["Fixed."]
    assert notes_of(Version(0, 7, 0, 2)) == ()


def test_a_repository_without_a_release_reads_its_whole_history(git: Git, tmp_path: Path) -> None:
    _write(tmp_path, "first.toml", _note())
    commit_all(git, "feat: the first (#1)")
    git("tag", "-a", "v0.1.0-rc.1", "-m", "candidate")

    assert stamps() == {"first.toml": Stamp(Version(0, 1, 0, 1), date.today(), 1)}


def test_the_log_is_read_newest_first() -> None:
    log = (
        "\0"
        + "2026-12-22\tHEAD -> main\tfeat: newest (#5)\n\nA\tdocs/release-notes/unreleased/e.toml\n"
        "\0" + "2026-12-21\ttag: v0.7.0-rc.3, tag: v0.7.0-rc.2, origin/x\tfix: d (#4)\n\n"
        "A\tdocs/release-notes/unreleased/d.toml\nA\tapp/x.py\nA\tdocs/release-notes/0.6.0.toml\n"
        "M\tdocs/release-notes/unreleased/b.toml\nD\tdocs/release-notes/unreleased/a.toml\n"
        "\0" + "2026-12-20\t\tfeat: c\n\nA\tdocs/release-notes/unreleased/c.toml\n"
        "A\tdocs/release-notes/unreleased/README.md\n"
        "\0" + "2026-12-19\ttag: nightly, tag: v0.7.0-rc.1\tfeat: b (#2)\n"
    )

    assert stamps_from(log, None) == {
        "d.toml": Stamp(Version(0, 7, 0, 2), date(2026, 12, 21), 4),
        "c.toml": Stamp(Version(0, 7, 0, 2), date(2026, 12, 21), None),
    }
    assert stamps_from(log, Version(0, 7, 0, 4))["e.toml"] == Stamp(
        Version(0, 7, 0, 4), date(2026, 12, 22), 5
    )
    assert stamps_from("", Version(0, 7, 0, 4)) == {}


def test_the_stamps_command_writes_the_images_file(
    cycle: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = cycle / "stamps.json"

    assert main(["stamps", "--out", str(out), "--next", "0.7.0-rc.3"]) == 0

    written = json.loads(out.read_text())
    assert list(written) == ["first.toml", "second.toml", "third.toml"]
    assert written["second.toml"] == {
        "version": "0.7.0-rc.2",
        "date": date.today().isoformat(),
        "pr": 12,
    }
    assert "3 unreleased files stamped" in capsys.readouterr().out
    assert main(["stamps", "--out", str(out), "--next", "v0.7.0-rc.3"]) == 1
    assert "::error::v0.7.0-rc.3 is not a version" in capsys.readouterr().err
    assert main(["stamps", "--out", str(out), "--next", "main"]) == 1


# A version's notes, for its text on GitHub.


def test_a_candidate_announces_the_notes_it_carried_first(
    cycle: Path, git: Git, capsys: pytest.CaptureFixture[str]
) -> None:
    # Without its tag a candidate is the one being built: what merged after the last tag.
    assert [note.en for note in notes_of(Version(0, 7, 0, 3))] == ["Third."]
    assert [note.en for note in notes_of(Version(0, 7, 0, 2))] == ["Second."]
    git("tag", "-a", "v0.7.0-rc.3", "-m", "candidate")
    assert [note.en for note in notes_of(Version(0, 7, 0, 3))] == ["Third."]

    assert main(["announce", "--version", "0.7.0-rc.2"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("<!-- openplanner-release-notes/1 ")
    assert "- **Fixed:** Second. (#12)\n" in text
    assert "First." not in text

    # Nothing merged after rc.3: the next candidate has nothing to announce.
    assert main(["announce", "--version", "0.7.0-rc.4"]) == 0
    assert capsys.readouterr().out == ""


# The release.


def test_a_release_gathers_the_unreleased_files_into_its_own(cycle: Path) -> None:
    body = freeze("0.7.0", "2026-12-23")

    assert sorted(path.name for path in (cycle / UNRELEASED).iterdir()) == []
    text = (cycle / NOTES / "0.7.0.toml").read_text()
    assert text.startswith('version = "0.7.0"\nreleased = 2026-12-23\n')
    assert text.index("First.") < text.index("Second.") < text.index("Third.")
    assert 'pr = 11\nsince = "0.7.0-rc.1"' in text
    assert (
        body
        == "### New\n\n- First. (#11)\n\n### Fixed\n\n- Second. (#12)\n\n### Security\n\n- Third."
    )
    # The release's own notes are now what the release announces.
    assert [note.en for note in notes_of(Version(0, 7, 0))] == ["First.", "Second.", "Third."]


def test_a_release_prepared_again_keeps_its_notes_and_adds_the_new_ones(
    cycle: Path, git: Git
) -> None:
    """A change that merges while the release PR is open is gathered by preparing it again."""
    freeze("0.7.0", "2026-12-23")
    commit_all(git, "chore(release): v0.7.0 (#20)")
    assert waiting("HEAD") == []
    _write(cycle, "late.toml", _note("fixed", "Late."))
    commit_all(git, "fix: late (#21)")
    assert waiting("HEAD") == ["docs/release-notes/unreleased/late.toml"]

    body = freeze("0.7.0", "2026-12-24")

    text = (cycle / NOTES / "0.7.0.toml").read_text()
    assert text.startswith('version = "0.7.0"\nreleased = 2026-12-24\n')
    assert text.index("First.") < text.index("Third.") < text.index("Late.")
    assert 'en = "Late."\npr = 21\nsince = "0.7.0"' in text
    assert body == "### Fixed\n\n- Late. (#21)"
    assert list((cycle / UNRELEASED).iterdir()) == []


def test_a_release_without_notes_writes_no_file(git: Git, tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a\n")
    commit_all(git, "chore: a")

    assert freeze("0.1.0", "2026-12-23") == ""
    assert not (tmp_path / NOTES).exists()
