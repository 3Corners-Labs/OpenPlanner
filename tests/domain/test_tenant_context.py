"""The tenant context and the second lock's decision (ADR 0138 point 6)."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace

import pytest

from app.domain.audit import ANONYMOUS_ACTOR
from app.domain.authorization import Grant, Principal
from app.domain.errors import ErrorCode
from app.domain.tenant_context import (
    TenantContext,
    TenantGuard,
    TenantKind,
    current_guard,
    narrow_tenant,
    platform_work,
    tenant_scope,
)
from tests.support.agent_api import api_caller


def _person(*grants: Grant) -> Principal:
    return Principal("sub-1", "Ada", frozenset(grants))


def test_a_superuser_acts_for_the_platform() -> None:
    context = TenantContext.for_principal(_person(Grant("superuser")))

    assert context.kind is TenantKind.PLATFORM


def test_an_admin_acts_for_the_organisations_of_every_grant() -> None:
    context = TenantContext.for_principal(
        _person(Grant("org_admin", "demo"), Grant("group_admin", "andere", "team"))
    )

    assert context == TenantContext.for_organisations(frozenset({"demo", "andere"}))


def test_an_unbound_guard_binds_to_the_first_organisation() -> None:
    guard = TenantGuard(TenantContext.unbound())

    assert guard.admits(1)
    assert guard.admits(1)
    assert not guard.admits(2)


def test_an_organisations_guard_admits_its_resolved_ids_only() -> None:
    guard = TenantGuard(TenantContext.for_organisations(frozenset({"demo"})))

    assert guard.needs_ids
    guard.resolve(frozenset({1}))

    assert not guard.needs_ids
    assert guard.admits(1)
    assert not guard.admits(2)


def test_a_platform_guard_admits_everything_and_needs_nothing() -> None:
    guard = TenantGuard(TenantContext.platform())

    assert guard.is_platform
    assert not guard.needs_ids
    assert guard.admits(1)
    assert guard.admits(2)


def test_a_refusal_records_the_breach_without_the_row() -> None:
    guard = TenantGuard(TenantContext.unbound())

    error = guard.refuse("bookings", "read")

    assert error.code is ErrorCode.TENANT_BOUNDARY
    assert error.field == "bookings"
    assert [(b.table, b.kind, b.operation) for b in guard.breaches] == [
        ("bookings", TenantKind.UNBOUND, "read")
    ]


def test_narrowing_replaces_the_context_and_forgets_the_binding() -> None:
    with tenant_scope() as guard:
        assert guard.admits(2)
        narrow_tenant(TenantContext.for_organisations(frozenset({"demo"})), "sub-1")

    assert guard.actor == "sub-1"
    assert guard.needs_ids
    guard.resolve(frozenset({1}))
    assert guard.admits(1)


def test_outside_a_request_there_is_no_guard_and_narrowing_does_nothing() -> None:
    narrow_tenant(TenantContext.platform(), "sub-1")

    assert current_guard() is None


def test_scopes_and_platform_work_restore_the_previous_guard() -> None:
    with tenant_scope() as outer:
        assert outer.actor == ANONYMOUS_ACTOR
        with platform_work():
            inner = current_guard()
            assert inner is not None
            assert inner.is_platform
        assert current_guard() is outer
    assert current_guard() is None


@pytest.mark.parametrize("kind", list(TenantKind))
def test_every_kind_has_a_value_for_the_audit_detail(kind: TenantKind) -> None:
    assert kind.value.isidentifier()


def test_a_principal_without_grants_admits_no_organisation() -> None:
    """No rights must produce an empty context, never an unbound first-row allowance."""
    context = TenantContext.for_principal(_person())
    assert context.kind is TenantKind.ORGANISATIONS
    assert context.organisations == frozenset()
    guard = TenantGuard(context)
    guard.resolve(frozenset())

    assert not guard.admits(1)


def test_a_machine_context_stays_with_its_organisation_despite_group_names() -> None:
    """The controller boundary is the bot's organisation; Scope handles its groups."""
    client = replace(api_caller().client, groups=frozenset({"acme"}))

    context = TenantContext.for_client(client)

    assert context.kind is TenantKind.ORGANISATIONS
    assert context.organisations == frozenset({"demo"})


def test_an_unresolved_organisation_context_never_admits_a_row() -> None:
    """An adapter that forgot to resolve the context must fail closed."""
    guard = TenantGuard(TenantContext.for_organisations(frozenset({"demo"})))

    with pytest.raises(LookupError):
        guard.admits(1)


def test_narrowing_discards_previously_resolved_organisation_ids() -> None:
    """A context replacement must not inherit the previous organisation's access."""
    guard = TenantGuard(TenantContext.for_organisations(frozenset({"demo"})))
    guard.resolve(frozenset({1}))
    guard.narrow(TenantContext.for_organisations(frozenset({"acme"})), "sub-acme")
    guard.resolve(frozenset({2}))

    assert not guard.admits(1)
    assert guard.admits(2)


def test_replacing_an_unbound_context_discards_its_first_row_binding() -> None:
    """The next context gets its own binding even when both contexts start unbound."""
    guard = TenantGuard(TenantContext.unbound())
    assert guard.admits(1)
    guard.narrow(TenantContext.unbound(), "sub-acme")

    assert guard.admits(2)
    assert not guard.admits(1)


def test_platform_work_keeps_the_request_guard_for_pending_writes() -> None:
    """The adapter needs the original guard to check an autoflush inside platform work."""
    with tenant_scope() as request_guard:
        assert request_guard.admits(1)
        with platform_work():
            platform_guard = current_guard()
            assert platform_guard is not None
            assert platform_guard.parent is request_guard
            assert not platform_guard.parent.admits(2)


@pytest.mark.parametrize("scope", [tenant_scope, platform_work], ids=["request", "platform"])
def test_an_exception_restores_the_outer_tenant_guard(
    scope: Callable[[], AbstractContextManager[object]],
) -> None:
    """An aborted inner operation must not leave the task with its context or privileges."""
    with tenant_scope() as outer:
        assert outer.admits(1)
        with pytest.raises(RuntimeError), scope():
            raise RuntimeError

        assert current_guard() is outer
        assert not outer.admits(2)
    assert current_guard() is None


async def test_concurrent_requests_have_independent_bindings_and_breaches() -> None:
    """Interleaved requests must not share the mutable guard stored in the context."""
    first_ready, second_ready = asyncio.Event(), asyncio.Event()

    async def request(
        own: int, foreign: int, ready: asyncio.Event, other: asyncio.Event
    ) -> tuple[bool, int]:
        """Bind, let the other request run, then check the original request's boundary."""
        with tenant_scope() as guard:
            assert guard.admits(own)
            ready.set()
            await other.wait()
            assert current_guard() is guard
            allowed = guard.admits(foreign)
            if own == 1:
                guard.refuse("bookings", "read")
            await asyncio.sleep(0)
            return allowed, len(guard.breaches)

    with tenant_scope() as outer:
        results = await asyncio.wait_for(
            asyncio.gather(
                request(1, 2, first_ready, second_ready), request(2, 1, second_ready, first_ready)
            ),
            timeout=5,
        )
        assert results == [(False, 1), (False, 0)]
        assert current_guard() is outer
