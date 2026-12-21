"""Migration 0125 (ADR 0036 point 4): the table of write-transaction counts per hour.

Expand only: upgrading adds one empty table and touches nothing else; downgrading drops it.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.config import Config

from tests.support.database import start_at


def _tables(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as database:
        return {
            row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def test_upgrading_adds_one_empty_table_and_downgrading_removes_it(
    alembic_config: Config, tmp_path: Path
) -> None:
    start_at(alembic_config, "0124")
    path = tmp_path / "migrate.db"
    before = _tables(path)

    command.upgrade(alembic_config, "0125")

    assert _tables(path) - before == {"db_load_hour"}
    with closing(sqlite3.connect(path)) as database:
        columns = [row[1] for row in database.execute("PRAGMA table_info(db_load_hour)")]
        assert columns == [
            "hour", "service", "writes", "busy", "wait_ms_total", "wait_ms_max", "buckets",
        ]  # fmt: skip
        assert database.execute("SELECT count(*) FROM db_load_hour").fetchone() == (0,)
    command.downgrade(alembic_config, "0124")
    assert _tables(path) == before
