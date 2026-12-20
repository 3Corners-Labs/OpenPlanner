"""The data migration rows on SQLite, and the guard of the migrations (ADR 0116 point 8)."""

import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.uow import SqlUnitOfWork
from app.domain.data_migration_runner import DataMigrationRunner
from app.domain.data_migrations import BatchOutcome, DataMigrationProgress, MigrationState
from app.domain.ports import Transaction
from tests.fakes.clock import FixedClock
from tests.support.database import ROOT
from tests.support.domain import NOW


def _insert(path: str, name: str, state: str = "pending") -> None:
    """Register a step the way ``register_step`` does."""
    url = path.removeprefix("sqlite+aiosqlite:///")
    with closing(sqlite3.connect(url)) as database:
        database.execute(
            "INSERT INTO data_migrations (name, state, done, error) VALUES (?, ?, 0, '')",
            (name, state),
        )
        database.commit()


async def test_progress_is_read_by_name_and_saved_for_registered_rows_only(
    engine: AsyncEngine, database_url: str
) -> None:
    _insert(database_url, "b_second")
    _insert(database_url, "a_first")
    started = DataMigrationProgress(
        "a_first", MigrationState.PENDING, done=40, total=100, started_at=NOW, updated_at=NOW
    )

    async with SqlUnitOfWork(engine).locked() as tx:
        await tx.save_data_migration(started)
        await tx.save_data_migration(DataMigrationProgress("gone", MigrationState.DONE))

    async with SqlUnitOfWork(engine).read() as tx:
        rows = await tx.data_migration_progress()
    assert rows == [started, DataMigrationProgress("b_second", MigrationState.PENDING)]


async def test_failure_and_finish_are_kept(engine: AsyncEngine, database_url: str) -> None:
    _insert(database_url, "a_first")
    failed = DataMigrationProgress("a_first", MigrationState.FAILED, error="OperationalError")
    done = DataMigrationProgress(
        "a_first", MigrationState.DONE, done=5, total=5, finished_at=NOW, updated_at=NOW
    )

    for progress in (failed, done):
        async with SqlUnitOfWork(engine).locked() as tx:
            await tx.save_data_migration(progress)
        async with SqlUnitOfWork(engine).read() as tx:
            assert await tx.data_migration_progress() == [progress]


class WritesThenFails:
    """A batch that writes through its transaction and then raises."""

    name = "writes_then_fails"

    async def batch(self, tx: Transaction, limit: int) -> BatchOutcome:
        await tx.save_data_migration(
            DataMigrationProgress("victim", MigrationState.DONE, done=99, total=99)
        )
        raise RuntimeError("after the write")


async def test_a_failed_batch_leaves_nothing_it_wrote_on_the_sql_adapter(
    engine: AsyncEngine, database_url: str
) -> None:
    _insert(database_url, "writes_then_fails")
    _insert(database_url, "victim")
    uow = SqlUnitOfWork(engine)
    runner = DataMigrationRunner(
        uow, [WritesThenFails()], FixedClock(NOW), lambda: 10, lambda: timedelta(minutes=15)
    )

    failed = await runner.run_round()

    assert failed is not None
    assert (failed.state, failed.error) == (MigrationState.FAILED, "RuntimeError")
    async with uow.read() as tx:
        rows = {row.name: row for row in await tx.data_migration_progress()}
    assert rows["victim"].state is MigrationState.PENDING
    assert rows["victim"].done == 0
    assert rows["writes_then_fails"].state is MigrationState.FAILED


