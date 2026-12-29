"""SQLite backups for the host updater (ADR 0029), and the dump of the bundled provider.

The updater backs up the database before it changes anything, and puts the backup back when
the new version does not become healthy. Backups hold personal data: they are written with
mode 600 next to the database (``data/backups``), never leave the data volume, and are deleted
after ``BACKUP_LIFETIME`` by the updater and, as a second safety net, by the worker (ADR 0102).
Both directions use SQLite's online backup API, so a copy is
consistent even while the database is in WAL mode.

Where the installation bundles Keycloak on its own PostgreSQL (``idp-db``, ADR 0106 point 4),
the updater also keeps that database's ``pg_dump`` as ``NAME.sql.gz`` next to ``NAME.db``
(ADR 0106 step 5c): the staff accounts and their password hashes roll back with the
application's data, are private and expire in the same way, and count as one backup.

Callers reach backups through ``DatabaseBackup`` (ADR 0036 point 3): ``database_backup`` gives
the one for a ``DATABASE_URL``, so another database brings its own implementation and no caller
names SQLite.
"""

import gzip
import re
import sqlite3
import zlib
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
_DUMP_SUFFIX = ".sql.gz"
_DUMP_COMPLETE = b"-- PostgreSQL database dump complete"
"""The last comment ``pg_dump`` writes: a dump without it was cut short."""
_DUMP_TAIL = 1024
"""How far from the end that comment must be: newer ``pg_dump`` adds a closing meta-command."""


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


def _backup_file(directory: Path, name: str, suffix: str = _SUFFIX) -> Path:
    """Return the path of backup ``name``; the name is a plain word, never a path."""
    if not _NAME.fullmatch(name):
        raise ValueError("backup name must be letters, digits, '-' or '_'")
    return directory / f"{name}{suffix}"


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


def backup_provider_dump(directory: Path, name: str, dump: bytes) -> Path:
    """Write the bundled provider's ``pg_dump`` as ``directory/name.sql.gz`` (mode 600).

    Raises:
        ValueError: If ``name`` is not a plain word, or ``dump`` is not a finished ``pg_dump``
            (an empty or cut-off dump must never replace a rollback copy).
    """
    target = _backup_file(directory, name, _DUMP_SUFFIX)
    if _DUMP_COMPLETE not in dump[-_DUMP_TAIL:]:
        raise ValueError("the dump is not complete")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.unlink(missing_ok=True)
    partial.touch(mode=0o600)
    try:
        partial.write_bytes(gzip.compress(dump))
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    target.chmod(0o600)
    return target


def read_provider_dump(directory: Path, name: str) -> bytes:
    """Return the SQL of backup ``name``'s provider dump.

    Raises:
        ValueError: If ``name`` is not a plain word or the file is damaged.
        FileNotFoundError: If there is no such dump.
    """
    source = _backup_file(directory, name, _DUMP_SUFFIX)
    if not source.is_file():
        raise FileNotFoundError(source.name)
    raw = source.read_bytes()  # an unreadable file is the caller's OSError, not a damaged dump
    try:
        return gzip.decompress(raw)
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError("the dump is damaged") from error


def _files(directory: Path) -> list[Path]:
    """Return every file of a backup: the database copy and the provider dump."""
    return [*directory.glob(f"*{_SUFFIX}"), *directory.glob(f"*{_DUMP_SUFFIX}")]


def _leftovers(directory: Path) -> list[Path]:
    """Return the half-written dumps a killed process left behind (they hold accounts too)."""
    return list(directory.glob(f"*{_DUMP_SUFFIX}.part"))


def prune_backups(directory: Path, now: datetime) -> int:
    """Delete backups older than ``BACKUP_LIFETIME``; return how many files were deleted.

    A database copy and the provider dump of one name are one backup: it expires when its
    newest file does, and its files go together. Another process may prune at the same time, so
    a file that is already gone counts for nothing and stops nothing.
    """
    if not directory.is_dir():
        return 0
    cutoff = (now - BACKUP_LIFETIME).timestamp()
    by_name: dict[str, list[Path]] = {}
    for backup in _files(directory):
        by_name.setdefault(_name_of(backup), []).append(backup)
    # A half-written dump is its own backup: nothing else shares its name.
    stale = [files for files in by_name.values() if _newest(files) < cutoff]
    stale.extend([leftover] for leftover in _leftovers(directory) if _newest([leftover]) < cutoff)
    deleted = 0
    for files in stale:
        if _newest(files) >= cutoff:  # rewritten since the sweep began: it is a new backup
            continue
        for backup in files:
            try:
                backup.unlink()
            except FileNotFoundError:
                continue
            deleted += 1
    return deleted


def _name_of(backup: Path) -> str:
    """Return the backup name of a database copy or a provider dump."""
    return backup.name.removesuffix(_DUMP_SUFFIX).removesuffix(_SUFFIX)


def _mtimes(files: list[Path]) -> dict[Path, float]:
    """Return the modification time of each of ``files``; one that vanished is left out."""
    times: dict[Path, float] = {}
    for path in files:
        try:
            times[path] = path.stat().st_mtime
        except FileNotFoundError:
            continue
    return times


def _newest(files: list[Path]) -> float:
    """Return the newest modification time of ``files``; a vanished file counts as expired."""
    return max(_mtimes(files).values(), default=0.0)


def oldest_backup(directory: Path) -> BackupAge | None:
    """Return how many backups there are and when the oldest was written, or ``None``.

    A database copy and the provider dump of the same name are one backup, written when its
    newest file was: that is also when ``prune_backups`` lets it expire, so the age shown is the
    age that decides the pruning. ``oldest_since`` is that moment of the oldest *backup*.
    """
    if not directory.is_dir():
        return None
    times = _mtimes(_files(directory))  # a pruner may delete files between listing and reading
    if not times:
        return None
    newest: dict[str, float] = {}  # a backup is as old as its newest file, as in prune_backups
    for path, written in times.items():
        newest[_name_of(path)] = max(written, newest.get(_name_of(path), 0.0))
    return BackupAge(len(newest), datetime.fromtimestamp(min(newest.values()), tz=UTC))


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


def update_backups(database_url: str) -> BackupAge | None:
    """Return the count and age of the update back-ups, for a page or answer that shows them.

    ``None`` when there are none, for a kind of database the application does not back up, and
    when the directory cannot be read.
    """
    try:
        return database_backup(database_url).oldest()
    except (OSError, ValueError):
        return None
