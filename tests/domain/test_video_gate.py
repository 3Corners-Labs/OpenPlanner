"""A booking for a service with video passes the gate of ADR 0139 (points 7 and 8)."""

from datetime import timedelta
from typing import Any

import pytest

from app.domain.bookability import VideoPolicy
from app.domain.chain_readiness import ChainReadiness, Reason, Verdict
from app.domain.checks import CheckArea, CheckStatus
from app.domain.errors import DomainError, ErrorCode
from app.domain.flow_resolution import ResolvedFlow
from app.domain.interaction import InteractionKind
from app.domain.scheduling import Group, ScheduleRule
from app.domain.services import BookingService
from app.domain.system_log import SystemLog
from app.domain.video_gate import WARNED_EVENT, VideoGateService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import (
    ADA,
    NOW,
    TEST_TOKEN_KEY,
    book_pending,
    make_group,
    window,
)

DOWN = ChainReadiness(
    Verdict.NOT_READY,
    (Reason("webex.host.not_found", CheckArea.WEBEX, CheckStatus.FAIL),),
    NOW - timedelta(hours=1),
    timedelta(hours=1),
)
UP = ChainReadiness(Verdict.READY, (), NOW - timedelta(hours=1), timedelta(hours=1))
NOT_VIDEO = ChainReadiness(Verdict.NOT_APPLICABLE, (), None, None)


class _Readiness:
    """Answers the readiness it is given and counts the questions."""

    def __init__(self, answer: ChainReadiness) -> None:
        self.answer = answer
        self.asked = 0

    async def of(self, group: Group) -> ChainReadiness:
        self.asked += 1
        return self.answer


def _site(
    answer: ChainReadiness,
    policy: VideoPolicy = VideoPolicy.REFUSE,
    group: Group | None = None,
) -> tuple[BookingService, InMemoryUnitOfWork, _Readiness]:
    state = State()
    state.groups[1] = group or make_group(slug="balie", video_host_email="host@example.nl")
    state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=2))]
    uow = InMemoryUnitOfWork(state)
    clock = FixedClock(NOW)
    readiness = _Readiness(answer)
    gate: Any = VideoGateService(
        lambda: readiness,  # type: ignore[arg-type,return-value]
        timedelta(hours=48),
        lambda _organisation: policy,
        SystemLog(uow, clock),
    )
    service = BookingService(uow, clock, TEST_TOKEN_KEY, treatment_buffer=0, video_gate=gate)
    return service, uow, readiness


async def test_a_video_booking_is_refused_while_the_chain_is_down() -> None:
    service, uow, _ = _site(DOWN)

    with pytest.raises(DomainError) as refused:
        await book_pending(service)

    assert refused.value.code is ErrorCode.VIDEO_UNAVAILABLE
    assert not uow.state.bookings  # nothing was placed


async def test_a_video_booking_is_taken_when_the_chain_holds() -> None:
    service, _, _ = _site(UP)

    receipt = await book_pending(service)

    assert receipt.booking.id is not None


async def test_book_and_warn_takes_the_booking_and_leaves_a_trace() -> None:
    service, uow, _ = _site(DOWN, VideoPolicy.BOOK_AND_WARN)

    receipt = await book_pending(service)

    events = [e for e in uow.state.audit if e.action == WARNED_EVENT]
    assert len(events) == 1
    assert events[0].reason == "webex.host.not_found"
    assert events[0].booking_id == receipt.booking.id


async def test_a_group_without_a_host_is_never_asked_nor_refused() -> None:
    plain = make_group(slug="balie")
    service, _, readiness = _site(DOWN, group=plain)

    receipt = await book_pending(service)

    assert receipt.booking.id is not None
    assert readiness.asked == 0


async def test_without_a_gate_every_booking_is_taken() -> None:
    service, uow, _ = _site(DOWN)
    ungated = BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)

    assert (await book_pending(ungated)).booking.id is not None


async def test_the_decision_says_refused_for_the_page_and_the_widget() -> None:
    service, _, _ = _site(DOWN)

    decision = await service.video_decision("balie")

    assert decision.refused
    assert decision.reason == "webex.host.not_found"


async def test_an_unknown_group_is_not_found_by_the_gate() -> None:
    service, _, _ = _site(DOWN)

    with pytest.raises(DomainError) as missing:
        await service.video_decision("nope")

    assert missing.value.code is ErrorCode.GROUP_NOT_FOUND


async def test_the_booking_of_ada_keeps_her_details_out_of_the_trace() -> None:
    service, uow, _ = _site(DOWN, VideoPolicy.BOOK_AND_WARN)

    await book_pending(service)

    assert ADA.email not in repr(uow.state.audit)


@pytest.mark.parametrize(
    ("kind", "legacy", "video"),
    [
        (InteractionKind.VIDEO, False, True),
        (InteractionKind.TELEPHONE, False, False),
        (InteractionKind.TELEPHONE, True, True),  # a flow of a service from before flows is video
    ],
)
def test_only_a_flow_with_video_is_gated(kind: InteractionKind, legacy: bool, video: bool) -> None:
    assert ResolvedFlow(1, "x", 1, kind, legacy=legacy).is_video is video


async def test_a_failing_trace_never_fails_a_booking_that_is_taken() -> None:
    service, uow, _ = _site(DOWN, VideoPolicy.BOOK_AND_WARN)

    async def broken(*_: object, **__: object) -> None:
        raise RuntimeError("the log is down")

    gate = service._video_gate  # noqa: SLF001
    assert gate is not None
    gate._system_log.record = broken  # type: ignore[method-assign]  # noqa: SLF001

    receipt = await book_pending(service)

    assert receipt.booking.id is not None
