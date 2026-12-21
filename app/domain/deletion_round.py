"""The deletion round: personal data goes at the organisation's period (ADR 0149).

Every plan puts a booking's ``purge_pii`` job at the longest period an organisation may choose
(``job_plan.PURGE_AFTER``). The organisation's own period (``personal_data_retention_hours``,
class D) can only be shorter. This round applies it: it brings the planned purge forward to now
once the booking's purge moment under the setting of this minute has passed.

    booking past ``purge_moment``? ─► its purge is still planned for later?
                                    ─► nothing else is left to do for it? ─► purge planned now

So there is one deletion, the job, with its retries, its event and its place in the booking's
job list, and a changed setting holds for bookings made before the change. Without this round the
data still goes at the longest period, and the nightly sweep is the net under both.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass

from app.domain.job_plan import JobStatus, JobType
from app.domain.ports import Clock, UnitOfWork
from app.domain.purge import move_purge
from app.domain.retention import (
    DueBooking,
    candidates_before,
    has_open_work,
    is_unchanged,
    purge_moment,
)
from app.domain.retention_limits import RetentionLimitsOf
from app.domain.tunable import value_of


@dataclass(frozen=True)
class RoundResult:
    """What one round did.

    Attributes:
        moved: Bookings whose purge is now due.
        errors: The type name of the error of every booking that failed; their purge stays where
            it was planned.
    """

    moved: int = 0
    errors: tuple[str, ...] = ()


class DeletionRound:
    """Brings the purge of a booking forward when its organisation's period is over.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        limits_of: Each organisation's retention limits, read live.
        handled: The job types this worker runs now: the work a deletion waits for.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        limits_of: RetentionLimitsOf,
        handled: Collection[JobType] | Callable[[], Collection[JobType]],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._limits_of = limits_of
        self._handled = handled

    async def run(self) -> RoundResult:
        """Bring every purge forward that is due by now; one failure never stops the others."""
        now = self._clock.now()
        async with self._uow.read() as tx:
            found = await tx.due_for_purge(candidates_before(now))
        due = [
            d
            for d in found
            if purge_moment(d.candidate, self._limits_of(d.candidate.organisation_id)) <= now
        ]
        moved = 0
        errors: list[str] = []
        for booking in due:
            try:
                moved += await self._bring_forward(booking)
            except Exception as exc:  # one booking must not hold up another organisation's
                errors.append(type(exc).__name__)
        return RoundResult(moved, tuple(errors))

    async def _bring_forward(self, due: DueBooking) -> bool:
        """Plan the booking's purge for now, unless it is due already or work comes first.

        Only a purge that was never tried moves. One that waits for a retry keeps its place and
        its count of attempts, and one that ran out of them is the sweep's: planning either again
        here would try it without end and never report it as failed.
        """
        now = self._clock.now()
        async with self._uow.locked() as tx:
            booking = await tx.get_booking(due.booking_id)
            jobs = await tx.get_booking_jobs(due.booking_id)
            planned = any(
                j.type is JobType.PURGE_PII
                and j.status is JobStatus.PENDING
                and j.attempts == 0
                and j.run_at > now
                for j in jobs
            )
            if (
                not planned
                or has_open_work(jobs, value_of(self._handled))
                or not is_unchanged(booking, due.candidate)
            ):
                return False
            await move_purge(tx, due.booking_id, now)
        return True
