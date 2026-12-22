"""Migration 0134: the calendar event's origin and revision on a booking.

An expand step (ADR 0116): two columns on ``bookings``, no row rewritten. A booking stored before
it reads as its own origin at revision 0, so it keeps the event it was sent; a row the previous
image inserts afterwards does too. Downgrading drops both columns and keeps every booking.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from tests.support.database import start_at

SLOT = (
    'INSERT INTO slots (id, group_id, start, "end", capacity_snapshot)'
    " VALUES (1, 1, '2026-01-05 08:00:00', '2026-01-05 08:30:00', 2)"
)
BOOKING = (
    "INSERT INTO bookings (id, slot_id, group_id, status, locale, management_token_hash,"
    " management_token_salt, public_ref, created_at, consents)"
    " VALUES ({id}, 1, 1, 'confirmed', 'nl', 'h{id}', 's', 'ref-{id}', '2026-01-01 08:00:00', '')"
)


@pytest.fixture
def old_database(alembic_config: Config, tmp_path: Path) -> Path:
    """Return a database at 0133 holding one booking, as stored by the previous image."""
    start_at(alembic_config, "0133")
    path = tmp_path / "migrate.db"
    with closing(sqlite3.connect(path)) as database:
        database.execute("INSERT INTO organisations (id, name, slug) VALUES (1, 'Acme', 'acme')")
        database.execute(
            "INSERT INTO groups (id, organisation_id, name, slug, timezone, slot_minutes,"
            " min_notice_minutes, horizon_days, phone_mode, idp_key)"
            " VALUES (1, 1, 'Balie', 'balie', 'Europe/Amsterdam', 30, 60, 60, 'optional', 'g1')"
        )
        database.execute(SLOT)
        database.execute(BOOKING.format(id=1))
        database.commit()
    return path


def _rows(path: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(path)) as database:
        return database.execute(
            "SELECT id, calendar_origin_id, calendar_sequence FROM bookings ORDER BY id"
        ).fetchall()


def _columns(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as database:
        return [row[1] for row in database.execute("PRAGMA table_info(bookings)")]


def test_a_stored_booking_is_its_own_origin_at_revision_zero(
    alembic_config: Config, old_database: Path
) -> None:
    command.upgrade(alembic_config, "0134")

    assert _rows(old_database) == [(1, None, 0)]


def test_a_row_the_previous_image_inserts_after_the_upgrade_reads_the_same(
    alembic_config: Config, old_database: Path
) -> None:
    command.upgrade(alembic_config, "0134")
    with closing(sqlite3.connect(old_database)) as database:
        database.execute(BOOKING.format(id=2))  # without the new columns
        database.commit()

    assert _rows(old_database) == [(1, None, 0), (2, None, 0)]


def test_the_downgrade_drops_both_columns_and_keeps_the_bookings(
    alembic_config: Config, old_database: Path
) -> None:
    command.upgrade(alembic_config, "0134")
    with closing(sqlite3.connect(old_database)) as database:
        database.execute(BOOKING.format(id=2))
        database.execute(
            "UPDATE bookings SET calendar_origin_id = 1, calendar_sequence = 1 WHERE id = 2"
        )
        database.commit()

    command.downgrade(alembic_config, "0133")

    columns = _columns(old_database)
    assert "calendar_origin_id" not in columns
    assert "calendar_sequence" not in columns
    with closing(sqlite3.connect(old_database)) as database:
        assert database.execute("SELECT id, public_ref FROM bookings ORDER BY id").fetchall() == [
            (1, "ref-1"),
            (2, "ref-2"),
        ]
    command.upgrade(alembic_config, "0134")  # and up again
    assert _rows(old_database) == [(1, None, 0), (2, None, 0)]
