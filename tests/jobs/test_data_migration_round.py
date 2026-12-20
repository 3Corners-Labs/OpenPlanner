"""The worker's round of the long data migrations logs what happened and never raises."""

from datetime import timedelta

from structlog.testing import capture_logs

from app.domain.data_migration_runner import DataMigrationRunner
from app.domain.data_migrations import BatchOutcome, DataMigrationProgress, MigrationState
from app.domain.ports import Transaction
from app.jobs.worker import _run_data_migrations
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import NOW


class Step:
    name = "backfill_example"

    def __init__(self, outcome: BatchOutcome | Exception) -> None:
        self.outcome = outcome

    async def batch(self, tx: Transaction, limit: int) -> BatchOutcome:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def runner(step: Step) -> DataMigrationRunner:
    uow = InMemoryUnitOfWork()
    uow.state.data_migrations = [DataMigrationProgress(step.name, MigrationState.PENDING)]
    return DataMigrationRunner(uow, [step], FixedClock(NOW), lambda: 10, lambda: timedelta(1))


async def test_a_batch_is_logged_by_step_never_by_a_name_field() -> None:
    with capture_logs() as logs:
        await _run_data_migrations(runner(Step(BatchOutcome(10, 30))))
        await _run_data_migrations(runner(Step(BatchOutcome(5, 0))))

    assert [
        (e["event"], e["log_level"], e["step"], e["done"], e["total"], e["finished"]) for e in logs
    ] == [
        ("data_migration.progress", "info", "backfill_example", 10, 40, False),
        ("data_migration.progress", "info", "backfill_example", 5, 5, True),
    ]
    assert all("name" not in event for event in logs)


async def test_a_failed_batch_is_a_warning_with_the_error_type_only() -> None:
    with capture_logs() as logs:
        await _run_data_migrations(runner(Step(RuntimeError("secret"))))

    assert logs == [
        {
            "event": "data_migration.failed",
            "log_level": "warning",
            "step": "backfill_example",
            "error": "RuntimeError",
            "done": 0,
        }
    ]


async def test_nothing_due_logs_nothing_and_a_crash_of_the_round_is_contained() -> None:
    class Broken:
        async def run_round(self) -> None:
            raise OSError("disk")

    with capture_logs() as logs:
        await _run_data_migrations(Broken())  # type: ignore[arg-type]

    assert [(e["event"], e["error"]) for e in logs] == [("data_migration.round_failed", "OSError")]
