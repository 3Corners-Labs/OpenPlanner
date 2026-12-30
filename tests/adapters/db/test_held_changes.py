"""What a held change holds is sealed in the database, and gone once it is over (ADR 0162)."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.crypto import SecretBox
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.held_changes import (
    ApprovalMode,
    HeldChange,
    HeldKind,
    HeldRequest,
    HeldState,
    Line,
)
from tests.support.domain import NOW

REQUEST = HeldRequest(
    "/admin/logging/1",
    "secret=geheim",
    (Line("l", "nu", "eerst"), Line("s", secret=True)),
    b"\x00geheim",
    passphrase=True,
)
CHANGE = HeldChange(
    None,
    HeldKind.LOG_DESTINATION_UPDATE,
    "demo",
    ApprovalMode.ONE_ADMINISTRATOR,
    timedelta(hours=24),
    "sub-super",
    NOW,
    "salt",
    "f" * 64,
    request=REQUEST,
)


@pytest.fixture
def uow(engine: AsyncEngine) -> SqlUnitOfWork:
    return SqlUnitOfWork(engine, SecretBox(b"k" * 32))


async def _raw(engine: AsyncEngine) -> str:
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT * FROM held_changes"))
        return repr(rows.all())


async def test_a_change_round_trips_and_its_request_is_sealed(
    uow: SqlUnitOfWork, engine: AsyncEngine
) -> None:
    async with uow.locked() as tx:
        stored = replace(CHANGE, id=await tx.add_held_change(CHANGE))
        later = replace(CHANGE, token_hash="e" * 64)
        second = await tx.add_held_change(later)

    async with uow.read() as tx:
        assert await tx.held_change(stored.id or 0) == stored
        assert await tx.held_change_by_token("f" * 64) == stored
        assert await tx.held_change_by_token("0" * 64) is None
        assert [c.id for c in await tx.held_changes()] == [second, stored.id]
    assert "geheim" not in await _raw(engine)


async def test_the_state_is_saved_and_a_closed_change_holds_nothing(
    uow: SqlUnitOfWork, engine: AsyncEngine
) -> None:
    async with uow.locked() as tx:
        stored = replace(CHANGE, id=await tx.add_held_change(CHANGE))
        told = replace(
            stored, told=(3, 7), told_at=NOW, tries=2, tell_at=NOW, approved_at=NOW,
            state=HeldState.APPROVED,
        )  # fmt: skip
        await tx.save_held_change(told)
        assert await tx.held_change(stored.id or 0) == told
        await tx.save_held_change(told.closed(HeldState.STOPPED, NOW))

    async with uow.read() as tx:
        over = await tx.held_change(stored.id or 0)
    assert over is not None
    assert (over.state, over.request) == (HeldState.STOPPED, None)
    async with engine.connect() as connection:
        sealed = await connection.execute(text("SELECT request_ciphertext FROM held_changes"))
        assert sealed.scalar_one() is None
    async with uow.locked() as tx:
        await tx.delete_held_change(stored.id or 0)
        assert await tx.held_changes() == []


async def test_a_request_no_key_opens_reads_as_gone_and_is_not_overwritten(
    uow: SqlUnitOfWork, engine: AsyncEngine
) -> None:
    async with uow.locked() as tx:
        change_id = await tx.add_held_change(CHANGE)

    async with SqlUnitOfWork(engine, SecretBox(b"x" * 32)).locked() as tx:
        unreadable = await tx.held_change(change_id)
        assert unreadable is not None
        assert unreadable.request is None
        await tx.save_held_change(replace(unreadable, tries=1))

    async with uow.read() as tx:
        readable = await tx.held_change(change_id)
    assert readable is not None
    assert readable.request == REQUEST


async def test_without_a_key_nothing_is_stored(engine: AsyncEngine) -> None:
    async with SqlUnitOfWork(engine).locked() as tx:
        with pytest.raises(RuntimeError):
            await tx.add_held_change(CHANGE)
