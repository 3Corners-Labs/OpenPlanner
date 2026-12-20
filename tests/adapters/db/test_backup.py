"""SQLite backups for the host updater (ADR 0029): consistent copy, private, pruned, restorable."""

import gzip
import os
import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.adapters.db import backup as backup_module
from app.adapters.db.backup import (
    BACKUP_LIFETIME,
    DatabaseBackup,
    SqliteBackup,
    backup_database,
    backup_directory,
    backup_provider_dump,
    database_backup,
    database_path,
    oldest_backup,
    prune_backups,
    read_provider_dump,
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


DUMP = (
    b"-- PostgreSQL database dump\n"
    b"DROP TABLE IF EXISTS user_entity;\n"
    b"-- PostgreSQL database dump complete\n"
)


def test_a_provider_dump_is_a_private_compressed_copy(tmp_path: Path) -> None:
    target = backup_provider_dump(tmp_path / "backups", "request-7", DUMP)

    assert target == tmp_path / "backups" / "request-7.sql.gz"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
    assert gzip.decompress(target.read_bytes()) == DUMP
    assert read_provider_dump(tmp_path / "backups", "request-7") == DUMP


@pytest.mark.parametrize("dump", [b"", b"-- PostgreSQL database dump\nDROP TABLE x;\n"])
def test_a_dump_that_did_not_finish_is_refused(tmp_path: Path, dump: bytes) -> None:
    with pytest.raises(ValueError, match="complete"):
        backup_provider_dump(tmp_path / "backups", "request-7", dump)

    assert not (tmp_path / "backups" / "request-7.sql.gz").exists()


def test_the_completion_line_must_end_the_dump_not_open_it(tmp_path: Path) -> None:
    dump = b"-- PostgreSQL database dump complete\n" + b"INSERT INTO x VALUES (1);\n" * 200

    with pytest.raises(ValueError, match="complete"):
        backup_provider_dump(tmp_path / "backups", "request-7", dump)


def test_a_closing_meta_command_after_the_completion_line_is_fine(tmp_path: Path) -> None:
    # Newer pg_dump versions end with a \\unrestrict line.
    dump = DUMP + b"\n\\unrestrict " + b"k" * 64 + b"\n"

    backup_provider_dump(tmp_path / "backups", "request-7", dump)

    assert read_provider_dump(tmp_path / "backups", "request-7") == dump


def test_a_damaged_provider_dump_is_a_refusal_and_a_replaced_one_leaves_no_part_file(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "backups"
    path = backup_provider_dump(directory, "request-7", DUMP)
    path.write_bytes(path.read_bytes()[:20])

    with pytest.raises(ValueError, match="damaged"):
        read_provider_dump(directory, "request-7")

    backup_provider_dump(directory, "request-7", DUMP)
    assert read_provider_dump(directory, "request-7") == DUMP
    assert [p.name for p in directory.iterdir()] == ["request-7.sql.gz"]


@pytest.mark.parametrize("name", ["../escape", "a/b", "", "x" * 65])
def test_a_provider_dump_name_is_a_plain_word(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="name"):
        backup_provider_dump(tmp_path / "backups", name, DUMP)
    with pytest.raises(ValueError, match="name"):
        read_provider_dump(tmp_path / "backups", name)


def test_reading_a_missing_provider_dump_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_provider_dump(tmp_path / "backups", "request-8")


def test_prune_deletes_old_provider_dumps_too(database: Path, tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    old_db = backup_database(database, directory, "old")
    old_dump = backup_provider_dump(directory, "old", DUMP)
    new_dump = backup_provider_dump(directory, "new", DUMP)
    stale = (NOW - BACKUP_LIFETIME - timedelta(minutes=1)).timestamp()
    for path in (old_db, old_dump):
        os.utime(path, (stale, stale))
    os.utime(new_dump, (NOW.timestamp(), NOW.timestamp()))

    assert prune_backups(directory, NOW) == 2
    assert not old_db.exists()
    assert not old_dump.exists()
    assert new_dump.exists()


def test_prune_deletes_a_half_written_dump_a_killed_process_left(tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    directory.mkdir()
    leftover = directory / "request-9.sql.gz.part"
    leftover.write_bytes(b"cut off")
    stale = (NOW - BACKUP_LIFETIME - timedelta(minutes=1)).timestamp()
    os.utime(leftover, (stale, stale))

    assert prune_backups(directory, NOW) == 1
    assert not leftover.exists()
    assert oldest_backup(directory) is None


def test_deflate_corruption_in_a_provider_dump_is_a_refusal_not_a_crash(tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    path = backup_provider_dump(directory, "request-8", b"INSERT 1;\n" * 600 + DUMP)
    raw = bytearray(path.read_bytes())
    for i in range(20, 60):  # inside the deflate stream, the header stays valid
        raw[i] ^= 0xFF
    path.write_bytes(bytes(raw))

    with pytest.raises(ValueError, match="damaged"):
        read_provider_dump(directory, "request-8")


def test_a_backup_expires_with_its_newest_file_and_goes_together(
    database: Path, tmp_path: Path
) -> None:
    directory = tmp_path / "backups"
    db_copy = backup_database(database, directory, "request-7")
    dump = backup_provider_dump(directory, "request-7", DUMP)
    stale = (NOW - BACKUP_LIFETIME - timedelta(minutes=1)).timestamp()
    os.utime(db_copy, (stale, stale))  # the dump, written seconds later, is still fresh
    os.utime(dump, (NOW.timestamp(), NOW.timestamp()))

    assert prune_backups(directory, NOW) == 0
    assert db_copy.exists()
    assert dump.exists()


def test_prune_goes_on_when_another_process_removed_a_file_meanwhile(
    database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "backups"
    old = backup_database(database, directory, "old")
    stale = (NOW - BACKUP_LIFETIME - timedelta(minutes=1)).timestamp()
    os.utime(old, (stale, stale))
    gone = directory / "gone.db"  # listed, then deleted by the other pruner
    monkeypatch.setattr(backup_module, "_files", lambda _directory: [gone, old])

    assert prune_backups(directory, NOW) == 1
    assert not old.exists()


def test_an_unreadable_provider_dump_is_not_called_damaged(tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    path = backup_provider_dump(directory, "request-8", DUMP)
    path.chmod(0)
    try:
        with pytest.raises(PermissionError):
            read_provider_dump(directory, "request-8")
    finally:
        path.chmod(0o600)


def test_the_status_survives_a_file_pruned_between_listing_and_reading(
    database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "backups"
    kept = backup_database(database, directory, "kept")
    gone = directory / "gone.db"
    monkeypatch.setattr(backup_module, "_files", lambda _directory: [gone, kept])

    found = oldest_backup(directory)

    assert found is not None
    assert found.count == 1


def test_a_backup_rewritten_during_the_sweep_is_not_pruned(
    database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "backups"
    db_copy = backup_database(database, directory, "same")
    dump = backup_provider_dump(directory, "same", DUMP)
    real = backup_module._newest
    calls: list[int] = []

    def stale_at_first_look(files: list[Path]) -> float:
        calls.append(1)
        return 0.0 if len(calls) == 1 else real(files)  # the writer refreshed it after that

    monkeypatch.setattr(backup_module, "_newest", stale_at_first_look)

    assert prune_backups(directory, NOW) == 0
    assert db_copy.exists()
    assert dump.exists()


def test_the_age_of_a_backup_is_that_of_its_newest_file(database: Path, tmp_path: Path) -> None:
    directory = tmp_path / "backups"
    db_copy = backup_database(database, directory, "request-7")
    dump = backup_provider_dump(directory, "request-7", DUMP)
    old = (NOW - timedelta(days=40)).timestamp()
    os.utime(db_copy, (old, old))
    os.utime(dump, (NOW.timestamp(), NOW.timestamp()))

    found = oldest_backup(directory)

    assert found is not None
    assert found.oldest_since == NOW


def test_a_database_and_its_provider_dump_count_as_one_backup(
    database: Path, tmp_path: Path
) -> None:
    directory = tmp_path / "backups"
    db_copy = backup_database(database, directory, "request-7")
    dump = backup_provider_dump(directory, "request-7", DUMP)
    written = NOW - timedelta(hours=30)
    for path in (db_copy, dump):
        os.utime(path, (written.timestamp(), written.timestamp()))

    found = oldest_backup(directory)

    assert found is not None
    assert (found.count, found.oldest_since) == (1, written)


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
