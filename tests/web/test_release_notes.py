"""The release notes in the portal: the changelog rendered per release."""

from app.web.release_notes import CHANGELOG, release_notes, shipped_release_notes

CHANGELOG_TEXT = """# Changelog

## Unreleased

## 0.6.0 (2026-11-14)

### Features

- Reporting on use <script>alert(1)</script>.

## 0.5.1 (2026-11-07)
"""


def test_raw_html_is_escaped_and_an_empty_unreleased_section_is_left_out() -> None:
    notes = release_notes(CHANGELOG_TEXT)

    assert [str(n.section.version) for n in notes] == ["0.6.0", "0.5.1"]
    assert "<h3>Features</h3>" in notes[0].html
    assert "&lt;script&gt;" in notes[0].html
    assert "<script>" not in notes[0].html
    assert notes[1].html == ""


def test_the_anchor_names_the_release() -> None:
    unreleased, released = release_notes("## Unreleased\n\n- New.\n\n## 0.6.0 (2026-11-14)\n")

    assert unreleased.section.version is None
    assert unreleased.anchor == "release-unreleased"
    assert released.anchor == "release-0-6-0"


def test_the_shipped_changelog_names_the_version_in_pyproject() -> None:
    """The image ships ``CHANGELOG.md``; its newest release is the project's version."""
    pyproject = (CHANGELOG.parent / "pyproject.toml").read_text(encoding="utf-8")

    newest = next(n.section.version for n in shipped_release_notes() if n.section.version)

    assert f'\nversion = "{newest}"\n' in pyproject
