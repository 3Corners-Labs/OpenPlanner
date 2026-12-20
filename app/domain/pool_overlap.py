"""Who holds a shortfall, and where a service's own staffing overlaps a pool's (ADR 0122).

Two reads for the staffing page of a counted pool, both pure:

    shares_at     the services whose places make up one shortfall, counted per service
    overlaps      the weekdays on which a service that draws on the pool has staffing of its
                  own at the same time as the pool (decision P5: a warning, never a block)

The system counts people, it does not know them (ADR 0122 point 7), so a service that has its own
staffing beside a flow on the pool may be counting the same person twice. ``overlaps`` lists what
the system can see of that, from the weekly blocks of both schedules; it proves nothing and
blocks nothing. ``shares_at`` says whose appointments a shortfall consists of, counts only.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.domain.pool_accounting import Commitment, Shortfall, one_per_key
from app.domain.pool_staffing import PoolStaffing, window_span
from app.domain.scheduling import ScheduleRule

_WEEK = 7
_MARGIN = timedelta(days=2)
"""Days of a service's schedule read either side of the pool's week: two zones differ by at most
26 hours, so a service's local date can lie two days off the pool's."""


@dataclass(frozen=True)
class ServiceShare:
    """How many of the places in one shortfall a service holds.

    Attributes:
        group_id: The service, ``None`` for places that belong to no service booking (work
            without an appointment).
        count: Places held at the start of the shortfall; at least 1.
    """

    group_id: int | None
    count: int


def shares_at(shortfall: Shortfall, commitments: Iterable[Commitment]) -> tuple[ServiceShare, ...]:
    """Return who holds the places at the start of ``shortfall``, most places first.

    A shortfall is a stretch with the same units and the same load throughout, so the load is
    the number of commitments in force at its start; the shares add up to it. A service with
    equal counts comes in order of its id and the places without a service last. A place
    belongs to the service of any commitment with its key, so an appointment that has started
    (its occupation replaces the booking's hold, and has no service) stays with its service.
    """
    every = list(commitments)
    owners = {c.key: c.group_id for c in every if c.group_id is not None}
    held = Counter(
        owners.get(c.key) for c in one_per_key(every) if c.start <= shortfall.start < c.until
    )
    return tuple(
        ServiceShare(group, count)
        for group, count in sorted(
            held.items(), key=lambda item: (-item[1], item[0] is None, item[0] or 0)
        )
    )


@dataclass(frozen=True)
class OwnStaffing:
    """A service's weekly blocks and the time zone they are read in."""

    group_id: int
    timezone: ZoneInfo
    rules: tuple[ScheduleRule, ...]


@dataclass(frozen=True, order=True)
class ServiceOverlap:
    """A stretch of one weekday in which a service staffs itself while the pool is staffed.

    Attributes:
        weekday: 0 (Monday) to 6, in the pool's time zone.
        opens: Local start in the pool's time zone.
        closes: Local end in the pool's time zone; after ``opens``.
        group_id: The service.
    """

    weekday: int
    opens: time
    closes: time
    group_id: int


def _spans(
    rules: Iterable[ScheduleRule], zone: ZoneInfo, first: date, days: int
) -> list[tuple[datetime, datetime]]:
    """Return the staffed blocks of ``rules`` on ``days`` days from ``first`` as UTC intervals."""
    found: list[tuple[datetime, datetime]] = []
    for offset in range(days):
        day = first + timedelta(days=offset)
        for rule in rules:
            if rule.window.staffed and rule.applies_on(day):
                found.append(window_span(day, rule.window, zone))
    return found


def overlaps(
    pool: PoolStaffing, services: Iterable[OwnStaffing], today: date
) -> tuple[ServiceOverlap, ...]:
    """Return where the weekly blocks of each service meet the pool's, one row per stretch.

    The blocks of both sides are put on the same days as UTC intervals: the pool's for the week
    from ``today`` in its zone, the service's for two days before to two days after that week in
    its own. A service in another time zone is compared on the clock, not on the weekday. A block
    with no units and a block no longer in force are left out; exceptions and holidays are not
    looked at, because the list answers where the plans meet, not what happens on one date.
    """
    zone = pool.timezone
    mine = _spans(pool.rules, zone, today, _WEEK)
    found: set[ServiceOverlap] = set()
    for service in services:
        theirs = _spans(service.rules, service.timezone, today - _MARGIN, _WEEK + 2 * _MARGIN.days)
        for start, end in mine:
            for other_start, other_end in theirs:
                lower = max(start, other_start)
                upper = min(end, other_end)
                if lower < upper:
                    local = lower.astimezone(zone)
                    found.add(
                        ServiceOverlap(
                            local.weekday(),
                            local.time(),
                            upper.astimezone(zone).time(),
                            service.group_id,
                        )
                    )
    return tuple(sorted(found))
