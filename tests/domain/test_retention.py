from datetime import datetime, timedelta

import pytest

from app.domain.booking import Booking, BookingStatus, Contact
from app.domain.calls import JOIN_CLOSES_AFTER
from app.domain.flow_resolution import FlowRef
from app.domain.immediate_intake import new_access
from app.domain.job_plan import (
    BACKOFF,
    MIN_PURGE_AFTER,
    OUTLIVES_PURGE,
    PURGE_AFTER,
    JobType,
    PlannedJob,
)
from app.domain.retention import (
    PURGE_GRACE,
    GroupRetentionCounts,
    PurgeCandidate,
    RetentionFacts,
    candidates_before,
    is_backlog,
    is_overdue,
    is_record_backlog,
    is_record_overdue,
    jobs_after_purge,
    purge_moment,
    summarise,
)
from app.domain.retention_limits import DEFAULT_RETENTION_LIMITS as LIMITS
from app.domain.retention_limits import RetentionLimits
from app.domain.scheduling import GroupSummary
from app.domain.service_requests import ServiceRequest, on_demand_request
from app.domain.settings_registry import BY_KEY
from tests.support.domain import NOW, make_group

DAY = timedelta(hours=24)
HOUR = timedelta(hours=1)
SHORT = RetentionLimits.of(after_hours=1, max_retention_days=90, notice_days=14)
DEMO = GroupSummary(make_group(id=1, slug="demo"), "demo", "Demo")
OTHER = GroupSummary(make_group(id=2, slug="other"), "demo", "Demo")


def candidate(
    status: BookingStatus = BookingStatus.CONFIRMED,
    *,
    end_ago: timedelta = 2 * DAY,
    cancelled_ago: timedelta | None = None,
    closure_ended_ago: timedelta | None = None,
    group_id: int = 1,
) -> PurgeCandidate:
    return PurgeCandidate(
        group_id,
        status,
        NOW - end_ago,
        NOW - cancelled_ago if cancelled_ago is not None else None,
        NOW - closure_ended_ago if closure_ended_ago is not None else None,
    )


@pytest.mark.parametrize(
    "status", [BookingStatus.CONFIRMED, BookingStatus.COMPLETED, BookingStatus.NO_SHOW]
)
def test_an_ended_booking_is_purged_a_day_after_its_slot(status: BookingStatus) -> None:
    assert purge_moment(candidate(status, end_ago=DAY), LIMITS) == NOW


def test_a_cancelled_booking_is_purged_a_day_after_the_cancellation() -> None:
    found = candidate(BookingStatus.CANCELLED, end_ago=-7 * DAY, cancelled_ago=DAY)

    assert purge_moment(found, LIMITS) == NOW


def test_a_suspended_booking_waits_for_the_end_of_its_closure() -> None:
    lifted = candidate(BookingStatus.SUSPENDED, closure_ended_ago=30 * DAY)

    assert purge_moment(lifted, LIMITS) == NOW


def test_a_suspended_booking_under_an_open_closure_goes_at_the_maximum() -> None:
    open_ended = candidate(BookingStatus.SUSPENDED, end_ago=60 * DAY)
    shorter = RetentionLimits.of(after_hours=24, max_retention_days=30, notice_days=3)

    assert purge_moment(open_ended, LIMITS) == NOW + 30 * DAY
    assert purge_moment(open_ended, shorter) == NOW - 30 * DAY
    assert not is_overdue(open_ended, NOW, LIMITS)
    assert is_overdue(open_ended, NOW, shorter)


def test_a_late_closure_end_does_not_keep_the_data_past_the_maximum() -> None:
    late = PurgeCandidate(
        1, BookingStatus.SUSPENDED, NOW - 100 * DAY, None, NOW + 200 * DAY, organisation_id=3
    )

    assert purge_moment(late, LIMITS) == NOW - 10 * DAY
    assert is_overdue(late, NOW, LIMITS)
    assert is_backlog(late, NOW, LIMITS)


def test_the_overview_uses_the_maximum_of_the_candidates_own_organisation() -> None:
    held = PurgeCandidate(1, BookingStatus.SUSPENDED, NOW - 60 * DAY, None, None, organisation_id=7)
    other = PurgeCandidate(
        2, BookingStatus.SUSPENDED, NOW - 60 * DAY, None, None, organisation_id=8
    )
    facts = RetentionFacts(
        [GroupRetentionCounts(DEMO, 1, 0, None), GroupRetentionCounts(OTHER, 1, 0, None)],
        [held, other],
    )

    def of(organisation_id: int) -> RetentionLimits:
        return RetentionLimits.of(
            after_hours=24, max_retention_days=30 if organisation_id == 7 else 90, notice_days=7
        )

    overview = summarise(facts, NOW, of)

    assert [g.overdue for g in overview.groups] == [1, 0]


