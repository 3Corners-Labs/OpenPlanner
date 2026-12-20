"""Worker housekeeping (ADR 0040): storage watch with log and event, hourly page reclaim."""

import os
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from app.adapters.db.backup import SqliteBackup
from app.adapters.db.engine import create_engine
from app.domain.backup_age import BACKUP_LIFETIME
from app.domain.db_load import LoadRecorder
from app.domain.db_load_service import LoadService
from app.domain.retention_sweep import SweepResult
from app.domain.storage import StorageLimits
from app.jobs.housekeeping import Housekeeping
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.fakes.storage import Disk
from tests.support.database import migrated_database


@pytest.fixture
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    return migrated_database(tmp_path, monkeypatch, "housekeeping")


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    yield engine
    await engine.dispose()


class Setup:
    def __init__(self, engine: AsyncEngine, uow: InMemoryUnitOfWork | None = None) -> None:
        self.clock = FixedClock()
        self.disk = Disk()
        self.uow = uow or InMemoryUnitOfWork(State())
        self.housekeeping = Housekeeping(engine, self.uow, self.clock, StorageLimits(), self.disk)

    async def run(self, free_percent: float, after: timedelta = timedelta()) -> list[str]:
        self.clock.advance(after)
        self.disk.free_percent = free_percent
        with capture_logs() as logs:
            await self.housekeeping.run()
        return [f"{e['log_level']}:{e['event']}" for e in logs if e["event"].startswith("storage")]


async def test_a_healthy_volume_is_quiet(engine: AsyncEngine) -> None:
    setup = Setup(engine)

    assert await setup.run(50) == []
    assert setup.uow.state.audit == []


async def test_a_degraded_volume_is_logged_on_change_then_hourly(engine: AsyncEngine) -> None:
    setup = Setup(engine)

    assert await setup.run(10) == ["warning:storage.degraded"]
    assert await setup.run(10, after=timedelta(minutes=59)) == []
    assert await setup.run(10, after=timedelta(minutes=1)) == ["warning:storage.degraded"]
    assert await setup.run(3) == ["error:storage.degraded"]
    assert await setup.run(40) == ["info:storage.recovered"]
    assert await setup.run(40, after=timedelta(hours=2)) == []

    assert [e.reason for e in setup.uow.state.audit] == [
        "free_space_low",
        "free_space_critical",
        "",
    ]


class BrokenUnitOfWork(InMemoryUnitOfWork):
    """Fails every write, like a disk that is full."""

    def locked(self):  # type: ignore[no-untyped-def]
        raise OSError("disk full")


async def test_the_log_does_not_depend_on_the_database(engine: AsyncEngine) -> None:
    setup = Setup(engine, BrokenUnitOfWork(State()))

    assert await setup.run(2) == ["error:storage.degraded", "warning:storage.record_failed"]


async def test_an_unknown_volume_is_skipped(engine: AsyncEngine) -> None:
    housekeeping = Housekeeping(
        engine, InMemoryUnitOfWork(State()), FixedClock(), StorageLimits(), lambda: None
    )

    with capture_logs() as logs:
        await housekeeping.run()

    assert [e for e in logs if e["event"].startswith("storage")] == []


async def _free_pages(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text("PRAGMA freelist_count"))).scalar_one())


