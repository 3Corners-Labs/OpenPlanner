"""Housekeeping lets go of replaced platform suffixes nobody carries, hourly (ADR 0106 point 10)."""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from app.adapters.db.engine import create_engine
from app.domain.storage import StorageLimits
from app.jobs.housekeeping import SUFFIXES_EVERY, Housekeeping
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.fakes.storage import Disk
from tests.support.database import migrated_database
from tests.support.domain import NOW


@pytest.fixture
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    return migrated_database(tmp_path, monkeypatch, "housekeeping-suffixes")


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    yield engine
    await engine.dispose()


class Releaser:
    """Counts how often housekeeping asked to release suffixes; fails on demand."""

    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    async def __call__(self) -> int:
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider down")
        return 1


def _housekeeping(engine: AsyncEngine, clock: FixedClock, releaser: Releaser) -> Housekeeping:
    return Housekeeping(
        engine,
        InMemoryUnitOfWork(State()),
        clock,
        StorageLimits(),
        Disk(),
        release_suffixes=releaser,
    )


async def test_suffixes_are_released_once_an_hour(engine: AsyncEngine) -> None:
    clock, releaser = FixedClock(NOW), Releaser()
    housekeeping = _housekeeping(engine, clock, releaser)

    with capture_logs() as logs:
        await housekeeping.run()
        clock.advance(SUFFIXES_EVERY - timedelta(minutes=1))
        await housekeeping.run()
        clock.advance(timedelta(minutes=1))
        await housekeeping.run()

    assert releaser.calls == 2
    assert [e["suffixes"] for e in logs if e["event"] == "login.suffixes_released"] == [1, 1]


async def test_a_failure_is_logged_by_its_type_only_and_the_loop_goes_on(
    engine: AsyncEngine,
) -> None:
    clock, releaser = FixedClock(NOW), Releaser()
    releaser.fail = True

    with capture_logs() as logs:
        await _housekeeping(engine, clock, releaser).run()

    failed = [e for e in logs if e["event"] == "login.suffixes_release_failed"]
    assert [e["error"] for e in failed] == ["RuntimeError"]
    assert "provider down" not in repr(logs)