def _config(path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setenv("ENVIRONMENT", "test")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def test_the_table_is_dropped_by_the_downgrade_and_made_again_by_the_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "x.db"
    config = _config(path, monkeypatch)
    command.upgrade(config, "0126")

    def tables() -> set[str]:
        with closing(sqlite3.connect(path)) as database:
            return {r[0] for r in database.execute("SELECT name FROM sqlite_master")}

    assert "data_migrations" in tables()
    command.downgrade(config, "0125")
    assert "data_migrations" not in tables()
    command.upgrade(config, "0126")
    assert "data_migrations" in tables()


EXPAND = '''
"""Expand: a column, and the step that fills it."""
from alembic import op
from migrations.data_migration_guard import register_step

revision = "9001"
down_revision = "{base}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS example_rows (id INTEGER PRIMARY KEY, example_new INTEGER)"
    )
    register_step("backfill_example", "SELECT 1 FROM example_rows WHERE example_new IS NULL")


def downgrade() -> None:
    op.execute("DROP TABLE example_rows")
'''
CONTRACT = '''
"""Contract: refuses while the step is not done."""
from alembic import op
from migrations.data_migration_guard import refuse_while_pending

revision = "9002"
down_revision = "9001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    refuse_while_pending("backfill_example")
    op.execute("CREATE TABLE contracted (id INTEGER)")


def downgrade() -> None:
    op.execute("DROP TABLE contracted")
'''


def _chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db: Path) -> Config:
    """An Alembic directory with the repository's migrations and two more, run from the root."""
    scripts = tmp_path / "scripts"
    (scripts / "versions").mkdir(parents=True)
    for source in (ROOT / "migrations" / "versions").glob("[0-9]*.py"):
        (scripts / "versions" / source.name).write_text(source.read_text())
    base = "0126"
    for newest in sorted((ROOT / "migrations" / "versions").glob("[0-9]*.py")):
        base = newest.name.split("_", 1)[0]
    (scripts / "versions" / "9001_expand.py").write_text(EXPAND.format(base=base))
    (scripts / "versions" / "9002_contract.py").write_text(CONTRACT)
    (scripts / "env.py").write_text((ROOT / "migrations" / "env.py").read_text())
    (scripts / "script.py.mako").write_text((ROOT / "migrations" / "script.py.mako").read_text())
    config = _config(db, monkeypatch)
    config.set_main_option("script_location", str(scripts))
    config.set_main_option("prepend_sys_path", str(ROOT))
    return config


def test_a_fresh_database_runs_expand_and_contract_in_one_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "fresh.db"
    command.upgrade(_chain(tmp_path, monkeypatch, db), "9002")

    with closing(sqlite3.connect(db)) as database:
        state = database.execute("SELECT state FROM data_migrations").fetchall()
        tables = {r[0] for r in database.execute("SELECT name FROM sqlite_master")}
    assert state == [("done",)]
    assert "contracted" in tables


def test_an_installation_with_rows_to_fill_stops_at_the_contract_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "used.db"
    config = _chain(tmp_path, monkeypatch, db)
    command.upgrade(config, "0126")
    with closing(sqlite3.connect(db)) as database:
        database.execute("CREATE TABLE example_rows (id INTEGER PRIMARY KEY, example_new INTEGER)")
        database.execute("INSERT INTO example_rows (id) VALUES (1)")
        database.commit()
    command.upgrade(config, "9001")

    with pytest.raises(RuntimeError, match="data_migration_pending: backfill_example"):
        command.upgrade(config, "9002")

    with closing(sqlite3.connect(db)) as database:
        assert database.execute("SELECT state FROM data_migrations").fetchall() == [("pending",)]
        database.execute("UPDATE data_migrations SET state = 'done'")
        database.commit()
    command.upgrade(config, "9002")


def test_the_guard_checks_the_data_again_when_asked_and_replaces_a_stale_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from migrations.data_migration_guard import refuse_while_pending, register_step

    db = tmp_path / "guard.db"
    command.upgrade(_config(db, monkeypatch), "0126")
    with closing(sqlite3.connect(db)) as database:
        database.execute("CREATE TABLE example_rows (id INTEGER PRIMARY KEY, example_new INTEGER)")
        database.commit()
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{db}")
    work = "SELECT 1 FROM example_rows WHERE example_new IS NULL"
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        register_step("backfill_example", work)  # no rows: done
        refuse_while_pending("backfill_example", work_exists=work)
        connection.exec_driver_sql("INSERT INTO example_rows (id) VALUES (1)")  # a rollback's row
        with pytest.raises(RuntimeError, match="data_migration_pending: backfill_example"):
            refuse_while_pending("backfill_example", work_exists=work)
        refuse_while_pending("backfill_example")  # the recorded state alone still says done
        with pytest.raises(ValueError, match="exactly one name"):
            refuse_while_pending("backfill_example", "other", work_exists=work)
        register_step("backfill_example", work)  # downgrade and upgrade again: replaced
        state = connection.exec_driver_sql("SELECT state FROM data_migrations").fetchall()
        assert state == [("pending",)]
        with pytest.raises(ValueError, match="1 to 64 characters"):
            register_step("x" * 65, work)
