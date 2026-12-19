"""The open-source components the running application is made of, read from what is installed.

The portal lists them for transparency (*Handleiding* → *Open-sourcecomponenten*). Nothing is kept
in a list by hand: the Python packages are the distributions installed next to the application (in
the image exactly the locked runtime set, ``uv sync --no-dev``; in a development checkout the
development tools as well), each with the version, licence and project address its own package
metadata states. A vendored front-end file (ADR 0118, 0123) is listed only while it ships: placed
and matching the checksum of its manifest (``app.adapters.vendored_files``).

The licence is what the package declares, not a legal review: the review of every dependency is in
``docs/dependencies.md`` and CI checks the licences against the allowed list. A project address is
offered only as an ``https://`` URL, so package metadata can never put another kind of link in the
page.
"""

import re
from dataclasses import dataclass
from functools import cache
from importlib.metadata import distributions
from pathlib import Path
from typing import Protocol

import structlog

from app.adapters.vendored_files import STATIC_VENDOR, ManifestError, file_matches, manifests

log = structlog.get_logger()

PROJECT = "openplanner"
"""The application's own distribution in a development checkout; it is not a component."""

LICENCE_TEXT_CHARS = 64
"""A ``License`` field longer than this, or over several lines, is the licence's full text."""

_LICENCE_GROUPS = frozenset({"OSI Approved", "DFSG approved"})
"""Classifier parts that name a group of licences, not a licence; never shown alone."""

_HOMEPAGE_LABELS = ("homepage", "source", "source code", "repository", "github")
"""``Project-URL`` labels that name the project's home, in order of preference."""

_HTTPS = re.compile(r"https://[^\s<>\"']+")
_NAME = re.compile(r"[-_.]+")


@dataclass(frozen=True)
class Component:
    """One open-source component in the running application.

    Attributes:
        name: The package's name as it publishes itself.
        version: The installed version.
        licence: The licence the package declares (an SPDX expression where it gives one);
            ``None`` when it declares none.
        homepage: The project's ``https://`` address; ``None`` when it gives none.
    """

    name: str
    version: str
    licence: str | None
    homepage: str | None


@dataclass(frozen=True)
class InstalledSoftware:
    """The components of the running application, by where they come from.

    Attributes:
        python: The installed Python distributions, by name.
        frontend: The vendored front-end files that ship.
    """

    python: tuple[Component, ...]
    frontend: tuple[Component, ...]


class Metadata(Protocol):
    """The part of a distribution's core metadata read here (``importlib.metadata``)."""

    def get(self, name: str) -> str | None:
        """Return the first value of field ``name``."""

    def get_all(self, name: str) -> list[str] | None:
        """Return every value of field ``name``."""


def licence_of(metadata: Metadata) -> str | None:
    """Return the licence a package declares.

    ``License-Expression`` (an SPDX expression, core metadata 2.4) first; else a short
    ``License`` field; else the licence classifiers, by their last part.
    """
    expression = (metadata.get("License-Expression") or "").strip()
    if expression:
        return expression
    text = (metadata.get("License") or "").strip()
    if text and "\n" not in text and len(text) <= LICENCE_TEXT_CHARS and text.upper() != "UNKNOWN":
        return text
    classifiers = [
        name
        for c in metadata.get_all("Classifier") or []
        if c.startswith("License ::")
        and (name := c.rsplit("::", 1)[-1].strip()) not in _LICENCE_GROUPS
    ]
    return ", ".join(classifiers) or None


def homepage_of(metadata: Metadata) -> str | None:
    """Return the project's ``https://`` address from ``Project-URL`` or ``Home-page``."""
    urls: dict[str, list[str]] = {}
    for entry in metadata.get_all("Project-URL") or []:
        label, _, url = entry.partition(",")
        urls.setdefault(label.strip().lower(), []).append(url.strip())
    candidates = [url for label in _HOMEPAGE_LABELS for url in urls.get(label, [])]
    candidates.append((metadata.get("Home-page") or "").strip())
    return next((url for url in candidates if _HTTPS.fullmatch(url)), None)


def _key(name: str) -> str:
    """Return a distribution name normalised as PEP 503 does (``Jinja2`` → ``jinja2``)."""
    return _NAME.sub("-", name).lower()


def python_components(installed: list[Metadata]) -> list[Component]:
    """Return one component per installed distribution, by name, without the application.

    The first distribution of a name wins, as it does on import; one without a name or a
    version is skipped.
    """
    found: dict[str, Component] = {}
    for metadata in installed:
        name = (metadata.get("Name") or "").strip()
        version = (metadata.get("Version") or "").strip()
        if not name or not version or _key(name) == PROJECT or _key(name) in found:
            continue
        found[_key(name)] = Component(name, version, licence_of(metadata), homepage_of(metadata))
    return sorted(found.values(), key=lambda c: _key(c.name))


def frontend_components(vendor: Path) -> list[Component]:
    """Return the vendored front-end files under ``vendor`` that ship.

    A manifest that does not load is a bug in the repository, which ``tests/web/test_vendor.py``
    catches; here it is logged and the list stays empty, so the page still shows the rest.
    """
    try:
        found = manifests(vendor)
    except ManifestError as error:
        log.warning("components.vendor_manifest_unreadable", error=type(error).__name__)
        return []
    return [Component(m.name, m.version, None, None) for m in found if file_matches(m)]


@cache
def installed_components() -> InstalledSoftware:
    """Return the components of the running application; they do not change while it runs."""
    metadata: list[Metadata] = [d.metadata for d in distributions()]
    return InstalledSoftware(
        tuple(python_components(metadata)), tuple(frontend_components(STATIC_VENDOR))
    )
