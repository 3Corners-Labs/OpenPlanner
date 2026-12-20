"""The security audit event of a row the second lock refused (ADR 0138 point 6).

The lock refuses inside the request's or job's own transaction, which then rolls back; an
audit event written there would roll back with it. So the lock records each breach on the
``TenantGuard`` and the edge (the HTTP middleware, the job runner) hands the guard here once
the request or job is over. The event says which table and which kind of context, never a
row, an id or a value.
"""

import structlog

from app.domain.audit import AuditEvent, Category, Outcome, Source
from app.domain.errors import ErrorCode
from app.domain.ports import Clock, UnitOfWork
from app.domain.tenant_context import TenantGuard, platform_work

log = structlog.get_logger(__name__)

BOUNDARY_ACTION = "tenancy.boundary"
"""The audit action of a refused row."""


class TenantAudit:
    """Writes the breaches of a finished request or job as security audit events.

    Args:
        uow: Opens the transaction the events are written in.
        clock: Stamps them.
    """

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        """Store the unit of work and the clock."""
        self._uow = uow
        self._clock = clock

    async def record(self, guard: TenantGuard) -> None:
        """Write one event per breach on ``guard`` and clear them; never raise.

        The write is platform work: the event is the installation's, about a refused
        organisation, and the request's own context may be the reason it was refused.
        """
        if not guard.breaches:
            return
        breaches, guard.breaches = list(guard.breaches), []
        at = self._clock.now()
        try:
            with platform_work():
                async with self._uow.locked() as tx:
                    for breach in breaches:
                        await tx.add_audit_event(
                            AuditEvent(
                                at=at,
                                actor=guard.actor,
                                action=BOUNDARY_ACTION,
                                outcome=Outcome.DENIED,
                                reason=ErrorCode.TENANT_BOUNDARY.value,
                                detail=(
                                    f"table:{breach.table},operation:{breach.operation},"
                                    f"context:{breach.kind.value}"
                                ),
                                source=Source.SYSTEM,
                                category=Category.SECURITY,
                            )
                        )
        except Exception as exc:  # the request or job is over; nothing may fail it now
            log.error("tenancy.audit_failed", error=type(exc).__name__)
