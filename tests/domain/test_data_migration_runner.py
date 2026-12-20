"""The runner of the long data migrations (ADR 0116 point 8)."""

from collections.abc import Sequence
from datetime import timedelta

import pytest

from app.domain.data_migration_runner import DataMigrationRunner
from app.domain.data_migrations import (
    BatchOutcome,
    DataMigrationProgress,
    MigrationState,
    unfinished,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import Transaction
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import NOW


class CountingMigration:
    """Handles ``total`` rows, at most ``limit`` per batch; ``fail`` makes a batch raise."""

    def __init__(self, name: str, total: int) -> None:
        self.name = name
        self.remaining = total
        self.limits: list[int] = []
        self.fail: Exception | None = None

    async def batch(self, tx: Transaction, limit: int) -> BatchOutcome:
        self.limits.append(limit)
        if self.fail:
            raise self.fail
        handled = min(limit, self.remaining)
        self.remaining -= handled
        return BatchOutcome(handled, self.remaining)


def pending(*names: str) -> InMemoryUnitOfWork:
    uow = InMemoryUnitOfWork()
    uow.state.data_migrations = [DataMigrationProgress(n, MigrationState.PENDING) for n in names]
    return uow


def runner(
    uow: InMemoryUnitOfWork,
    migrations: Sequence[CountingMigration],
    clock: FixedClock,
    rows: int = 100,
) -> DataMigrationRunner:
    return DataMigrationRunner(uow, migrations, clock, lambda: rows, lambda: timedelta(minutes=15))


def row(uow: InMemoryUnitOfWork, name: str) -> DataMigrationProgress:
    return next(r for r in uow.state.data_migrations if r.name == name)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(NOW)


async def test_a_migration_runs_in_batches_and_finishes(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 250)
    run = runner(uow, [step], clock)

    first = await run.run_round()

    assert first == row(uow, "backfill_example")
    assert (first.state, first.done, first.total, first.percent) == (
        MigrationState.PENDING,
        100,
        250,
        40,
    )
    assert first.started_at == NOW
    assert first.finished_at is None

    await run.run_round()
    last = await run.run_round()

    assert last is not None
    assert (last.state, last.done, last.total, last.percent) == (MigrationState.DONE, 250, 250, 100)
    assert last.finished_at == NOW
    assert step.limits == [100, 100, 100]


async def test_a_finished_migration_is_never_run_again(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 10)
    run = runner(uow, [step], clock)
    await run.run_round()

    assert await run.run_round() is None
    assert step.limits == [100]


async def test_the_first_unfinished_name_goes_first(clock: FixedClock) -> None:
    uow = pending("one", "two")
    one, two = CountingMigration("one", 5), CountingMigration("two", 5)
    run = runner(uow, [one, two], clock)

    await run.run_round()
    await run.run_round()

    assert (one.limits, two.limits) == ([100], [100])
    assert unfinished(uow.state.data_migrations) == []


async def test_a_failure_is_kept_as_a_code_and_retried_after_the_wait(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 50)
    step.fail = RuntimeError("secret detail that must not be stored")
    run = runner(uow, [step], clock)

    failed = await run.run_round()

    assert failed is not None
    assert (failed.state, failed.error) == (MigrationState.FAILED, "RuntimeError")
    assert "secret" not in repr(row(uow, "backfill_example"))

    step.fail = None
    clock.advance(timedelta(minutes=14))
    assert await run.run_round() is None  # still waiting
    clock.advance(timedelta(minutes=1))
    retried = await run.run_round()

    assert retried is not None
    assert (retried.state, retried.error) == (MigrationState.DONE, "")


async def test_a_domain_error_is_kept_by_its_own_code(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 5)
    step.fail = DomainError(ErrorCode.INVALID_CONFIGURATION)

    failed = await runner(uow, [step], clock).run_round()

    assert failed is not None
    assert failed.error == ErrorCode.INVALID_CONFIGURATION.value


async def test_a_busy_database_skips_the_round_and_is_no_failure(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 5)
    step.fail = DomainError(ErrorCode.DATABASE_BUSY)

    assert await runner(uow, [step], clock).run_round() is None
    assert row(uow, "backfill_example").state is MigrationState.PENDING

    step.fail = None
    assert (await runner(uow, [step], clock).run_round()) is not None


async def test_a_row_another_worker_finished_meanwhile_is_not_run_again(clock: FixedClock) -> None:
    uow, step = InMemoryUnitOfWork(), CountingMigration("backfill_example", 5)
    uow.state.data_migrations = [
        DataMigrationProgress("backfill_example", MigrationState.DONE, done=5, total=5)
    ]
    stale = DataMigrationProgress("backfill_example", MigrationState.PENDING)

    # the runner read the row as pending before it took the lock; under the lock it is done
    assert await runner(uow, [step], clock)._attempt(stale, NOW) is None  # noqa: SLF001
    assert step.limits == []


async def test_a_failed_batch_keeps_nothing_of_its_progress(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 500)
    run = runner(uow, [step], clock)
    await run.run_round()
    step.fail = RuntimeError("x")
    clock.advance(timedelta(minutes=1))

    await run.run_round()

    kept = row(uow, "backfill_example")
    assert (kept.state, kept.done, kept.total) == (MigrationState.FAILED, 100, 500)


async def test_a_row_this_image_does_not_know_is_left_alone(clock: FixedClock) -> None:
    uow = pending("from_a_newer_version")

    assert await runner(uow, [CountingMigration("other", 1)], clock).run_round() is None
    assert row(uow, "from_a_newer_version").state is MigrationState.PENDING


async def test_nothing_is_read_when_no_migration_is_registered(clock: FixedClock) -> None:
    uow = pending("anything")

    assert await runner(uow, [], clock).run_round() is None
    assert uow.reads == 0


async def test_a_batch_size_of_zero_still_makes_progress(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 3)

    await runner(uow, [step], clock, rows=0).run_round()

    assert step.limits == [1]


def test_percent_is_unknown_before_the_first_batch_and_never_100_while_pending() -> None:
    assert DataMigrationProgress("x", MigrationState.PENDING).percent is None
    almost = DataMigrationProgress("x", MigrationState.PENDING, done=999, total=1000)
    assert almost.percent == 99
    assert DataMigrationProgress("x", MigrationState.PENDING, total=0).percent == 100
    assert DataMigrationProgress("x", MigrationState.DONE).percent == 100


async def test_the_first_registered_migration_goes_first_not_the_first_name(
    clock: FixedClock,
) -> None:
    uow = pending("alpha", "beta")
    beta, alpha = CountingMigration("beta", 5), CountingMigration("alpha", 5)

    await runner(uow, [beta, alpha], clock).run_round()

    assert (beta.limits, alpha.limits) == ([100], [])


async def test_a_failure_keeps_the_progress_another_worker_saved_meanwhile(
    clock: FixedClock,
) -> None:
    uow, step = InMemoryUnitOfWork(), CountingMigration("backfill_example", 500)
    uow.state.data_migrations = [
        DataMigrationProgress("backfill_example", MigrationState.PENDING, done=300, total=500)
    ]
    stale = DataMigrationProgress("backfill_example", MigrationState.PENDING)

    saved = await runner(uow, [step], clock)._failed(  # noqa: SLF001
        stale, RuntimeError("x")
    )

    assert saved is not None
    assert (saved.state, saved.done, saved.total) == (MigrationState.FAILED, 300, 500)


async def test_a_busy_database_while_saving_a_failure_is_no_exception(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 5)

    def busy() -> None:
        raise DomainError(ErrorCode.DATABASE_BUSY)

    uow.locked = busy  # type: ignore[method-assign,assignment]
    due = row(uow, "backfill_example")

    assert await runner(uow, [step], clock)._failed(due, RuntimeError("x")) is None  # noqa: SLF001


async def test_any_error_while_saving_a_failure_is_no_exception(clock: FixedClock) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 5)

    def broken() -> None:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION)

    uow.locked = broken  # type: ignore[method-assign,assignment]
    due = row(uow, "backfill_example")

    assert await runner(uow, [step], clock)._failed(due, RuntimeError("x")) is None  # noqa: SLF001


