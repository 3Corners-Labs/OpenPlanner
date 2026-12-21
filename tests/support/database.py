"""Migrated SQLite databases for integration tests and for the tests of the migrations.

Migrating from scratch costs more with every migration, and most integration tests want a
fresh database at head. The first call per test process migrates a template once; every call
copies it, after a WAL checkpoint, so each test still gets its own file. The admin site wants
the demo data as well: ``seeded_database`` seeds a second template once the same way (ADR 0058
point 6), so a test no longer seeds a database of its own.

A test of a migration wants an empty database at the revision before it. ``start_at`` gives it
a copy of a template at that revision; each template starts from the nearest older one, so a
test process walks the chain about once instead of once per test.
"""

import asyncio
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.adapters.db.engine import create_engine
from app.adapters.db.seed import seed_demo

ROOT = Path(__file__).resolve().parents[2]

MIGRATIONS = ROOT / "migrations"
HEAD = "head"
SQLITE_URL = "sqlite+aiosqlite:///"

_templates: dict[str, Path] = {}
_seeded: Path | None = None


def _older_template(revision: str) -> Path | None:
    """Return the newest template older than ``revision``, or ``None`` when there is none.

    Revisions are four digits, so they compare as text and ``head`` comes after them all.
    """
    assert revision == HEAD or re.fullmatch(r"\d{4}", revision), "four digits or head"
    older = [made for made in _templates if made < revision]
    return _templates[max(older)] if older else None


def _migrated_template(revision: str = HEAD) -> Path:
    """Return a database file at ``revision``, migrated once per test process."""
    if revision not in _templates:
        path = Path(tempfile.mkdtemp(prefix="openplanner-template-")) / "template.db"
        older = _older_template(revision)
        if older is not None:
            shutil.copyfile(older, path)
        with pytest.MonkeyPatch.context() as scoped:
            scoped.setenv("DATABASE_URL", f"{SQLITE_URL}{path}")
            scoped.setenv("ENVIRONMENT", "test")
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(MIGRATIONS))
            command.upgrade(config, revision)
        _checkpoint(path)
        _templates[revision] = path
    return _templates[revision]


def remove_templates() -> None:
    """Delete the templates of this test process; the next database makes them again."""
    global _seeded
    for template in [*_templates.values(), *([_seeded] if _seeded else [])]:
        shutil.rmtree(template.parent, ignore_errors=True)
    _templates.clear()
    _seeded = None


def start_at(config: Config, revision: str) -> None:
    """Create the empty database of a migration test at ``revision``, from a template.

    Only for the state a test starts from. The step a test is about is ``command.upgrade`` or
    ``command.downgrade`` on that database, so it always runs for real.

    Args:
        config: The Alembic configuration of the test; it migrates the database this creates.
        revision: Four digits, or ``head``.
    """
    url = os.environ["DATABASE_URL"]
    path = Path(url.removeprefix(SQLITE_URL))
    assert config.get_main_option("script_location") == str(MIGRATIONS), "not this repository's"
    assert not path.exists(), "the database exists already; migrate it with command.upgrade"
    shutil.copyfile(_migrated_template(revision), path)


def _checkpoint(path: Path) -> None:
    """Fold the write-ahead log of ``path`` into the file, so copying the file copies it all."""
    with closing(sqlite3.connect(path)) as database:
        database.execute("PRAGMA wal_checkpoint(TRUNCATE)")


async def _seed(path: Path) -> None:
    """Seed the demo data into the database file ``path``."""
    engine = create_engine(f"{SQLITE_URL}{path}")
    try:
        await seed_demo(engine)
    finally:
        await engine.dispose()


def _seeded_template() -> Path:
    """Return a database file at head with the demo data, seeded once per test process."""
    global _seeded
    if _seeded is None:
        path = Path(tempfile.mkdtemp(prefix="openplanner-seeded-")) / "template.db"
        shutil.copyfile(_migrated_template(), path)
        asyncio.run(_seed(path))
        _checkpoint(path)
        _seeded = path
    return _seeded


def _copy_of(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> str:
    """Copy ``template`` to ``tmp_path / name``, point the environment at it, return its URL."""
    target = tmp_path / f"{name}.db"
    shutil.copyfile(template, target)
    url = f"{SQLITE_URL}{target}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ENVIRONMENT", "test")
    return url


def migrated_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "test") -> str:
    """Create a SQLite file at head in ``tmp_path`` and return its URL."""
    return _copy_of(_migrated_template(), tmp_path, monkeypatch, name)


def seeded_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "test") -> str:
    """Create a SQLite file at head with the demo data in ``tmp_path`` and return its URL.

    Call it from a sync fixture: the first call migrates and seeds the template, which needs an
    event loop of its own.
    """
    return _copy_of(_seeded_template(), tmp_path, monkeypatch, name)
