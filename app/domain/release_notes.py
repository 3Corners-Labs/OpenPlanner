"""Release notes for the reader of a release: what is new, improved or fixed (ADR 0144).

A note is one or two sentences for the person who runs or uses an installation, in Dutch and in
English, with its kind. It is written in the pull request that causes it, in a file of its own
under ``docs/release-notes/unreleased/``, so two pull requests never edit the same lines. A
release gathers those files into ``docs/release-notes/X.Y.Z.toml``; from then on that file is the
release's notes.

This module is the one reader and writer of that shape (TOML, read with the standard library):

- ``parse`` reads a file and refuses anything it does not know, so a typing error fails the
  pull request and not the release;
- ``library`` reads a whole folder of them, given as names and texts, and checks that every
  file is where its content says it belongs;
- ``entries`` orders notes into what a page shows, newest first: one entry per release and,
  for the release in preparation, one per release candidate;
- ``dump`` writes a release's file, ``changelog`` its section of ``CHANGELOG.md`` and
  ``announcement`` the text of the release on GitHub, which carries the notes in a form the
  public website reads.

Which candidate first carried a note is not written by hand: the build reads it from git and
hands it over as a ``Stamp``. A note may state it itself (``since``, ``date``, ``pr``), which is
how notes written afterwards keep the candidate they belong to.
"""

import json
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum

from app.domain.updates import Version

MAX_TEXT = 400
"""Longest text of a note in one language: a note is a sentence or two, not a paragraph."""

MAX_NOTES = 400
"""Most notes one file may hold; a release of a year's work stays far below it."""

FORMAT = "openplanner-release-notes/1"
"""Names the block of notes inside a release's text on GitHub (``announcement``)."""

MAX_BLOCK = 60_000
"""Most characters of that block: GitHub refuses a release text over 125,000 characters, and
the block shares it with the reader's lines and GitHub's own list of pull requests."""

MAX_LINES = 30_000
"""Most characters of the reader's lines in that text; what does not fit is counted in a last
line. Together with ``MAX_BLOCK`` this leaves GitHub's own list a quarter of the text."""

_FRAGMENT = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\.toml")
_FILE_KEYS = frozenset({"version", "released", "note"})
_NOTE_KEYS = frozenset({"kind", "nl", "en", "pr", "since", "date"})


class NoteError(ValueError):
    """A release notes file that does not have the shape this module reads."""


class Kind(StrEnum):
    """What a note tells the reader, in the order a page shows the kinds."""

    UPGRADE = "upgrade"
    """Something to do or to know before or after updating."""
    NEW = "new"
    """Something that was not there before."""
    IMPROVED = "improved"
    """Something that works better, faster or more clearly."""
    FIXED = "fixed"
    """A fault that is gone."""
    SECURITY = "security"
    """A fix or a hardening that matters for the security of an installation."""
    KNOWN = "known"
    """A known problem of this version, with what to do meanwhile."""


HEADINGS = {
    Kind.UPGRADE: "Before you update",
    Kind.NEW: "New",
    Kind.IMPROVED: "Improved",
    Kind.FIXED: "Fixed",
    Kind.SECURITY: "Security",
    Kind.KNOWN: "Known issues",
}
"""The English heading of each kind, for ``CHANGELOG.md`` and the release on GitHub."""


@dataclass(frozen=True)
class Stamp:
    """Where a note first shipped, as the build read it from git.

    Attributes:
        version: The release candidate or release that first carried the note.
        day: The day of that version.
        pr: The pull request that brought it, when the commit names one.
    """

    version: Version
    day: date
    pr: int | None = None

    def plain(self) -> dict[str, object]:
        """Return the stamp as JSON values, the shape ``Stamp.read`` takes."""
        return {"version": str(self.version), "date": self.day.isoformat(), "pr": self.pr}

    @classmethod
    def read(cls, data: object) -> "Stamp | None":
        """Return the stamp written by ``plain``; ``None`` for anything else."""
        if not isinstance(data, Mapping):
            return None
        version = Version.parse(str(data.get("version", "")))
        try:
            day = date.fromisoformat(str(data.get("date", "")))
        except ValueError:
            return None
        pr = data.get("pr")
        if version is None or isinstance(pr, bool) or not (pr is None or isinstance(pr, int)):
            return None
        return cls(version, day, pr)


