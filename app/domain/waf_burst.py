"""Many WAF findings from one caller in a short time: a security event (ADR 0129 step 4).

A single finding is a line in the security log; an attack is many of them from the same caller.
The worker counts each caller's findings, by its pseudonym of ADR 0053, over a sliding period;
the finding that reaches the threshold raises one security event, and the count for that caller
starts again, so a long attack raises one event per threshold reached, not one per finding:

    finding ─► observe(caller, at) ─► count within waf_burst_minutes ≥ waf_burst_findings?
                                       └─► True once: the worker records ``waf.burst``

At most ``max_callers`` callers are counted; beyond that, those without a finding in the period
are forgotten first and further callers count together under ``many``, so a distributed attack
costs bounded memory and still raises its event. Nothing is persisted: a restart starts the
counts again, and every finding is still in the log.
"""

from bisect import insort
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta

from app.domain.client_pseudonym import MANY_CLIENTS, admit
from app.domain.tunable import value_of


class WafBurstWatch:
    """Counts WAF findings per caller and says when one reaches the threshold.

    Args:
        findings: How many findings within the period raise the event (``waf_burst_findings``).
        period: The sliding period (``waf_burst_minutes``).
        max_callers: How many callers are counted at most (``security_event_max_sources``).
    """

    def __init__(
        self,
        findings: int | Callable[[], int],
        period: timedelta | Callable[[], timedelta],
        *,
        max_callers: int | Callable[[], int] = 1000,
    ) -> None:
        """Start with no caller counted."""
        self._findings = findings
        self._period = period
        self._max_callers = max_callers
        self._seen: dict[str, deque[datetime]] = {}
        self._newest: datetime | None = None

    def observe(self, caller: str, at: datetime) -> str | None:
        """Count one finding of ``caller`` at ``at``.

        Returns:
            The caller the event is for (``caller``, or ``many`` when the callers counted are
            at their maximum) when this finding reaches the threshold; ``None`` otherwise.
        """
        period = value_of(self._period)
        # Idle is judged against the newest time seen, not this finding's: a line that comes
        # late must not keep a caller that is already idle and push a new one into ``many``.
        self._newest = at if self._newest is None else max(self._newest, at)
        idle_before = self._newest - period
        caller = admit(
            self._seen,
            caller,
            MANY_CLIENTS,
            value_of(self._max_callers),
            lambda times: not times or times[-1] <= idle_before,
        )
        # The time is the proxy's own, read from its log: after a roll or a restart a line can
        # come later than a newer one, so the times stay sorted and the period ends at the
        # newest of them, not at the one that came last.
        times = self._seen.setdefault(caller, deque())
        insort(times, at)
        while times and times[0] <= times[-1] - period:
            times.popleft()
        if len(times) < value_of(self._findings):
            return None
        times.clear()
        return caller
