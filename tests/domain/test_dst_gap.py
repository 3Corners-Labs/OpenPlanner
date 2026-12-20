"""Tests of the missing hour of a spring change and the blocks that touch it (ADR 0122 step 4)."""

from datetime import date, time
from zoneinfo import ZoneInfo

from app.domain.dst_gap import DstGap, next_gap, touched_windows
from app.domain.scheduling import ScheduleOverride, ScheduleRule, TimeWindow

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
GAP = DstGap(date(2027, 3, 28), time(2, 0), time(3, 0))


def block(opens: int, closes: int, weekday: int = 6) -> ScheduleRule:
    """Return a weekly block of one agent on ``weekday`` (Sunday by default)."""
    return ScheduleRule(weekday, TimeWindow(time(opens), time(closes), 1))


def test_the_next_gap_is_the_last_sunday_of_march_at_two() -> None:
    assert next_gap(AMSTERDAM, date(2027, 1, 1)) == GAP


def test_the_day_itself_counts_and_the_next_year_is_found_after_it() -> None:
    assert next_gap(AMSTERDAM, date(2027, 3, 28)) == GAP
    assert next_gap(AMSTERDAM, date(2027, 3, 29)) == DstGap(date(2028, 3, 26), time(2), time(3))


def test_a_zone_without_daylight_saving_time_has_no_gap() -> None:
    assert next_gap(ZoneInfo("Asia/Kolkata"), date(2027, 1, 1)) is None
    assert next_gap(ZoneInfo("UTC"), date(2027, 1, 1)) is None


def test_the_change_back_in_autumn_is_no_gap() -> None:
    assert next_gap(AMSTERDAM, date(2027, 10, 1), horizon_days=60) is None


def test_a_half_hour_shift_is_found_with_its_own_times() -> None:
    found = next_gap(ZoneInfo("Australia/Lord_Howe"), date(2027, 1, 1))
    assert found == DstGap(date(2027, 10, 3), time(2, 0), time(2, 30))


def test_a_block_touches_the_gap_when_it_ends_starts_or_spans_it() -> None:
    assert GAP.touches(TimeWindow(time(1), time(2, 30), 1))
    assert GAP.touches(TimeWindow(time(2, 30), time(5), 1))
    assert GAP.touches(TimeWindow(time(0), time(6), 1))
    assert GAP.touches(TimeWindow(time(2), time(3), 1))


def test_a_block_next_to_the_gap_does_not_touch_it() -> None:
    assert not GAP.touches(TimeWindow(time(0), time(2), 1))
    assert not GAP.touches(TimeWindow(time(3), time(9), 1))


def test_only_the_blocks_of_that_day_that_touch_it_are_named() -> None:
    rules = [block(0, 2), block(1, 4), block(9, 17), block(1, 4, weekday=0)]
    found = touched_windows(GAP, rules, [])
    assert [(w.opens, w.closes) for w in found] == [(time(1), time(4))]


def test_an_exception_on_the_day_replaces_the_weekly_blocks() -> None:
    closed = ScheduleOverride(GAP.day, None)
    assert touched_windows(GAP, [block(1, 4)], [closed]) == []
    own = TimeWindow(time(2), time(6), 2)
    assert touched_windows(GAP, [block(9, 17)], [ScheduleOverride(GAP.day, own)]) == [own]


def test_a_change_at_local_midnight_is_found_and_counts_from_the_first_minute() -> None:
    """The clock of Santiago goes from 00:00 to 01:00, so the day has no midnight of its own."""
    found = next_gap(ZoneInfo("America/Santiago"), date(2027, 1, 1))
    assert found == DstGap(date(2027, 9, 5), time(0), time(1))
    assert next_gap(ZoneInfo("America/Santiago"), date(2027, 9, 5)) == found
    assert found.touches(TimeWindow(time(0), time(6), 1))
    assert not found.touches(TimeWindow(time(1), time(6), 1))
