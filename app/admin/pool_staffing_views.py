"""What the staffing pages of a counted pool show of its shortfalls and its time zone (ADR 0122).

View models and the time-zone field of the pages in ``app.admin.pool_staffing_routes``. The
blocks and exceptions themselves are shown by ``app.admin.staffing_views``, which a service's
staffing tab uses as well.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.admin.forms import Field, FormData
from app.admin.timezones import DEFAULT_TIMEZONE, timezone_options
from app.domain.capacity import MAX_WAITING
from app.domain.pool_accounting import Shortfall
from app.domain.pool_overlap import ServiceOverlap, ServiceShare
from app.i18n.dates import format_clock, format_day_short, format_time_of_day, weekday_names
from app.web.locale import RequestLocale

TIMEZONE_FIELD = "timezone"
"""The name and id of the time-zone select, where an error about it links to."""


@dataclass(frozen=True)
class ShortfallRow:
    """One stretch where more places are held than people are counted, as a sentence.

    ``holders`` says whose places they are, counts per service; empty when no booking holds one.
    """

    text: str
    holders: str = ""


@dataclass(frozen=True)
class ShortfallList:
    """The shortfalls to show: the first ones as sentences and how many more there are."""

    rows: tuple[ShortfallRow, ...]
    more: int


def _moment(moment: datetime, zone: ZoneInfo, locale: str) -> str:
    """Return the day and clock time of ``moment`` in the pool's zone, e.g. ``12 nov 10:00``."""
    day = format_day_short(moment.astimezone(zone).date(), locale)
    return f"{day} {format_clock(moment, zone, locale)}"


def _when(item: Shortfall, zone: ZoneInfo, locale: str) -> str:
    """Return a shortfall's stretch: ``12 nov 10:00–10:30``, or both days when it spans two."""
    start = _moment(item.start, zone, locale)
    if item.start.astimezone(zone).date() == item.end.astimezone(zone).date():
        return f"{start}–{format_clock(item.end, zone, locale)}"
    return f"{start} – {_moment(item.end, zone, locale)}"


def _service_name(services: Mapping[int, str], group_id: int, locale: RequestLocale) -> str:
    """Return the name of a service, or a phrase for one the page may not name."""
    return services.get(group_id) or locale.gettext("admin.pool_staffing.holder_unknown")


def _holders(
    shares: tuple[ServiceShare, ...], services: Mapping[int, str], locale: RequestLocale
) -> str:
    """Return who holds the places of a shortfall: ``Service A: 2, Service B: 1``."""
    _ = locale.gettext
    return ", ".join(
        _(
            "admin.pool_staffing.holder_item",
            service=_("admin.pool_staffing.holder_without_appointment")
            if share.group_id is None
            else _service_name(services, share.group_id, locale),
            count=share.count,
        )
        for share in shares
    )


def shortfall_list(
    found: tuple[Shortfall, ...],
    total: int,
    zone_name: str,
    locale: RequestLocale,
    shares: tuple[tuple[ServiceShare, ...], ...],
    services: Mapping[int, str],
) -> ShortfallList:
    """Turn the pool's listed shortfalls into sentences in the pool's time zone.

    ``total`` is how many there are in all; the page model carries only the first ones.
    ``shares`` has one entry per listed shortfall, in the same order, and ``services`` names the
    services in them.
    """
    _ = locale.gettext
    zone = ZoneInfo(zone_name)
    rows = [
        ShortfallRow(
            _(
                "admin.pool_staffing.shortfall_row",
                when=_when(item, zone, locale.code),
                units=item.units,
                load=item.load,
            ),
            _(
                "admin.pool_staffing.shortfall_holders",
                holders=_holders(held, services, locale),
            )
            if held
            else "",
        )
        for item, held in zip(found, shares, strict=True)
    ]
    return ShortfallList(tuple(rows), max(0, total - len(found)))


def overlap_list(
    found: tuple[ServiceOverlap, ...], services: Mapping[int, str], locale: RequestLocale
) -> tuple[str, ...]:
    """Turn the overlaps of services' own staffing with the pool into one sentence each."""
    _ = locale.gettext
    days = weekday_names(locale.code)
    return tuple(
        _(
            "admin.pool_staffing.overlap_row",
            service=_service_name(services, item.group_id, locale),
            weekday=days[item.weekday],
            opens=format_time_of_day(item.opens, locale.code),
            closes=format_time_of_day(item.closes, locale.code),
        )
        for item in found
    )


def timezone_field(form: FormData, locale: RequestLocale, stored: str | None) -> Field:
    """Return the time-zone select: the submitted zone, else the stored one, else the default."""
    _ = locale.gettext
    zone = form.text(TIMEZONE_FIELD) or stored or DEFAULT_TIMEZONE
    return Field(
        TIMEZONE_FIELD,
        _("admin.field.timezone"),
        "select",
        zone,
        hint=_("admin.pool_staffing.timezone_hint"),
        error=form.error_for(TIMEZONE_FIELD),
        options=timezone_options(zone),
    )


MAX_WAITING_FIELD = "max_waiting"


def max_waiting_field(form: FormData, locale: RequestLocale, stored: int | None) -> Field:
    """Return the waiting-limit input: the submitted value, else the stored one; empty is none.

    How many people without an appointment may wait for the pool at once (ADR 0121 step 7).
    """
    _ = locale.gettext
    submitted = form.text(MAX_WAITING_FIELD)
    value = submitted if submitted or form.errors else str(stored or "")
    return Field(
        MAX_WAITING_FIELD,
        _("admin.pool_staffing.max_waiting"),
        "number",
        value,
        hint=_("admin.pool_staffing.max_waiting_hint"),
        error=form.error_for(MAX_WAITING_FIELD),
        attributes={"min": "1", "max": str(MAX_WAITING), "step": "1", "inputmode": "numeric"},
    )
