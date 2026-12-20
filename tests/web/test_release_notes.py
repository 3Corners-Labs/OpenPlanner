"""The release notes in the portal: the notes per version, the older changelog below them."""

from datetime import date

from app.adapters.release_notes import read
from app.domain.release_notes import Kind, Library, Note, Notes
from app.domain.updates import Version
from app.web.release_notes import (
    CHANGELOG,
    FIRST_NOTED,
    release_notes,
    running_notes,
    shipped_release_notes,
)

CHANGELOG_TEXT = """# Changelog

## Unreleased

## 0.7.0 (2026-12-23)

### New

- Written from the notes.

## 0.6.0 (2026-11-14)

### Features

- Reporting on use <script>alert(1)</script>.

## 0.5.1 (2026-11-07)
"""


def _note(since: str | None = None) -> Note:
    return Note(Kind.NEW, "Nieuw.", "New.", None, Version.parse(since) if since else None)


LIBRARY = Library(
    (
        Notes(Version(0, 7, 0), date(2026, 12, 23), (_note(),)),
        Notes(Version(0, 6, 0), date(2026, 11, 14), (_note(),)),
    ),
    (_note("0.8.0-rc.2"), _note("0.8.0-rc.1")),
)


def test_the_page_is_every_version_newest_first() -> None:
    notes = release_notes(LIBRARY, CHANGELOG_TEXT)

    assert [str(n.entry.version) for n in notes] == [
        "0.8.0-rc.2",
        "0.8.0-rc.1",
        "0.7.0",
        "0.6.0",
        "0.5.1",
    ]
    assert [n.anchor for n in notes][:3] == [
        "release-0-8-0-rc-2",
        "release-0-8-0-rc-1",
        "release-0-7-0",
    ]


def test_the_changelog_is_shown_only_where_the_notes_do_not_say_it_all() -> None:
    by_version = {str(n.entry.version): n for n in release_notes(LIBRARY, CHANGELOG_TEXT)}

    # From the first noted release on the section repeats the notes.
    assert by_version["0.7.0"].changelog == ""
    assert by_version["0.7.0"].entry.version == FIRST_NOTED
    # An older release keeps its hand-written text below its notes; raw HTML is escaped.
    assert "<h3>Features</h3>" in by_version["0.6.0"].changelog
    assert "&lt;script&gt;" in by_version["0.6.0"].changelog
    assert "<script>" not in by_version["0.6.0"].changelog
    assert by_version["0.6.0"].entry.notes
    # A release only the changelog knows is a heading without notes, with its day.
    assert by_version["0.5.1"].entry.notes == ()
    assert by_version["0.5.1"].entry.day == date(2026, 11, 7)
    assert by_version["0.5.1"].changelog == ""


def test_a_release_from_the_notes_era_without_notes_shows_its_changelog() -> None:
    notes = release_notes(Library(), CHANGELOG_TEXT)

    assert [str(n.entry.version) for n in notes] == ["0.7.0", "0.6.0", "0.5.1"]
    assert "Written from the notes." in notes[0].changelog


def test_what_no_version_carries_yet_is_on_top() -> None:
    waiting = Library((), (_note(), _note("0.8.0-rc.1")))
    text = "## Unreleased\n\n- By hand.\n\n## 0.6.0 (2026-11-14)\n"

    notes = release_notes(waiting, text)

    assert [n.entry.version for n in notes] == [None, Version(0, 8, 0, 1), Version(0, 6, 0)]
    assert notes[0].anchor == "release-unreleased"
    assert "By hand." in notes[0].changelog
    assert len(notes[0].entry.notes) == 1


def test_an_unreleased_changelog_section_with_text_is_a_heading_and_an_empty_one_is_not() -> None:
    written = release_notes(Library(), "## Unreleased\n\n- New.\n\n## 0.6.0 (2026-11-14)\n")
    empty = release_notes(Library(), "## Unreleased\n\n## 0.6.0 (2026-11-14)\n")

    assert [n.entry.version for n in written] == [None, Version(0, 6, 0)]
    assert [n.entry.version for n in empty] == [Version(0, 6, 0)]
    assert release_notes(Library(), "") == ()


def test_the_running_version_is_its_own_heading() -> None:
    notes = release_notes(LIBRARY, CHANGELOG_TEXT)

    def running(version: str) -> str | None:
        found = running_notes(notes, Version.parse(version))
        return str(found.entry.version) if found else None

    assert running("0.7.0") == "0.7.0"
    assert running("0.8.0-rc.1") == "0.8.0-rc.1"
    # The candidate the release PR made: described by its release.
    assert running("0.7.0-rc.40") == "0.7.0"
    # A candidate that brought no note of its own, and a release nobody wrote down.
    assert running("0.8.0-rc.9") is None
    assert running("0.4.0") is None
    assert running_notes(notes, None) is None


def test_a_build_that_does_not_know_its_candidates_runs_what_is_unreleased() -> None:
    notes = release_notes(Library((), (_note(),)), CHANGELOG_TEXT)

    found = running_notes(notes, Version(0, 8, 0, 3))

    assert found is not None
    assert found.entry.version is None
    assert running_notes(notes, Version(0, 9, 0)) is None


def test_the_shipped_notes_name_the_version_in_pyproject() -> None:
    """The image ships the notes and ``CHANGELOG.md``; the newest release is the project's."""
    pyproject = (CHANGELOG.parent / "pyproject.toml").read_text(encoding="utf-8")

    newest = next(n.entry.version for n in shipped_release_notes() if n.entry.version)
    released = next(
        v for n in shipped_release_notes() if (v := n.entry.version) and not v.is_candidate
    )

    assert newest is not None
    assert f'\nversion = "{released}"\n' in pyproject


def test_every_shipped_release_has_notes_for_readers() -> None:
    """ADR 0142: no release is a heading with only an English changelog."""
    shipped = read().released

    assert {str(file.version) for file in shipped} >= {"0.1.0", "0.6.0"}
    assert all(file.notes for file in shipped)
