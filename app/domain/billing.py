"""Plans and billing of a tenant (ADR 0145): the rules, without the payment provider.

A *plan* is a set of the six quotas of ADR 0138 point 14, of which services and staff seats
are the priced ones (fixed bundles, ADR 0145 point 7); the amounts live only at the provider.
What the provider says about a tenant's subscription is normalised into a ``BillingSubscription``,
and ``tenant_state`` derives from it, and from the dunning periods, which of ADR 0138's four
states the tenant is in. The derivation is a pure function of what was *fetched* from the
provider (ADR 0145 point 11): applying it twice changes nothing, and an event's body never
decides a state.

Nothing here holds personal data: a subscription is references, a state and dates (ADR 0145
point 4). The provider itself is behind ``BillingProvider`` in ``app.domain.ports``.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.errors import DomainError, ErrorCode
from app.domain.routing import SUBJECT_CODE
from app.domain.tenancy import TenantState


class Term(StrEnum):
    """How long one paid period of a subscription runs (ADR 0145 point 5)."""

    YEAR = "year"
    """The default: one payment a year, cheaper than twelve monthly ones."""
    MONTH = "month"


class BillingMode(StrEnum):
    """How a tenant pays (ADR 0145 point 13)."""

    PSP = "psp"
    """Through the payment provider; its state drives the tenant's state."""
    CONTRACT = "contract"
    """On contract and invoice from the operator's accounting; no automatic state change."""


class SubscriptionStatus(StrEnum):
    """A provider's subscription state, normalised by the adapter (ADR 0145 point 11)."""

    PENDING = "pending"
    """The first payment has not been made: a checkout that was not completed."""
    ACTIVE = "active"
    """Paid, and running."""
    PAST_DUE = "past_due"
    """An invoice is unpaid. A subscription that the provider ended for non-payment is
    reported as this too, so a misconfigured provider never terminates a tenant."""
    ENDED = "ended"
    """Cancelled by the customer, and the paid period is over."""


class BillingEventKind(StrEnum):
    """The provider's events that OpenPlanner accepts (ADR 0145 point 11, fixed on purpose).

    Every accepted event only makes OpenPlanner fetch the subscription or checkout it names;
    any other event is answered and counted as unknown.
    """

    CHECKOUT_COMPLETED = "checkout_completed"
    SUBSCRIPTION_CHANGED = "subscription_changed"
    """Created, updated or deleted: the adapter maps all three here."""
    INVOICE_PAID = "invoice_paid"
    INVOICE_PAYMENT_FAILED = "invoice_payment_failed"


@dataclass(frozen=True)
class PlanLimits:
    """The six quotas of ADR 0138 point 14 that a plan sets.

    Attributes:
        services: Services of the tenant (priced).
        staff_seats: Staff seats of the tenant (priced, ADR 0145 point 8).
        bookings_per_day: Fair-use limit.
        emails_per_day: Fair-use limit.
        sms_per_day: Fair-use limit.
        api_requests_per_minute: Fair-use limit.
    """

    services: int
    staff_seats: int
    bookings_per_day: int
    emails_per_day: int
    sms_per_day: int
    api_requests_per_minute: int


@dataclass(frozen=True)
class Plan:
    """One fixed bundle of the plan table (ADR 0145 points 6 and 7).

    Attributes:
        code: Stable code, of the grammar every code shares (``routing.SUBJECT_CODE``).
        limits: The quotas the plan sets.
        price_year: The provider's price reference for a yearly term.
        price_month: The provider's price reference for a monthly term.
    """

    code: str
    limits: PlanLimits
    price_year: str
    price_month: str

    def __post_init__(self) -> None:
        """Refuse a code outside the shared grammar of codes.

        Raises:
            DomainError: ``invalid_configuration`` on the field ``plan_code``.
        """
        if not SUBJECT_CODE.fullmatch(self.code):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "plan_code")

    def price(self, term: Term) -> str:
        """Return the provider's price reference of this plan for ``term``."""
        return self.price_year if term is Term.YEAR else self.price_month


@dataclass(frozen=True)
class Use:
    """What a tenant uses of the priced quotas now.

    Attributes:
        services: Its services.
        staff_seats: Its staff seats (ADR 0145 point 8).
    """

    services: int
    staff_seats: int


def fits(limits: PlanLimits, use: Use) -> bool:
    """Return whether ``use`` stays within the priced quotas of ``limits``."""
    return use.services <= limits.services and use.staff_seats <= limits.staff_seats


class ChangeTiming(StrEnum):
    """When a change of plan or term applies (ADR 0145 point 15)."""

    NOW = "now"
    """An upgrade: at once, prorated by the provider."""
    PERIOD_END = "period_end"
    """A downgrade or year to month: at the end of the current period, without refund."""


def plan_change(
    current: Plan, current_term: Term, new: Plan, new_term: Term, use: Use
) -> ChangeTiming:
    """Return when a change from one plan and term to another applies.

    An upgrade raises at least one priced quota and lowers none, or keeps the plan and moves
    from month to year; it applies at once. Anything that lowers a priced quota, or moves from
    year to month, applies at the end of the period, and only while the use fits the new plan.

    Args:
        current: The tenant's plan.
        current_term: Its term.
        new: The plan asked for.
        new_term: The term asked for.
        use: What the tenant uses now.

    Raises:
        DomainError: ``plan_change_same`` when nothing changes; ``plan_change_does_not_fit``
            when the use does not fit the new plan.
    """
    if (current.code, current_term) == (new.code, new_term):
        raise DomainError(ErrorCode.PLAN_CHANGE_SAME)
    if not fits(new.limits, use):
        raise DomainError(ErrorCode.PLAN_CHANGE_DOES_NOT_FIT)
    lower = (
        new.limits.services < current.limits.services
        or new.limits.staff_seats < current.limits.staff_seats
    )
    shorter = current_term is Term.YEAR and new_term is Term.MONTH
    return ChangeTiming.PERIOD_END if lower or shorter else ChangeTiming.NOW


