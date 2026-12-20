"""In-memory ``BillingProvider``: the payment provider of a shared installation (ADR 0145).

The fake keeps checkouts and subscriptions in dictionaries and records every change and every
usage report, so a test reads what OpenPlanner asked of the provider. ``pay`` stands in for a
buyer who completes the hosted checkout.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from app.domain.billing import (
    BillingSubscription,
    ChangeTiming,
    CheckoutResult,
    CheckoutStart,
    FetchedSubscription,
    PaidCheckout,
    SubscriptionStatus,
)
from app.domain.ports import IntegrationError


@dataclass
class FakeBillingProvider:
    """A provider that answers from memory; ``down`` makes every call fail as unreachable."""

    checkouts: dict[str, tuple[str, str, CheckoutResult]] = field(default_factory=dict)
    subscriptions: dict[str, tuple[str, BillingSubscription]] = field(default_factory=dict)
    changes: list[tuple[str, str, ChangeTiming]] = field(default_factory=list)
    usage: list[tuple[str, str, int, datetime]] = field(default_factory=list)
    down: bool = False

    def _up(self) -> None:
        if self.down:
            raise IntegrationError("unreachable", retryable=True)

    async def start_checkout(
        self, tenant: str, price: str, success_url: str, cancel_url: str
    ) -> CheckoutStart:
        self._up()
        reference = f"cs_{len(self.checkouts) + 1}"
        self.checkouts[reference] = (tenant, price, CheckoutResult())
        return CheckoutStart(f"https://checkout.invalid/{reference}", reference)

    def pay(self, reference: str, period_end: datetime) -> str:
        """Complete the checkout ``reference`` and return the subscription it made."""
        tenant, price, _ = self.checkouts[reference]
        subscription = f"sub_{len(self.subscriptions) + 1}"
        customer = f"cus_{len(self.subscriptions) + 1}"
        self.checkouts[reference] = (
            tenant,
            price,
            CheckoutResult(PaidCheckout(customer, subscription)),
        )
        self.subscriptions[subscription] = (
            tenant,
            BillingSubscription(SubscriptionStatus.ACTIVE, price, period_end),
        )
        return subscription

    async def fetch_checkout(self, reference: str) -> CheckoutResult:
        self._up()
        return self.checkouts[reference][2]

    async def fetch_subscription(self, reference: str) -> BillingSubscription:
        self._up()
        return self.subscriptions[reference][1]

    async def list_subscriptions(self) -> Sequence[FetchedSubscription]:
        self._up()
        return [FetchedSubscription(ref, t, s) for ref, (t, s) in self.subscriptions.items()]

    async def customer_portal(self, customer: str, return_url: str) -> str:
        self._up()
        return f"https://portal.invalid/{customer}"

    async def change_price(self, subscription: str, price: str, timing: ChangeTiming) -> None:
        self._up()
        self.changes.append((subscription, price, timing))
        if timing is ChangeTiming.NOW:
            tenant, current = self.subscriptions[subscription]
            self.subscriptions[subscription] = (tenant, replace(current, price=price))

    async def cancel_at_period_end(self, subscription: str) -> None:
        self._up()
        tenant, current = self.subscriptions[subscription]
        self.subscriptions[subscription] = (tenant, replace(current, ends_at_period_end=True))

    async def report_usage(self, customer: str, meter: str, count: int, at: datetime) -> None:
        self._up()
        self.usage.append((customer, meter, count, at))