@dataclass(frozen=True)
class Note:
    """One line of the release notes.

    Attributes:
        kind: What the note tells.
        nl: The text in Dutch.
        en: The text in English.
        pr: The pull request that brought the change.
        since: The release candidate or release that first carried it.
        day: The day of that version.
    """

    kind: Kind
    nl: str
    en: str
    pr: int | None = None
    since: Version | None = None
    day: date | None = None

    def text(self, locale: str) -> str:
        """Return the note in ``locale``; any language but Dutch reads the English text."""
        return self.nl if locale == "nl" else self.en

    def stamped(self, stamp: Stamp | None) -> "Note":
        """Return the note with what ``stamp`` knows; what the note states itself stays."""
        if stamp is None:
            return self
        return replace(
            self,
            pr=self.pr if self.pr is not None else stamp.pr,
            since=self.since or stamp.version,
            day=self.day or stamp.day,
        )


@dataclass(frozen=True)
class Notes:
    """The notes of one file.

    Attributes:
        version: The release the file describes; ``None`` for a file of unreleased notes.
        released: The release date, when the file gives one.
        notes: The notes in the order written.
    """

    version: Version | None
    released: date | None
    notes: tuple[Note, ...]


@dataclass(frozen=True)
class Entry:
    """One heading of a release notes page with the notes under it.

    Attributes:
        version: The release or release candidate; ``None`` for notes no version carries yet.
        day: The day of that version, when known.
        notes: Its notes in the order written.
    """

    version: Version | None
    day: date | None
    notes: tuple[Note, ...]

    @property
    def anchor(self) -> str:
        """The fragment of this heading on the public page (``heading_anchor``)."""
        return heading_anchor(self.version)

    @property
    def groups(self) -> tuple[tuple[Kind, tuple[Note, ...]], ...]:
        """The notes per kind, in the order of ``Kind``; a kind without notes is left out."""
        found = ((kind, tuple(n for n in self.notes if n.kind is kind)) for kind in Kind)
        return tuple((kind, notes) for kind, notes in found if notes)


def _day(value: object, where: str) -> date:
    """Return the date of a TOML date or an ISO string."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise NoteError(f"{where} must be a date, YYYY-MM-DD")


def _text(value: object, where: str) -> str:
    """Return one language's text of a note, checked."""
    if not isinstance(value, str) or not value.strip():
        raise NoteError(f"{where} is missing: a note has a text in nl and in en")
    text = value.strip()
    if len(text) > MAX_TEXT:
        raise NoteError(f"{where} is longer than {MAX_TEXT} characters")
    if not text.isprintable():
        raise NoteError(f"{where} must be one line of plain text")
    return text


def _note(raw: object, where: str) -> Note:
    """Return one ``[[note]]`` table as a note."""
    if not isinstance(raw, dict):
        raise NoteError(f"{where} must be a [[note]] table")
    unknown = sorted(set(raw) - _NOTE_KEYS)
    if unknown:
        raise NoteError(f"{where} has an unknown key: {', '.join(unknown)}")
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in set(Kind):
        raise NoteError(f"{where}: kind must be one of {', '.join(Kind)}")
    pr = raw.get("pr")
    if pr is not None and (isinstance(pr, bool) or not isinstance(pr, int) or pr < 1):
        raise NoteError(f"{where}: pr must be the number of a pull request")
    since = None
    if "since" in raw:
        since = Version.parse(raw["since"]) if isinstance(raw["since"], str) else None
        if since is None or raw["since"].startswith("v"):
            raise NoteError(f"{where}: since must be a version, X.Y.Z or X.Y.Z-rc.N")
    return Note(
        Kind(kind),
        _text(raw.get("nl"), f"{where}: nl"),
        _text(raw.get("en"), f"{where}: en"),
        pr,
        since,
        _day(raw["date"], f"{where}: date") if "date" in raw else None,
    )


