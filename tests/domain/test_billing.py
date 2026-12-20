"""Tests for the rules of plans and billing (ADR 0145), without the payment provider."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.billing import (
    BillingEventKind,
    BillingMode,
    BillingSubscription,
    ChangeTiming,
    DunningPeriods,
    Plan,
    PlanLimits,
    SubscriptionStatus,
    Term,
    Use,
    fits,
    plan_change,
    tenant_state,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import BillingProvider, IntegrationError
from app.domain.tenancy import TenantState
from tests.fakes.billing import FakeBillingProvider

NOW = datetime(2027, 3, 1, 9, tzinfo=UTC)
PERIODS = DunningPeriods(restrict_after=21, suspend_after=51)
STALE = timedelta(hours=48)


def plan(code: str, services: int, seats: int) -> Plan:
    """Return a plan with the given priced quotas and fixed fair-use limits."""
    return Plan(code, PlanLimits(services, seats, 2000, 5000, 1000, 600), f"{code}-y", f"{code}-m")


START, TEAM, LARGE = plan("start", 2, 10), plan("team", 5, 25), plan("large", 15, 100)


def unpaid(
    days: float, status: SubscriptionStatus = SubscriptionStatus.PAST_DUE
) -> BillingSubscription:
    """Return a subscription unpaid for ``days`` days at ``NOW``."""
    return BillingSubscription(
        status, "team-y", NOW + timedelta(days=300), NOW - timedelta(days=days)
    )


def state(
    subscription: BillingSubscription,
    *,
    mode: BillingMode = BillingMode.PSP,
    current: TenantState = TenantState.ACTIVE,
    synced_hours_ago: float = 1,
) -> TenantState:
    """Return ``tenant_state`` at ``NOW`` with the default timeline."""
    return tenant_state(
        mode=mode,
        current=current,
        subscription=subscription,
        periods=PERIODS,
        synced_at=NOW - timedelta(hours=synced_hours_ago),
        stale_after=STALE,
        now=NOW,
    )


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (0, TenantState.ACTIVE),
        (14, TenantState.ACTIVE),
        (20.9, TenantState.ACTIVE),
        (21, TenantState.RESTRICTED),
        (50.9, TenantState.RESTRICTED),
        (51, TenantState.SUSPENDED),
        (400, TenantState.SUSPENDED),
    ],
)
def test_an_unpaid_tenant_follows_the_timeline(days: float, expected: TenantState) -> None:
    """ADR 0145 point 14: restricted on day 21, suspended on day 51, never terminated."""
    assert state(unpaid(days)) is expected


def test_a_checkout_that_was_never_paid_follows_the_same_timeline() -> None:
    """Point 19: a tenant the superuser made in mode psp runs the timeline from its creation."""
    assert state(unpaid(30, SubscriptionStatus.PENDING)) is TenantState.RESTRICTED


@pytest.mark.parametrize("current", [TenantState.RESTRICTED, TenantState.SUSPENDED])
def test_a_payment_makes_the_tenant_active_at_once(current: TenantState) -> None:
    paid = BillingSubscription(SubscriptionStatus.ACTIVE, "team-y", NOW + timedelta(days=365))
    assert state(paid, current=current) is TenantState.ACTIVE


def test_only_the_customers_notice_terminates_and_nothing_revives_it() -> None:
    """Points 14 and 16: an ended subscription terminates; a terminated tenant stays so."""
    ended = BillingSubscription(SubscriptionStatus.ENDED, "team-y", NOW - timedelta(days=1))
    paid = BillingSubscription(SubscriptionStatus.ACTIVE, "team-y", NOW + timedelta(days=365))
    assert state(ended) is TenantState.TERMINATED
    assert state(paid, current=TenantState.TERMINATED) is TenantState.TERMINATED


@pytest.mark.parametrize("current", list(TenantState))
def test_a_tenant_on_contract_never_changes_by_itself(current: TenantState) -> None:
    """Point 13: the accounting invoices it; the provider's state is not read."""
    assert state(unpaid(90), mode=BillingMode.CONTRACT, current=current) is current


def test_an_outage_of_the_provider_never_restricts_a_tenant() -> None:
    """Point 12: beyond ``billing_sync_stale_hours`` the state stays as it was."""
    assert state(unpaid(30), synced_hours_ago=49) is TenantState.ACTIVE
    assert state(unpaid(30), synced_hours_ago=47) is TenantState.RESTRICTED


def test_the_state_is_the_same_however_often_it_is_derived() -> None:
    """Point 11: a replayed event that makes us fetch again changes nothing."""
    first = state(unpaid(25))
    assert state(unpaid(25), current=first) is first


@pytest.mark.parametrize("held", [TenantState.RESTRICTED, TenantState.SUSPENDED])
def test_a_payment_never_loosens_what_the_superuser_set(held: TenantState) -> None:
    """A tenant the superuser restricted or suspended by hand stays so when it pays."""
    paid = BillingSubscription(SubscriptionStatus.ACTIVE, "team-y", NOW + timedelta(days=365))
    derived = tenant_state(
        mode=BillingMode.PSP,
        current=held,
        subscription=paid,
        periods=PERIODS,
        synced_at=NOW,
        stale_after=STALE,
        now=NOW,
        held=held,
    )
    assert derived is held
    late = tenant_state(
        mode=BillingMode.PSP,
        current=TenantState.RESTRICTED,
        subscription=unpaid(60),
        periods=PERIODS,
        synced_at=NOW,
        stale_after=STALE,
        now=NOW,
        held=TenantState.RESTRICTED,
    )
    assert late is TenantState.SUSPENDED


