"""The agenda's records read one group at a time, through the ``Transaction`` methods.

``InMemoryTransaction.get_agenda_records`` is this function; the contract test
``tests/adapters/db/test_agenda_records.py`` compares the SQL adapter's set queries with it on the
same database.
"""

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.domain.agenda_records import AgendaInputs, AgendaRange, AgendaRecords


async def records_one_by_one(
    tx: Any, spans: Mapping[int, AgendaRange], now: datetime
) -> dict[int, AgendaRecords]:
    """Return per existing group the records of its span, reading each group on its own."""
    records = {}
    for group_id, span in spans.items():
        group = await tx.get_group_by_id(group_id)
        if group is None:
            continue
        rules, overrides = await tx.get_schedule(group_id, span.first_day, span.last_day)
        holding = await tx.find_agenda_bookings(group_id, span.lower, span.upper)
        proposals = await tx.find_open_proposals(group_id, span.lower, span.upper)
        records[group_id] = AgendaRecords(
            inputs=AgendaInputs(
                rules=rules,
                overrides=overrides,
                booked=Counter(b.start for b in holding),
                pending=Counter(b.start for b in holding if b.awaits_confirmation),
                proposed=Counter(p.start for p in proposals),
                closures=await tx.get_closures(group_id, now),
                acceptances=await tx.get_shortfall_acceptances(group_id, span.lower, span.upper),
            ),
            holidays=await tx.get_group_holidays(group_id),
            organisation_calendars=await tx.get_organisation_holiday_calendars(
                group.organisation_id
            ),
        )
    return records