def parse(text: str) -> Notes:
    """Return the notes of a release notes file.

    Raises:
        NoteError: The text is not TOML, has a key this module does not know, or a note
            without a kind or without a text in both languages.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise NoteError(f"not TOML: {error}") from error
    unknown = sorted(set(data) - _FILE_KEYS)
    if unknown:
        raise NoteError(f"unknown key: {', '.join(unknown)}")
    version = None
    if "version" in data:
        version = (
            Version.parse_release(data["version"]) if isinstance(data["version"], str) else None
        )
        if version is None:
            raise NoteError("version must be a release, X.Y.Z")
    released = _day(data["released"], "released") if "released" in data else None
    raw = data.get("note", [])
    if not isinstance(raw, list) or not raw:
        raise NoteError("a file has at least one [[note]]")
    if len(raw) > MAX_NOTES:
        raise NoteError(f"more than {MAX_NOTES} notes in one file")
    return Notes(
        version, released, tuple(_note(item, f"note {index}") for index, item in enumerate(raw, 1))
    )


def entries(released: Iterable[Notes], unreleased: Iterable[Note]) -> tuple[Entry, ...]:
    """Return what a release notes page shows, newest first.

    Notes no version carries yet come first, then the release candidates of the release in
    preparation, one entry each, then the releases. A file without a version is not a release
    and is left out of ``released``.
    """
    waiting: list[Note] = []
    candidates: dict[Version, list[Note]] = {}
    for note in unreleased:
        if note.since is None:
            waiting.append(note)
        else:
            candidates.setdefault(note.since, []).append(note)
    found = [Entry(None, None, tuple(waiting))] if waiting else []
    found += [
        Entry(version, next((n.day for n in notes if n.day), None), tuple(notes))
        for version, notes in sorted(candidates.items(), reverse=True)
    ]
    releases = sorted(
        (file for file in released if file.version is not None),
        key=lambda file: (file.version, file.released or date.min),
        reverse=True,
    )
    found += [Entry(file.version, file.released, file.notes) for file in releases]
    return tuple(found)


@dataclass(frozen=True)
class Library:
    """Every release notes file of a checkout or an image.

    Attributes:
        released: One file per release.
        unreleased: The notes merged after the last release, each with the candidate that
            first carried it when the build knew it.
    """

    released: tuple[Notes, ...] = ()
    unreleased: tuple[Note, ...] = ()

    @property
    def entries(self) -> tuple[Entry, ...]:
        """What a release notes page shows, newest first (``entries``)."""
        return entries(self.released, self.unreleased)

    def of(self, version: Version) -> tuple[Note, ...]:
        """Return the notes of one release or one release candidate; empty when it has none."""
        return next((e.notes for e in self.entries if e.version == version), ())


def _named(name: str, text: str) -> Notes:
    """Return the notes of file ``name``, with the file named in any error."""
    try:
        return parse(text)
    except NoteError as error:
        raise NoteError(f"{name}: {error}") from error


def library(
    released: Mapping[str, str],
    unreleased: Mapping[str, str],
    stamps: Mapping[str, Stamp] | None = None,
) -> Library:
    """Return the notes of a folder, each file given as its name and its text.

    Args:
        released: The files of releases; ``X.Y.Z.toml`` holds the notes of ``X.Y.Z``.
        unreleased: The files written with a change that is not released yet.
        stamps: Per unreleased file name, where its notes first shipped.

    Raises:
        NoteError: A file that ``parse`` refuses, a release file whose name and ``version``
            differ, or an unreleased file that claims a release or has an unusable name.
    """
    releases = []
    for name, text in sorted(released.items()):
        notes = _named(name, text)
        if notes.version is None or name != f"{notes.version}.toml":
            raise NoteError(f"{name}: a release file is named after its `version`, X.Y.Z.toml")
        releases.append(notes)
    waiting: list[Note] = []
    for name, text in sorted(unreleased.items()):
        notes = _named(name, text)
        if not _FRAGMENT.fullmatch(name):
            raise NoteError(f"{name}: name the file in lower case, digits and hyphens, .toml")
        if notes.version is not None or notes.released is not None:
            raise NoteError(f"{name}: an unreleased file has no `version` and no `released`")
        stamp = (stamps or {}).get(name)
        waiting += [note.stamped(stamp) for note in notes.notes]
    return Library(tuple(releases), tuple(waiting))


def heading_anchor(version: Version | None) -> str:
    """Return the fragment of a version's heading on the public release notes page.

    The one place that names it: the website's build gives the heading this id, the portal
    links to it, and the website's script uses the release's tag, which reads the same.
    """
    return f"v{version}" if version is not None else "unreleased"


def heading_address(page: str | None, version: Version | None = None) -> str:
    """Return the address of ``version``'s heading on the public release notes page.

    Args:
        page: The page's address (the setting ``release_notes_url``); empty for none.
        version: The release or candidate to point at; ``None`` for the page itself.

    Returns:
        The address, or ``""`` when the installation has no page to link to. An address that
        is not ``https`` is no page: the portal refuses one, and a value locked from the
        environment outside those bounds must not become a link.
    """
    if not page or not page.startswith("https://"):
        return ""
    if version is None:
        return page
    return f"{page.partition('#')[0]}#{heading_anchor(version)}"


def _quoted(text: str) -> str:
    """Return ``text`` as a TOML basic string; a checked note has no control characters."""
    return json.dumps(text, ensure_ascii=False)


def dump(notes: Notes) -> str:
    """Return the file of a release, the text ``parse`` reads back as the same notes."""
    lines = []
    if notes.version is not None:
        lines.append(f"version = {_quoted(str(notes.version))}")
    if notes.released is not None:
        lines.append(f"released = {notes.released.isoformat()}")
    for note in notes.notes:
        lines += ["", "[[note]]", f"kind = {_quoted(note.kind.value)}"]
        lines += [f"nl = {_quoted(note.nl)}", f"en = {_quoted(note.en)}"]
        if note.pr is not None:
            lines.append(f"pr = {note.pr}")
        if note.since is not None:
            lines.append(f"since = {_quoted(str(note.since))}")
        if note.day is not None:
            lines.append(f"date = {note.day.isoformat()}")
    return "\n".join(lines).lstrip("\n") + "\n"


def _line(note: Note) -> str:
    """Return a note's English text with its pull request, as a changelog line reads."""
    return f"{note.en} (#{note.pr})" if note.pr is not None else note.en


