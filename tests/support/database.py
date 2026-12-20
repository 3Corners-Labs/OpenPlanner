"""Migrated SQLite databases for integration tests.

Migrating from scratch costs more with every migration, and most integration tests want a
fresh database at head. The first call per test process migrates a template once; every call
copies it, after a WAL checkpoint, so each test still gets its own file. The admin site wants
the demo data as well: ``seeded_database`` seeds a second template once the same way (ADR 0058
point 6), so a test no longer seeds a database of its own.
"""

import asyncio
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

_template: Path | None = None
_seeded: Path | None = None


def _migrated_template(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a database file at head, migrated once per test process."""
    global _template
    if _template is None:
        path = Path(tempfile.mkdtemp(prefix="openplanner-template-")) / "template.db"
        with monkeypatch.context() as scoped:
            scoped.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
            scoped.setenv("ENVIRONMENT", "test")
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "migrations"))
            command.upgrade(config, "head")
        _checkpoint(path)
        _template = path
    return _template


def _checkpoint(path: Path) -> None:
    """Fold the write-ahead log of ``path`` into the file, so copying the file copies it all."""
    with closing(sqlite3.connect(path)) as database:
        database.execute("PRAGMA wal_checkpoint(TRUNCATE)")


async def _seed(path: Path) -> None:
    """Seed the demo data into the database file ``path``."""
    engine = create_engine(f"sqlite+aiosqlite:///{path}")
    try:
        await seed_demo(engine)
    finally:
        await engine.dispose()


def _seeded_template(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a database file at head with the demo data, seeded once per test process."""
    global _seeded
    if _seeded is None:
        path = Path(tempfile.mkdtemp(prefix="openplanner-seeded-")) / "template.db"
        shutil.copyfile(_migrated_template(monkeypatch), path)
        asyncio.run(_seed(path))
        _checkpoint(path)
        _seeded = path
    return _seeded


def _copy_of(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> str:
    """Copy ``template`` to ``tmp_path / name``, point the environment at it, return its URL."""
    target = tmp_path / f"{name}.db"
    shutil.copyfile(template, target)
    url = f"sqlite+aiosqlite:///{target}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ENVIRONMENT", "test")
    return url


def migrated_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "test") -> str:
    """Create a SQLite file at head in ``tmp_path`` and return its URL."""
    return _copy_of(_migrated_template(monkeypatch), tmp_path, monkeypatch, name)


def seeded_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "test") -> str:
    """Create a SQLite file at head with the demo data in ``tmp_path`` and return its URL.

    Call it from a sync fixture: the first call migrates and seeds the template, which needs an
    event loop of its own.
    """
    return _copy_of(_seeded_template(monkeypatch), tmp_path, monkeypatch, name)
