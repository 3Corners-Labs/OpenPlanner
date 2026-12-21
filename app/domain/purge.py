"""Purging a booking in a transaction: what the adapter stores and what follows (ADR 0102, 0123).

The adapter's ``purge_personal_data`` only stores. This module is the one place that decides what
a purge adds (``retention.jobs_after_purge``) and what it must leave pending
(``job_plan.OUTLIVES_PURGE``); the ``purge_pii`` job and the sweep both call it.
"""

from datetime import datetime

from app.domain.job_plan import OUTLIVES_PURGE, JobType, plan_purge
from app.domain.ports import Transaction
from app.domain.retention import DueBooking, is_unchanged, jobs_after_purge


async def purge_booking(tx: Transaction, booking_id: int, now: datetime) -> None:
    """Purge a booking's personal data and add what follows, in the caller's transaction.

    The one entry the ``purge_pii`` job and the sweep use: the adapter only stores
    (``purge_personal_data``), this decides what follows (``jobs_after_purge``). What the purge
    must not delete is ``OUTLIVES_PURGE``.
    """
    booking = await tx.get_booking(booking_id)
    await tx.purge_personal_data(booking_id, now)
    await tx.add_jobs(booking_id, jobs_after_purge(booking, now))


async def delete_jobs_of_purged(tx: Transaction, booking_id: int) -> None:
    """Delete every pending job of a purged booking except the ones that outlive the purge."""
    await tx.delete_pending_jobs(booking_id, set(JobType) - OUTLIVES_PURGE)


async def is_still_due(tx: Transaction, due: DueBooking) -> bool:
    """Return whether nothing moved the booking's purge moment since ``due`` was read.

    The sweep and the deletion round read their candidates first and lock each booking later;
    both ask this under the lock.
    """
    booking = await tx.get_booking(due.booking_id)
    closure = None
    if booking is not None and booking.closure_id is not None:
        closure = await tx.get_closure(booking.closure_id)
    return is_unchanged(booking, closure.ends_at if closure else None, due.candidate)


async def move_purge(tx: Transaction, booking_id: int, at: datetime) -> None:
    """Plan the booking's purge for ``at`` instead of the moment it is planned for now."""
    await tx.delete_pending_jobs(booking_id, {JobType.PURGE_PII})
    await tx.add_jobs(booking_id, plan_purge(at))
