"""The gate in front of a video booking: reads the chain, applies the organisation's policy.

``VideoGateService.decide`` is what the booking service is handed as its ``VideoGate``. It reads
the group's chain readiness (``ChainReadinessService``), the platform's limit for the age of a
check and the organisation's policy, both live, and gives the rule of ``app.domain.bookability``
the facts. A group without a Webex host is answered without reading anything.

A booking taken under ``book_and_warn`` leaves the system event ``booking.video_unavailable``
(``warn``), at the booking's group with the blocking code; the group check's own alert (ADR
0065) is the one that tells the planners the chain is down.
"""

from collections.abc import Callable
from datetime import timedelta

from app.domain.audit import Outcome as EventOutcome
from app.domain.bookability import OPEN, Decision, VideoGate, VideoPolicy, decide
from app.domain.chain_readiness_service import ChainReadinessService
from app.domain.errors import DomainError, ErrorCode
from app.domain.flow_resolver import resolve_flow
from app.domain.ports import UnitOfWork
from app.domain.scheduling import Group
from app.domain.service_flows import IntakeMode
from app.domain.system_log import SystemLog
from app.domain.tunable import value_of

WARNED_EVENT = "booking.video_unavailable"
"""System event of a booking taken while the chain was down (``book_and_warn``); the reason is
the blocking code."""


class VideoGateService:
    """Decides whether a booking for a group with video may be taken.

    Args:
        readiness: The current chain readiness service, as a function: the application
            rebuilds it with the integrations.
        max_age: How old the latest check may be (``chain_check_max_age_hours``).
        policy: The organisation's ``video_unavailable_policy``, by organisation id.
        system_log: Where the trace of a warned booking goes.
    """

    def __init__(
        self,
        readiness: Callable[[], ChainReadinessService],
        max_age: timedelta | Callable[[], timedelta],
        policy: Callable[[int], VideoPolicy],
        system_log: SystemLog,
    ) -> None:
        """Store the collaborators."""
        self._readiness = readiness
        self._max_age = max_age
        self._policy = policy
        self._system_log = system_log

    async def decide(self, group: Group) -> Decision:
        """Return the gate's answer for a booking in ``group`` now."""
        if not group.video_enabled:
            return OPEN
        return decide(
            await self._readiness().of(group),
            max_age=value_of(self._max_age),
            policy=self._policy(group.organisation_id),
        )

    async def warn(self, group: Group, booking_id: int | None, reason: str) -> None:
        """Leave the system event of a booking taken while the chain was down."""
        await self._system_log.record(
            WARNED_EVENT,
            EventOutcome.FAILURE,
            booking_id=booking_id,
            group_slug=group.slug,
            reason=reason,
        )


async def video_decision(
    uow: UnitOfWork, gate: VideoGate | None, group_slug: str, flow: str | None
) -> Decision:
    """Return what the gate says about a new booking in ``group_slug`` under ``flow``.

    Only a booking that is a video call is gated: a group without a host, a new flow without
    video and a service wired without a gate are open (ADR 0139 point 7). The flow is resolved
    as the booking itself resolves it, so an explicit ``flow`` that does not exist is refused here
    with the same error. Read before the booking's own transaction, which holds the write lock.

    Raises:
        DomainError: ``group_not_found`` or ``flow_not_available``.
    """
    if gate is None:
        return OPEN
    async with uow.read() as tx:
        group = await tx.get_group(group_slug)
        if group is None or group.is_archived:
            raise DomainError(ErrorCode.GROUP_NOT_FOUND)
        if not group.video_enabled:
            return OPEN
        resolved = await resolve_flow(tx, group.id, IntakeMode.APPOINTMENT, flow)
    if resolved is not None and not resolved.is_video:
        return OPEN
    return await gate.decide(group)
