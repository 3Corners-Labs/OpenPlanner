"""The security events of rows the second lock refused (ADR 0138 point 6)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.audit import Category, Outcome
from app.domain.security_log import TENANT_BOUNDARY, SecurityLog, record_breaches
from app.domain.tenant_context import TenantContext, TenantGuard
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import CommitFailingUnitOfWork, InMemoryUnitOfWork, State

NOW = datetime(2026, 12, 20, 9, tzinfo=UTC)
DEMO = TenantContext.for_organisations(frozenset({"demo"}))


def _security(uow: InMemoryUnitOfWork | CommitFailingUnitOfWork) -> SecurityLog:
    return SecurityLog(uow, FixedClock(NOW), timedelta(minutes=15))  # type: ignore[arg-type]


async def test_a_breach_becomes_one_security_event_and_is_cleared() -> None:
    uow = InMemoryUnitOfWork(State())
    guard = TenantGuard(DEMO, actor="sub-1")
    guard.refuse("bookings", "read")

    await record_breaches(guard, _security(uow))

    [event] = uow.state.audit
    assert (event.action, event.outcome, event.category) == (
        TENANT_BOUNDARY,
        Outcome.DENIED,
        Category.SECURITY,
    )
    assert (event.actor, event.reason) == ("sub-1", "tenant_boundary")
    assert event.detail == "table:bookings,operation:read,context:organisations"  # no subject
    assert guard.breaches == []


async def test_a_page_that_breaches_on_every_request_writes_one_event_per_window() -> None:
    uow = InMemoryUnitOfWork(State())
    security = _security(uow)
    for _ in range(5):
        guard = TenantGuard(DEMO, actor="sub-1")
        guard.refuse("bookings", "read")
        await record_breaches(guard, security)

    assert len(uow.state.audit) == 1


async def test_a_breach_of_one_person_does_not_hide_another_persons() -> None:
    uow = InMemoryUnitOfWork(State())
    security = _security(uow)
    for actor in ("sub-1", "sub-2"):
        guard = TenantGuard(DEMO, actor=actor)
        guard.refuse("bookings", "read")
        await record_breaches(guard, security)

    assert [event.actor for event in uow.state.audit] == ["sub-1", "sub-2"]


async def test_a_failing_write_raises_for_the_edge_and_clears_the_breaches() -> None:
    guard = TenantGuard(TenantContext.unbound())
    guard.refuse("groups", "write")

    with pytest.raises(RuntimeError):
        await record_breaches(guard, _security(CommitFailingUnitOfWork(InMemoryUnitOfWork())))

    assert guard.breaches == []


async def test_one_failed_write_does_not_drop_the_other_breaches() -> None:
    uow = InMemoryUnitOfWork(State())
    security = _security(uow)
    record = security.record
    calls = 0

    async def fail_first(*args: object, **kwargs: object) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("busy")
        return await record(*args, **kwargs)  # type: ignore[arg-type]

    security.record = fail_first  # type: ignore[method-assign]
    guard = TenantGuard(DEMO, actor="sub-1")
    guard.refuse("bookings", "read")
    guard.refuse("slots", "read")

    with pytest.raises(RuntimeError):
        await record_breaches(guard, security)

    assert [event.detail.split(",")[0] for event in uow.state.audit] == ["table:slots"]


async def test_a_failed_write_does_not_hold_back_the_next_event_of_its_kind() -> None:
    uow = InMemoryUnitOfWork(State())
    failing = _security(CommitFailingUnitOfWork(uow))
    guard = TenantGuard(DEMO, actor="sub-1")
    guard.refuse("bookings", "read")
    with pytest.raises(RuntimeError):
        await record_breaches(guard, failing)

    failing._uow = uow  # noqa: SLF001 - the database is back
    guard.refuse("bookings", "read")
    await record_breaches(guard, failing)

    assert len(uow.state.audit) == 1


async def test_many_actors_past_the_cap_share_one_window() -> None:
    uow = InMemoryUnitOfWork(State())
    security = SecurityLog(uow, FixedClock(NOW), timedelta(minutes=15), max_sources=2)
    for n in range(6):
        guard = TenantGuard(DEMO, actor=f"sub-{n}")
        guard.refuse("bookings", "read")
        await record_breaches(guard, security)

    assert [event.actor for event in uow.state.audit] == ["sub-0", "sub-1", "sub-2"]


async def test_a_write_cancelled_or_failed_keeps_what_came_in_meanwhile() -> None:
    uow = InMemoryUnitOfWork(State())
    security = _security(uow)
    write = security._write  # noqa: SLF001 - the write that is pending

    async def held(*args: object) -> None:
        guard = TenantGuard(DEMO, actor="sub-1")
        guard.refuse("bookings", "read")
        await record_breaches(guard, security)  # comes in while the first is pending
        raise asyncio.CancelledError

    security._write = held  # type: ignore[method-assign]  # noqa: SLF001
    first = TenantGuard(DEMO, actor="sub-1")
    first.refuse("bookings", "read")
    with pytest.raises(asyncio.CancelledError):
        await record_breaches(first, security)

    security._write = write  # type: ignore[method-assign]  # noqa: SLF001
    again = TenantGuard(DEMO, actor="sub-1")
    again.refuse("bookings", "read")
    await record_breaches(again, security)

    [event] = uow.state.audit
    assert event.detail.endswith("suppressed:1")
