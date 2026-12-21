"""The participant's journey on one booking, merged from what is stored (ADR 0076 step 3).

The booking page shows three lists: the call events, the booking's jobs and the requests made
to the video platform and the contact center. This module puts them in one chronological order
and says which of the steps are problems, so the page can show everything or *problems only*.
Pure and derived at render: nothing is stored, and a step carries the entry it stands for, so
the texts stay with the layer that translates them.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.audit import PROBLEMS, AuditEvent
from app.domain.calls import BookingEvent, EventKind
from app.domain.job_plan import JobStatus, JobSummary

PROBLEM_EVENTS = frozenset(
    {
        EventKind.MEETING_FAILED,
        EventKind.TRIAL_FAILED,
        EventKind.TASK_FAILED,
        EventKind.END_NOT_POSSIBLE,
        EventKind.FALLBACK_QUEUED,
        EventKind.INTEGRATION_ERROR,
    }
)
"""The call events that mean something went wrong: a meeting, a trial meeting or a task that
could not be made, a task that could not be ended, a booking that fell back to the own queue
and an integration error. A fixed rule of ADR 0076 step 3, not a setting."""


class JourneySource(StrEnum):
    """Where a step of the journey comes from."""

    EVENT = "event"
    """A call event of the booking (``BookingEvent``)."""
    JOB = "job"
    """One of the booking's jobs, including a message that was not delivered."""
    REQUEST = "request"
    """A request made to the video platform or the contact center."""
    SIGNAL = "signal"
    """The derived signal *the link was followed, nobody entered* (ADR 0076 step 2)."""


@dataclass(frozen=True)
class JourneyStep:
    """One step of the journey: when, where it comes from, what it is, and whether it went wrong.

    Attributes:
        at: When it happened, or for a job when it ran or is planned to run (UTC).
        source: The list the step comes from.
        problem: Whether it is something that went wrong.
        entry: The event, job or request the step stands for; ``None`` for the signal.
    """

    at: datetime
    source: JourneySource
    problem: bool
    entry: BookingEvent | JobSummary | AuditEvent | None = None


def journey(
    events: Sequence[BookingEvent],
    jobs: Sequence[JobSummary],
    requests: Sequence[AuditEvent],
    signal_at: datetime | None = None,
) -> list[JourneyStep]:
    """Merge a booking's events, jobs and requests into one chronological list.

    Args:
        events: The call events of the booking.
        jobs: The booking's jobs.
        requests: The requests made for the booking (audit events).
        signal_at: When the signal *the link was followed, nobody entered* holds from (the
            click plus the organisation's wait), or ``None`` when it does not hold.

    Returns:
        The steps, oldest first; steps at the same time keep the order events, jobs, requests,
        signal. A failed job is a problem, a pending or finished one is not; a request is a
        problem when it was refused, failed or is retried.
    """
    steps = [JourneyStep(e.at, JourneySource.EVENT, e.kind in PROBLEM_EVENTS, e) for e in events]
    steps += [
        JourneyStep(j.run_at, JourneySource.JOB, j.status is JobStatus.FAILED, j) for j in jobs
    ]
    steps += [JourneyStep(r.at, JourneySource.REQUEST, r.outcome in PROBLEMS, r) for r in requests]
    if signal_at is not None:
        steps.append(JourneyStep(signal_at, JourneySource.SIGNAL, True))
    return sorted(steps, key=lambda step: step.at)


def problems_only(steps: Sequence[JourneyStep]) -> list[JourneyStep]:
    """Return the steps that are problems, in the same order."""
    return [step for step in steps if step.problem]
