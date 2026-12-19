"""The shape of ``CHANGELOG.md``: one ``##`` section per release, newest first.

This module is the one reader and writer of that shape. The release PR (``scripts/release_pr.py``)
releases the unreleased section and merges the sections of a maintenance line; the portal's release
notes (``app.web.release_notes``) show the sections. A release is ``## 0.6.0 (2026-11-14)`` (the
date may be missing in old entries), and what merged after the last release is ``## Unreleased``.
Any other ``##`` heading, and a ``##`` line inside a fenced code block, is part of the section above
it, so splitting never drops text.
"""

import re
from dataclasses import dataclass, replace
from datetime import date

from app.domain.updates import Version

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
    line = line.rstrip("\r\n")
    if line.rstrip() == UNRELEASED:
        return None, None
    match = _HEADING.match(line)
    version = Version.parse_release(match.group(1)) if match else None
    if match is None or version is None:
        return None
    try:
        released = date.fromisoformat(match.group(2)) if match.group(2) else None
    except ValueError:
        released = None
    return version, released


def _closes(line: str, fence: str) -> bool:
    """Whether ``line`` closes a block opened by ``fence`` (CommonMark).

    Only the same character, at least as many of them, and nothing after but spaces: a line
    with an info string (```` ```python ````) or a shorter fence leaves the block open.
    """
    marker = line.strip()
    return marker[:1] == fence[0] and set(marker) == {fence[0]} and len(marker) >= len(fence)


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
            fence = marker.group(1)
        elif marker and fence is not None and _closes(line, fence):
            fence = None
        opened = None if fence is not None or marker else _opens(line)
        if opened is not None:
            sections.append((*opened, [line]))
        elif sections:
            sections[-1][2].append(line)
        else:
            head.append(line)
    return "".join(head), tuple(Section(v, d, "".join(body)) for v, d, body in sections)


def release(text: str, version: str, released: str) -> str:
    """Return ``text`` with its unreleased section released as ``version`` on ``released``.

    The section's heading becomes ``heading(version, released)`` and a fresh, empty
    ``## Unreleased`` goes above it.

    Raises:
        ValueError: The changelog has no unreleased section.
    """
    head, sections = split(text)
    for index, section in enumerate(sections):
        if section.version is None:
            body = section.text.partition("\n")[2]
            done = f"{UNRELEASED}\n\n{heading(version, released)}\n{body}"
            rest = "".join(s.text for s in sections[index + 1 :])
            return head + "".join(s.text for s in sections[:index]) + done + rest
    raise ValueError("CHANGELOG.md has no `## Unreleased` heading")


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
