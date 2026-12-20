"""The progress of long data migrations (ADR 0116 point 8).

A schema step that cannot finish within the migration budget on the large fixture is split: the
*expand* step stays in the Alembic migration, the data step becomes a ``DataMigration`` that the
worker runs in bounded, idempotent batches (``app.domain.data_migration_runner``). The *contract*
step of a later minor refuses to run while one is unfinished (``data_migration_pending``,
``migrations/data_migration_guard.py``).

    expand migration ─► registers the step: ``pending`` when rows are waiting, else ``done``
    worker round ─► one batch and its progress in one transaction ─► ``done`` when nothing remains
    batch fails ─► ``failed`` with an error code, tried again after ``data_migration_retry_minutes``
    contract migration ─► refuses while the step is not ``done``

Progress is counts and an error code, never data. The table lives next to ``jobs`` and not in it: a
job belongs to a booking, and a row without one would break the previous image's ``JobType(...)``
in its job loop and on its status page, which is the rollback that ADR 0116 point 5 promises.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

MAX_ERROR_LENGTH = 64
"""An error code, never a message: the column holds no free text."""


class MigrationState(StrEnum):
    """Where a data migration stands."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class BatchOutcome:
    """What one batch did.

    Attributes:
        done: Rows handled by this batch.
        remaining: Rows still to handle after it; ``0`` finishes the migration.
    """

    done: int
    remaining: int


@dataclass(frozen=True)
class DataMigrationProgress:
    """The recorded progress of one data migration, counts only.

    Attributes:
        name: The migration's name (the expand migration registered it under this name).
        state: Pending, done or failed.
        done: Rows handled so far.
        total: Rows handled plus rows remaining at the last batch; ``None`` before the first.
        error: The code of the last failure, empty when none.
        started_at: When the first batch ran, ``None`` before that.
        finished_at: When the last row was handled, ``None`` while it is unfinished.
        updated_at: When this row was last written (a failure's retry is counted from it).
    """

    name: str
    state: MigrationState
    done: int = 0
    total: int | None = None
    error: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def percent(self) -> int | None:
        """Whole percent finished; ``None`` while the total is unknown, 99 at most until done."""
        if self.state is MigrationState.DONE:
            return 100
        if self.total is None:
            return None
        if self.total == 0:
            return 100
        return min(99, self.done * 100 // self.total)


def unfinished(rows: list[DataMigrationProgress]) -> list[DataMigrationProgress]:
    """Return the rows that are not done, for the updates page."""
    return [row for row in rows if row.state is not MigrationState.DONE]
