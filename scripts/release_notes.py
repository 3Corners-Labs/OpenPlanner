"""The release notes files: check them, find each note's candidate, announce a version (ADR 0144).

A note is written with the change that causes it, in ``docs/release-notes/unreleased/`` (its
shape: ``app.domain.release_notes``). This script is what the workflows and the release run:

- ``check [--base REF (--pull FILE | --title TITLE)]``: every file is readable; with a base
  and a title also the rule of ADR 0144: a pull request that changes what an installation
  does (``feat``, ``fix``, ``security``, ``perf``; not a dependency update, scope ``deps``)
  adds a note file, or says in its description ``Release note: none (reason)``.
  ``--pull`` is the pull request as GitHub's API gives it now (``title``, ``body``), so a
  run that is started again reads a description that was changed after the first one.
- ``stamps --out FILE [--next X.Y.Z-rc.N]``: which release candidate first carried each
  unreleased file, read from git: the first tag at or after the commit that added the file.
  ``--next`` is the candidate being built, which has no tag yet. The image ships the file.
- ``announce --version X.Y.Z[-rc.N]``: the opening of that version's text on GitHub, with
  the notes in the form the public website reads; empty when the version has no notes.

``freeze`` is the release's step (``scripts/release_pr.py prepare``): it gathers the unreleased
files into ``docs/release-notes/X.Y.Z.toml`` and removes them; ``waiting`` is what its tag
step asks, so that no release is tagged with notes left behind. Nothing here pushes or tags.
"""

import argparse
import json
import re
import subprocess  # noqa: S404 - only for git's CalledProcessError
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from app.adapters.release_notes import STAMPS, UNRELEASED, read
from app.domain import release_notes
from app.domain.release_notes import Note, NoteError, Notes, Stamp
from app.domain.updates import Version
from scripts.release_plan import git, last_release

NOTES = Path("docs/release-notes")
"""The folder of the notes, from the repository's root, where every release script runs."""

WAITING = NOTES / UNRELEASED
"""The folder of the notes that are in no release yet: one file per pull request."""

_NOTED = re.compile(r"(feat|fix|security|perf)(\((?!deps\))[^()]*\))?!?: ")
_WAIVER = re.compile(r"^\s*release note: none\b[^\w\n]*\w", re.IGNORECASE | re.MULTILINE)
_TAG = re.compile(r"tag: (v[^,\s]+)")
_PULL = re.compile(r"\(#(\d+)\)\s*$")


def needs_note(title: str) -> bool:
    """Whether a pull request with this title changes what an installation does.

    A dependency update (scope ``deps``, opened by Renovate) needs none; one that fixes a
    vulnerability in the running application gets its ``security`` note by hand.
    """
    return _NOTED.match(title) is not None


def waived(description: str) -> bool:
    """Whether a pull request's description says it needs no note, with its reason."""
    return _WAIVER.search(description) is not None


def changed_notes(base: str) -> list[str]:
    """Return the unreleased files added from ``base`` to ``HEAD``.

    Only a new file counts: a file belongs to the candidate that first carried it, so a note
    appended to an older file would be filed under that older candidate.
    """
    folder = WAITING.as_posix()
    names = git("diff", "--name-only", "--diff-filter=A", f"{base}...HEAD", "--", folder)
    return [name for name in names.splitlines() if name.endswith(".toml")]


def stamps_from(log: str, coming: Version | None) -> dict[str, Stamp]:
    """Return where each unreleased file first shipped, from one ``git log``.

    Args:
        log: Newest commit first, one record per commit: a NUL, then the commit day, the
            decorations and the subject separated by tabs, then the files the commit touched
            as ``git log --name-status`` gives them (``A<tab>path`` for an added file). Every
            commit is in it, also one that adds nothing: its tag still counts.
        coming: The candidate being built from the newest commit, which has no tag yet.

    Returns:
        Per file name the first candidate or release tagged at or after the commit that added
        it; a file added after the last tag belongs to ``coming`` and has no stamp without it.
    """
    found: dict[str, Stamp] = {}
    version, day = coming, None
    for record in log.split("\0")[1:]:
        head, _, touched = record.partition("\n")
        committed, decorations, subject = (head.split("\t") + ["", ""])[:3]
        if day is None:
            day = date.fromisoformat(committed)
        tagged = sorted(v for t in _TAG.findall(decorations) if (v := Version.parse(t)))
        if tagged:
            version, day = tagged[0], date.fromisoformat(committed)
        pull = _PULL.search(subject)
        prefix = f"{WAITING.as_posix()}/"
        for line in touched.splitlines():
            status, _, path = line.partition("\t")
            if version is None or day is None or status != "A":
                continue
            if path.startswith(prefix) and path.endswith(".toml"):
                number = int(pull.group(1)) if pull else None
                found[path.removeprefix(prefix)] = Stamp(version, day, number)
    return found


