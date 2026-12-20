"""The tenant context and the second lock's decision (ADR 0138 point 6)."""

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
