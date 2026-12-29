"""Migration 0137 (ADR 0164): a booking remembers the account that holds its trial call."""

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.config import Config

from tests.support.database import start_at


def _columns(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        return {row[1] for row in connection.execute("PRAGMA table_info(bookings)")}


def test_the_column_comes_and_goes(alembic_config: Config, tmp_path: Path) -> None:
    start_at(alembic_config, "0136")
    path = tmp_path / "migrate.db"
    before = _columns(path)

    command.upgrade(alembic_config, "0137")
    assert _columns(path) - before == {"trial_host_email"}

    command.downgrade(alembic_config, "0136")
    assert _columns(path) == before
