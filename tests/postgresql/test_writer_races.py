"""Writers that select before they insert stay correct on PostgreSQL (ADR 0141 points 2 and 5).

Each test starts several writers at once, each on an engine of its own, through the entry point
the application uses: the job queue claims, and a credential update reads and then writes.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.crypto import SecretBox
from app.adapters.db.credentials import CredentialStore
from app.adapters.db.engine import create_engine
from app.adapters.db.jobs import SqlJobQueue
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.channels import ChannelKind
from app.domain.job_plan import JobType
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.support.domain import NOW, TEST_TOKEN_KEY, book
from tests.support.seed_rows import seed_group

WRITERS = 4


@pytest.fixture
async def engines(postgresql_url: str) -> AsyncIterator[list[AsyncEngine]]:
    """Several engines on one database, one per writer."""
    async with AsyncExitStack() as stack:
        found = []
        for _ in range(WRITERS):
            engine = create_engine(postgresql_url)
            stack.push_async_callback(engine.dispose)
            found.append(engine)
        yield found


async def test_a_due_job_is_claimed_by_exactly_one_worker(engines: list[AsyncEngine]) -> None:
    await seed_group(engines[0])
    await book(
        BookingService(
            SqlUnitOfWork(engines[0]), FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0
        )
    )
    types = {JobType.SEND_CONFIRMATION}

    claims = await asyncio.gather(
        *(SqlJobQueue(e).claim_due(NOW, types, {ChannelKind.EMAIL}) for e in engines)
    )

    assert sorted(len(claimed) for claimed in claims) == [0] * (WRITERS - 1) + [1]


async def test_concurrent_updates_of_one_credential_all_count(engines: list[AsyncEngine]) -> None:
    box = SecretBox(b"k" * 32)
    now = datetime(2026, 12, 20, tzinfo=UTC)

    def add_one(current: dict[str, int] | None) -> dict[str, int]:
        return {"count": (current or {"count": 0})["count"] + 1}

    stores = [CredentialStore(engine, box) for engine in engines]
    await asyncio.gather(*(store.update("counter", add_one, now) for store in stores))

    assert await stores[0].get("counter") == {"count": WRITERS}
