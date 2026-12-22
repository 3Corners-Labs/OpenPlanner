"""What the agenda of one group reads from storage, for many groups at once (ADR 0044).

``AgendaService.summaries`` builds the agenda of every group in scope. Reading each group on its
own costs about ten queries per group; ``Transaction.get_agenda_records`` reads the same records
for a set of groups in a fixed number of queries and returns them per group as
``AgendaRecords``. The agenda's rules (``agenda_service.agenda_days``) then run on them
unchanged.

Bookings arrive as counts per slot start, never as bookings: the agenda counts places and shows
no contact data.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.domain.agenda import ShortfallAcceptance
from app.domain.availability import utc_bounds
from app.domain.closure import Closure
from app.domain.holidays import GroupHolidays
from app.domain.scheduling import Group, ScheduleOverride, ScheduleRule


@dataclass(frozen=True)
class AgendaRange:
    """The local days of one group's agenda and their UTC bounds.

    Attributes:
        first_day: The first local day.
        last_day: The last local day, included.
        lower: Local midnight at ``first_day``, in UTC.
        upper: Local midnight after ``last_day``, in UTC.
    """

    first_day: date
    last_day: date
    lower: datetime
    upper: datetime

    @classmethod
    def of(cls, group: Group, first_day: date, days: int) -> "AgendaRange":
        """Return the range of ``days`` local days of ``group`` from ``first_day``."""
        last_day = first_day + timedelta(days=days - 1)
        return cls(first_day, last_day, *utc_bounds(group, first_day, last_day))

    def holds(self, start: datetime) -> bool:
        """Return whether ``start`` falls within the range: lower <= start < upper."""
        return self.lower <= start < self.upper


@dataclass(frozen=True)
class AgendaInputs:
    """What the agenda's rules read for one group over an ``AgendaRange``.

    Attributes:
        rules: All weekly rules of the group.
        overrides: The group's exceptions within the range; holidays included once the
            domain has added them (``with_holidays``).
        booked: Bookings in the agenda (``IN_AGENDA``) per slot start within the range, on the
            group's own slots.
        pending: Of ``booked``, those awaiting the participant's confirmation.
        proposed: Open proposals of a new time (ADR 0057) per slot start within the range.
        closures: The group's closures that have not ended.
        acceptances: The group's accepted shortfalls of slots starting within the range.
    """

    rules: list[ScheduleRule]
    overrides: list[ScheduleOverride]
    booked: Counter[datetime]
    pending: Counter[datetime]
    proposed: Counter[datetime]
    closures: list[Closure]
    acceptances: list[ShortfallAcceptance]


@dataclass(frozen=True)
class AgendaRecords:
    """One group's stored records, as ``Transaction.get_agenda_records`` reads them.

    Attributes:
        inputs: The agenda's inputs, with the exceptions as stored (no holidays yet).
        holidays: The group's holiday choice.
        organisation_calendars: The holiday calendars its organisation chose.
    """

    inputs: AgendaInputs
    holidays: GroupHolidays
    organisation_calendars: frozenset[int]
