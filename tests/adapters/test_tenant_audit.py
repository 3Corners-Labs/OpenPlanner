"""The security audit event of a row the second lock refused (ADR 0138 point 6)."""

from datetime import UTC, datetime

from app.adapters.tenant_audit import BOUNDARY_ACTION, TenantAudit
from app.domain.audit import Category, Outcome
from app.domain.tenant_context import TenantContext, TenantGuard
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import CommitFailingUnitOfWork, InMemoryUnitOfWork, State

NOW = datetime(2026, 12, 20, 9, tzinfo=UTC)


async def test_a_breach_becomes_one_security_event_and_is_cleared() -> None:
    uow = InMemoryUnitOfWork(State())
    guard = TenantGuard(TenantContext.for_organisations(frozenset({"demo"})), actor="sub-1")
    guard.refuse("bookings", "read")

    await TenantAudit(uow, FixedClock(NOW)).record(guard)
    await TenantAudit(uow, FixedClock(NOW)).record(guard)

    [event] = uow.state.audit
    assert (event.action, event.outcome, event.category) == (
        BOUNDARY_ACTION,
        Outcome.DENIED,
        Category.SECURITY,
    )
    assert event.actor == "sub-1"
    assert event.detail == "table:bookings,operation:read,context:organisations"
    assert guard.breaches == []


async def test_a_failing_audit_write_never_fails_the_request() -> None:
    uow = CommitFailingUnitOfWork(InMemoryUnitOfWork(State()))
    guard = TenantGuard(TenantContext.unbound())
    guard.refuse("groups", "write")

    await TenantAudit(uow, FixedClock(NOW)).record(guard)  # type: ignore[arg-type]

    assert guard.breaches == []
