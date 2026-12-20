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

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.errors import DomainError, ErrorCode
from app.domain.staff import StaffStatus
from app.domain.tenancy import TenantState

PLAN_CODE = re.compile(r"[a-z][a-z0-9-]{1,31}")
"""A plan's stable code: lower case, digits and hyphens, 2 to 32 characters."""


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
        staff_seats: Staff seats of the tenant (priced, ``counts_as_seat``).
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
        code: Stable code, ``PLAN_CODE``.
        limits: The quotas the plan sets.
        price_year: The provider's price reference for a yearly term.
        price_month: The provider's price reference for a monthly term.
    """

    code: str
    limits: PlanLimits
    price_year: str
    price_month: str

    def __post_init__(self) -> None:
        """Refuse a code outside ``PLAN_CODE``.

        Raises:
            DomainError: ``invalid_range`` on the field ``code``.
        """
        if not PLAN_CODE.fullmatch(self.code):
            raise DomainError(ErrorCode.INVALID_RANGE, "code")

    def price(self, term: Term) -> str:
        """Return the provider's price reference of this plan for ``term``."""
        return self.price_year if term is Term.YEAR else self.price_month


@dataclass(frozen=True)
class Use:
    """What a tenant uses of the priced quotas now.

    Attributes:
        services: Its services.
        staff_seats: Its staff seats (``counts_as_seat``).
    """

    services: int
    staff_seats: int


def fits(limits: PlanLimits, use: Use) -> bool:
    """Return whether ``use`` stays within the priced quotas of ``limits``."""
    return use.services <= limits.services and use.staff_seats <= limits.staff_seats


def counts_as_seat(status: StaffStatus, grants_in_organisation: int, support_access: bool) -> bool:
    """Return whether one staff record takes a seat of its tenant (ADR 0145 point 8).

    A seat is an active staff record with at least one grant in the organisation. The
    operator's support access (ADR 0138 point 12) takes none: the tenant does not pay for
    being helped.

    Args:
        status: The record's status (ADR 0046).
        grants_in_organisation: How many grants the record holds in the organisation.
        support_access: Whether the rights come from a support grant only.
    """
    return status is StaffStatus.ACTIVE and grants_in_organisation > 0 and not support_access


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

    Attributes:
        reminders: The days on which a reminder goes out, ascending.
        restrict_after: The day the tenant becomes ``restricted``.
        suspend_after: The day the tenant becomes ``suspended``.
        sync_stale_hours: Beyond this age of the last successful sync, nothing changes.
    """

    reminders: tuple[int, ...]
    restrict_after: int
    suspend_after: int
    sync_stale_hours: int

    def __post_init__(self) -> None:
        """Refuse a timeline out of order.

        Raises:
            DomainError: ``invalid_range`` on the field of the first period out of order:
                reminders must ascend and come before the restriction, which must come at
                least seven days before the suspension.
        """
        days = (0, *self.reminders, self.restrict_after)
        if any(later <= earlier for earlier, later in zip(days, days[1:], strict=False)):
            raise DomainError(ErrorCode.INVALID_RANGE, "billing_reminder_days")
        if self.suspend_after < self.restrict_after + 7:
            raise DomainError(ErrorCode.INVALID_RANGE, "billing_suspend_after_days")

    def restricted_on(self, unpaid_since: datetime) -> datetime:
        """Return the moment a tenant unpaid since ``unpaid_since`` becomes ``restricted``."""
        return unpaid_since + timedelta(days=self.restrict_after)

    def reminder_due(
        self, unpaid_since: datetime, now: datetime, sent: frozenset[int]
    ) -> int | None:
        """Return the latest reminder day that has passed and was not sent, if any.

        One reminder at most per run: a tenant that was not reached for a while gets the
        latest one, not every one it missed.
        """
        passed = [d for d in self.reminders if now >= unpaid_since + timedelta(days=d)]
        return passed[-1] if passed and passed[-1] not in sent else None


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


def tenant_state(
    *,
    mode: BillingMode,
    current: TenantState,
    subscription: BillingSubscription,
    periods: DunningPeriods,
    synced_at: datetime,
    now: datetime,
) -> TenantState:
    """Return the state a tenant is in, from what was fetched (ADR 0145 points 11 to 16).

    The state stays as it is for a tenant on contract, after a stale sync (an outage of the
    provider never restricts a tenant) and once it is terminated. An ended subscription
    terminates it; a paid one makes it active; an unpaid one follows the timeline. Nothing
    leads to ``terminated`` but the customer's own notice.

    Args:
        mode: The tenant's billing mode.
        current: Its state now.
        subscription: What the provider said, fetched at ``synced_at``.
        periods: The dunning timeline.
        synced_at: When the subscription was last fetched successfully.
        now: The current time.
    """
    stale = now - synced_at > timedelta(hours=periods.sync_stale_hours)
    if mode is BillingMode.CONTRACT or stale or current is TenantState.TERMINATED:
        return current
    if subscription.status is SubscriptionStatus.ENDED:
        return TenantState.TERMINATED
    unpaid_since = subscription.unpaid_since
    if subscription.status is SubscriptionStatus.ACTIVE or unpaid_since is None:
        return TenantState.ACTIVE
    unpaid = now - unpaid_since
    if unpaid >= timedelta(days=periods.suspend_after):
        return TenantState.SUSPENDED
    if unpaid >= timedelta(days=periods.restrict_after):
        return TenantState.RESTRICTED
    return TenantState.ACTIVE


def add_months(moment: datetime, months: int) -> datetime:
    """Return ``moment`` moved ``months`` calendar months on, on the same day where it exists.

    A day past the end of the target month becomes its last day (31 January plus one month is
    28 or 29 February; 29 February plus a year is 28 February).
    """
    index = moment.month - 1 + months
    year, month = moment.year + index // 12, index % 12 + 1
    return moment.replace(
        year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1])
    )


def new_price_from(
    period_end: datetime, term: Term, set_at: datetime, notice_days: int
) -> datetime:
    """Return the renewal from which a plan's new price applies to a tenant (ADR 0145 point 15).

    That is the tenant's first renewal at least ``notice_days`` after the superuser set the
    price: the current period always runs out at the old price. Renewals are counted from the
    current period's end, each a whole term on, so a period that ends on the 31st does not
    drift to an earlier day.

    Args:
        period_end: The end of the tenant's current period.
        term: Its term.
        set_at: When the new price was set.
        notice_days: ``billing_price_notice_days``.
    """
    step = 12 if term is Term.YEAR else 1
    earliest, periods = set_at + timedelta(days=notice_days), 0
    while (renewal := add_months(period_end, periods * step)) < earliest:
        periods += 1
    return renewal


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
class CheckoutResult:
    """What a checkout led to, as fetched from the provider.

    Attributes:
        paid: Whether the first payment was made.
        customer: The provider's customer reference, once paid.
        subscription: The provider's subscription reference, once paid.
    """

    paid: bool
    customer: str = ""
    subscription: str = ""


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
