"""The release notes files on disk: ``docs/release-notes`` of a checkout or an image (ADR 0142).

The folder holds one file per release (``X.Y.Z.toml``), the files of what is not released yet
(``unreleased/*.toml``) and, in a built image, ``stamps.json``: per unreleased file the release
candidate that first carried it, which the build read from git (``scripts/release_notes.py``).
Their shape is ``app.domain.release_notes``; this module only reads the files. The Dockerfile
ships the folder next to the manual, so the portal shows the notes without asking anyone.
"""

import json
from functools import cache
from pathlib import Path

from app.domain.release_notes import Library, NoteError, Stamp, library

ROOT = Path(__file__).resolve().parents[2] / "docs" / "release-notes"
"""The folder in the repository; the image ships it at the same place (Dockerfile)."""

UNRELEASED = "unreleased"
"""The sub-folder of the notes written with a change that is not released yet."""

STAMPS = "stamps.json"
"""The build's file: unreleased file name to where its notes first shipped."""


def _texts(folder: Path) -> dict[str, str]:
    """Return the TOML files of ``folder`` as name and text; empty without the folder."""
    if not folder.is_dir():
        return {}
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.toml"))}


def _stamps(path: Path) -> dict[str, Stamp]:
    """Return the stamps the build wrote; none when the file is missing or not readable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    found = {name: Stamp.read(raw) for name, raw in data.items()}
    return {name: stamp for name, stamp in found.items() if stamp is not None}


def read(root: Path = ROOT, stamps: dict[str, Stamp] | None = None) -> Library:
    """Return the release notes under ``root``.

    Args:
        root: The folder to read.
        stamps: Where each unreleased file first shipped; ``None`` reads ``stamps.json``.

    Raises:
        NoteError: A file does not have the shape of ``app.domain.release_notes``.
    """
    found = _stamps(root / STAMPS) if stamps is None else stamps
    return library(_texts(root), _texts(root / UNRELEASED), found)


@cache
def shipped() -> Library:
    """Return the release notes that ship with the application.

    CI checks every file before it merges; an image that carries a broken one anyway shows
    no notes rather than failing the page.
    """
    try:
        return read(ROOT)
    except NoteError:
        return Library()
