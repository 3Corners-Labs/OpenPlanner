"""Every live region carries the shared controls of ADR 0118 point 4."""

import re
from pathlib import Path

import pytest

APP = Path("app")
REGION = re.compile(r"\bdata-live(?=[\s>])")
"""An element marked ``data-live``: the region, not ``data-live-fragment`` or ``-status``."""
OWN_CONTROLS = {Path("app/admin/templates/admin/_wallboard_region.html")}
"""The wallboard says "as of" a time in its own banners (ADR 0117 point 20)."""
TEMPLATES = sorted(
    path
    for path in APP.rglob("*.html")
    if REGION.search(path.read_text()) and path not in OWN_CONTROLS
)


def test_the_regions_are_found() -> None:
    names = {path.name for path in TEMPLATES}
    assert {"wait.html", "group_queue.html", "_frame.html"} <= names


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_a_region_has_the_pause_and_old_data_controls(path: Path) -> None:
    text = path.read_text()
    assert "live_controls()" in text, (
        f"{path} marks a live region without live_controls() (_live.html)"
    )