def stamps(coming: Version | None = None) -> dict[str, Stamp]:
    """Return where each unreleased file first shipped, read from git since the last release."""
    try:
        commits = f"{last_release()}..HEAD"
    except subprocess.CalledProcessError:
        commits = "HEAD"  # no release yet: the whole history
    log = git(
        "log",
        "--first-parent",
        "--no-renames",
        "--name-status",
        "--format=%x00%cs%x09%D%x09%s",
        commits,
    )
    return stamps_from(log, coming)


def freeze(version: str, released: str) -> str:
    """Gather the unreleased notes into the file of release ``version`` and remove their files.

    A release that is prepared a second time, because a change merged while its pull request
    was open, keeps the notes its file already has and gets the new ones after them.

    Returns:
        The notes gathered now as the body of the release's ``CHANGELOG.md`` section; empty
        when nothing was written since the last release (or since the release was prepared
        before), and then no file is made or changed.
    """
    number = Version.parse_release(version)
    # What merged after the last candidate ships first in the release itself.
    notes = read(NOTES, stamps(number)).unreleased
    if not notes:
        return ""
    ordered = sorted(notes, key=lambda note: (note.since is None, note.since))
    path = NOTES / f"{version}.toml"
    earlier = release_notes.parse(path.read_text(encoding="utf-8")).notes if path.exists() else ()
    file = Notes(number, date.fromisoformat(released), (*earlier, *ordered))
    path.write_text(release_notes.dump(file), encoding="utf-8")
    for fragment in WAITING.glob("*.toml"):
        fragment.unlink()
    return release_notes.changelog(ordered)


def waiting(commit: str) -> list[str]:
    """Return the unreleased note files in the tree of ``commit``.

    A release's commit has none: its pull request gathered them. One that has some took a
    change in while the pull request was open; the release is prepared again before its tag.
    """
    folder = WAITING.as_posix()
    names = git("ls-tree", "-r", "--name-only", commit, "--", folder)
    return [name for name in names.splitlines() if name.endswith(".toml")]


def notes_of(version: Version) -> tuple[Note, ...]:
    """Return the notes of a release, or of a release candidate, also one that is being built.

    A candidate without a tag is the one being built from ``HEAD``: what merged after the last
    tag is its own. A candidate that has its tag gets only what git files under it.
    """
    found: dict[str, Stamp] = {}
    if version.is_candidate:
        tagged = git("tag", "--list", f"v{version}").strip()
        found = stamps(None if tagged else version)
    return read(NOTES, found).of(version)


def _check(args: argparse.Namespace) -> None:
    read(NOTES, {})
    title, description = args.title, ""
    if args.pull:
        pull = json.loads(Path(args.pull).read_text(encoding="utf-8"))
        if not isinstance(pull, dict):
            raise NoteError(f"{args.pull} is not a pull request as the API gives it")
        title = title or str(pull.get("title") or "")
        description = str(pull.get("body") or "")
    if not args.base or not needs_note(title):
        return
    if changed_notes(args.base) or waived(description):
        return
    raise NoteError(
        f"`{title}` changes what an installation does and has no release note: add a "
        f"file to {WAITING}/ (see {NOTES}/README.md), or write `Release note: none "
        "(reason)` in the description (ADR 0144)"
    )


def _coming(raw: str) -> Version | None:
    """Return the version typed on the command line; nothing typed is no version."""
    version = Version.parse(raw) if raw else None
    if raw and (version is None or raw.startswith("v")):
        raise NoteError(f"{raw} is not a version, X.Y.Z or X.Y.Z-rc.N")
    return version


def _stamps(args: argparse.Namespace) -> None:
    found = {name: stamp.plain() for name, stamp in sorted(stamps(_coming(args.next)).items())}
    Path(args.out).write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    sys.stdout.write(f"{len(found)} unreleased files stamped in {args.out}\n")


def _announce(args: argparse.Namespace) -> None:
    version = _coming(args.version)
    if version is not None:
        sys.stdout.write(release_notes.announcement(notes_of(version)))


def main(argv: Sequence[str] | None = None) -> int:
    """Run one subcommand; print the reason and return 1 when a file or a rule is wrong."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="every file reads; a change has its note")
    check.add_argument("--base", default="", help="the commit the pull request starts from")
    check.add_argument("--title", default="", help="the pull request's title")
    check.add_argument("--pull", default="", help="the pull request as JSON: title and body")
    stamp = commands.add_parser("stamps", help="which candidate first carried each file")
    stamp.add_argument("--out", default=str(NOTES / STAMPS))
    stamp.add_argument("--next", default="", help="the candidate being built, X.Y.Z-rc.N")
    announce = commands.add_parser("announce", help="the notes of a version for GitHub")
    announce.add_argument("--version", required=True)
    args = parser.parse_args(argv)
    try:
        {"check": _check, "stamps": _stamps, "announce": _announce}[args.command](args)
    except NoteError as error:
        sys.stderr.write(f"::error::{error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
