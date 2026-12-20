"""Hold SQLite's write lock on a connection of its own, to make other writers wait."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.engine import BEGIN_MODE_OPTION


@asynccontextmanager
async def hold_write_lock(engine: AsyncEngine) -> AsyncIterator[None]:
    """Hold SQLite's write lock on a separate connection for the duration of the block."""
    async with engine.connect() as raw:
        conn = await raw.execution_options(**{BEGIN_MODE_OPTION: "IMMEDIATE"})
        await conn.begin()
        await conn.exec_driver_sql("SELECT 1")
        yield
        await conn.rollback()