def test_a_booking_awaiting_a_new_time_is_purged_a_day_after_the_request_lapses() -> None:
    waiting = PurgeCandidate(
        1, BookingStatus.AWAITING_REBOOK, NOW - 13 * DAY, None, None, rebook_by=NOW - DAY
    )

    assert purge_moment(waiting, LIMITS) == NOW


def test_a_refused_booking_is_purged_a_day_after_the_attempt() -> None:
    """ADR 0066 step 8: the refusal email goes at once; the slot's end does not matter."""
    refused = PurgeCandidate(
        1, BookingStatus.REFUSED, NOW + 14 * DAY, None, None, created_at=NOW - DAY
    )

    assert purge_moment(refused, LIMITS) == NOW


def test_a_purge_within_its_grace_is_not_overdue() -> None:
    waiting = candidate(end_ago=DAY + PURGE_GRACE)
    late = candidate(end_ago=DAY + PURGE_GRACE + timedelta(seconds=1))

    assert not is_overdue(waiting, NOW, LIMITS)
    assert is_overdue(late, NOW, LIMITS)


def test_candidates_start_where_the_shortest_period_lies() -> None:
    assert candidates_before(NOW) == NOW - MIN_PURGE_AFTER


@pytest.mark.parametrize(
    "ended",
    [
        candidate(end_ago=HOUR),
        candidate(BookingStatus.CANCELLED, end_ago=-7 * DAY, cancelled_ago=HOUR),
        PurgeCandidate(
            1, BookingStatus.AWAITING_REBOOK, NOW - 13 * DAY, None, None, rebook_by=NOW - HOUR
        ),
        PurgeCandidate(
            1, BookingStatus.PENDING_CONFIRMATION, NOW + DAY, None, None, confirm_by=NOW - HOUR
        ),
        PurgeCandidate(1, BookingStatus.REFUSED, NOW + DAY, None, None, created_at=NOW - HOUR),
    ],
    ids=lambda c: c.status.value,
)
def test_a_shorter_period_moves_every_purge_except_a_booking_on_hold(
    ended: PurgeCandidate,
) -> None:
    """ADR 0149: the period counts from the same event; a hold keeps its own maximum."""
    held = candidate(BookingStatus.SUSPENDED, end_ago=60 * DAY)

    assert purge_moment(ended, SHORT) == NOW
    assert purge_moment(ended, LIMITS) == NOW + DAY - HOUR
    assert purge_moment(held, SHORT) == purge_moment(held, LIMITS)


def test_the_backlog_alert_does_not_move_with_the_period() -> None:
    """Two days after the appointment is an incident, however short the period is."""
    assert not is_backlog(candidate(end_ago=2 * DAY), NOW, SHORT)
    assert is_backlog(candidate(end_ago=2 * DAY + HOUR), NOW, SHORT)


def test_a_request_record_follows_the_period_of_its_organisation() -> None:
    held = record(1, deleted_at=NOW + DAY - 3 * HOUR)  # its period started 3 hours ago

    assert not is_record_overdue(held, NOW, LIMITS)
    assert is_record_overdue(held, NOW, SHORT)
    assert not is_record_backlog(held, NOW)
    assert is_record_backlog(held, NOW + 2 * DAY)


def test_the_bounds_of_the_setting_are_the_ones_the_rules_rely_on() -> None:
    """The plans put the purge at the longest period; the query looks back the shortest."""
    spec = BY_KEY["personal_data_retention_hours"]

    assert (spec.minimum, spec.maximum) == (MIN_PURGE_AFTER / HOUR, PURGE_AFTER / HOUR)
    assert LIMITS.after == PURGE_AFTER == spec.default * HOUR  # type: ignore[operator]
    assert MIN_PURGE_AFTER > JOIN_CLOSES_AFTER
    assert MIN_PURGE_AFTER > sum(BACKOFF, timedelta())


def test_the_overview_counts_per_group_and_in_total() -> None:
    last = NOW - timedelta(hours=3)
    facts = RetentionFacts(
        groups=[
            GroupRetentionCounts(DEMO, holding=5, failed_purges=1, last_purged_at=last),
            GroupRetentionCounts(OTHER, holding=2, failed_purges=0, last_purged_at=None),
        ],
        candidates=[
            candidate(end_ago=3 * DAY),
            candidate(end_ago=3 * DAY),
            candidate(BookingStatus.SUSPENDED, end_ago=60 * DAY),
            candidate(end_ago=DAY, group_id=2),
        ],
    )

    overview = summarise(facts, NOW, lambda _org: LIMITS)

    rows = [(g.group.group.slug, g.holding, g.overdue, g.failed_purges) for g in overview.groups]
    assert rows == [
        ("demo", 5, 2, 1),
        ("other", 2, 0, 0),
    ]
    assert overview.checked_at == NOW
    assert overview.overdue == 2
    assert overview.failed_purges == 1
    assert overview.last_purged_at == last
    assert not overview.in_order
    assert overview.groups[0].needs_attention
    assert not overview.groups[1].needs_attention


