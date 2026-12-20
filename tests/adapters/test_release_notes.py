"""The release notes files on disk: the folder read, the build's stamps, the shipped folder."""

import json
from datetime import date
from pathlib import Path

import pytest

from app.adapters import release_notes
from app.adapters.release_notes import ROOT, STAMPS, UNRELEASED, read, shipped
from app.domain.release_notes import Library, NoteError, Stamp
from app.domain.updates import Version

NOTE = '[[note]]\nkind = "fixed"\nnl = "Opgelost."\nen = "Fixed."\n'
RELEASE = 'version = "0.6.0"\nreleased = 2026-11-14\n\n' + NOTE


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A release notes folder with one release and one unreleased file."""
    (tmp_path / UNRELEASED).mkdir()
    (tmp_path / "0.6.0.toml").write_text(RELEASE, encoding="utf-8")
    (tmp_path / "README.md").write_text("# not a notes file\n", encoding="utf-8")
    (tmp_path / UNRELEASED / "a-fix.toml").write_text(NOTE, encoding="utf-8")
    return tmp_path


def test_the_folder_is_read_with_the_stamps_the_build_wrote(folder: Path) -> None:
    stamp = Stamp(Version(0, 7, 0, 3), date(2026, 12, 20), 12)
    (folder / STAMPS).write_text(
        json.dumps({"a-fix.toml": stamp.plain(), "gone.toml": {"version": "x"}}), encoding="utf-8"
    )

    found = read(folder)

    assert [file.version for file in found.released] == [Version(0, 6, 0)]
    assert [(note.since, note.day, note.pr) for note in found.unreleased] == [
        (Version(0, 7, 0, 3), date(2026, 12, 20), 12)
    ]


def test_stamps_handed_over_replace_the_file(folder: Path) -> None:
    (folder / STAMPS).write_text(
        json.dumps({"a-fix.toml": Stamp(Version(0, 7, 0, 3), date(2026, 12, 20)).plain()}),
        encoding="utf-8",
    )

    assert read(folder, {}).unreleased[0].since is None
    given = {"a-fix.toml": Stamp(Version(0, 7, 0, 9), date(2026, 12, 21))}
    assert read(folder, given).unreleased[0].since == Version(0, 7, 0, 9)


@pytest.mark.parametrize("content", ["not json", "[1, 2]", '"text"'])
def test_a_stamps_file_that_cannot_be_read_stamps_nothing(folder: Path, content: str) -> None:
    (folder / STAMPS).write_text(content, encoding="utf-8")

    assert read(folder).unreleased[0].since is None


def test_a_folder_that_is_not_there_has_no_notes(tmp_path: Path) -> None:
    assert read(tmp_path / "missing") == Library()


def test_a_broken_file_is_refused_when_read_and_shows_nothing_when_shipped(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (folder / UNRELEASED / "broken.toml").write_text("kind = 1\n", encoding="utf-8")

    with pytest.raises(NoteError, match="broken.toml"):
        read(folder)
    monkeypatch.setattr(release_notes, "ROOT", folder)
    shipped.cache_clear()
    try:
        assert shipped() == Library()
    finally:
        shipped.cache_clear()


def test_the_repositorys_own_notes_read_and_cover_every_release_in_the_changelog() -> None:
    """Every file under docs/release-notes has the shape; the released ones match CHANGELOG.md."""
    found = read(ROOT, {})
    changelog = (ROOT.parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")

    assert found.released, "docs/release-notes holds the notes of the releases"
    for file in found.released:
        assert f"\n## {file.version} (" in changelog, file.version
        assert file.released is not None, file.version