async def test_the_first_batchs_moment_survives_a_worker_that_read_the_row_earlier(
    clock: FixedClock,
) -> None:
    uow, step = InMemoryUnitOfWork(), CountingMigration("backfill_example", 500)
    first = NOW - timedelta(hours=1)
    uow.state.data_migrations = [
        DataMigrationProgress(
            "backfill_example", MigrationState.PENDING, done=100, total=500, started_at=first
        )
    ]
    stale = DataMigrationProgress("backfill_example", MigrationState.PENDING)

    saved = await runner(uow, [step], clock)._attempt(stale, NOW)  # noqa: SLF001

    assert saved is not None
    assert saved.started_at == first


async def test_the_retry_wait_counts_from_the_failure_not_from_the_round_start(
    clock: FixedClock,
) -> None:
    uow, step = pending("backfill_example"), CountingMigration("backfill_example", 5)
    run = runner(uow, [step], clock)

    class SlowFailure(CountingMigration):
        async def batch(self, tx: Transaction, limit: int) -> BatchOutcome:
            clock.advance(timedelta(minutes=10))  # the batch runs for ten minutes, then fails
            raise RuntimeError("x")

    slow = SlowFailure("backfill_example", 5)
    await runner(uow, [slow], clock).run_round()

    assert row(uow, "backfill_example").updated_at == NOW + timedelta(minutes=10)
    clock.advance(timedelta(minutes=14))  # 14 min after the failure: still waiting (15)
    assert await run.run_round() is None
    assert step.limits == []
