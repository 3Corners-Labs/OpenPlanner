"""The one mapping of a weekly rule row and of an exception row to the domain."""

from app.adapters.db.models import ScheduleOverrideRow, ScheduleRuleRow
from app.adapters.db.routing_json import subjects_from_column
from app.domain.scheduling import Offer, ScheduleOverride, ScheduleRule, TimeWindow


def rule_from_row(row: ScheduleRuleRow) -> ScheduleRule:
    """Map a weekly rule row, with its validity dates and id, to the domain."""
    window = TimeWindow(
        row.opens,
        row.closes,
        row.capacity,
        row.label,
        Offer(row.offer),
        subjects_from_column(row.subjects),
    )
    return ScheduleRule(row.weekday, window, row.valid_from, row.valid_to, id=row.id)


def override_from_row(row: ScheduleOverrideRow) -> ScheduleOverride:
    """Map an override row; NULL window columns mean a closed day."""
    if row.opens is None or row.closes is None or row.capacity is None:
        return ScheduleOverride(day=row.day, window=None, id=row.id)
    return ScheduleOverride(
        day=row.day,
        window=TimeWindow(
            row.opens,
            row.closes,
            row.capacity,
            row.label,
            Offer(row.offer),
            subjects_from_column(row.subjects),
        ),
        id=row.id,
    )
