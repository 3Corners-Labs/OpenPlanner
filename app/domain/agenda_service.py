"""Agenda use cases for admins: a group's slots with agents and shortfalls (ADR 0044).

Reading only; everything needs ``bookings.view`` on the group (the matrix, ADR 0014). The
agenda counts bookings and shows no contact data; the day view adds first names through
``IntegrationService.day_overview``, as before.

    days        bookings.view   group level   slots of up to MAX_AGENDA_DAYS days
    shortfalls  bookings.view   group level   slots short of agents within the horizon
    summaries   bookings.view   every group in scope (dashboard)
    counts_today bookings.view  confirmed bookings today per group in scope (ADR 0061 widget)
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.domain.admin import AdminService
from app.domain.agenda import AgendaSlot, agenda_day, first_shortfall
from app.domain.authorization import Permission, Principal, scope_for
from app.domain.availability import utc_bounds
from app.domain.errors import DomainError, ErrorCode
from app.domain.holiday_service import effective_schedule
from app.domain.ports import Clock, Transaction, UnitOfWork
from app.domain.scheduling import Group, windows_on
from app.domain.tunable import value_for

MAX_AGENDA_DAYS = 31
"""Largest number of days one agenda request may cover (a week view uses 7)."""


@dataclass(frozen=True)
class AgendaDay:
    """The slots of one local day."""

    day: date
    slots: list[AgendaSlot]


@dataclass(frozen=True)
class ShortfallSummary:
    """How many slots ahead are short of agents, and the first of them."""

    count: int
    first: AgendaSlot | None
    horizon_days: int


class AgendaService:
    """Application service for a group's agenda.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        admin: Authorises every operation and audits refusals.
        horizon_days: How far ahead the shortfall summary looks (``shortfall_horizon_days``).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        horizon_days: int | Callable[[int], int],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._horizon_days = horizon_days

    async def days(
        self, principal: Principal, slug: str, first_day: date, days: int
    ) -> list[AgendaDay]:
        """Return the group's slots from ``first_day`` (group time) for ``days`` days.

        Raises:
            DomainError: ``not_permitted``, ``group_not_found`` or ``invalid_range``.
        """
        group = await self._authorize(principal, slug)
        if not 1 <= days <= MAX_AGENDA_DAYS:
            raise DomainError(ErrorCode.INVALID_RANGE)
        async with self._uow.read() as tx:
            return await agenda_days(tx, group, first_day, days, self._clock.now())

    async def shortfalls(self, principal: Principal, slug: str) -> ShortfallSummary:
        """Return the group's slots short of agents from now to the horizon.

        Raises:
            DomainError: ``not_permitted`` or ``group_not_found``.
        """
        group = await self._authorize(principal, slug)
        async with self._uow.read() as tx:
            return await self._summary(tx, group)

    async def summaries(self, principal: Principal) -> dict[str, ShortfallSummary]:
        """Return the shortfall summary of every group whose bookings ``principal`` may view."""
        async with self._uow.read() as tx:
            groups = await tx.list_groups(scope_for(principal, Permission.BOOKINGS_VIEW))
            return {g.group.slug: await self._summary(tx, g.group) for g in groups}

    async def counts_today(self, principal: Principal) -> dict[str, int]:
        """Return today's confirmed bookings per group whose bookings ``principal`` may view.

        Counts only, keyed by group slug; "today" is each group's own local day (ADR 0061
        §8: the overview shows counts, group names and times, never booking fields). Every
        confirmed appointment counts, on the service's own slots and on a pool (ADR 0122).
        """
        now = self._clock.now()
        async with self._uow.read() as tx:
            groups = await tx.list_groups(scope_for(principal, Permission.BOOKINGS_VIEW))
            windows = {g.group.id: _today_bounds(g.group, now) for g in groups}
            counts = await tx.count_confirmed_bookings(windows)
        return {g.group.slug: counts[g.group.id] for g in groups}

    async def _summary(self, tx: Transaction, group: Group) -> ShortfallSummary:
        """Return ``group``'s shortfall summary at the current time."""
        now = self._clock.now()
        horizon = value_for(self._horizon_days, group.organisation_id)
        days = await agenda_days(tx, group, group.today(now), horizon, now)
        short = [s for d in days for s in d.slots if s.open_shortfall and s.start >= now]
        return ShortfallSummary(len(short), first_shortfall(short, now), horizon)

    async def _authorize(self, principal: Principal, slug: str) -> Group:
        """Require ``bookings.view`` on the group and return it."""
        return (await self._admin.authorize_group(principal, Permission.BOOKINGS_VIEW, slug)).group


def _today_bounds(group: Group, now: datetime) -> tuple[datetime, datetime]:
    """Return the UTC bounds of ``group``'s own local day at ``now``."""
    today = group.today(now)
    return utc_bounds(group, today, today)


async def agenda_days(
    tx: Transaction, group: Group, first_day: date, days: int, now: datetime
) -> list[AgendaDay]:
    """Return ``days`` agenda days of ``group`` from ``first_day``."""
    last_day = first_day + timedelta(days=days - 1)
    rules, overrides = await effective_schedule(tx, group, first_day, last_day)
    lower, upper = utc_bounds(group, first_day, last_day)
    holding = await tx.find_agenda_bookings(group.id, lower, upper)
    held = Counter(p.start for p in await tx.find_open_proposals(group.id, lower, upper))
    # ADR 0057 point 7: a held proposal counts like a booking awaiting confirmation.
    booked = Counter(b.start for b in holding) + held
    pending = Counter(b.start for b in holding if b.awaits_confirmation) + held
    closures = await tx.get_closures(group.id, now)
    accepted = {a.start: a for a in await tx.get_shortfall_acceptances(group.id, lower, upper)}
    result = []
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        windows = windows_on(day, rules, overrides)
        slots = agenda_day(group, day, windows, booked, closures, accepted, pending)
        result.append(AgendaDay(day, slots))
    return result