def test_an_overview_without_problems_is_in_order() -> None:
    facts = RetentionFacts([GroupRetentionCounts(DEMO, 3, 0, None)], [candidate(end_ago=DAY)])

    overview = summarise(facts, NOW, lambda _org: LIMITS)

    assert overview.in_order
    assert overview.last_purged_at is None


def test_an_unconfirmed_booking_is_purged_a_day_after_its_confirm_deadline() -> None:
    # The same moment ``plan_for_pending`` plans (ADR 0056): before the slot, not after it.
    pending = PurgeCandidate(
        1, BookingStatus.PENDING_CONFIRMATION, NOW + 7 * DAY, None, None, confirm_by=NOW - DAY
    )

    assert purge_moment(pending, LIMITS) == NOW


def test_a_booking_is_backlog_once_it_held_data_two_days_after_it_started_to_count() -> None:
    old = candidate(end_ago=2 * DAY + DAY)  # ended 3 days ago: purge moment was 2 days ago
    fresh = candidate(end_ago=2 * DAY)  # ended 2 days ago: only 24 h overdue

    assert is_backlog(old, NOW, LIMITS)
    assert not is_backlog(fresh, NOW, LIMITS)
    assert not is_backlog(candidate(BookingStatus.SUSPENDED, end_ago=50 * DAY), NOW, LIMITS)


def test_request_level_records_are_counted_on_their_own() -> None:
    """ADR 0121 step 7, follow-up 5d: held and overdue records per service, never bookings."""
    facts = RetentionFacts(
        [GroupRetentionCounts(DEMO, 0, 0, None), GroupRetentionCounts(OTHER, 0, 0, None)], []
    )
    records = [
        record(1, deleted_at=NOW + DAY),  # still within its time
        record(1, deleted_at=NOW - PURGE_GRACE - timedelta(minutes=1)),  # past moment and grace
        record(2, deleted_at=NOW - PURGE_GRACE + timedelta(minutes=1)),  # within the grace
        record(9, deleted_at=NOW - 9 * DAY),  # a service outside the overview's scope
    ]

    overview = summarise(facts, NOW, lambda _org: LIMITS, records)

    rows = [(g.requests_holding, g.requests_overdue, g.overdue) for g in overview.groups]
    assert rows == [(2, 1, 0), (1, 0, 0)]
    assert overview.requests_overdue == 1
    assert overview.groups[0].needs_attention
    assert not overview.in_order


def record(group_id: int, *, deleted_at: datetime) -> ServiceRequest:
    """Return immediate work of ``group_id`` whose data goes at ``deleted_at``."""
    access, _ = new_access("k" * 43)
    return on_demand_request(
        organisation_id=1,
        group_id=group_id,
        flow=FlowRef(1, 1),
        pool_id=1,
        subject=None,
        access=access,
        now=deleted_at - 2 * DAY,
        unresolved_hours=24,
    )


def _booking(*, minted: bool, contact: bool = True) -> Booking:
    return Booking(
        id=1,
        group_id=1,
        slot_id=1,
        start=NOW,
        end=NOW + timedelta(minutes=30),
        status=BookingStatus.CONFIRMED,
        contact=Contact("Ada", "Lovelace", "ada@example.org", None) if contact else None,
        locale="nl",
        token_hash="h",
        created_at=NOW,
        guest_minted_at=NOW if minted else None,
    )


def test_a_purge_adds_one_rename_for_a_booking_whose_guest_was_minted() -> None:
    assert jobs_after_purge(_booking(minted=True), NOW) == [
        PlannedJob(JobType.RENAME_GUEST, NOW, None)
    ]


@pytest.mark.parametrize(
    "booking",
    [_booking(minted=False), _booking(minted=True, contact=False), None],
    ids=["no guest minted", "purged before", "no such booking"],
)
def test_a_purge_adds_nothing_without_a_guest_or_for_a_booking_purged_before(
    booking: Booking | None,
) -> None:
    assert jobs_after_purge(booking, NOW) == []


def test_the_rename_is_the_one_job_that_outlives_a_purge() -> None:
    assert frozenset({JobType.RENAME_GUEST}) == OUTLIVES_PURGE
    assert JobType.PURGE_PII not in OUTLIVES_PURGE
