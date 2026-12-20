"""The measurements behind the triggers of ADR 0036: buckets, percentile, grade."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.db_load import (
    BUCKETS,
    DURATION_EDGES_MS,
    LoadCell,
    LoadGrade,
    LoadRecorder,
    bucket_of,
    grade,
    hour_of,
    summarise,
)

NOW = datetime(2026, 12, 19, 10, 17, 30, tzinfo=UTC)
HOUR = datetime(2026, 12, 19, 10, tzinfo=UTC)


def cell(
    *, writes: int = 0, busy: int = 0, held: dict[int, int] | None = None, wait: int = 0
) -> LoadCell:
    buckets = [0] * BUCKETS
    for index, count in (held or {}).items():
        buckets[index] = count
    return LoadCell(HOUR, "web", writes, busy, wait * writes, wait, tuple(buckets))


@pytest.mark.parametrize(
    ("ms", "index"), [(0, 0), (10, 0), (10.1, 1), (1000, 6), (5000, 8), (5001, 9), (90_000, 9)]
)
def test_a_duration_falls_in_the_bucket_of_its_upper_edge(ms: float, index: int) -> None:
    assert bucket_of(ms) == index


def test_the_hour_is_the_utc_hour() -> None:
    assert hour_of(NOW) == HOUR


def test_the_recorder_counts_and_drains_by_hour() -> None:
    clock = [NOW]
    recorder = LoadRecorder(lambda: clock[0])
    recorder.record(wait_seconds=0.020, held_seconds=0.030, busy=False)
    recorder.record(wait_seconds=0.100, held_seconds=0.600, busy=False)
    clock[0] = NOW + timedelta(hours=1)
    recorder.record(wait_seconds=5.0, held_seconds=0.0, busy=True)

    first, second = recorder.drain("web")

    assert (first.hour, first.writes, first.busy, first.wait_ms_total, first.wait_ms_max) == (
        HOUR,
        2,
        0,
        120,
        100,
    )
    assert first.buckets[bucket_of(30)] == 1
    assert first.buckets[bucket_of(600)] == 1
    assert (second.writes, second.busy, second.wait_ms_max, sum(second.buckets)) == (1, 1, 5000, 0)
    assert recorder.drain("web") == []


def test_cells_put_back_are_counted_again() -> None:
    recorder = LoadRecorder(lambda: NOW)
    recorder.record(wait_seconds=0.0, held_seconds=0.01, busy=False)
    drained = recorder.drain("worker")

    recorder.put_back(drained)
    recorder.record(wait_seconds=0.0, held_seconds=0.01, busy=False)

    [again] = recorder.drain("worker")
    assert again.writes == 2


def test_cells_add_up() -> None:
    total = cell(writes=2, held={0: 2}, wait=10).plus(cell(writes=1, busy=1, held={3: 1}, wait=40))

    assert (total.writes, total.busy, total.wait_ms_max, total.buckets[0], total.buckets[3]) == (
        3,
        1,
        40,
        2,
        1,
    )


def test_no_writes_is_no_percentile() -> None:
    summary = summarise([])

    assert (summary.writes, summary.p95_ms, summary.beyond_edges) == (0, None, False)
    assert grade(summary, 1000) is LoadGrade.OK


def test_the_95th_percentile_is_the_upper_edge_of_its_bucket() -> None:
    fast, slow = 0, bucket_of(800)  # 800 ms is the bucket with edge 1000
    summary = summarise([cell(writes=100, held={fast: 94, slow: 6})])

    assert summary.p95_ms == DURATION_EDGES_MS[slow]
    assert grade(summary, 1000) is LoadGrade.OK
    assert grade(summary, 500) is LoadGrade.SLOW


def test_a_95th_percentile_beyond_the_last_edge_is_slow_whatever_the_threshold() -> None:
    summary = summarise([cell(writes=10, held={BUCKETS - 1: 10})])

    assert summary.p95_ms is None
    assert summary.beyond_edges
    assert grade(summary, 10_000) is LoadGrade.SLOW


def test_one_busy_timeout_is_a_trigger() -> None:
    summary = summarise([cell(writes=1000, busy=1, held={0: 999})])

    assert grade(summary, 1000) is LoadGrade.BUSY


def test_the_mean_wait_is_over_all_writes() -> None:
    summary = summarise([cell(writes=4, held={0: 4}, wait=100)])

    assert summary.wait_ms_mean == 100


def test_the_worker_polling_does_not_bury_the_slow_tail_of_the_web() -> None:
    web = cell(writes=80, held={bucket_of(3000): 80})
    polls = cell(writes=40_000, held={0: 40_000})
    polls = LoadCell(polls.hour, "worker", polls.writes, 0, 0, 0, polls.buckets)

    summary = summarise([web, polls])

    assert summary.p95_ms == DURATION_EDGES_MS[bucket_of(3000)]
    assert summary.writes == 40_080
    assert grade(summary, 1000) is LoadGrade.SLOW


def test_a_busy_worker_is_a_trigger_too() -> None:
    worker = cell(writes=10, busy=1, held={0: 9})
    worker = LoadCell(worker.hour, "worker", worker.writes, 1, 0, 5000, worker.buckets)

    assert grade(summarise([worker]), 1000) is LoadGrade.BUSY
