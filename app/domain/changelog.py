"""The shape of ``CHANGELOG.md``: one ``##`` section per release, newest first.

This module is the one reader and writer of that shape. The release PR (``scripts/release_pr.py``)
writes a release's heading and merges the sections of a maintenance line; the portal's release
notes (``app.web.release_notes``) show the sections. A release is ``## 0.6.0 (2026-11-14)``
(the date may be missing in old entries), and what merged after the last release is
``## Unreleased``. Any other ``##`` heading, and a ``##`` line inside a fenced code block, is part
of the section above it, so splitting never drops text.
"""

import re
from dataclasses import dataclass, replace
from datetime import date

from app.domain.updates import Version, valid_release

UNRELEASED = "## Unreleased"
"""The heading of what merged after the last release."""

_HEADING = re.compile(r"^## (\S+)(?: \(([^)]*)\))?[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def heading(version: str, released: str) -> str:
    """Return the heading of release ``version`` (``X.Y.Z``) on ``released`` (``YYYY-MM-DD``)."""
    return f"## {version} ({released})"


@dataclass(frozen=True)
class Section:
    """One section of the changelog.

    Attributes:
        version: The release; ``None`` for the unreleased section.
        released: The release date, when the heading gives a valid one.
        text: The section as written: its heading line and its body.
    """

    version: Version | None
    released: date | None
    text: str

    @property
    def body(self) -> str:
        """The section without its heading line, stripped."""
        return self.text.partition("\n")[2].strip()


def _opens(line: str) -> tuple[Version | None, date | None] | None:
    """Return the version and date of a section heading; ``None`` if ``line`` opens none."""
    if line.rstrip() == UNRELEASED:
        return None, None
    match = _HEADING.match(line)
    if match is None or not valid_release(match.group(1)):
        return None
    try:
        released = date.fromisoformat(match.group(2)) if match.group(2) else None
    except ValueError:
        released = None
    return Version.parse(match.group(1)), released


def split(text: str) -> tuple[str, tuple[Section, ...]]:
    """Return the text before the first section, and the sections in the order written.

    ``head + "".join(s.text for s in sections)`` is ``text`` again.
    """
    lines = text.splitlines(keepends=True)
    head: list[str] = []
    sections: list[tuple[Version | None, date | None, list[str]]] = []
    fence: str | None = None
    for line in lines:
        marker = _FENCE.match(line)
        if marker and fence is None:
            fence = marker.group(1)[0] * 3
        elif marker and fence is not None and marker.group(1).startswith(fence):
            fence = None
        opened = None if fence is not None or marker else _opens(line)
        if opened is not None:
            sections.append((*opened, [line]))
        elif sections:
            sections[-1][2].append(line)
        else:
            head.append(line)
    return "".join(head), tuple(Section(v, d, "".join(body)) for v, d, body in sections)


def section_of(sections: tuple[Section, ...], running: Version | None) -> Section | None:
    """Return the section that describes the running version, if the changelog has one.

    A release is its own section. A release candidate is the section of its number once the
    release PR wrote it, and before that the unreleased section, when that says anything. A
    build without a version has none.
    """
    if running is None:
        return None
    number = replace(running, candidate=None)
    own = next((s for s in sections if s.version == number), None)
    if own is not None or not running.is_candidate:
        return own
    return next((s for s in sections if s.version is None and s.body), None)
