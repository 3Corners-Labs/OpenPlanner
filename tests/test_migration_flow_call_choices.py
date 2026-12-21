"""Migration 0131 (ADR 0123 step 12): a video flow may choose its own client, option and kind.

An expand step (ADR 0116): three nullable, checked columns on ``flow_revisions``, nothing
backfilled, so every stored revision keeps acting as its service. Downgrading drops them.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from tests.support.database import start_at

COLUMNS = ("join_client", "embedded_call_webex_option", "task_kind")


@pytest.fixture
def old_database(alembic_config: Config, tmp_path: Path) -> Path:
    """Return a database at 0129 with one service and one stored revision of its flow."""
    start_at(alembic_config, "0129")
    path = tmp_path / "migrate.db"
    with closing(sqlite3.connect(path)) as database:
        database.execute(
            "INSERT INTO organisations (id, name, slug, idp_key) VALUES (1, 'Acme', 'acme', 'acme')"
        )
        database.execute(
            "INSERT INTO groups (id, organisation_id, name, slug, timezone, slot_minutes,"
            " min_notice_minutes, horizon_days, phone_mode, dispatch_kind, idp_key)"
            " VALUES (1, 1, 'Balie', 'balie', 'Europe/Amsterdam', 30, 60, 60, 'optional',"
            " 'contact_center', 'balie')"
        )
        database.execute(
            "INSERT INTO service_flows (id, group_id, code, state, draft_revision)"
            " VALUES (1, 1, 'samen', 'draft', 1)"
        )
        database.execute(
            "INSERT INTO flow_revisions (flow_id, revision, labels, intake_modes, interaction_kind)"
            " VALUES (1, 1, '{}', 'appointment', 'video')"
        )
        database.commit()
    return path


def _columns(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as database:
        return [row[1] for row in database.execute("PRAGMA table_info(flow_revisions)")]


def test_a_stored_revision_acts_as_its_service_after_the_upgrade(
    alembic_config: Config, old_database: Path
) -> None:
    command.upgrade(alembic_config, "0131")

    assert set(COLUMNS) <= set(_columns(old_database))
    with closing(sqlite3.connect(old_database)) as database:
        assert database.execute(
            "SELECT join_client, embedded_call_webex_option, task_kind FROM flow_revisions"
        ).fetchall() == [(None, None, None)]


def test_the_checks_accept_only_the_values_of_the_service(
    alembic_config: Config, old_database: Path
) -> None:
    command.upgrade(alembic_config, "0131")

    with closing(sqlite3.connect(old_database)) as database:
        database.execute(
            "UPDATE flow_revisions SET join_client = 'embedded',"
            " embedded_call_webex_option = 'on_failure', task_kind = 'conversation'"
        )
        for column in COLUMNS:
            with pytest.raises(sqlite3.IntegrityError):
                database.execute(f"UPDATE flow_revisions SET {column} = 'popup'")  # noqa: S608


def test_the_downgrade_drops_the_columns_and_goes_up_again(
    alembic_config: Config, old_database: Path
) -> None:
    command.upgrade(alembic_config, "0131")
    with closing(sqlite3.connect(old_database)) as database:
        database.execute("UPDATE flow_revisions SET join_client = 'embedded'")
        database.commit()

    command.downgrade(alembic_config, "0129")

    assert not set(COLUMNS) & set(_columns(old_database))
    with closing(sqlite3.connect(old_database)) as database:
        assert database.execute("SELECT COUNT(*) FROM flow_revisions").fetchone() == (1,)
    command.upgrade(alembic_config, "0131")
    assert set(COLUMNS) <= set(_columns(old_database))
