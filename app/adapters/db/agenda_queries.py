"""SQL queries of the admin overview's agenda figures over a set of groups (ADR 0061, 0044).

A mixin of ``SqlTransaction``, so these queries run in the caller's transaction. They read many
groups in one statement instead of one statement per group, so the overview costs the same
number of queries for three groups as for thirty; a long list of groups is split into parts of
``IN_LIST_SIZE``, below every database's limit on bound parameters. Each table is read in its
own statement over the widest range of the set and narrowed per group afterwards, never in one
join that would multiply the rows of one table by those of another.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import datetime
from itertools import batched
from typing import Any

from sqlalchemy import func, or_, select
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
from app.domain.booking import IN_AGENDA, BookingKind, BookingStatus
from app.domain.closure import Closure
from app.domain.holidays import GroupHolidays, HolidaySource

_IN_AGENDA = sorted(status.value for status in IN_AGENDA)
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
        groups = await self._in_parts(
            ids,
            lambda part: select(
                GroupRow.id, GroupRow.organisation_id, GroupRow.holiday_source
            ).where(GroupRow.id.in_(part)),
        )
        organisations = {group_id: organisation_id for group_id, organisation_id, _ in groups}
        rules = await self._in_parts(
            ids,
            lambda part: (
                select(ScheduleRuleRow)
                .where(ScheduleRuleRow.group_id.in_(part))
                .order_by(ScheduleRuleRow.id)
            ),
            entities=True,
        )
        overrides = await self._in_parts(
            ids,
            lambda part: (
                select(ScheduleOverrideRow)
                .where(
                    ScheduleOverrideRow.group_id.in_(part),
                    ScheduleOverrideRow.day.between(first, last),
                )
                .order_by(ScheduleOverrideRow.id)
            ),
            entities=True,
        )
        own_calendars = await self._in_parts(
            ids,
            lambda part: select(
                GroupHolidayCalendarRow.group_id, GroupHolidayCalendarRow.calendar_id
            ).where(GroupHolidayCalendarRow.group_id.in_(part)),
        )
        open_days = await self._in_parts(
            ids,
            lambda part: select(GroupHolidayOpenDayRow.group_id, GroupHolidayOpenDayRow.day).where(
                GroupHolidayOpenDayRow.group_id.in_(part)
            ),
        )
        inherited = await self._in_parts(
            sorted(set(organisations.values())),
            lambda part: select(
                OrganisationHolidayCalendarRow.organisation_id,
                OrganisationHolidayCalendarRow.calendar_id,
            ).where(OrganisationHolidayCalendarRow.organisation_id.in_(part)),
        )
        holding = await self._in_parts(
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
        proposed = await self._in_parts(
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
        acceptances = await self._in_parts(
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
            entities=True,
        )
        closures = await self._open_closures(ids, now)

        def within(group_id: int, start: datetime) -> bool:
            span = spans[group_id]
            return span.lower <= start < span.upper

        def calendars_of(rows: Iterable[Any], key: int) -> frozenset[int]:
            return frozenset(calendar for owner, calendar in rows if owner == key)

        records = {}
        for group_id, organisation_id, source in groups:
            span = spans[group_id]
            booked = [
                (start, status)
                for owner, start, status in holding
                if owner == group_id and within(group_id, start)
            ]
            records[group_id] = AgendaRecords(
                inputs=AgendaInputs(
                    rules=[rule_from_row(r) for r in rules if r.group_id == group_id],
                    overrides=[
                        override_from_row(o)
                        for o in overrides
                        if o.group_id == group_id and span.first_day <= o.day <= span.last_day
                    ],
                    booked=Counter(start for start, _ in booked),
                    pending=Counter(start for start, status in booked if status == _PENDING),
                    proposed=Counter(
                        start
                        for owner, start in proposed
                        if owner == group_id and within(group_id, start)
                    ),
                    closures=[c for c in closures if c.group_id == group_id],
                    acceptances=[
                        ShortfallAcceptance(
                            a.group_id, a.start, a.agents, a.booked, a.accepted_at, a.actor
                        )
                        for a in acceptances
                        if a.group_id == group_id and within(group_id, a.start)
                    ],
                ),
                holidays=GroupHolidays(
                    HolidaySource(source or HolidaySource.INHERIT.value),
                    calendars_of(own_calendars, group_id),
                    frozenset(day for owner, day in open_days if owner == group_id),
                ),
                organisation_calendars=calendars_of(inherited, organisation_id),
            )
        return records

    async def _open_closures(self, group_ids: list[int], now: datetime) -> list[Closure]:
        """Return the closures of the groups that have not ended at ``now``, earliest first."""
        rows = await self._in_parts(
            group_ids,
            lambda part: (
                select(ClosureRow)
                .where(
                    ClosureRow.group_id.in_(part),
                    or_(ClosureRow.ends_at.is_(None), ClosureRow.ends_at > now),
                )
                .order_by(ClosureRow.starts_at, ClosureRow.id)
            ),
            entities=True,
        )
        closure_ids = [row.id for row in rows]
        notices = await self._in_parts(
            closure_ids,
            lambda part: select(ClosureNoticeRow).where(ClosureNoticeRow.closure_id.in_(part)),
            entities=True,
        )
        images = await page_images(self._session, {r.image_id for r in rows if r.image_id})
        return [
            closure_from_row(
                row,
                [n for n in notices if n.closure_id == row.id],
                images.get(row.image_id) if row.image_id else None,
            )
            for row in rows
        ]

    async def _in_parts(
        self,
        ids: Collection[int],
        query: Callable[[tuple[int, ...]], Any],
        *,
        entities: bool = False,
    ) -> list[Any]:
        """Run ``query`` for every part of ``ids`` of at most ``IN_LIST_SIZE``; all its rows.

        ``entities`` for a query of one mapped class (``select(Row)``): the rows themselves,
        not one-column tuples. No ids, no query.
        """
        found: list[Any] = []
        for part in batched(ids, IN_LIST_SIZE):
            statement = query(part)
            if entities:
                found.extend(await self._session.scalars(statement))
            else:
                found.extend(await self._session.execute(statement))
        return found
