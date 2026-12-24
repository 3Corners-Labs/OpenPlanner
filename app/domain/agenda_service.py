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
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from app.domain.admin import AdminService
from app.domain.agenda import AgendaSlot, agenda_day, first_shortfall
from app.domain.agenda_records import AgendaInputs, AgendaRange
from app.domain.authorization import Permission, Principal, scope_for
from app.domain.availability import utc_bounds
from app.domain.errors import DomainError, ErrorCode
from app.domain.holiday_service import effective_closures, effective_closures_of
from app.domain.holidays import with_holidays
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
        """Return the shortfall summary of every group whose bookings ``principal`` may view.

        The records of all those groups are read as one set (``get_agenda_records``), so the
        number of queries does not grow with the number of groups; each group keeps its own
        local days and its organisation's horizon.
        """
        now = self._clock.now()
        async with self._uow.read() as tx:
            groups = [
                g.group
                for g in await tx.list_groups(scope_for(principal, Permission.BOOKINGS_VIEW))
            ]
            horizons = {g.id: value_for(self._horizon_days, g.organisation_id) for g in groups}
            spans = {g.id: AgendaRange.of(g, g.today(now), horizons[g.id]) for g in groups}
            records = await tx.get_agenda_records(spans, now)
            closed = await effective_closures_of(
                tx,
                {gid: (r.holidays, r.organisation_calendars) for gid, r in records.items()},
                {gid: (s.first_day, s.last_day) for gid, s in spans.items()},
            )
        summaries = {}
        for group in groups:
            stored = records[group.id].inputs
            found = replace(stored, overrides=with_holidays(stored.overrides, closed[group.id]))
            days = _agenda_of(group, spans[group.id], found)
            summaries[group.slug] = _shortfall_summary(days, now, horizons[group.id])
        return summaries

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
        return _shortfall_summary(days, now, horizon)

    async def _authorize(self, principal: Principal, slug: str) -> Group:
        """Require ``bookings.view`` on the group and return it."""
        return (await self._admin.authorize_group(principal, Permission.BOOKINGS_VIEW, slug)).group


def _today_bounds(group: Group, now: datetime) -> tuple[datetime, datetime]:
    """Return the UTC bounds of ``group``'s own local day at ``now``."""
    today = group.today(now)
    return utc_bounds(group, today, today)


def _shortfall_summary(days: list[AgendaDay], now: datetime, horizon: int) -> ShortfallSummary:
    """Return the summary of the slots in ``days`` short of agents from ``now`` on."""
    short = [s for d in days for s in d.slots if s.open_shortfall and s.start >= now]
    return ShortfallSummary(len(short), first_shortfall(short, now), horizon)


async def agenda_days(
    tx: Transaction, group: Group, first_day: date, days: int, now: datetime
) -> list[AgendaDay]:
    """Return ``days`` agenda days of ``group`` from ``first_day``, reading this group only."""
    span = AgendaRange.of(group, first_day, days)
    stored = await agenda_inputs(tx, group.id, span, now)
    holidays = await effective_closures(tx, group, span.first_day, span.last_day)
    found = replace(stored, overrides=with_holidays(stored.overrides, holidays))
    return _agenda_of(group, span, found)


async def agenda_inputs(
    tx: Transaction, group_id: int, span: AgendaRange, now: datetime
) -> AgendaInputs:
    """Return one group's agenda inputs over ``span``, its exceptions as stored (no holidays)."""
    rules, overrides = await tx.get_schedule(group_id, span.first_day, span.last_day)
    holding = await tx.find_agenda_bookings(group_id, span.lower, span.upper)
    proposals = await tx.find_open_proposals(group_id, span.lower, span.upper)
    return AgendaInputs(
        rules=rules,
        overrides=overrides,
        booked=Counter(b.start for b in holding),
        pending=Counter(b.start for b in holding if b.awaits_confirmation),
        proposed=Counter(p.start for p in proposals),
        closures=await tx.get_closures(group_id, now),
        acceptances=await tx.get_shortfall_acceptances(group_id, span.lower, span.upper),
    )


def _agenda_of(group: Group, span: AgendaRange, found: AgendaInputs) -> list[AgendaDay]:
    """Return the agenda days of ``group`` over ``span`` from its inputs, holidays included."""
    # ADR 0057 point 7: a held proposal counts like a booking awaiting confirmation.
    booked = found.booked + found.proposed
    pending = found.pending + found.proposed
    accepted = {a.start: a for a in found.acceptances}
    result = []
    day = span.first_day
    while day <= span.last_day:
        windows = windows_on(day, found.rules, found.overrides)
        slots = agenda_day(group, day, windows, booked, found.closures, accepted, pending)
        result.append(AgendaDay(day, slots))
        day += timedelta(days=1)
    return result
