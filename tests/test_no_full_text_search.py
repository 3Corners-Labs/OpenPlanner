"""The application uses no full-text search of SQLite (ADR 0157 point 3).

Two vulnerabilities in FTS5 wait for a fix because nothing here reaches that code. A table or a
query that does ends that reason, so it fails here first.
"""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FULL_TEXT = re.compile(r"\bfts[345]\w*|\bcreate\s+virtual\s+table\b", re.IGNORECASE)


def uses(text: str) -> bool:
    """Return whether ``text`` names SQLite's full-text search or makes a virtual table."""
    return FULL_TEXT.search(text) is not None


def test_no_code_or_migration_uses_full_text_search() -> None:
    files = [*(REPO / "app").rglob("*.py"), *(REPO / "migrations").rglob("*.py")]
    assert files
    found = [str(f.relative_to(REPO)) for f in files if uses(f.read_text(encoding="utf-8"))]
    assert found == [], "ADR 0157 point 3 lets two FTS5 vulnerabilities wait only while unused"


@pytest.mark.parametrize(
    "text",
    ["CREATE VIRTUAL TABLE notes USING fts5(body)", "create  virtual table x", "USING FTS4(a)"],
)
def test_the_check_finds_full_text_search(text: str) -> None:
    assert uses(text)
