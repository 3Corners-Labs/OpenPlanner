"""The *Database load* part of System status (ADR 0036 point 4).

Shows what the write lock cost in the last 24 hours, for the web and the worker together, and
warns when a trigger of ADR 0036 holds: a write that gave up waiting for the lock, or the slowest
5 % of writes above ``load_p95_warn_ms``. Only counts and milliseconds are shown.

    load_view(...)  the whole part, for the System status tab
"""

from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.domain.db_load import DURATION_EDGES_MS, LoadGrade, grade
from app.domain.db_load_service import LoadService
from app.web.locale import RequestLocale


@dataclass(frozen=True)
class LoadView:
    """The *Database load* part as the template shows it.

    Attributes:
        writes: Write transactions in the last 24 hours.
        p95: How long the slowest 5 % take, as a sentence part; empty without writes.
        wait_mean: The average wait for the write lock.
        wait_max: The longest wait for the write lock.
        busy: How many writes gave up waiting.
        warning: The warning text, empty while no trigger holds.
    """

    writes: int
    p95: str
    wait_mean: str
    wait_max: str
    busy: int
    warning: str


async def load_view(request: Request, locale: RequestLocale, settings: Settings) -> LoadView:
    """Describe the last 24 hours of writes; an unreadable database counts as none."""
    _ = locale.gettext
    service: LoadService = request.app.state.load_service
    try:
        summary = await service.summary()
    except SQLAlchemyError:
        return LoadView(0, "", "", "", 0, _("admin.settings.load.unreadable"))
    state = grade(summary, settings.load_p95_warn_ms)
    warning = ""
    if state is LoadGrade.BUSY:
        warning = _("admin.settings.load.busy_warning", count=summary.busy)
    elif state is LoadGrade.SLOW:
        warning = _("admin.settings.load.slow_warning", ms=settings.load_p95_warn_ms)
    if summary.p95_ms is None and not summary.beyond_edges:
        p95 = ""
    elif summary.p95_ms is None:
        p95 = _("admin.settings.load.p95.beyond", ms=DURATION_EDGES_MS[-1])
    else:
        p95 = _("admin.settings.load.p95.value", ms=summary.p95_ms)
    return LoadView(
        summary.writes,
        p95,
        _("admin.settings.load.ms", ms=summary.wait_ms_mean),
        _("admin.settings.load.ms", ms=summary.wait_ms_max),
        summary.busy,
        warning,
    )
