"""Runs the long data migrations one batch per worker round (ADR 0116 point 8).

    worker round ─► first row that is pending, or failed and past its wait, and known to this image
                 ─► one batch and the progress it made, in one write transaction
                 ─► nothing remains ─► done, never run again
                 ─► the batch raised ─► nothing of it is kept; ``failed`` with the error code in
                    a second transaction, retried after the wait

The batch and its progress commit together, so a crash repeats nothing and loses nothing; a batch
is idempotent all the same. The types are in ``app.domain.data_migrations``; the expand migration
that introduces a step registers its row (``migrations/data_migration_guard.py``), so the worker
only works what exists.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol

from app.domain.data_migrations import (
    MAX_ERROR_LENGTH,
    BatchOutcome,
    DataMigrationProgress,
    MigrationState,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import Clock, Transaction, UnitOfWork


class DataMigration(Protocol):
    """One data step of an expand/contract change.

    ``batch`` handles at most ``limit`` rows in the write transaction ``tx`` and returns how many
    remain. It is idempotent: a row handled twice ends as it would after once. The work itself is
    a method of ``Transaction``, so no SQL is written outside the adapter.
    """

    name: str
    """Stable name; the expand migration registered the row under it (at most 64 characters)."""

    async def batch(self, tx: Transaction, limit: int) -> BatchOutcome:
        """Handle up to ``limit`` rows and say how many remain."""
        ...


DATA_MIGRATIONS: tuple[DataMigration, ...] = ()
"""The data migrations of this version, in the order they were added.

None yet: the changes since ADR 0116 were all small enough for the migration itself. The first one
is a class here, added to this tuple, with the expand migration that registers its row.
"""


class DataMigrationRunner:
    """Runs the registered data migrations, one batch per round, first registered name first.

    Args:
        uow: Opens database transactions.
        migrations: The data migrations of this version.
        clock: Current time.
        batch_rows: Rows per batch (``data_migration_batch_rows``, read at each round).
        retry_after: How long a failed migration waits (``data_migration_retry_minutes``).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        migrations: Sequence[DataMigration],
        clock: Clock,
        batch_rows: Callable[[], int],
        retry_after: Callable[[], timedelta],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._migrations = {migration.name: migration for migration in migrations}
        self._clock = clock
        self._batch_rows = batch_rows
        self._retry_after = retry_after

    async def run_round(self) -> DataMigrationProgress | None:
        """Run one batch of the first migration that is due; return the progress it saved.

        ``None`` when nothing is due or the write lock was taken. A batch that raises is recorded
        as ``failed`` and returned, never raised.
        """
        if not self._migrations:
            return None
        now = self._clock.now()
        async with self._uow.read() as tx:
            rows = await tx.data_migration_progress()
        due = self._due(rows, now)
        if due is None:
            return None
        saved = await self._attempt(due, now)
        return saved

    async def _attempt(
        self, due: DataMigrationProgress, now: datetime
    ) -> DataMigrationProgress | None:
        """Run one batch of ``due`` and save the outcome; ``None`` when the round is skipped."""
        try:
            async with self._uow.locked() as tx:
                # Read again under the lock: another worker may have moved the row on.
                current = next(
                    (row for row in await tx.data_migration_progress() if row.name == due.name),
                    None,
                )
                if current is None or not self._runnable(current, now):
                    return None
                outcome = await self._migrations[due.name].batch(tx, max(1, self._batch_rows()))
                # The first batch's moment is the one the locked row holds, not this worker's.
                saved = self._after(current, outcome, current.started_at or now, now)
                await tx.save_data_migration(saved)
                return saved
        except DomainError as exc:
            if exc.code is ErrorCode.DATABASE_BUSY:
                return None  # the write lock was taken: not the step's fault, next round
            return await self._failed(due, exc)
        except Exception as exc:  # a failing step must not stop the worker loop
            return await self._failed(due, exc)

    async def _failed(
        self, due: DataMigrationProgress, exc: Exception
    ) -> DataMigrationProgress | None:
        """Record the failure of the last batch (which kept nothing) and return the row.

        The row is read again under the lock, so progress another worker saved meanwhile is kept;
        ``None`` when the row moved on, or the failure could not be written (a busy write lock or
        any other error of the store): the batch kept nothing, so the next round tries it again.
        The retry wait counts from this moment, not from the start of the round: a batch can
        run for minutes before it fails.
        """
        now = self._clock.now()
        try:
            async with self._uow.locked() as tx:
                current = next(
                    (row for row in await tx.data_migration_progress() if row.name == due.name),
                    None,
                )
                if current is None or not self._runnable(current, now):
                    return None
                saved = replace(
                    current,
                    state=MigrationState.FAILED,
                    error=_code(exc),
                    started_at=current.started_at or now,
                    updated_at=now,
                )
                await tx.save_data_migration(saved)
        except Exception:  # noqa: BLE001  # recording a failure must not stop the worker loop either
            return None
        return saved

    def _runnable(self, row: DataMigrationProgress, now: datetime) -> bool:
        """Say whether ``row`` is pending, or failed and past its wait."""
        if row.state is MigrationState.PENDING:
            return True
        return row.state is MigrationState.FAILED and (
            row.updated_at is None or now - row.updated_at >= self._retry_after()
        )

    @staticmethod
    def _after(
        due: DataMigrationProgress, outcome: BatchOutcome, started: datetime, now: datetime
    ) -> DataMigrationProgress:
        """Return the row as it stands after ``outcome``."""
        finished = outcome.remaining <= 0
        done = due.done + outcome.done
        return replace(
            due,
            state=MigrationState.DONE if finished else MigrationState.PENDING,
            done=done,
            total=done + max(0, outcome.remaining),
            error="",
            started_at=started,
            finished_at=now if finished else None,
            updated_at=now,
        )

    def _due(
        self, rows: Sequence[DataMigrationProgress], now: datetime
    ) -> DataMigrationProgress | None:
        """Return the row of the first registered migration that is pending, or failed and due."""
        by_name = {row.name: row for row in rows}
        for name in self._migrations:
            row = by_name.get(name)
            if row is not None and self._runnable(row, now):
                return row
        return None


def _code(exc: Exception) -> str:
    """Return the failure as a code: a domain error's own, else the exception's type.

    Never the message: it could hold data.
    """
    if isinstance(exc, DomainError):
        return exc.code.value[:MAX_ERROR_LENGTH]
    return type(exc).__name__[:MAX_ERROR_LENGTH]
