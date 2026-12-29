"""The data that the browser checks of every page read (``e2e/layout.mjs``, ADR 0161)."""

import json
from pathlib import Path

from app.i18n import CATALOGUE_DIR, DEFAULT_LOCALE, load_catalogues

LISTED = Path(__file__).resolve().parents[2] / "e2e" / "text-keys.json"


def test_the_page_check_knows_every_kind_of_key() -> None:
    """The browser check finds a key on a page by its first part."""
    keys = load_catalogues(CATALOGUE_DIR)[DEFAULT_LOCALE]

    assert json.loads(LISTED.read_text(encoding="utf-8")) == sorted(
        {key.split(".")[0] for key in keys if "." in key}
    )