async def _fill_and_empty(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE IF NOT EXISTS filler (a TEXT)"))
        for _ in range(200):
            await conn.execute(text("INSERT INTO filler VALUES (:a)"), {"a": "x" * 1000})
        await conn.execute(text("DELETE FROM filler"))


async def test_freed_pages_are_reclaimed_once_per_hour(engine: AsyncEngine) -> None:
    setup = Setup(engine)

    await _fill_and_empty(engine)
    await setup.run(50)
    assert await _free_pages(engine) == 0

    await _fill_and_empty(engine)
    await setup.run(50, after=timedelta(minutes=30))
    assert await _free_pages(engine) > 0

    await setup.run(50, after=timedelta(minutes=30))
    assert await _free_pages(engine) == 0


async def test_at_grade_critical_the_brake_ends_diagnostic_mode(engine: AsyncEngine) -> None:
    # ADR 0040, part 4: the emergency brake runs every loop at critical, never otherwise.
    reasons: list[str] = []

    async def brake(reason: str) -> int:
        reasons.append(reason)
        return 1

    clock, disk = FixedClock(), Disk()
    housekeeping = Housekeeping(
        engine, InMemoryUnitOfWork(State()), clock, StorageLimits(), disk, brake
    )

    for free in (10, 3, 3, 40):
        disk.free_percent = free
        with capture_logs() as logs:
            await housekeeping.run()

    assert reasons == ["free_space_critical", "free_space_critical"]
    assert not [e for e in logs if e["event"] == "diagnostics.braked"]  # recovered: no brake


async def test_a_failing_brake_never_stops_housekeeping(engine: AsyncEngine) -> None:
    async def brake(_reason: str) -> int:
        raise RuntimeError("disk full")

    disk = Disk()
    disk.free_percent = 3
    housekeeping = Housekeeping(
        engine, InMemoryUnitOfWork(State()), FixedClock(), StorageLimits(), disk, brake
    )

    with capture_logs() as logs:
        await housekeeping.run()

    assert "diagnostics.brake_failed" in [e["event"] for e in logs]


# --- archived groups (ADR 0084 step 3) --------------------------------------------------------


class Eraser:
    """Counts how often housekeeping asked it to erase; fails on demand."""

    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    async def __call__(self) -> int:
        self.calls += 1
        if self.fail:
            raise RuntimeError("database locked")
        return 2


async def test_archived_groups_are_swept_once_a_day(engine: AsyncEngine) -> None:
    setup = Setup(engine)
    eraser = Eraser()
    setup.housekeeping = Housekeeping(
        engine, setup.uow, setup.clock, StorageLimits(), setup.disk, erase=eraser
    )

    with capture_logs() as logs:
        await setup.housekeeping.run()
        setup.clock.advance(timedelta(hours=23))
        await setup.housekeeping.run()
        setup.clock.advance(timedelta(hours=1))
        await setup.housekeeping.run()

    assert eraser.calls == 2
    assert [e["event"] for e in logs if e["event"].startswith("group.")] == [
        "group.erase_done",
        "group.erase_done",
    ]


async def test_a_failing_erase_never_stops_housekeeping(engine: AsyncEngine) -> None:
    setup = Setup(engine)
    eraser = Eraser()
    eraser.fail = True
    setup.housekeeping = Housekeeping(
        engine, setup.uow, setup.clock, StorageLimits(), setup.disk, erase=eraser
    )

    with capture_logs() as logs:
        await setup.housekeeping.run()

    assert [e["event"] for e in logs if e["event"].startswith("group.")] == ["group.erase_failed"]
    assert eraser.calls == 1


# --- retention sweep (WP-A1) ---------------------------------------------------------------


class Sweeper:
    """Counts how often housekeeping asked for a sweep and returns what the test sets."""

    def __init__(self, result: SweepResult) -> None:
        self.calls = 0
        self.result = result
        self.fail = False

    async def __call__(self) -> SweepResult:
        self.calls += 1
        if self.fail:
            raise RuntimeError("database locked")
        return self.result


def _sweeping(engine: AsyncEngine, sweeper: Sweeper) -> Setup:
    setup = Setup(engine)
    setup.housekeeping = Housekeeping(
        engine, setup.uow, setup.clock, StorageLimits(), setup.disk, sweep=sweeper
    )
    return setup


async def _sweep_logs(setup: Setup) -> list[str]:
    with capture_logs() as logs:
        await setup.housekeeping.run()
    return [f"{e['log_level']}:{e['event']}" for e in logs if e["event"].startswith("retention")]


async def test_the_retention_sweep_runs_once_a_day(engine: AsyncEngine) -> None:
    sweeper = Sweeper(SweepResult())
    setup = _sweeping(engine, sweeper)

    await _sweep_logs(setup)
    setup.clock.advance(timedelta(hours=23))
    await _sweep_logs(setup)
    assert sweeper.calls == 1
    setup.clock.advance(timedelta(hours=1))
    await _sweep_logs(setup)
    assert sweeper.calls == 2


async def test_a_quiet_sweep_logs_nothing(engine: AsyncEngine) -> None:
    assert await _sweep_logs(_sweeping(engine, Sweeper(SweepResult()))) == []


async def test_a_sweep_that_purged_logs_counts_and_a_backlog_raises_the_alert(
    engine: AsyncEngine,
) -> None:
    recent = Sweeper(SweepResult(overdue=2, purged=2))
    assert await _sweep_logs(_sweeping(engine, recent)) == ["warning:retention.sweep"]

    old = Sweeper(SweepResult(overdue=2, purged=2, backlog=1))
    assert await _sweep_logs(_sweeping(engine, old)) == [
        "warning:retention.sweep",
        "error:retention.backlog",
    ]


async def test_a_failing_sweep_is_logged_and_never_stops_housekeeping(
    engine: AsyncEngine,
) -> None:
    sweeper = Sweeper(SweepResult())
    sweeper.fail = True

    assert await _sweep_logs(_sweeping(engine, sweeper)) == ["error:retention.sweep_failed"]


async def test_a_sweep_that_purged_empties_the_wal_and_a_quiet_one_does_not(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoints: list[AsyncEngine] = []

    async def record(target: AsyncEngine) -> None:
        checkpoints.append(target)

    monkeypatch.setattr("app.jobs.housekeeping.checkpoint_wal", record)

    await _sweep_logs(_sweeping(engine, Sweeper(SweepResult())))
    assert checkpoints == []

    await _sweep_logs(_sweeping(engine, Sweeper(SweepResult(overdue=1, purged=1))))
    assert checkpoints == [engine]


async def test_a_failing_checkpoint_is_logged_and_never_stops_housekeeping(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(_engine: AsyncEngine) -> None:
        raise RuntimeError("database locked")

    monkeypatch.setattr("app.jobs.housekeeping.checkpoint_wal", fail)
    setup = _sweeping(engine, Sweeper(SweepResult(overdue=1, purged=1)))

    with capture_logs() as logs:
        await setup.housekeeping.run()

    assert "retention.checkpoint_failed" in [e["event"] for e in logs]


# --- admin sessions (ADR 0098 step 2) --------------------------------------------------------


class SessionCleaner:
    """Counts how often housekeeping asked to delete sessions; fails on demand."""

    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    async def __call__(self) -> int:
        self.calls += 1
        if self.fail:
            raise RuntimeError("database locked")
        return 3


def _with_cleaner(setup: Setup, engine: AsyncEngine, cleaner: SessionCleaner) -> None:
    setup.housekeeping = Housekeeping(
        engine, setup.uow, setup.clock, StorageLimits(), setup.disk, clean_sessions=cleaner
    )


async def test_ended_and_expired_sessions_are_cleaned_once_an_hour(engine: AsyncEngine) -> None:
    setup = Setup(engine)
    cleaner = SessionCleaner()
    _with_cleaner(setup, engine, cleaner)

    with capture_logs() as logs:
        await setup.housekeeping.run()
        setup.clock.advance(timedelta(minutes=59))
        await setup.housekeeping.run()
        setup.clock.advance(timedelta(minutes=1))
        await setup.housekeeping.run()

    assert cleaner.calls == 2
    assert [(e["event"], e["sessions"]) for e in logs if e["event"].startswith("sessions.")] == [
        ("sessions.cleaned", 3),
        ("sessions.cleaned", 3),
    ]


async def test_a_failing_session_clean_never_stops_housekeeping(engine: AsyncEngine) -> None:
    setup = Setup(engine)
    cleaner = SessionCleaner()
    cleaner.fail = True
    _with_cleaner(setup, engine, cleaner)

    with capture_logs() as logs:
        await setup.housekeeping.run()

    assert [e["event"] for e in logs if e["event"].startswith("sessions.")] == [
        "sessions.clean_failed"
    ]


# --- update back-ups (ADR 0102 point 10) -----------------------------------------------------


def _backup_at(directory: Path, name: str, written: datetime) -> Path:
    directory.mkdir(exist_ok=True)
    path = directory / f"{name}.db"
    path.write_bytes(b"x")
    os.utime(path, (written.timestamp(), written.timestamp()))
    return path


def _with_backups(setup: Setup, engine: AsyncEngine, directory: Path) -> None:
    setup.housekeeping = Housekeeping(
        engine,
        setup.uow,
        setup.clock,
        StorageLimits(),
        setup.disk,
        backups=SqliteBackup(directory.parent / "booking.db", directory),
    )


async def test_the_worker_deletes_backups_older_than_a_day_without_the_updater(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    setup = Setup(engine)
    directory = tmp_path / "backups"
    now = setup.clock.now()
    old = _backup_at(directory, "request-1", now - BACKUP_LIFETIME - timedelta(minutes=1))
    new = _backup_at(directory, "request-2", now - timedelta(hours=1))
    _with_backups(setup, engine, directory)

    with capture_logs() as logs:
        await setup.housekeeping.run()

    assert not old.exists()
    assert new.exists()
    assert [(e["event"], e["backups"]) for e in logs if e["event"] == "backups.pruned"] == [
        ("backups.pruned", 1)
    ]


async def test_backups_are_pruned_once_an_hour(engine: AsyncEngine, tmp_path: Path) -> None:
    setup = Setup(engine)
    directory = tmp_path / "backups"
    _with_backups(setup, engine, directory)
    await setup.housekeeping.run()
    stale = _backup_at(
        directory, "request-3", setup.clock.now() - BACKUP_LIFETIME - timedelta(minutes=5)
    )

    setup.clock.advance(timedelta(minutes=30))
    await setup.housekeeping.run()
    assert stale.exists()

    setup.clock.advance(timedelta(minutes=30))
    await setup.housekeeping.run()
    assert not stale.exists()


async def test_a_backup_that_cannot_be_deleted_is_logged_and_never_stops_housekeeping(
    engine: AsyncEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = Setup(engine)
    _with_backups(setup, engine, tmp_path / "backups")

    def refuse(_self: SqliteBackup, _now: datetime) -> int:
        raise PermissionError("read-only volume")

    monkeypatch.setattr(SqliteBackup, "prune", refuse)

    with capture_logs() as logs:
        await setup.housekeeping.run()

    assert [e["event"] for e in logs if e["event"].startswith("backups.")] == [
        "backups.prune_failed"
    ]


async def test_housekeeping_for_a_database_prunes_the_backups_next_to_it(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    clock = FixedClock()
    old = _backup_at(tmp_path / "backups", "request-9", clock.now() - timedelta(days=3))
    housekeeping = Housekeeping.for_database(
        engine,
        InMemoryUnitOfWork(State()),
        clock,
        StorageLimits(),
        f"sqlite+aiosqlite:///{tmp_path}/booking.db",
    )

    await housekeeping.run()

    assert not old.exists()


# --- the write-lock measurements (ADR 0036 point 4) ---------------------------------------------


async def test_the_worker_flushes_its_measurements_once_a_minute(
    engine: AsyncEngine,
) -> None:
    setup = Setup(engine)
    recorder = LoadRecorder(setup.clock.now)
    load = LoadService(setup.uow, setup.clock, "worker", lambda: timedelta(days=30), recorder)
    housekeeping = Housekeeping(
        engine, setup.uow, setup.clock, StorageLimits(), setup.disk, load=load
    )
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)

    await housekeeping.run()
    recorder.record(wait_seconds=0.0, held_seconds=0.02, busy=False)
    setup.clock.advance(timedelta(seconds=30))
    await housekeeping.run()
    assert (await load.summary()).writes == 1

    setup.clock.advance(timedelta(seconds=40))
    await housekeeping.run()
    assert (await load.summary()).writes == 2
