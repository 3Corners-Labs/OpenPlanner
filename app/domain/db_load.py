"""What the write lock costs: the measurements behind the triggers of ADR 0036.

Every write transaction records how long it waited for the write lock, how long it held the
transaction and whether the wait ended in a busy timeout. The numbers are kept per hour and per
process (``web`` or ``worker``) as counts in a fixed set of duration buckets, so a 95th percentile
over any number of hours can be read without keeping a single transaction. Nothing here names a
person, a booking or a statement: only counts and milliseconds.

    LoadRecorder   collects in the process, drains into ``LoadCell`` rows
    summarise      adds cells up
    grade          says whether a trigger of the ADR holds
"""

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

PERCENTILE_SERVICE = "web"
"""Whose writes the percentile is read from: the web process, where a write is a booking or an
admin action. The worker polls the job queue with one write transaction per poll, tens of
thousands a day, which would bury the slow tail of the writes people wait for."""

DURATION_EDGES_MS: tuple[int, ...] = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000)
"""Upper edges of the duration buckets in milliseconds; a transaction slower than the last edge
falls in the one overflow bucket. Fixed, because stored counts of one edge set cannot be added
to another: the edges are a storage format, not a threshold."""

BUCKETS = len(DURATION_EDGES_MS) + 1
"""How many duration buckets a cell holds: one per edge and one for everything slower."""

P95 = 0.95
"""The quantile of the first trigger of ADR 0036 (p95 booking latency)."""


class LoadGrade(StrEnum):
    """Whether a trigger of ADR 0036 holds in the measured period."""

    OK = "ok"
    SLOW = "slow"
    BUSY = "busy"


@dataclass(frozen=True)
class LoadCell:
    """The write transactions of one process in one hour.

    Attributes:
        hour: The start of the hour, UTC.
        service: ``web`` or ``worker``.
        writes: How many write transactions finished (or timed out) in the hour.
        busy: How many of them gave up on the write lock (``database is locked``).
        wait_ms_total: The summed time they waited for the lock.
        wait_ms_max: The longest wait for the lock.
        buckets: How many transactions held the lock for how long, by ``DURATION_EDGES_MS``.
    """

    hour: datetime
    service: str
    writes: int
    busy: int
    wait_ms_total: int
    wait_ms_max: int
    buckets: tuple[int, ...]

    def plus(self, other: "LoadCell") -> "LoadCell":
        """Return both cells added (counts and totals add, the longest wait is the larger)."""
        return LoadCell(
            self.hour,
            self.service,
            self.writes + other.writes,
            self.busy + other.busy,
            self.wait_ms_total + other.wait_ms_total,
            max(self.wait_ms_max, other.wait_ms_max),
            tuple(a + b for a, b in zip(self.buckets, other.buckets, strict=True)),
        )


@dataclass(frozen=True)
class LoadSummary:
    """The cells of a period added up, as System status reads them.

    Attributes:
        writes: Write transactions in the period.
        busy: Busy timeouts in the period.
        wait_ms_max: The longest wait for the write lock.
        wait_ms_mean: The mean wait, 0 without writes.
        p95_ms: The upper edge of the bucket that holds the 95th percentile of the time a web
            transaction held the lock; ``None`` if it lies beyond the last edge or there are
            no writes.
        beyond_edges: Whether the 95th percentile lies beyond the last edge.
    """

    writes: int
    busy: int
    wait_ms_max: int
    wait_ms_mean: int
    p95_ms: int | None
    beyond_edges: bool


def hour_of(moment: datetime) -> datetime:
    """Return the start of the UTC hour of ``moment``."""
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def bucket_of(duration_ms: float) -> int:
    """Return the index of the duration bucket of ``duration_ms``."""
    for index, edge in enumerate(DURATION_EDGES_MS):
        if duration_ms <= edge:
            return index
    return len(DURATION_EDGES_MS)


