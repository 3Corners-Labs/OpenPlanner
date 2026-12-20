"""What the week card of a staffing page needs, the same for a service and for a pool.

``_week.html`` draws the blocks of a week. It takes everything from the four names this module
returns, so the two tabs cannot drift apart (ADR 0122 step 4):

* ``week``: the days and their blocks;
* ``staffing_base``: the address the block actions (change, split, remove, add) live under;
* ``week_zone``: the name of the time zone the blocks are read in, said on the card, because a
  block is a local time and moves in absolute time when the zone changes;
* ``gap_notice``: the next day the clocks go forward in that zone, when a block of that day
  touches the hour that does not exist (``domain.dst_gap``); ``None`` when none does.
"""

from collections.abc import Callable, Sequence
from zoneinfo import ZoneInfo

from fastapi import Request

from app.admin.staffing_views import clock_text, week
from app.domain.dst_gap import next_gap, touched_windows
from app.domain.ports import Clock
from app.domain.scheduling import ScheduleOverride, ScheduleRule
from app.i18n.dates import format_day, format_time_of_day
from app.web.locale import RequestLocale


def _gap_notice(
    request: Request,
    locale: RequestLocale,
    zone: ZoneInfo,
    rules: Sequence[ScheduleRule],
    overrides: Sequence[ScheduleOverride],
) -> str | None:
    """Return the sentence about the missing hour of the next spring change, or ``None``.

    It names the change and the blocks of that day that touch it, and says what happens to
    them. Nothing is said when no block touches the missing hour: the change then changes nothing.
    """
    clock: Clock = request.app.state.clock
    gap = next_gap(zone, clock.now().astimezone(zone).date())
    if gap is None:
        return None
    touched = touched_windows(gap, rules, overrides)
    if not touched:
        return None
    return locale.gettext(
        "admin.hours.gap_notice",
        day=format_day(gap.day, locale.code),
        zone=zone.key,
        starts=format_time_of_day(gap.starts, locale.code),
        ends=format_time_of_day(gap.ends, locale.code),
        blocks=", ".join(clock_text(window, locale.code) for window in touched),
    )


def week_card(
    request: Request,
    locale: RequestLocale,
    *,
    base: str,
    zone: ZoneInfo | None,
    rules: Sequence[ScheduleRule],
    overrides: Sequence[ScheduleOverride],
    version: Callable[[ScheduleRule], str] | None = None,
) -> dict[str, object]:
    """Return the template variables of the week card at ``base``, for a zone or none yet."""
    return {
        "week": week(rules, locale, version),
        "staffing_base": base,
        "week_zone": zone.key if zone else None,
        "gap_notice": _gap_notice(request, locale, zone, rules, overrides) if zone else None,
    }
