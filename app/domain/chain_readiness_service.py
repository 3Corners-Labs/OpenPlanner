"""Gathers what a group's chain says right now (ADR 0139 point 5).

The facts are the ones the screens already read: whether a meeting could be made for the
organisation (``CallService``), the group's latest connection check and the live state of the
worker and its queue (``IntegrationCheckService``). The rule that joins them is
``app.domain.chain_readiness.chain_readiness``.

    of(group) ─► provider? + latest check + live worker findings ─► ChainReadiness

The caller has already been authorised for the group: the machine API through its scope
(``readiness:read``, ADR 0023), never this service. Both services are handed over as functions,
because the application rebuilds them when the integrations change.
"""

from collections.abc import Callable

from app.domain.call_service import CallService
from app.domain.chain_readiness import ChainReadiness, chain_readiness
from app.domain.integration_check import IntegrationCheckService
from app.domain.ports import Clock, UnitOfWork
from app.domain.scheduling import Group


class ChainReadinessService:
    """Application service answering whether a group can take video bookings.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        calls: The current call service, for the provider question.
        checks: The current integration check service, for the live worker findings.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        calls: Callable[[], CallService],
        checks: Callable[[], IntegrationCheckService],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._calls = calls
        self._checks = checks

    async def of(self, group: Group) -> ChainReadiness:
        """Return the chain readiness of ``group``, an already authorised group."""
        async with self._uow.read() as tx:
            check = await tx.get_group_check(group.id)
        return chain_readiness(
            group,
            provider=await self._calls().can_make_meetings(group),
            check=check,
            worker=await self._checks().worker_status(group),
            now=self._clock.now(),
        )
