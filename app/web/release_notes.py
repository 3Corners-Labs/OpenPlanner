"""The release notes in the portal: ``CHANGELOG.md``, one rendered section per release.

The changelog is written in English on every release (``chore(release):``) and ships in the
image next to the manual (Dockerfile), so the portal shows the notes of every release up to the
one that runs, without asking GitHub. Its shape is ``app.domain.changelog``; the text is rendered
like the manual (``app.web.help``): raw HTML off. An unreleased section without notes is left out:
a release image always carries an empty one.
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from markupsafe import Markup

from app.domain.changelog import Section, split
from app.web.help import render_markdown

CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
"""The changelog in the repository; the image ships it at the same place (Dockerfile)."""


@dataclass(frozen=True)
class ReleaseNotes:
    """The notes of one release, ready for a template.

    Attributes:
        section: The changelog section.
        html: Its body, rendered; empty when the release has no notes.
    """

    section: Section
    html: Markup

    @property
    def anchor(self) -> str:
        """The fragment that links to this release on the page."""
        version = self.section.version
        return f"release-{str(version).replace('.', '-')}" if version else "release-unreleased"


def release_notes(text: str) -> tuple[ReleaseNotes, ...]:
    """Return the rendered sections of a changelog, newest first as written."""
    return tuple(
        ReleaseNotes(section, render_markdown(section.body) if section.body else Markup(""))
        for section in split(text)[1]
        if section.version is not None or section.body
    )


@cache
def shipped_release_notes() -> tuple[ReleaseNotes, ...]:
    """Return the release notes of the changelog that ships with the application.

    An image built without the changelog shows no releases rather than failing the page.
    """
    if not CHANGELOG.is_file():
        return ()
    return release_notes(CHANGELOG.read_text(encoding="utf-8"))
