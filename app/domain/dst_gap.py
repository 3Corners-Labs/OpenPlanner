"""The hour that does not exist when the clocks go forward, and the blocks that touch it.

A weekly block is a local time (``TimeWindow``). On the day the clocks of a zone go forward an
hour of local time is missing, and ``pool_staffing`` and ``availability`` read a block that
touches it in a fixed way: a block that *ends* in the missing hour ends at the change, a block
that *starts* in it starts when the hour is over, a block wholly inside it does not take place
(ADR 0122 point 1). This module finds the next such day of a zone and the blocks of that day
that touch it, so a screen can say so in words before it surprises anyone.

Pure functions; the caller supplies today, the zone and the blocks.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.domain.scheduling import ScheduleOverride, ScheduleRule, TimeWindow, windows_on

HORIZON_DAYS = 366
"""How far ahead the next change is looked for: one whole year always holds one, where it exists."""

_STEP = timedelta(minutes=1)
"""Zones shift by 30 or 60 minutes at a minute boundary; a minute step finds the change exactly."""


@dataclass(frozen=True)
class DstGap:
    """The local times that do not exist on one day.

    Attributes:
        day: The local date of the change.
        starts: First local time that is missing (the clock jumps from here ...).
        ends: ... to this local time, which is the first one that exists again.
    """

    day: date
    starts: time
    ends: time

    def touches(self, window: TimeWindow) -> bool:
        """Return whether ``window`` opens or ends inside the missing time or spans it."""
        return window.opens < self.ends and window.closes > self.starts


def next_gap(zone: ZoneInfo, today: date, horizon_days: int = HORIZON_DAYS) -> DstGap | None:
    """Return the first day from ``today`` on, within ``horizon_days``, whose clock jumps forward.

    A change that sets the clock back repeats an hour instead of removing one and is no gap. A
    zone without daylight saving time returns ``None``. The change must lie within one local
    day; the rare zone that skips a whole day gets no notice.
    """
    for offset in range(horizon_days):
        day = today + timedelta(days=offset)
        found = _gap_on(zone, day)
        if found is not None:
            return found
    return None


def _gap_on(zone: ZoneInfo, day: date) -> DstGap | None:
    """Return the gap of ``day`` in ``zone``, or ``None`` when the clock does not jump forward."""
    first = datetime(day.year, day.month, day.day, tzinfo=zone)
    # Start one step before local midnight: a zone that jumps at 00:00 has no midnight that day,
    # and the instant ``first`` stands for is then the change itself, with the new offset.
    moment = first.astimezone(UTC) - _STEP
    last = (first + timedelta(days=1)).astimezone(UTC)
    before = moment.astimezone(zone).utcoffset()
    if before is None or last.astimezone(zone).utcoffset() == before:
        return None
    while moment < last:
        moment += _STEP
        after = moment.astimezone(zone).utcoffset()
        if after is None or after == before:
            continue
        start = (moment + before).replace(tzinfo=None)
        stop = (moment + after).replace(tzinfo=None)
        if after < before or start.date() != stop.date():
            return None
        return DstGap(start.date(), start.time(), stop.time())
    return None


def touched_windows(
    gap: DstGap, rules: Iterable[ScheduleRule], overrides: Iterable[ScheduleOverride]
) -> list[TimeWindow]:
    """Return the blocks that take place on the gap's day and touch the missing time.

    An exception on that date replaces the weekly blocks, as everywhere else.
    """
    return [w for w in windows_on(gap.day, rules, overrides) if gap.touches(w)]
