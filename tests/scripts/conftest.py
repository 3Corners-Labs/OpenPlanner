"""Fixtures shared by the tests of the scripts."""

from pathlib import Path

import pytest

from scripts import release_plan
from scripts.build_site import build


@pytest.fixture(autouse=True)
def published_releases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat every release tag as published, unless a test says otherwise (no `gh`, no network)."""
    monkeypatch.setattr(release_plan, "release_published", lambda _tag: True)


@pytest.fixture(scope="session")
def site_dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The website built once from this checkout, without release data (a local build)."""
    out = tmp_path_factory.mktemp("site-dist")
    build(out, None, "0123456789abcdef")
    return out
