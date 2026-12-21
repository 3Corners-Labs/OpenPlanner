"""Whether a video group takes a booking now, from its chain readiness (ADR 0139 points 7 to 9)."""

from datetime import timedelta

import pytest

from app.domain.bookability import (
    CHECK_STALE,
    OPEN,
    Decision,
    GateOutcome,
    VideoPolicy,
    decide,
)
from app.domain.chain_readiness import ChainReadiness, Reason, Verdict
from app.domain.checks import CheckArea, CheckStatus
from tests.support.domain import NOW

MAX_AGE = timedelta(hours=48)
FAILED = Reason("webex.host.not_found", CheckArea.WEBEX, CheckStatus.FAIL)
WARNING = Reason("worker.failed_jobs", CheckArea.WORKER, CheckStatus.WARN)


def _readiness(
    verdict: Verdict, *reasons: Reason, age: timedelta | None = timedelta(hours=1)
) -> ChainReadiness:
    return ChainReadiness(verdict, reasons, None if age is None else NOW - age, age)


def _decide(readiness: ChainReadiness, policy: VideoPolicy = VideoPolicy.REFUSE) -> Decision:
    return decide(readiness, max_age=MAX_AGE, policy=policy)


def test_a_group_that_holds_is_open() -> None:
    assert _decide(_readiness(Verdict.READY)) == OPEN


def test_a_warning_does_not_close_a_group() -> None:
    assert _decide(_readiness(Verdict.READY, WARNING)) == OPEN


@pytest.mark.parametrize("policy", list(VideoPolicy))
def test_a_group_without_video_is_never_affected(policy: VideoPolicy) -> None:
    assert _decide(_readiness(Verdict.NOT_APPLICABLE, age=None), policy) == OPEN


@pytest.mark.parametrize("policy", list(VideoPolicy))
def test_a_group_never_checked_is_not_refused_for_it(policy: VideoPolicy) -> None:
    assert _decide(_readiness(Verdict.UNVERIFIED, age=None), policy) == OPEN


@pytest.mark.parametrize("code", ["worker.stale", "worker.never_seen", "worker.failed_jobs"])
def test_a_worker_that_stands_still_does_not_close_the_group(code: str) -> None:
    down = Reason(code, CheckArea.WORKER, CheckStatus.FAIL)

    assert _decide(_readiness(Verdict.NOT_READY, down)) == OPEN
    assert _decide(_readiness(Verdict.NOT_READY, down, age=None)) == OPEN


def test_a_failed_link_still_closes_the_group_next_to_a_worker_failure() -> None:
    down = Reason("worker.stale", CheckArea.WORKER, CheckStatus.FAIL)

    assert _decide(_readiness(Verdict.NOT_READY, down, FAILED)).reason == "webex.host.not_found"


def test_a_failed_chain_is_refused_with_its_first_failing_code() -> None:
    decision = _decide(_readiness(Verdict.NOT_READY, FAILED, WARNING))

    assert decision == Decision(GateOutcome.REFUSED, "webex.host.not_found")
    assert decision.refused


def test_the_policy_book_and_warn_takes_the_booking_and_keeps_the_reason() -> None:
    decision = _decide(_readiness(Verdict.NOT_READY, FAILED), VideoPolicy.BOOK_AND_WARN)

    assert decision == Decision(GateOutcome.WARNED, "webex.host.not_found")
    assert not decision.refused


def test_a_check_older_than_the_limit_closes_the_group() -> None:
    old = _readiness(Verdict.READY, age=MAX_AGE + timedelta(minutes=1))

    assert _decide(old) == Decision(GateOutcome.REFUSED, CHECK_STALE)


def test_a_check_exactly_at_the_limit_still_holds() -> None:
    assert _decide(_readiness(Verdict.READY, age=MAX_AGE)) == OPEN


def test_a_stale_check_under_book_and_warn_is_warned() -> None:
    old = _readiness(Verdict.READY, age=MAX_AGE + timedelta(hours=1))

    assert _decide(old, VideoPolicy.BOOK_AND_WARN) == Decision(GateOutcome.WARNED, CHECK_STALE)
