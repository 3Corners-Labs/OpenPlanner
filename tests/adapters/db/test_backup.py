"""SQLite backups for the host updater (ADR 0029): consistent copy, private, pruned, restorable."""

import os
import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.adapters.db.backup import (
    BACKUP_LIFETIME,
    DatabaseBackup,
    SqliteBackup,
    backup_database,
    backup_directory,
    database_backup,
    database_path,
    oldest_backup,
    prune_backups,
    restore_database,
)

NOW = datetime(2026, 10, 26, 22, 0, tzinfo=UTC)


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "booking.db"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE t (v TEXT)")
        db.execute("INSERT INTO t VALUES ('before')")
    return path


def rows(path: Path) -> list[str]:
    with sqlite3.connect(path) as db:
        return [v for (v,) in db.execute("SELECT v FROM t")]


def test_database_path_from_the_url() -> None:
    assert database_path("sqlite+aiosqlite:///data/booking.db") == Path("data/booking.db")
    assert database_path("sqlite+aiosqlite:////srv/data/booking.db") == Path("/srv/data/booking.db")
    with pytest.raises(ValueError, match="SQLite"):
        database_path("postgresql+asyncpg://db/booking")


def test_backup_is_a_private_consistent_copy(database: Path, tmp_path: Path) -> None:
    target = backup_database(database, tmp_path / "backups", "request-7")
    assert target == tmp_path / "backups" / "request-7.db"
    assert rows(target) == ["before"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


@pytest.mark.parametrize("name", ["../escape", "a/b", "", "x" * 65, "naam met spatie"])
def test_backup_name_is_a_plain_word(database: Path, tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="name"):
        backup_database(database, tmp_path / "backups", name)


def test_restore_puts_the_backup_back(database: Path, tmp_path: Path) -> None:
    backup_database(database, tmp_path / "backups", "request-7")
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO t VALUES ('after')")
    restore_database(database, tmp_path / "backups", "request-7")
    assert rows(database) == ["before"]


def test_restore_of_a_missing_backup_fails(database: Path, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        restore_database(database, tmp_path / "backups", "request-8")


def test_prune_deletes_backups_older_than_a_day(database: Path, tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    old = backup_database(database, directory, "old")
    new = backup_database(database, directory, "new")
    stale = (NOW - BACKUP_LIFETIME - timedelta(minutes=1)).timestamp()
    os.utime(old, (stale, stale))
    os.utime(new, (NOW.timestamp(), NOW.timestamp()))
    assert prune_backups(directory, NOW) == 1
    assert not old.exists()
    assert new.exists()
    assert prune_backups(tmp_path / "none", NOW) == 0


def test_the_oldest_backup_is_reported_with_the_count(database: Path, tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    assert oldest_backup(directory) is None
    directory.mkdir()
    assert oldest_backup(directory) is None
    old = backup_database(database, directory, "old")
    backup_database(database, directory, "new")
    written = NOW - timedelta(hours=30)
    os.utime(old, (written.timestamp(), written.timestamp()))

    found = oldest_backup(directory)

    assert found is not None
    assert (found.count, found.oldest_since) == (2, written)


def test_the_backup_directory_is_next_to_the_database() -> None:
    assert backup_directory("sqlite+aiosqlite:////srv/data/booking.db") == Path("/srv/data/backups")
    with pytest.raises(ValueError, match="SQLite"):
        backup_directory("postgresql+asyncpg://db/booking")


# --- one interface for every database (ADR 0036 point 3) ---------------------------------------


def test_the_sqlite_backup_is_a_database_backup(database: Path, tmp_path: Path) -> None:
    backup: DatabaseBackup = SqliteBackup(database, tmp_path / "backups")

    backup.backup("request-9")
    with sqlite3.connect(database) as db:
        db.execute("UPDATE t SET v = 'after'")
    backup.restore("request-9")

    assert rows(database) == ["before"]


def test_the_interface_prunes_and_reports_the_oldest(database: Path, tmp_path: Path) -> None:
    backup = SqliteBackup(database, tmp_path / "backups")
    backup.backup("request-1")
    assert backup.oldest() is not None
    assert backup.oldest().count == 1  # type: ignore[union-attr]
    assert backup.prune(datetime.now(UTC) + BACKUP_LIFETIME + timedelta(days=1)) == 1
    assert backup.oldest() is None


def test_the_factory_picks_the_backup_of_the_database_in_the_url(tmp_path: Path) -> None:
    backup = database_backup(f"sqlite+aiosqlite:///{tmp_path}/data/booking.db")

    assert isinstance(backup, SqliteBackup)
    assert backup.directory == tmp_path / "data" / "backups"


def test_another_database_has_no_backup_yet_and_says_so() -> None:
    with pytest.raises(ValueError, match="no backup"):
        database_backup("postgresql+asyncpg://db/booking")


def test_only_a_postgresql_database_is_said_to_have_its_own_backup() -> None:
    with pytest.raises(ValueError, match="database service"):
        database_backup("postgresql+asyncpg://db/booking")
    with pytest.raises(ValueError, match="no backup") as other:
        database_backup("mysql+aiomysql://db/booking")

    assert "PostgreSQL" not in str(other.value)


def test_an_in_memory_database_has_no_backup() -> None:
    with pytest.raises(ValueError, match="in-memory"):
        database_backup("sqlite+aiosqlite:///:memory:")


def test_a_bare_sqlite_url_is_an_in_memory_database_too() -> None:
    with pytest.raises(ValueError, match="in-memory"):
        database_backup("sqlite://")
