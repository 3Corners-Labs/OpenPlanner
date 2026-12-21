"""Whether a group that offers video may take a booking now (ADR 0139 points 7 to 9).

A pure rule over the group's chain readiness (``app.domain.chain_readiness``): the participant
is promised a video call, so the booking is taken only while the chain that makes it holds. The
chain holds while the latest connection check did not fail and is not older than
``chain_check_max_age_hours``; the worker's own findings (a heartbeat gone, failed jobs) are not
a reason to refuse. A group that was never checked is checked first by the worker and
not refused for it; a group without a Webex host is never affected.

What happens to a booking that is blocked is the organisation's choice
(``video_unavailable_policy``, class D): ``refuse`` (the default) or ``book_and_warn``, which
takes it and leaves a trace for the planners. Switching the rule off is not a choice.

    decide(readiness, max_age=..., policy=...) ─► Decision
"""

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Protocol

from app.domain.chain_readiness import ChainReadiness
from app.domain.checks import CheckArea, CheckStatus
from app.domain.scheduling import Group

CHECK_STALE = "check_stale"
"""The reason of a group whose latest check is older than the platform allows."""


class VideoPolicy(StrEnum):
    """What the organisation does with a booking the chain cannot make a meeting for."""

    REFUSE = "refuse"
    """No times are offered and the booking route answers ``video_unavailable``."""

    BOOK_AND_WARN = "book_and_warn"
    """The booking is taken and the planners find a system event about it."""


class GateOutcome(StrEnum):
    """What the gate says about one booking."""

    OPEN = "open"
    """Nothing in the way."""

    REFUSED = "refused"
    """The chain is down and the policy is ``refuse``."""

    WARNED = "warned"
    """The chain is down and the policy is ``book_and_warn``: take it, leave a trace."""


@dataclass(frozen=True)
class Decision:
    """The gate's answer.

    Attributes:
        outcome: Open, refused or warned.
        reason: The code that blocks (a failing finding's, ``no_provider`` or ``check_stale``);
            empty when the outcome is ``OPEN``.
    """

    outcome: GateOutcome
    reason: str = ""

    @property
    def refused(self) -> bool:
        """Whether no booking may be taken."""
        return self.outcome is GateOutcome.REFUSED


OPEN = Decision(GateOutcome.OPEN)


class VideoGate(Protocol):
    """What the booking service asks before it offers times or takes a video booking."""

    async def decide(self, group: Group) -> Decision:
        """Return the gate's answer for a booking in ``group`` now."""
        ...

    async def warn(self, group: Group, booking_id: int | None, reason: str) -> None:
        """Leave the trace of a booking taken while the chain was down."""
        ...


def decide(readiness: ChainReadiness, *, max_age: timedelta, policy: VideoPolicy) -> Decision:
    """Return whether a booking may be taken in the state ``readiness`` describes.

    Args:
        readiness: The group's chain readiness now.
        max_age: How old the latest check may be before the chain counts as unknown.
        policy: What to do with a booking the chain cannot serve.
    """
    reason = _blocker(readiness, max_age)
    if reason is None:
        return OPEN
    return Decision(
        GateOutcome.REFUSED if policy is VideoPolicy.REFUSE else GateOutcome.WARNED, reason
    )


def _blocker(readiness: ChainReadiness, max_age: timedelta) -> str | None:
    """Return the code that blocks video bookings, or ``None`` when nothing does.

    The worker's findings do not count (ADR 0139 point 7): a worker that stands still for a
    while, as after an update, delays a meeting that the retry of point 10 still makes; it does
    not turn participants away. The readiness API and the checklist still show them.
    """
    failing = next(
        (
            r.code
            for r in readiness.reasons
            if r.status is CheckStatus.FAIL and r.area is not CheckArea.WORKER
        ),
        None,
    )
    if failing is not None:
        return failing
    if readiness.check_age is None:
        return None  # not applicable, or never checked: the worker checks first
    return CHECK_STALE if readiness.check_age > max_age else None
