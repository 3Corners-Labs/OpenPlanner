"""Shares of a shortfall and the overlap of a service's own staffing with a pool (ADR 0122)."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from app.domain.pool_accounting import Commitment, Shortfall
from app.domain.pool_overlap import OwnStaffing, ServiceOverlap, ServiceShare, overlaps, shares_at
from app.domain.pool_staffing import PoolStaffing
from app.domain.scheduling import ScheduleRule, TimeWindow

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
LONDON = ZoneInfo("Europe/London")
MONDAY = date(2026, 3, 2)
T0 = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)
T1 = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)
T2 = datetime(2026, 3, 2, 11, 0, tzinfo=UTC)


def block(weekday: int, opens: int, closes: int, units: int = 1, **kwargs: date) -> ScheduleRule:
    return ScheduleRule(weekday, TimeWindow(time(opens), time(closes), units), **kwargs)


def held(key: int, group: int | None, start: datetime = T0, until: datetime = T2) -> Commitment:
    return Commitment(("booking", key), start, until, group_id=group)


def test_shares_count_the_places_held_at_the_start_of_the_shortfall_per_service() -> None:
    short = Shortfall(T1, T2, 1, 3)
    commitments = [
        held(1, 7),
        held(2, 7),
        held(3, 4),
        held(4, 9, T2, datetime(2026, 3, 2, 12, 0, tzinfo=UTC)),  # starts when the stretch ends
        held(5, 4, T0, T1),  # ended when it begins
    ]

    assert shares_at(short, commitments) == (ServiceShare(7, 2), ServiceShare(4, 1))


def test_shares_put_equal_counts_by_service_id_and_work_without_a_service_last() -> None:
    short = Shortfall(T0, T1, 0, 3)
    commitments = [held(1, None), held(2, 9), held(3, 4)]

    assert shares_at(short, commitments) == (
        ServiceShare(4, 1),
        ServiceShare(9, 1),
        ServiceShare(None, 1),
    )


def test_an_appointment_that_has_started_stays_with_its_service() -> None:
    reservation = held(1, 7)
    occupation = Commitment(("booking", 1), T0, T2, in_progress=True)  # no service of its own

    assert shares_at(Shortfall(T0, T1, 0, 1), [reservation, occupation]) == (ServiceShare(7, 1),)


def test_a_unit_held_twice_under_one_key_is_one_place() -> None:
    reservation = held(1, 7)
    started = Commitment(("booking", 1), T0, T2, in_progress=True, group_id=7)

    assert shares_at(Shortfall(T0, T1, 0, 1), [reservation, started]) == (ServiceShare(7, 1),)


def test_a_service_overlaps_the_pool_on_the_weekday_they_are_both_staffed() -> None:
    pool = PoolStaffing(AMSTERDAM, (block(1, 9, 12), block(2, 9, 12)))
    service = OwnStaffing(5, AMSTERDAM, (block(1, 11, 15), block(3, 9, 12)))

    assert overlaps(pool, [service], MONDAY) == (ServiceOverlap(1, time(11, 0), time(12, 0), 5),)


def test_touching_blocks_do_not_overlap_and_a_block_without_units_is_left_out() -> None:
    pool = PoolStaffing(AMSTERDAM, (block(1, 9, 12),))
    touching = OwnStaffing(5, AMSTERDAM, (block(1, 12, 15),))
    lunch = OwnStaffing(6, AMSTERDAM, (block(1, 10, 11, units=0),))

    assert overlaps(pool, [touching, lunch], MONDAY) == ()


def test_a_block_that_is_no_longer_in_force_is_left_out() -> None:
    pool = PoolStaffing(AMSTERDAM, (block(1, 9, 12),))
    over = OwnStaffing(5, AMSTERDAM, (block(1, 9, 12, valid_to=date(2026, 3, 1)),))
    ahead = OwnStaffing(6, AMSTERDAM, (block(1, 9, 12, valid_from=date(2026, 3, 3)),))

    assert overlaps(pool, [over], MONDAY) == ()
    assert overlaps(pool, [ahead], MONDAY) == (ServiceOverlap(1, time(9), time(12), 6),)


def test_a_service_in_another_time_zone_is_compared_on_the_clock() -> None:
    pool = PoolStaffing(AMSTERDAM, (block(1, 9, 12),))
    london = OwnStaffing(5, LONDON, (block(1, 9, 12),))  # 10:00-13:00 in Amsterdam

    assert overlaps(pool, [london], MONDAY) == (ServiceOverlap(1, time(10), time(12), 5),)


def test_each_weekday_is_listed_once_and_services_come_in_order() -> None:
    pool = PoolStaffing(AMSTERDAM, (block(0, 9, 12), block(4, 9, 12)))
    first = OwnStaffing(8, AMSTERDAM, (block(0, 9, 10), block(4, 9, 10)))
    second = OwnStaffing(3, AMSTERDAM, (block(0, 9, 10),))

    assert overlaps(pool, [first, second], date(2026, 3, 4)) == (
        ServiceOverlap(0, time(9), time(10), 3),
        ServiceOverlap(0, time(9), time(10), 8),
        ServiceOverlap(4, time(9), time(10), 8),
    )


def test_the_hours_across_a_clock_change_are_read_on_the_clock_of_each_day() -> None:
    pool = PoolStaffing(AMSTERDAM, (block(6, 9, 12),))
    service = OwnStaffing(5, AMSTERDAM, (block(6, 9, 12),))

    assert overlaps(pool, [service], date(2026, 3, 25)) == (
        ServiceOverlap(6, time(9), time(12), 5),
    )  # 29 March 2026 is the spring change


def test_zones_a_day_apart_still_meet_at_the_edge_of_the_week() -> None:
    kiritimati = ZoneInfo("Pacific/Kiritimati")  # UTC+14
    midway = ZoneInfo("Etc/GMT+12")  # UTC-12
    pool = PoolStaffing(kiritimati, (block(0, 0, 1),))
    service = OwnStaffing(5, midway, (block(5, 22, 23),))  # Saturday 22:00 there, Monday 00:00 here

    assert overlaps(pool, [service], MONDAY) == (ServiceOverlap(0, time(0), time(1), 5),)
