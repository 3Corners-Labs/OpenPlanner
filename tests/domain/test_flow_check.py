"""The report and the watch of the synthetic booking (ADR 0139 points 11 and 12)."""

import asyncio
from datetime import timedelta

import pytest

from app.domain.audit import Outcome
from app.domain.flow_check import (
    FLOW_EVENT,
    FlowReport,
    FlowStep,
    FlowTarget,
    FlowWatch,
)
from app.domain.system_log import SystemLog
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, make_group

OK = FlowReport((FlowStep.SLOT, FlowStep.BOOK, FlowStep.CANCEL), skipped=(FlowStep.LAUNCH_APP,))
FAILED = FlowReport((FlowStep.SLOT, FlowStep.BOOK), FlowStep.MAIL, "no_mail")


def test_a_report_is_one_line_of_codes() -> None:
    assert OK.line() == "ok slot,book,cancel skipped=launch_app"
    assert FAILED.line() == "failed mail no_mail after=slot,book"
    assert FlowReport(failed=FlowStep.SLOT, code="no_slot").line() == "failed slot no_slot after=-"


def test_a_report_is_ok_while_no_step_failed() -> None:
    assert OK.ok
    assert not FAILED.ok


class _Run:
    """A run that answers one report and counts how often it was asked."""

    def __init__(self, report: FlowReport | Exception) -> None:
        self.report = report
        self.runs = 0

    async def __call__(self, target: FlowTarget) -> FlowReport:
        self.runs += 1
        if isinstance(self.report, Exception):
            raise self.report
        return self.report


TARGET = FlowTarget("https://x.example", "test", "flowcheck@example.org", "http://mail:8025")


def _watch(
    run: _Run, *, on: bool = True, version: str = "1.0", clock: FixedClock | None = None
) -> tuple[FlowWatch, InMemoryUnitOfWork, FixedClock]:
    state = State()
    state.groups[1] = make_group(slug="test")
    uow = InMemoryUnitOfWork(state)
    clock = clock or FixedClock(NOW)
    watch = FlowWatch(
        uow,
        clock,
        SystemLog(uow, clock),
        run,
        lambda: TARGET if on else None,
        lambda: timedelta(hours=24),
        version,
    )
    return watch, uow, clock


async def test_a_run_is_recorded_as_a_system_event_with_the_step_and_the_version() -> None:
    watch, uow, _ = _watch(_Run(FAILED))

    report = await watch.check()

    assert report == FAILED
    [event] = [e for e in uow.state.audit if e.action == FLOW_EVENT]
    assert (event.outcome, event.reason, event.group) == (Outcome.FAILURE, "no_mail", "test")
    assert event.detail == "version:1.0,step:mail"


async def test_a_good_run_is_a_success_event_that_closes_the_alert() -> None:
    watch, uow, _ = _watch(_Run(OK))

    await watch.check()

    [event] = [e for e in uow.state.audit if e.action == FLOW_EVENT]
    assert (event.outcome, event.reason) == (Outcome.SUCCESS, "")


async def test_nothing_runs_without_a_test_group() -> None:
    run = _Run(OK)
    watch, uow, _ = _watch(run, on=False)

    assert await watch.check() is None
    assert run.runs == 0
    assert not uow.state.audit


async def test_a_run_waits_for_its_interval_and_repeats_after_it() -> None:
    run = _Run(OK)
    watch, _, clock = _watch(run)

    await watch.check()
    assert await watch.check() is None  # the same version, within the interval
    clock.advance(timedelta(hours=25))
    assert await watch.check() is not None

    assert run.runs == 2


async def test_a_new_version_is_tried_at_once() -> None:
    run = _Run(OK)
    watch, uow, clock = _watch(run, version="1.0")
    await watch.check()
    newer = FlowWatch(
        uow,
        clock,
        SystemLog(uow, clock),
        run,
        lambda: TARGET,
        lambda: timedelta(hours=24),
        "1.1",
    )

    assert await newer.check() is not None
    assert run.runs == 2


async def test_a_run_that_breaks_is_a_failure_event_and_backs_off() -> None:
    run = _Run(ValueError("unreadable answer"))
    watch, uow, _ = _watch(run)

    report = await watch.check()
    assert await watch.check() is None  # no booking again at the next poll

    assert (report.failed, report.code) == (FlowStep.RUN, "crashed_valueerror")  # type: ignore[union-attr]
    [event] = [e for e in uow.state.audit if e.action == FLOW_EVENT]
    assert (event.outcome, event.reason) == (Outcome.FAILURE, "crashed_valueerror")
    assert run.runs == 1


async def test_a_result_that_cannot_be_written_does_not_book_again_at_the_next_poll() -> None:
    run = _Run(OK)
    watch, _, _ = _watch(run)

    class _Broken:
        async def record(self, *args: object, **kwargs: object) -> None:
            raise RuntimeError("database busy")

    watch._system_log = _Broken()  # type: ignore[assignment]  # noqa: SLF001

    with pytest.raises(RuntimeError):
        await watch.check()

    assert await watch.check() is None
    assert run.runs == 1


async def test_two_calls_at_once_book_the_test_group_once() -> None:
    release = asyncio.Event()

    class _Slow(_Run):
        async def __call__(self, target: FlowTarget) -> FlowReport:
            await release.wait()
            return await super().__call__(target)

    run = _Slow(OK)
    watch, _, _ = _watch(run)

    first = asyncio.create_task(watch.check())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    second = await watch.check()
    release.set()

    assert second is None
    assert (await first) is not None
    assert run.runs == 1
