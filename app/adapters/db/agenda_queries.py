"""SQL queries of the admin overview's agenda figures over a set of groups (ADR 0061, 0044).

A mixin of ``SqlTransaction``, so these queries run in the caller's transaction. They read many
groups in one statement instead of one statement per group, so the overview costs the same
number of queries for three groups as for thirty; a long list of groups is split into parts of
``IN_LIST_SIZE``, below every database's limit on bound parameters.
"""

from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime
from itertools import batched

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import BookingRow, SlotRow
from app.domain.booking import BookingKind, BookingStatus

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