@pytest.mark.parametrize("status", [SubscriptionStatus.PENDING, SubscriptionStatus.PAST_DUE])
def test_an_unpaid_subscription_names_since_when(status: SubscriptionStatus) -> None:
    """Without the moment it became unpaid the timeline would never start."""
    with pytest.raises(DomainError, match="unpaid_since"):
        BillingSubscription(status, "team-y", NOW)


@pytest.mark.parametrize("status", [SubscriptionStatus.ACTIVE, SubscriptionStatus.ENDED])
def test_a_paid_or_ended_subscription_has_no_unpaid_date(status: SubscriptionStatus) -> None:
    """An adapter that mixes the two up is caught, not read as a paid tenant."""
    with pytest.raises(DomainError, match="unpaid_since"):
        BillingSubscription(status, "team-y", NOW, NOW - timedelta(days=3))


def test_use_fits_a_plan_on_both_priced_quotas() -> None:
    assert fits(TEAM.limits, Use(5, 25))
    assert not fits(TEAM.limits, Use(6, 1))
    assert not fits(TEAM.limits, Use(1, 26))


@pytest.mark.parametrize(
    ("current", "term", "new", "new_term", "timing"),
    [
        (START, Term.YEAR, TEAM, Term.YEAR, ChangeTiming.NOW),
        (TEAM, Term.MONTH, TEAM, Term.YEAR, ChangeTiming.NOW),
        (TEAM, Term.YEAR, START, Term.YEAR, ChangeTiming.PERIOD_END),
        (TEAM, Term.YEAR, TEAM, Term.MONTH, ChangeTiming.PERIOD_END),
        (START, Term.YEAR, LARGE, Term.MONTH, ChangeTiming.PERIOD_END),
        (TEAM, Term.YEAR, plan("wide", 10, 20), Term.YEAR, ChangeTiming.PERIOD_END),
    ],
)
def test_up_at_once_and_down_at_the_end_of_the_period(
    current: Plan, term: Term, new: Plan, new_term: Term, timing: ChangeTiming
) -> None:
    """Point 15: more of both, or month to year, is an upgrade; anything lower waits."""
    assert plan_change(current, term, new, new_term, Use(1, 5)) is timing


def test_a_change_must_change_something_and_fit() -> None:
    with pytest.raises(DomainError) as same:
        plan_change(TEAM, Term.YEAR, TEAM, Term.YEAR, Use(1, 1))
    assert same.value.code is ErrorCode.PLAN_CHANGE_SAME
    with pytest.raises(DomainError) as too_big:
        plan_change(TEAM, Term.YEAR, START, Term.YEAR, Use(3, 5))
    assert too_big.value.code is ErrorCode.PLAN_CHANGE_DOES_NOT_FIT


@pytest.mark.parametrize("code", ["", "Team", "team plan", "-team", "x" * 41])
def test_a_plan_code_is_a_code_like_every_other(code: str) -> None:
    with pytest.raises(DomainError) as refused:
        plan(code, 1, 1)
    assert (refused.value.code, refused.value.field) == (
        ErrorCode.INVALID_CONFIGURATION,
        "plan_code",
    )


def test_a_plan_names_its_price_per_term() -> None:
    assert (TEAM.price(Term.YEAR), TEAM.price(Term.MONTH)) == ("team-y", "team-m")


def test_the_accepted_events_are_a_closed_list() -> None:
    assert {kind.value for kind in BillingEventKind} == {
        "checkout_completed",
        "subscription_changed",
        "invoice_paid",
        "invoice_payment_failed",
    }


async def test_the_fake_provider_is_a_billing_provider() -> None:
    """The fake later steps test with keeps the port's contract: references in, states out."""
    fake = FakeBillingProvider()
    provider: BillingProvider = fake
    start = await provider.start_checkout(
        "t-1", "team-y", "https://a.invalid/ok", "https://a.invalid/no"
    )
    assert (await provider.fetch_checkout(start.reference)).paid is None
    reference = fake.pay(start.reference, NOW + timedelta(days=365))
    paid = (await provider.fetch_checkout(start.reference)).paid
    assert paid is not None
    assert paid.subscription == reference
    assert (await provider.fetch_subscription(reference)).status is SubscriptionStatus.ACTIVE
    await provider.change_price(reference, "large-y", ChangeTiming.NOW)
    await provider.cancel_at_period_end(reference)
    listed = await provider.list_subscriptions()
    assert [
        (s.tenant, s.subscription.price, s.subscription.ends_at_period_end) for s in listed
    ] == [("t-1", "large-y", True)]
    fake.down = True
    with pytest.raises(IntegrationError, match="unreachable"):
        await provider.fetch_subscription(reference)
