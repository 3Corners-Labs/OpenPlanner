"""SQL queries of the admin overview's agenda figures over a set of groups (ADR 0061, 0044).

A mixin of ``SqlTransaction``, so these queries run in the caller's transaction. They read many
groups in one statement instead of one statement per group, so the overview costs the same
number of queries for three groups as for thirty; a long list of groups is split into parts of
``IN_LIST_SIZE``, below every database's limit on bound parameters. Each table is read in its
own statement over the widest range of the set and narrowed per group afterwards, never in one
join that would multiply the rows of one table by those of another.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime
from itertools import batched, pairwise
from typing import Any

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.closure_rows import closure_from_row
from app.adapters.db.images import page_images
from app.adapters.db.legacy_slot import legacy_slot
from app.adapters.db.models import (
    BookingRow,
    ClosureNoticeRow,
    ClosureRow,
    GroupHolidayCalendarRow,
    GroupHolidayOpenDayRow,
    GroupRow,
    OrganisationHolidayCalendarRow,
    RescheduleProposalRow,
    ScheduleOverrideRow,
    ScheduleRuleRow,
    ShortfallAcceptanceRow,
    SlotRow,
)
from app.adapters.db.proposals import open_proposal
from app.adapters.db.schedule_rules import override_from_row, rule_from_row
from app.domain.agenda import ShortfallAcceptance
from app.domain.agenda_records import AgendaInputs, AgendaRange, AgendaRecords
from app.domain.booking import APPOINTMENTS, IN_AGENDA, BookingKind, BookingStatus
from app.domain.closure import Closure
from app.domain.holidays import GroupHolidays, HolidaySource

_IN_AGENDA = sorted(status.value for status in IN_AGENDA)
_APPOINTMENTS = sorted(status.value for status in APPOINTMENTS)
_PENDING = BookingStatus.PENDING_CONFIRMATION.value

IN_LIST_SIZE = 500
"""Most group ids bound in one ``IN`` list: a fixed limit of the databases, not a setting."""


class AgendaQueries:
    """The agenda's set queries of ``SqlTransaction``; needs ``_session``."""

    _session: AsyncSession

    async def count_confirmed_bookings(
        self, windows: Mapping[int, tuple[datetime, datetime]]
    ) -> dict[int, int]:
        """Return the confirmed scheduled bookings per group with lower <= start < upper.

        One count query per distinct window (and per ``IN_LIST_SIZE`` groups); a group without
        bookings counts 0, and no group outside ``windows`` is returned.
        """
        counts = dict.fromkeys(windows, 0)
        sharing: defaultdict[tuple[datetime, datetime], list[int]] = defaultdict(list)
        for group_id, window in windows.items():
            sharing[window].append(group_id)
        for (lower, upper), group_ids in sharing.items():
            for part in batched(group_ids, IN_LIST_SIZE):
                rows = await self._session.execute(
                    select(BookingRow.group_id, func.count(BookingRow.id))
                    .join(SlotRow, SlotRow.id == BookingRow.slot_id)
                    .where(
                        BookingRow.group_id.in_(part),
                        BookingRow.status == BookingStatus.CONFIRMED.value,
                        SlotRow.kind == BookingKind.SCHEDULED.value,
                        SlotRow.start >= lower,
                        SlotRow.start < upper,
                    )
                    .group_by(BookingRow.group_id)
                )
                counts.update({group_id: count for group_id, count in rows})
        return counts

    async def count_new_bookings(self, edges: Sequence[datetime]) -> dict[int, list[int]]:
        """Return per group id the bookings made in each period between ``edges``.

        One statement that reads the table once, whatever the number of periods and groups.
        """
        made = BookingRow.created_at
        periods = [
            func.sum(case((and_(made >= lower, made < upper), 1), else_=0))
            for lower, upper in pairwise(edges)
        ]
        rows = await self._session.execute(
            select(BookingRow.group_id, *periods)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(
                made >= edges[0],
                made < edges[-1],
                BookingRow.status.in_(_APPOINTMENTS),
                BookingRow.rescheduled_from_id.is_(None),
                SlotRow.kind == BookingKind.SCHEDULED.value,
            )
            .group_by(BookingRow.group_id)
        )
        return {group_id: [int(count) for count in counts] for group_id, *counts in rows}

    async def get_agenda_records(
        self, spans: Mapping[int, AgendaRange], now: datetime
    ) -> dict[int, AgendaRecords]:
        """Return per group id the records its agenda over its span needs, in a fixed few queries.

        One statement per table (and per ``IN_LIST_SIZE`` groups) over the widest range of
        ``spans``; every row is then kept only for its own group's span. Groups that do not
        exist are left out.
        """
        ids = sorted(spans)
        if not ids:
            return {}
        lower = min(s.lower for s in spans.values())
        upper = max(s.upper for s in spans.values())
        first = min(s.first_day for s in spans.values())
        last = max(s.last_day for s in spans.values())
        groups = await self._rows_in_parts(
            ids,
            lambda part: select(
                GroupRow.id, GroupRow.organisation_id, GroupRow.holiday_source
            ).where(GroupRow.id.in_(part)),
        )
        organisations = {group_id: organisation_id for group_id, organisation_id, _ in groups}
        rules = await self._entities_in_parts(
            ids,
            lambda part: (
                select(ScheduleRuleRow)
                .where(ScheduleRuleRow.group_id.in_(part))
                .order_by(ScheduleRuleRow.id)
            ),
        )
        overrides = await self._entities_in_parts(
            ids,
            lambda part: (
                select(ScheduleOverrideRow)
                .where(
                    ScheduleOverrideRow.group_id.in_(part),
                    ScheduleOverrideRow.day.between(first, last),
                )
                .order_by(ScheduleOverrideRow.id)
            ),
        )
        own_calendars = await self._rows_in_parts(
            ids,
            lambda part: select(
                GroupHolidayCalendarRow.group_id, GroupHolidayCalendarRow.calendar_id
            ).where(GroupHolidayCalendarRow.group_id.in_(part)),
        )
        open_days = await self._rows_in_parts(
            ids,
            lambda part: select(GroupHolidayOpenDayRow.group_id, GroupHolidayOpenDayRow.day).where(
                GroupHolidayOpenDayRow.group_id.in_(part)
            ),
        )
        inherited = await self._rows_in_parts(
            sorted(set(organisations.values())),
            lambda part: select(
                OrganisationHolidayCalendarRow.organisation_id,
                OrganisationHolidayCalendarRow.calendar_id,
            ).where(OrganisationHolidayCalendarRow.organisation_id.in_(part)),
        )
        holding = await self._rows_in_parts(
            ids,
            lambda part: (
                select(BookingRow.group_id, SlotRow.start, BookingRow.status)
                .join(SlotRow, SlotRow.id == BookingRow.slot_id)
                .where(
                    BookingRow.group_id.in_(part),
                    BookingRow.status.in_(_IN_AGENDA),
                    SlotRow.kind == BookingKind.SCHEDULED.value,
                    legacy_slot(),
                    SlotRow.start >= lower,
                    SlotRow.start < upper,
                )
            ),
        )
        proposed = await self._rows_in_parts(
            ids,
            lambda part: (
                select(BookingRow.group_id, RescheduleProposalRow.start)
                .join(BookingRow, BookingRow.id == RescheduleProposalRow.booking_id)
                .where(
                    BookingRow.group_id.in_(part),
                    RescheduleProposalRow.start >= lower,
                    RescheduleProposalRow.start < upper,
                    *open_proposal(BookingRow),
                )
            ),
        )
        acceptances = await self._entities_in_parts(
            ids,
            lambda part: (
                select(ShortfallAcceptanceRow)
                .where(
                    ShortfallAcceptanceRow.group_id.in_(part),
                    ShortfallAcceptanceRow.start >= lower,
                    ShortfallAcceptanceRow.start < upper,
                )
                .order_by(ShortfallAcceptanceRow.start)
            ),
        )
        closures = await self._open_closures(ids, now)

        rules_of = _bucket(rules, lambda r: r.group_id)
        overrides_of = _bucket(overrides, lambda o: o.group_id)
        acceptances_of = _bucket(acceptances, lambda a: a.group_id)
        closures_of = _bucket(closures, lambda c: c.group_id)
        holding_of = _bucket(holding, lambda row: row[0])
        proposed_of = _bucket(proposed, lambda row: row[0])
        own_of = _bucket(own_calendars, lambda row: row[0])
        open_of = _bucket(open_days, lambda row: row[0])
        inherited_of = _bucket(inherited, lambda row: row[0])
        records = {}
        for group_id, organisation_id, source in groups:
            span = spans[group_id]
            booked = [
                (start, status) for _, start, status in holding_of[group_id] if span.holds(start)
            ]
            records[group_id] = AgendaRecords(
                inputs=AgendaInputs(
                    rules=[rule_from_row(r) for r in rules_of[group_id]],
                    overrides=[
                        override_from_row(o)
                        for o in overrides_of[group_id]
                        if span.first_day <= o.day <= span.last_day
                    ],
                    booked=Counter(start for start, _ in booked),
                    pending=Counter(start for start, status in booked if status == _PENDING),
                    proposed=Counter(
                        start for _, start in proposed_of[group_id] if span.holds(start)
                    ),
                    closures=closures_of[group_id],
                    acceptances=[
                        acceptance_from_row(a)
                        for a in acceptances_of[group_id]
                        if span.holds(a.start)
                    ],
                ),
                holidays=GroupHolidays(
                    HolidaySource(source or HolidaySource.INHERIT.value),
                    frozenset(calendar for _, calendar in own_of[group_id]),
                    frozenset(day for _, day in open_of[group_id]),
                ),
                organisation_calendars=frozenset(c for _, c in inherited_of[organisation_id]),
            )
        return records

    async def _open_closures(self, group_ids: list[int], now: datetime) -> list[Closure]:
        """Return the closures of the groups that have not ended at ``now``, earliest first."""
        rows = await self._entities_in_parts(
            group_ids,
            lambda part: (
                select(ClosureRow)
                .where(
                    ClosureRow.group_id.in_(part),
                    or_(ClosureRow.ends_at.is_(None), ClosureRow.ends_at > now),
                )
                .order_by(ClosureRow.starts_at, ClosureRow.id)
            ),
        )
        closure_ids = [row.id for row in rows]
        notices = await self._entities_in_parts(
            closure_ids,
            lambda part: select(ClosureNoticeRow).where(ClosureNoticeRow.closure_id.in_(part)),
        )
        notices_of = _bucket(notices, lambda n: n.closure_id)
        images = await page_images(self._session, {r.image_id for r in rows if r.image_id})
        return [
            closure_from_row(
                row,
                notices_of[row.id],
                images.get(row.image_id) if row.image_id else None,
            )
            for row in rows
        ]

    async def _entities_in_parts[T](
        self, ids: Collection[int], query: Callable[[tuple[int, ...]], Select[T]]
    ) -> list[T]:
        """Run ``query`` of one mapped class per part of ``ids`` (``IN_LIST_SIZE``); its rows."""
        found: list[T] = []
        for part in batched(ids, IN_LIST_SIZE):
            found.extend(await self._session.scalars(query(part)))
        return found

    async def _rows_in_parts(
        self,
        ids: Collection[int],
        query: Callable[[tuple[int, ...]], Select[*tuple[Any, ...]]],
    ) -> list[tuple[Any, ...]]:
        """Run ``query`` of columns per part of ``ids`` (``IN_LIST_SIZE``); its tuples."""
        found: list[tuple[Any, ...]] = []
        for part in batched(ids, IN_LIST_SIZE):
            found.extend(tuple(row) for row in await self._session.execute(query(part)))
        return found


def acceptance_from_row(row: ShortfallAcceptanceRow) -> ShortfallAcceptance:
    """Map an accepted shortfall row to the domain."""
    return ShortfallAcceptance(
        row.group_id, row.start, row.agents, row.booked, row.accepted_at, row.actor
    )


def _bucket[T](rows: Iterable[T], key: Callable[[T], int]) -> defaultdict[int, list[T]]:
    """Return ``rows`` grouped by ``key`` in their order; a missing key gives an empty list."""
    grouped: defaultdict[int, list[T]] = defaultdict(list)
    for row in rows:
        grouped[key(row)].append(row)
    return grouped
