"""The write lock on PostgreSQL: one advisory lock for every writer (ADR 0143 point 2).

SQLite takes its write lock with ``BEGIN IMMEDIATE`` (``app.adapters.db.engine``). PostgreSQL has no
such thing, so every writer takes one advisory lock for the length of its transaction. Writers stay
serialised database-wide, whatever process or host they run on, and the many select-then-insert
pre-checks that rely on that keep working. The transaction's limits are set first.
"""

from time import perf_counter

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.db.engine import database_limits
from app.domain.database_url import POSTGRESQL

ADVISORY_NAMESPACE = 0x4F50
"""First key of the PostgreSQL advisory lock (``OP``): a second guard next to the database of its
own, so another application's lock can never be the same one. Fixed: every process must agree."""

ADVISORY_WRITE_KEY = 1
"""Second key of the one write lock (ADR 0143 point 2). Fixed for the same reason."""

LOCK_TIMEOUT_STATE = "55P03"
"""SQLSTATE of ``lock_not_available``: what ``lock_timeout`` raises."""


def is_lock_timeout(exc: DBAPIError) -> bool:
    """Return whether the database gave up waiting for the write lock."""
    if getattr(exc.orig, "sqlstate", None) == LOCK_TIMEOUT_STATE:
        return True
    message = str(exc.orig).lower()
    return "database is locked" in message or "database is busy" in message


def is_postgresql(engine: AsyncEngine) -> bool:
    """Return whether ``engine`` talks to PostgreSQL."""
    return engine.dialect.name == POSTGRESQL


async def apply_limits(session: AsyncSession) -> None:
    """Set the limits in force for this transaction only (``DATABASE_*`` settings, live).

    Writers and readers alike, so a change in the portal reaches both at once.
    """
    limits = database_limits()
    # A wait for the lock never outlasts the statement limit, so the busy refusal (55P03) comes
    # first and is not hidden behind a cancelled statement (57014).
    lock_ms = min(limits.lock_timeout_ms, limits.statement_timeout_s * 1000)
    await session.execute(
        text(
            "SELECT set_config('lock_timeout', :lock, true), "
            "set_config('statement_timeout', :statement, true), "
            "set_config('idle_in_transaction_session_timeout', :idle, true)"
        ),
        {
            "lock": str(lock_ms),
            "statement": str(limits.statement_timeout_s * 1000),
            "idle": str(limits.idle_in_transaction_timeout_s * 1000),
        },
    )


async def take_write_lock(session: AsyncSession) -> float:
    """Take the PostgreSQL write lock for this transaction; return how long it waited (seconds).

    The transaction's limits are set first; ``lock_timeout`` then bounds the wait for the
    advisory lock, which the end of the transaction releases, commit or rollback alike.
    """
    await apply_limits(session)
    started = perf_counter()
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, :key)"),
        {"namespace": ADVISORY_NAMESPACE, "key": ADVISORY_WRITE_KEY},
    )
    return perf_counter() - started
