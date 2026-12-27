"""Far more new bookings than usual for one service: an alert (ADR 0160 step 1).

A bot that books from many addresses, with a new email address each time, passes every limit
that looks at the sender. What it cannot hide is the number: the service gets far more bookings
than on a normal day. The worker compares the last 24 hours with the 28 days before:

    counts per day, one query ─► usual = the median of the 28 days, from the first with bookings on
        ─► limit = the higher of ``booking_wave_minimum`` and usual x ``booking_wave_factor``
        ─► above the limit ─► system event ``booking.wave`` (failure, the alert)
        ─► at or under halfway between usual and the limit ─► one success, which ends it

The median, not the mean: an attack of some days hardly moves it, so it does not make itself
normal. Days before the first booking do not count, else a busy new service would be a wave for
two weeks; but a week always counts, else an attack on a quiet service would be usual the next
day. So both last about four days there. The alert ends halfway, not at the limit, so a number
around the limit gives one alert and not a row of them; archiving the service ends it too. It
only warns; a busy day after a campaign also raises it.

Counted is each booking of an appointment that a participant made and that held a place, also
when it was cancelled or lapsed since. A move is not a new booking, and a booking refused for
its email address held no place. Only counts and a slug leave: never who booked.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median_high

from app.domain.alerts import BOOKING_WAVE_EVENT, BOOKING_WAVE_REASON
from app.domain.authorization import Scope
from app.domain.condition_memory import GroupConditions
from app.domain.ports import Clock, UnitOfWork
from app.domain.system_log import SystemLog

DAY = timedelta(days=1)
USUAL_DAYS = 28
"""Days before the last one that say what is usual: four whole weeks, so each weekday counts as
often. Fixed, part of what *usual* means."""
LEAST_DAYS = 7
"""Days that always count, bookings or not. Fixed, part of what *usual* means."""
CHECK_EVERY = timedelta(minutes=5)
"""How often the worker counts: a fixed cadence, like the other rounds of the worker."""


@dataclass(frozen=True)
class WaveLimits:
    """When the bookings of one day are a wave.

    Attributes:
        minimum: Never at or under this many bookings in 24 hours (``booking_wave_minimum``).
        factor: Above this many times the usual number (``booking_wave_factor``).
    """

    minimum: int
    factor: int

    def limit(self, usual: int) -> int:
        """Return the number of bookings in 24 hours above which it is a wave."""
        return max(self.minimum, usual * self.factor)


def usual_day(days: Sequence[int]) -> int:
    """Return the usual number of new bookings in a day: the median of ``days``, oldest first.

    Counted from the first day with any, but always over the last ``LEAST_DAYS``.
    """
    first = next((i for i, count in enumerate(days) if count), len(days))
    return median_high(days[min(first, max(len(days) - LEAST_DAYS, 0)) :] or [0])


def is_wave(count: int, usual: int, limit: int, already: bool) -> bool:
    """Return whether ``count`` is a wave.

    One that is ``already`` open ends halfway between ``usual`` and ``limit``.
    """
    return count * 2 > usual + limit if already else count > limit


def day_edges(now: datetime) -> list[datetime]:
    """Return the edges of the counted days, oldest first; the last day ends at ``now``."""
    return [now - DAY * back for back in range(USUAL_DAYS + 1, -1, -1)]


class BookingWaveWatch:
    """Records, per service, when a wave of bookings starts and when it is over.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        system_log: Where the events go.
        limits: The limits of an organisation (by slug), read at every check.
        reported: Returns the service slugs with an open ``booking.wave`` alert, read once at
            start, so a restarted worker continues from them.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        system_log: SystemLog,
        limits: Callable[[str], WaveLimits],
        reported: Callable[[], Awaitable[set[str]]],
    ) -> None:
        """Start without memory; the first ``check`` reads the open alerts."""
        self._uow = uow
        self._clock = clock
        self._limits = limits
        self._waves = GroupConditions(system_log, BOOKING_WAVE_EVENT, BOOKING_WAVE_REASON, reported)
        self._checked_at: datetime | None = None

    async def check(self) -> list[str]:
        """Count when a check is due and record each change; return the slugs that changed."""
        now = self._clock.now()
        if self._checked_at is not None and now - self._checked_at < CHECK_EVERY:
            return []
        self._checked_at = now
        async with self._uow.read() as tx:
            groups = await tx.list_groups(Scope(everything=True))
            archived = await tx.list_groups(Scope(everything=True), archived=True)
            counts = await tx.count_new_bookings(day_edges(now))
        changed = []
        for summary in groups:
            slug = summary.group.slug
            days: Sequence[int] = counts.get(summary.group.id, [0])
            count, usual = days[-1], usual_day(days[:-1])
            limit = self._limits(summary.organisation_slug).limit(usual)
            wave = is_wave(count, usual, limit, await self._waves.is_open(slug))
            if await self._waves.observe(slug, wave, f"count:{count},usual:{usual}"):
                changed.append(slug)
        for summary in archived:  # takes no bookings any more, so its wave is over
            if await self._waves.observe(summary.group.slug, False, "count:0,usual:0"):
                changed.append(summary.group.slug)
        await self._waves.keep(g.group.slug for g in groups)
        return changed
