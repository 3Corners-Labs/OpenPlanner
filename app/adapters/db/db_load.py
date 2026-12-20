"""SQL queries of the write-transaction counts per hour (ADR 0036 point 4).

A mixin of ``SqlTransaction``, so these queries run in the caller's transaction. One row per hour
and process (``db_load_hour``); a flush adds to the row of its hour, because several flushes
(and, with more replicas, several processes of one kind) write the same hour. Counts and
milliseconds only.
"""

import json
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import DbLoadHourRow
from app.domain.db_load import BUCKETS, LoadCell


def _cell(row: DbLoadHourRow) -> LoadCell:
    """Return the cell a row holds, its buckets padded or cut to the current bucket count."""
    stored = [int(n) for n in json.loads(row.buckets)][:BUCKETS]
    stored += [0] * (BUCKETS - len(stored))
    return LoadCell(
        row.hour, row.service, row.writes, row.busy, row.wait_ms_total, row.wait_ms_max,
        tuple(stored),
    )  # fmt: skip


class LoadQueries:
    """The load part of ``SqlTransaction``; needs ``self._session``."""

    _session: AsyncSession

    async def add_load_cells(self, cells: Sequence[LoadCell]) -> None:
        """Add each cell to the row of its hour and process, or insert it."""
        for cell in cells:
            row = await self._session.get(DbLoadHourRow, (cell.hour, cell.service))
            if row is None:
                self._session.add(
                    DbLoadHourRow(
                        hour=cell.hour,
                        service=cell.service,
                        writes=cell.writes,
                        busy=cell.busy,
                        wait_ms_total=cell.wait_ms_total,
                        wait_ms_max=cell.wait_ms_max,
                        buckets=json.dumps(list(cell.buckets)),
                    )
                )
                continue
            total = _cell(row).plus(cell)
            row.writes = total.writes
            row.busy = total.busy
            row.wait_ms_total = total.wait_ms_total
            row.wait_ms_max = total.wait_ms_max
            row.buckets = json.dumps(list(total.buckets))
        await self._session.flush()

    async def load_cells_since(self, since: datetime) -> list[LoadCell]:
        """Return the cells of the hours from ``since`` on, oldest first."""
        rows = await self._session.scalars(
            select(DbLoadHourRow)
            .where(DbLoadHourRow.hour >= since)
            .order_by(DbLoadHourRow.hour, DbLoadHourRow.service)
        )
        return [_cell(row) for row in rows]

    async def prune_load_cells(self, before: datetime) -> int:
        """Delete the hours before ``before`` and return how many rows went."""
        result = await self._session.execute(
            delete(DbLoadHourRow).where(DbLoadHourRow.hour < before)
        )
        return int(getattr(result, "rowcount", 0) or 0)
