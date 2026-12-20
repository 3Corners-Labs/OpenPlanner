"""SQLite backups for the host updater (ADR 0029).

The updater backs up the database before it changes anything, and puts the backup back when
the new version does not become healthy. Backups hold personal data: they are written with
mode 600 next to the database (``data/backups``), never leave the data volume, and are deleted
after ``BACKUP_LIFETIME`` by the updater and, as a second safety net, by the worker (ADR 0102).
Both directions use SQLite's online backup API, so a copy is
consistent even while the database is in WAL mode.

Callers reach backups through ``DatabaseBackup`` (ADR 0036 point 3): ``database_backup`` gives
the one for a ``DATABASE_URL``, so another database brings its own implementation and no caller
names SQLite.
"""

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy.engine import make_url

from app.domain.backup_age import BACKUP_LIFETIME, BackupAge
from app.domain.database_url import POSTGRESQL, dialect

_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SUFFIX = ".db"


def database_path(database_url: str) -> Path:
    """Return the file of a SQLite ``DATABASE_URL``.

    Raises:
        ValueError: For any other database.
    """
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        raise ValueError("backups need a SQLite database file")
    return Path(url.database)


def backup_directory(database_url: str) -> Path:
    """Return ``data/backups`` next to the SQLite file of ``database_url``.

    Raises:
        ValueError: For any other database.
    """
    return database_path(database_url).parent / "backups"


def _backup_file(directory: Path, name: str) -> Path:
    """Return the path of backup ``name``; the name is a plain word, never a path."""
    if not _NAME.fullmatch(name):
        raise ValueError("backup name must be letters, digits, '-' or '_'")
    return directory / f"{name}{_SUFFIX}"


def _copy(source: Path, target: Path) -> None:
    """Copy one SQLite database into another with the online backup API."""
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def backup_database(database: Path, directory: Path, name: str) -> Path:
    """Write a consistent copy of ``database`` as ``directory/name.db`` (mode 600).

    Raises:
        ValueError: If ``name`` is not a plain word.
    """
    target = _backup_file(directory, name)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    target.touch(mode=0o600)
    _copy(database, target)
    target.chmod(0o600)
    return target


def restore_database(database: Path, directory: Path, name: str) -> None:
    """Put backup ``name`` back into ``database``; the application must be stopped.

    Raises:
        ValueError: If ``name`` is not a plain word.
        FileNotFoundError: If there is no such backup.
    """
    source = _backup_file(directory, name)
    if not source.is_file():
        raise FileNotFoundError(source.name)
    _copy(source, database)


def prune_backups(directory: Path, now: datetime) -> int:
    """Delete backups older than ``BACKUP_LIFETIME``; return how many were deleted."""
    if not directory.is_dir():
        return 0
    cutoff = (now - BACKUP_LIFETIME).timestamp()
    deleted = 0
    for backup in directory.glob(f"*{_SUFFIX}"):
        if backup.stat().st_mtime < cutoff:
            backup.unlink()
            deleted += 1
    return deleted


def oldest_backup(directory: Path) -> BackupAge | None:
    """Return how many backups there are and when the oldest was written, or ``None``."""
    if not directory.is_dir():
        return None
    written = [b.stat().st_mtime for b in directory.glob(f"*{_SUFFIX}")]
    if not written:
        return None
    return BackupAge(len(written), datetime.fromtimestamp(min(written), tz=UTC))


class DatabaseBackup(Protocol):
    """What the updater, the CLI, the worker and the portal need from a database's backups."""

    def backup(self, name: str) -> None:
        """Write a consistent copy as ``name``; raise ``ValueError`` if it is no plain word."""

    def restore(self, name: str) -> None:
        """Put backup ``name`` back (the application stopped); ``FileNotFoundError`` if none."""

    def prune(self, now: datetime) -> int:
        """Delete backups older than ``BACKUP_LIFETIME`` and return how many."""

    def oldest(self) -> BackupAge | None:
        """Return how many backups there are and when the oldest was written, or ``None``."""


@dataclass(frozen=True)
class SqliteBackup:
    """``DatabaseBackup`` for a SQLite file: copies in ``directory``, mode 600.

    Attributes:
        database: The SQLite file.
        directory: Where the copies live (``data/backups`` next to the file).
    """

    database: Path
    directory: Path

    def backup(self, name: str) -> None:
        """Write a consistent copy of the database as ``name``."""
        backup_database(self.database, self.directory, name)

    def restore(self, name: str) -> None:
        """Put backup ``name`` back into the database file."""
        restore_database(self.database, self.directory, name)

    def prune(self, now: datetime) -> int:
        """Delete backups past their lifetime; return how many."""
        return prune_backups(self.directory, now)

    def oldest(self) -> BackupAge | None:
        """Return the count and the age of the oldest backup, or ``None``."""
        return oldest_backup(self.directory)


def database_backup(database_url: str) -> DatabaseBackup:
    """Return the backups of the database ``database_url`` names.

    Raises:
        ValueError: If there is no backup implementation for that kind of database yet.
    """
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:"):
        raise ValueError("no backup for an in-memory database: it has no file to copy")
    try:
        return SqliteBackup(database_path(database_url), backup_directory(database_url))
    except ValueError:
        reason = "no backup by the application for this kind of database"
        if dialect(database_url) == POSTGRESQL:
            reason += ": a PostgreSQL database is backed up by its database service (ADR 0143)"
        raise ValueError(reason) from None
