"""The deletion round and the worker's purge against SQLite, per organisation (ADR 0149)."""

from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.db.models import BookingRow, JobRow
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.deletion_round import DeletionRound, RoundResult
from app.domain.job_plan import PURGE_AFTER, JobType
from app.domain.retention_limits import RetentionLimits
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.support.domain import NOW, SLOT_0900, SLOT_0930, TEST_TOKEN_KEY, book, retention_limits
from tests.support.seed_rows import seed_group


async def _purge_times(engine: AsyncEngine) -> list[tuple[str, object]]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            select(JobRow.status, JobRow.run_at).where(JobRow.type == JobType.PURGE_PII.value)
        )
        return [(status, run_at) for status, run_at in rows]


async def test_only_the_organisation_that_chose_a_shorter_period_is_deleted_sooner(
    engine: AsyncEngine,
) -> None:
    group_id = await seed_group(engine)
    clock = FixedClock(NOW)
    uow = SqlUnitOfWork(engine)
    service = BookingService(uow, clock, TEST_TOKEN_KEY, treatment_buffer=0)
    booking = (await book(service, SLOT_0900)).booking
    async with uow.locked() as tx:  # the worker did everything but the purge
        group = await tx.get_group_by_id(group_id)
        assert group is not None
        await tx.delete_pending_jobs(booking.id or 0, set(JobType) - {JobType.PURGE_PII})
    clock.advance(SLOT_0930 - NOW + timedelta(hours=1, minutes=5))

    def limits(chose_an_hour: int) -> Callable[[int], RetentionLimits]:
        return lambda organisation: retention_limits(1 if organisation == chose_an_hour else 24)

    unchanged = DeletionRound(uow, clock, limits(group.organisation_id + 1), frozenset(JobType))
    assert await unchanged.run() == RoundResult()
    assert await _purge_times(engine) == [("pending", SLOT_0930 + PURGE_AFTER)]

    sooner = DeletionRound(uow, clock, limits(group.organisation_id), frozenset(JobType))
    assert await sooner.run() == RoundResult(1)
    assert await _purge_times(engine) == [("pending", clock.now())]
    async with AsyncSession(engine) as session:
        assert (await session.scalars(select(BookingRow.email))).one()  # the job deletes, not this


async def test_a_purge_that_waits_for_a_retry_keeps_its_attempts(engine: AsyncEngine) -> None:
    """Moving it would start the count again, and a purge that keeps failing never be reported."""
    await seed_group(engine)
    clock = FixedClock(NOW)
    uow = SqlUnitOfWork(engine)
    service = BookingService(uow, clock, TEST_TOKEN_KEY, treatment_buffer=0)
    booking = (await book(service, SLOT_0900)).booking
    async with uow.locked() as tx:
        await tx.delete_pending_jobs(booking.id or 0, set(JobType) - {JobType.PURGE_PII})
    clock.advance(SLOT_0930 - NOW + timedelta(hours=2))
    retry_at = clock.now() + timedelta(minutes=15)
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(update(JobRow).values(attempts=3, run_at=retry_at))

    everything = frozenset(JobType)
    result = await DeletionRound(uow, clock, lambda _org: retention_limits(1), everything).run()

    assert result == RoundResult()
    async with AsyncSession(engine) as session:
        assert (await session.execute(select(JobRow.attempts, JobRow.run_at))).all() == [
            (3, retry_at)
        ]
