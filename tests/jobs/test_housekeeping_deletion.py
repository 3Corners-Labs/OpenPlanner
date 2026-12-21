"""Housekeeping applies the organisations' deletion periods every few minutes (ADR 0149)."""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from app.adapters.db.engine import create_engine
from app.domain.deletion_round import RoundResult
from app.domain.storage import StorageLimits
from app.jobs.housekeeping import Housekeeping
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.fakes.storage import Disk
from tests.support.database import migrated_database
from tests.support.domain import NOW


@pytest.fixture
async def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(migrated_database(tmp_path, monkeypatch, "housekeeping-deletion"))
    yield engine
    await engine.dispose()


async def test_the_round_runs_every_five_minutes_and_a_failure_never_stops_housekeeping(
    engine: AsyncEngine,
) -> None:
    clock = FixedClock(NOW)
    calls: list[int] = []

    async def advance() -> RoundResult:
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("database locked")
        return (
            RoundResult(3, ("ValueError", "KeyError", "ValueError"))
            if len(calls) == 1
            else (RoundResult())
        )

    housekeeping = Housekeeping(
        engine,
        InMemoryUnitOfWork(State()),
        clock,
        StorageLimits(),
        Disk(),
        advance_purges=advance,
    )

    with capture_logs() as logs:
        for wait in (0, 4, 1, 5):
            clock.advance(timedelta(minutes=wait))
            await housekeeping.run()

    assert len(calls) == 3
    events = [
        (e["event"], e.get("bookings"), e.get("error"))
        for e in logs
        if e["event"].startswith("retention.")
    ]
    assert events == [
        ("retention.round_failed", None, "KeyError, ValueError"),
        ("retention.brought_forward", 3, None),
        ("retention.round_failed", None, "RuntimeError"),
    ]
