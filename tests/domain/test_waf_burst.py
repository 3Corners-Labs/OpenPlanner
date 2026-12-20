"""Many WAF findings from one caller raise one security event (ADR 0129 step 4)."""

from datetime import UTC, datetime, timedelta

from app.domain.client_pseudonym import MANY_CLIENTS
from app.domain.waf_burst import WafBurstWatch

START = datetime(2026, 12, 20, 9, tzinfo=UTC)
PERIOD = timedelta(minutes=5)


def at(seconds: int) -> datetime:
    return START + timedelta(seconds=seconds)


def test_the_finding_that_reaches_the_threshold_raises_the_event_once() -> None:
    watch = WafBurstWatch(3, PERIOD)

    results = [watch.observe("a", at(second)) for second in range(6)]

    assert results == [None, None, "a", None, None, "a"]


def test_findings_outside_the_period_do_not_count() -> None:
    watch = WafBurstWatch(3, PERIOD)

    assert watch.observe("a", at(0)) is None
    assert watch.observe("a", at(1)) is None
    assert watch.observe("a", at(301)) is None
    assert watch.observe("a", at(302)) is None
    assert watch.observe("a", at(303)) == "a"


def test_a_finding_that_comes_late_counts_by_its_own_time() -> None:
    watch = WafBurstWatch(2, PERIOD)

    assert watch.observe("a", at(600)) is None
    assert watch.observe("a", at(0)) is None  # older than the period before the newest
    assert watch.observe("a", at(450)) == "a"  # within the period before 600


def test_each_caller_is_counted_on_its_own() -> None:
    watch = WafBurstWatch(2, PERIOD)

    assert watch.observe("a", at(0)) is None
    assert watch.observe("b", at(1)) is None
    assert watch.observe("a", at(2)) == "a"


def test_the_settings_are_read_live() -> None:
    threshold = [5]
    watch = WafBurstWatch(lambda: threshold[0], lambda: PERIOD)

    assert watch.observe("a", at(0)) is None
    threshold[0] = 2
    assert watch.observe("a", at(1)) == "a"


def test_beyond_the_maximum_new_callers_count_together() -> None:
    watch = WafBurstWatch(2, PERIOD, max_callers=2)
    watch.observe("a", at(0))
    watch.observe("b", at(0))

    assert watch.observe("c", at(1)) is None
    assert watch.observe("d", at(2)) == MANY_CLIENTS


def test_callers_without_a_recent_finding_are_forgotten_first() -> None:
    watch = WafBurstWatch(2, PERIOD, max_callers=2)
    watch.observe("a", at(0))
    watch.observe("b", at(0))

    assert watch.observe("c", at(400)) is None
    assert watch.observe("c", at(401)) == "c"


def test_a_late_finding_judges_idle_callers_against_the_newest_time_seen() -> None:
    # Five minutes: "a" was last seen at 09:54, "b" at 10:00; a late line of "c" says 09:58.
    # Against 10:00 "a" is idle and goes, so "c" counts under its own key, not under many.
    watch = WafBurstWatch(2, PERIOD, max_callers=2)
    watch.observe("a", at(54 * 60))
    watch.observe("b", at(60 * 60))

    assert watch.observe("c", at(58 * 60)) is None
    assert watch.observe("c", at(58 * 60 + 1)) == "c"
