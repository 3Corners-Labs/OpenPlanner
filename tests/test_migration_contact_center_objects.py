"""Migration 0124 (ADR 0132 step 2): the prefix and the record of provisioning, expand only.

Two new tables, nothing existing touched; the downgrade drops them and nothing else.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.adapters.db.models import ContactCenterObjectRow, ContactCenterProvisioningRow
from tests.support.database import start_at

TABLES = {"contact_center_provisioning", "contact_center_objects"}


@pytest.fixture
def before(alembic_config: Config, tmp_path: Path) -> Path:
    start_at(alembic_config, "0123")
    return tmp_path / "migrate.db"


def _tables(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as database:
        return {
            name
            for (name,) in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


def test_upgrade_adds_only_the_two_tables_and_downgrade_removes_only_them(
    alembic_config: Config, before: Path
) -> None:
    old = _tables(before)

    command.upgrade(alembic_config, "0124")
    up = _tables(before)
    command.downgrade(alembic_config, "0123")

    assert up - old == TABLES
    assert old - up == set()
    assert _tables(before) == old


def test_the_tables_have_the_models_columns_and_a_unique_prefix(
    alembic_config: Config, before: Path
) -> None:
    command.upgrade(alembic_config, "0124")
    engine = create_engine(f"sqlite:///{before}")
    found = inspect(engine)
    prefix = {c["name"] for c in found.get_columns("contact_center_provisioning")}
    objects = {c["name"] for c in found.get_columns("contact_center_objects")}
    unique = {
        table: {tuple(u["column_names"]) for u in found.get_unique_constraints(table)}
        for table in TABLES
    }
    engine.dispose()

    assert prefix == {c.name for c in ContactCenterProvisioningRow.__table__.columns}
    assert objects == {c.name for c in ContactCenterObjectRow.__table__.columns}
    assert unique["contact_center_provisioning"] == {("prefix",)}
    assert unique["contact_center_objects"] == {("organisation_id", "kind", "platform_id")}
