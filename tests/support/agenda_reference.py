"""The agenda overview's figures computed the old way, one group at a time: a test reference.

``AgendaService`` reads every group in scope in a fixed number of queries; these functions read
each group on its own, as the service did before, so a test can compare the two on the same data.
"""

from datetime import datetime

from app.domain.authorization import Permission, Principal, scope_for
from app.domain.availability import utc_bounds
from app.domain.ports import UnitOfWork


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