def summarise(cells: Iterable[LoadCell]) -> LoadSummary:
    """Add ``cells`` up; the percentile is read from the added buckets of ``PERCENTILE_SERVICE``.

    Writes, busy timeouts and lock waits count both processes: a worker that cannot get the
    lock is as much a trigger as a web request that cannot.
    """
    writes = busy = wait_total = wait_max = 0
    buckets = [0] * BUCKETS
    for cell in cells:
        writes += cell.writes
        busy += cell.busy
        wait_total += cell.wait_ms_total
        wait_max = max(wait_max, cell.wait_ms_max)
        if cell.service == PERCENTILE_SERVICE:
            for index, count in enumerate(cell.buckets):
                buckets[index] += count
    timed = sum(buckets)
    if timed == 0:
        return LoadSummary(writes, busy, wait_max, 0, None, beyond_edges=False)
    needed = P95 * timed
    seen = 0
    p95: int | None = None
    for index, count in enumerate(buckets):
        seen += count
        if seen >= needed:
            p95 = DURATION_EDGES_MS[index] if index < len(DURATION_EDGES_MS) else None
            break
    return LoadSummary(
        writes, busy, wait_max, wait_total // writes if writes else 0, p95, p95 is None
    )


def grade(summary: LoadSummary, p95_warn_ms: int) -> LoadGrade:
    """Return which trigger of ADR 0036 holds: a busy timeout first, then a slow 95th percentile.

    Args:
        summary: The period to judge.
        p95_warn_ms: The latency above which the 95th percentile is too slow (class C setting,
            1000 in the ADR).
    """
    if summary.busy > 0:
        return LoadGrade.BUSY
    if summary.writes and (summary.beyond_edges or (summary.p95_ms or 0) > p95_warn_ms):
        return LoadGrade.SLOW
    return LoadGrade.OK


@dataclass
class _Hour:
    """The running counts of one hour in a recorder."""

    writes: int = 0
    busy: int = 0
    wait_ms_total: int = 0
    wait_ms_max: int = 0
    buckets: list[int] = field(default_factory=lambda: [0] * BUCKETS)


class LoadRecorder:
    """Collects write-transaction timings in the process until they are drained.

    ``record`` is called from every write transaction and does arithmetic only: no I/O, no
    awaiting, nothing that can fail a request. ``drain`` hands the counts over and starts from
    zero, so the store only ever adds.
    """

    def __init__(self, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        """Start empty; ``now`` says which hour a record belongs to."""
        self._now = now
        self._hours: dict[datetime, _Hour] = {}
        self._lock = threading.Lock()

    def record(self, *, wait_seconds: float, held_seconds: float, busy: bool) -> None:
        """Count one write transaction.

        Args:
            wait_seconds: How long it waited for the write lock.
            held_seconds: How long it held the transaction once it had the lock.
            busy: Whether it gave up on the lock (a busy timeout).
        """
        wait_ms = int(wait_seconds * 1000)
        with self._lock:
            hour = self._hours.setdefault(hour_of(self._now()), _Hour())
            hour.writes += 1
            hour.wait_ms_total += wait_ms
            hour.wait_ms_max = max(hour.wait_ms_max, wait_ms)
            if busy:
                hour.busy += 1
            else:
                hour.buckets[bucket_of(held_seconds * 1000)] += 1

    def drain(self, service: str) -> list[LoadCell]:
        """Return everything counted so far as cells of ``service`` and forget it."""
        with self._lock:
            taken, self._hours = self._hours, {}
        return [
            LoadCell(
                start,
                service,
                counts.writes,
                counts.busy,
                counts.wait_ms_total,
                counts.wait_ms_max,
                tuple(counts.buckets),
            )
            for start, counts in sorted(taken.items())
        ]

    def put_back(self, cells: Iterable[LoadCell]) -> None:
        """Take drained cells back in, for a flush that failed and will be tried again."""
        with self._lock:
            for cell in cells:
                hour = self._hours.setdefault(cell.hour, _Hour())
                hour.writes += cell.writes
                hour.busy += cell.busy
                hour.wait_ms_total += cell.wait_ms_total
                hour.wait_ms_max = max(hour.wait_ms_max, cell.wait_ms_max)
                for index, count in enumerate(cell.buckets):
                    hour.buckets[index] += count


RECORDER = LoadRecorder()
"""The process-wide recorder: the write transactions of this process (web or worker)."""
