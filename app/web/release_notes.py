"""The release notes in the portal: one heading per release or release candidate (ADR 0142).

Two sources ship in the image next to the manual (Dockerfile), so the portal shows the notes of
everything up to the version that runs without asking anyone:

- ``docs/release-notes``: the notes written for the reader, in Dutch and in English, with
  their kind (``app.adapters.release_notes``, shape in ``app.domain.release_notes``);
- ``CHANGELOG.md``: the changelog in English (``app.domain.changelog``). From ``FIRST_NOTED``
  on a release's section is written from its notes and would say the same twice; the releases
  before it have a hand-written section, which is shown below their notes.

The changelog is rendered like the manual (``app.web.help``): raw HTML off.
"""

from dataclasses import dataclass, replace
from datetime import date
from functools import cache
from pathlib import Path

from markupsafe import Markup

from app.adapters.release_notes import shipped
from app.domain.changelog import Section, split
from app.domain.release_notes import Entry, Library
from app.domain.updates import Version
from app.web.help import render_markdown

CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
"""The changelog in the repository; the image ships it at the same place (Dockerfile)."""

FIRST_NOTED = Version(0, 7, 0)
"""The first release whose changelog section is written from its notes (ADR 0142)."""


@dataclass(frozen=True)
class ReleaseNotes:
    """One heading of the release notes page.

    Attributes:
        entry: The release or release candidate with its notes; no version for what no
            version carries yet.
        changelog: The hand-written changelog of the release, rendered; empty when the notes
            say it all.
    """

    entry: Entry
    changelog: Markup

    @property
    def anchor(self) -> str:
        """The fragment that links to this heading on the page."""
        version = self.entry.version
        if version is None:
            return "release-unreleased"
        return f"release-{str(version).replace('.', '-')}"


def _order(entry: Entry) -> tuple[bool, Version, date]:
    """Sort key, newest first when reversed: what no version carries yet goes on top."""
    return (entry.version is None, entry.version or Version(0, 0, 0), entry.day or date.min)


def release_notes(library: Library, changelog: str) -> tuple[ReleaseNotes, ...]:
    """Return the headings of the release notes page, newest first.

    Every release or candidate with notes is a heading; so is a release that only the
    changelog knows. An unreleased changelog section without text is left out: a release
    image always carries an empty one.
    """
    sections: dict[Version | None, Section] = {s.version: s for s in split(changelog)[1]}
    entries = {entry.version: entry for entry in library.entries}
    for version, section in sections.items():
        if version not in entries and (version is not None or section.body):
            entries[version] = Entry(version, section.released, ())
    found = []
    for entry in sorted(entries.values(), key=_order, reverse=True):
        own = sections.get(entry.version)
        written = entry.version is None or entry.version < FIRST_NOTED or not entry.notes
        body = own.body if own is not None and written else ""
        found.append(ReleaseNotes(entry, render_markdown(body) if body else Markup("")))
    return tuple(found)


def running_notes(notes: tuple[ReleaseNotes, ...], running: Version | None) -> ReleaseNotes | None:
    """Return the heading of the version that runs, if the page has one.

    A release candidate that brought no note of its own has no heading of its own: it is
    described by its release once the release PR wrote that, and before the build knew its
    candidates (a development build) by what is unreleased.
    """
    if running is None:
        return None
    for version in (running, replace(running, candidate=None), None):
        found = next((n for n in notes if n.entry.version == version), None)
        if found is not None or not running.is_candidate:
            return found
    return None


@cache
def shipped_release_notes() -> tuple[ReleaseNotes, ...]:
    """Return the release notes that ship with the application.

    An image built without the changelog shows the notes alone rather than failing the page.
    """
    changelog = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.is_file() else ""
    return release_notes(shipped(), changelog)
