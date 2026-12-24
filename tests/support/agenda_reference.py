"""The agenda overview's figures computed the old way, one group at a time: a test reference.

``AgendaService`` reads every group in scope in a fixed number of queries; these functions read
each group on its own, as the service did before, so a test can compare the two on the same data.
"""

from collections.abc import Callable
from datetime import datetime

from app.domain.agenda import first_shortfall
from app.domain.agenda_service import ShortfallSummary, agenda_days
from app.domain.authorization import Permission, Principal, scope_for
from app.domain.availability import utc_bounds
from app.domain.ports import UnitOfWork
from app.domain.tunable import value_for


async def counts_today_per_group(
    uow: UnitOfWork, principal: Principal, now: datetime
) -> dict[str, int]:
    """Return today's confirmed bookings per group in scope, one query per group."""
    async with uow.read() as tx:
        groups = await tx.list_groups(scope_for(principal, Permission.BOOKINGS_VIEW))
        counts = {}
        for summary in groups:
            today = summary.group.today(now)
            lower, upper = utc_bounds(summary.group, today, today)
            found = await tx.find_confirmed_bookings(
                summary.group.id, lower, upper, include_pool=True
            )
            counts[summary.group.slug] = len(found)
        return counts


async def summaries_per_group(
    uow: UnitOfWork,
    principal: Principal,
    now: datetime,
    horizon_days: int | Callable[[int], int],
) -> dict[str, ShortfallSummary]:
    """Return the shortfall summary of every group in scope, about ten queries per group."""
    async with uow.read() as tx:
        groups = await tx.list_groups(scope_for(principal, Permission.BOOKINGS_VIEW))
        summaries = {}
        for summary in groups:
            group = summary.group
            horizon = value_for(horizon_days, group.organisation_id)
            days = await agenda_days(tx, group, group.today(now), horizon, now)
            short = [s for d in days for s in d.slots if s.open_shortfall and s.start >= now]
            summaries[group.slug] = ShortfallSummary(
                len(short), first_shortfall(short, now), horizon
            )
        return summaries