@dataclass(frozen=True)
class DunningPeriods:
    """The timeline from the first failed payment, in days (ADR 0145 point 14).

    A plain value: the rules that combine the periods (reminders ascending and before the
    restriction, the suspension at least a week after it) belong with the settings, in
    ``Settings.cross_field_problem``, which also checks the portal's values (ADR 0042 §4).

    Attributes:
        restrict_after: The day the tenant becomes ``restricted``.
        suspend_after: The day the tenant becomes ``suspended``.
    """

    restrict_after: int
    suspend_after: int


@dataclass(frozen=True)
class BillingSubscription:
    """A tenant's subscription as fetched from the provider (ADR 0145 point 4).

    Attributes:
        status: The normalised status.
        price: The provider's price reference it runs on.
        period_end: The end of the current paid period.
        unpaid_since: The moment the first unpaid invoice failed, for ``past_due`` and
            ``pending``; ``None`` otherwise.
        ends_at_period_end: Whether the customer cancelled it for the end of the period.
    """

    status: SubscriptionStatus
    price: str
    period_end: datetime
    unpaid_since: datetime | None = None
    ends_at_period_end: bool = False

    def __post_init__(self) -> None:
        """Refuse ``unpaid_since`` that does not match the status.

        An unpaid subscription without it could never start the timeline, and a paid or ended
        one with it is an adapter's mistake; neither may pass for a paid tenant.

        Raises:
            DomainError: ``invalid_configuration`` on the field ``unpaid_since``.
        """
        unpaid = self.status in (SubscriptionStatus.PENDING, SubscriptionStatus.PAST_DUE)
        if unpaid is (self.unpaid_since is None):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "unpaid_since")


STRICTNESS: tuple[TenantState, ...] = (
    TenantState.ACTIVE,
    TenantState.RESTRICTED,
    TenantState.SUSPENDED,
    TenantState.TERMINATED,
)
"""The four states from the least to the most restricted."""


def stricter(first: TenantState, second: TenantState) -> TenantState:
    """Return the more restricted of two states."""
    return max(first, second, key=STRICTNESS.index)


def tenant_state(
    *,
    mode: BillingMode,
    current: TenantState,
    subscription: BillingSubscription,
    periods: DunningPeriods,
    synced_at: datetime,
    stale_after: timedelta,
    now: datetime,
    held: TenantState = TenantState.ACTIVE,
) -> TenantState:
    """Return the state a tenant is in, from what was fetched (ADR 0145 points 11 to 16).

    The state stays as it is for a tenant on contract, after a stale sync (an outage of the
    provider never restricts a tenant) and once it is terminated. An ended subscription
    terminates it; a paid one makes it active; an unpaid one follows the timeline. Nothing
    leads to ``terminated`` but the customer's own notice. A state the superuser set by hand
    (``held``) is never loosened by a payment: the result is at least as restricted.

    Args:
        mode: The tenant's billing mode.
        current: Its state now.
        subscription: What the provider said, fetched at ``synced_at``.
        periods: The dunning timeline.
        synced_at: When the subscription was last fetched successfully.
        stale_after: ``billing_sync_stale_hours``: an older sync changes nothing (point 12).
        now: The current time.
        held: The state the superuser set by hand (ADR 0138 point 18), if any.
    """
    stale = now - synced_at > stale_after
    if mode is BillingMode.CONTRACT or stale or current is TenantState.TERMINATED:
        return current
    return stricter(_from_payment(subscription, periods, now), held)


def _from_payment(
    subscription: BillingSubscription, periods: DunningPeriods, now: datetime
) -> TenantState:
    """Return the state that the payment alone leads to (ADR 0145 points 14 and 16)."""
    if subscription.status is SubscriptionStatus.ENDED:
        return TenantState.TERMINATED
    unpaid_since = subscription.unpaid_since
    if unpaid_since is None:  # paid: ``BillingSubscription`` holds the date for unpaid only
        return TenantState.ACTIVE
    unpaid = now - unpaid_since
    if unpaid >= timedelta(days=periods.suspend_after):
        return TenantState.SUSPENDED
    if unpaid >= timedelta(days=periods.restrict_after):
        return TenantState.RESTRICTED
    return TenantState.ACTIVE


@dataclass(frozen=True)
class CheckoutStart:
    """A hosted checkout the provider opened (ADR 0145 points 18 and 19).

    Attributes:
        url: Where the buyer goes; used for one redirect and never stored or logged.
        reference: The provider's reference of the checkout, kept to fetch its result.
    """

    url: str
    reference: str


@dataclass(frozen=True)
class PaidCheckout:
    """The references a paid checkout made at the provider.

    Attributes:
        customer: The provider's customer reference.
        subscription: The provider's subscription reference.
    """

    customer: str
    subscription: str


@dataclass(frozen=True)
class CheckoutResult:
    """What a checkout led to, as fetched from the provider.

    Attributes:
        paid: The references it made once the first payment was made; ``None`` before.
    """

    paid: PaidCheckout | None = None


@dataclass(frozen=True)
class FetchedSubscription:
    """One subscription of the reconciliation's listing (ADR 0145 point 12).

    Attributes:
        reference: The provider's subscription reference.
        tenant: The opaque reference OpenPlanner gave the tenant at the provider (point 4).
        subscription: Its normalised state.
    """

    reference: str
    tenant: str
    subscription: BillingSubscription