def changelog(notes: Sequence[Note]) -> str:
    """Return the notes as a section body of ``CHANGELOG.md``: English, one heading per kind."""
    return "\n\n".join(
        f"### {HEADINGS[kind]}\n\n" + "\n".join(f"- {_line(note)}" for note in group)
        for kind, group in Entry(None, None, tuple(notes)).groups
    )


def announcement(notes: Sequence[Note]) -> str:
    """Return the notes as the opening of a release's text on GitHub; empty without notes.

    A reader sees the English lines. The comment above them carries every note in both
    languages as JSON, which the public website reads to show a release it was not built
    with; ``<``, ``>`` and ``&`` are escaped, so no text can close the comment. A block over
    ``MAX_BLOCK`` is left out and the lines stop at ``MAX_LINES`` (a last line counts the
    rest), because the release must not fail on its text: the website then shows that
    version from its next build.
    """
    if not notes:
        return ""
    data = [
        {"kind": note.kind.value, "nl": note.nl, "en": note.en, "pr": note.pr} for note in notes
    ]
    packed = json.dumps({"notes": data}, ensure_ascii=False, separators=(",", ":"))
    for char in "<>&":
        packed = packed.replace(char, f"\\u{ord(char):04x}")
    lines = [
        f"- **{HEADINGS[kind]}:** {_line(note)}"
        for kind, group in Entry(None, None, tuple(notes)).groups
        for note in group
    ]
    shown: list[str] = []
    size = 0
    for line in lines:
        size += len(line) + 1
        if size > MAX_LINES:
            shown.append(f"- and {len(lines) - len(shown)} more, in `docs/release-notes/`")
            break
        shown.append(line)
    block = f"<!-- {FORMAT} {packed} -->\n" if len(packed) <= MAX_BLOCK else ""
    return f"{block}## Release notes\n\n" + "\n".join(shown) + "\n"
