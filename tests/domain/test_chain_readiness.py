"""Whether a group can take video bookings, as codes (ADR 0139 point 5)."""

from datetime import timedelta

from app.domain.chain_readiness import ChainReadiness, Verdict, chain_readiness
from app.domain.checks import CheckArea, CheckStatus, Finding, GroupCheck
from app.domain.scheduling import Group
from tests.support.domain import NOW, make_group

WEBEX_OK = Finding(CheckArea.WEBEX, "webex.host.ok", CheckStatus.OK)
WEBEX_DOWN = Finding(CheckArea.WEBEX, "webex.host.not_found", CheckStatus.FAIL, (("host", "h"),))
WEBEX_WARN = Finding(CheckArea.WEBEX, "webex.version.old", CheckStatus.WARN)
WXCC_DOWN = Finding(CheckArea.WXCC, "wxcc.queue.missing", CheckStatus.FAIL)
WEBHOOK_DOWN = Finding(CheckArea.WEBHOOKS, "webhooks.unreachable", CheckStatus.FAIL)
WORKER_NO_DISPATCH = Finding(CheckArea.WORKER, "worker.no_dispatch_jobs", CheckStatus.FAIL)
WORKER_OK = Finding(CheckArea.WORKER, "worker.alive", CheckStatus.OK)
WORKER_GONE = Finding(CheckArea.WORKER, "worker.stale", CheckStatus.FAIL, (("minutes", "9"),))
WORKER_FAILED_JOBS = Finding(CheckArea.WORKER, "worker.failed_jobs", CheckStatus.WARN)


def _group(host: bool = True) -> Group:
    return make_group(video_host_email="host@example.nl" if host else None)


def _check(*findings: Finding, age: timedelta = timedelta(minutes=30)) -> GroupCheck:
    return GroupCheck(1, NOW - age, findings)


def _readiness(
    *,
    group: Group | None = None,
    provider: bool = True,
    check: GroupCheck | None = None,
    worker: tuple[Finding, ...] = (WORKER_OK,),
) -> ChainReadiness:
    return chain_readiness(
        group or _group(), provider=provider, check=check, worker=worker, now=NOW
    )


def _codes(readiness: ChainReadiness) -> list[str]:
    return [reason.code for reason in readiness.reasons]


def test_a_group_without_a_host_is_not_affected() -> None:
    readiness = _readiness(group=_group(host=False), provider=False, worker=(WORKER_GONE,))

    assert readiness.verdict is Verdict.NOT_APPLICABLE
    assert readiness.reasons == ()


def test_a_group_with_a_passing_check_and_a_living_worker_is_ready() -> None:
    readiness = _readiness(check=_check(WEBEX_OK))

    assert readiness.verdict is Verdict.READY
    assert readiness.reasons == ()
    assert readiness.checked_at == NOW - timedelta(minutes=30)
    assert readiness.check_age == timedelta(minutes=30)


def test_a_check_stamped_ahead_of_the_clock_is_not_a_negative_age() -> None:
    readiness = _readiness(check=_check(WEBEX_OK, age=timedelta(minutes=-2)))

    assert readiness.check_age == timedelta(0)
    assert readiness.verdict is Verdict.READY


def test_a_group_that_was_never_checked_is_unverified_not_refused() -> None:
    readiness = _readiness(check=None)

    assert readiness.verdict is Verdict.UNVERIFIED
    assert _codes(readiness) == ["check_never_run"]
    assert readiness.checked_at is None
    assert readiness.check_age is None


def test_no_provider_is_not_ready() -> None:
    readiness = _readiness(provider=False, check=_check(WEBEX_OK))

    assert readiness.verdict is Verdict.NOT_READY
    assert _codes(readiness) == ["no_provider"]


def test_a_failed_check_is_not_ready_and_names_the_failing_link() -> None:
    readiness = _readiness(check=_check(WEBEX_OK, WEBEX_DOWN))

    assert readiness.verdict is Verdict.NOT_READY
    assert _codes(readiness) == ["webex.host.not_found"]


def test_a_warning_is_listed_but_does_not_block() -> None:
    readiness = _readiness(check=_check(WEBEX_OK, WEBEX_WARN))

    assert readiness.verdict is Verdict.READY
    assert _codes(readiness) == ["webex.version.old"]


def test_a_contact_center_fault_does_not_stop_video_bookings() -> None:
    readiness = _readiness(
        check=_check(WEBEX_OK, WXCC_DOWN, WEBHOOK_DOWN), worker=(WORKER_OK, WORKER_NO_DISPATCH)
    )

    assert readiness.verdict is Verdict.READY
    assert readiness.reasons == ()


def test_the_live_worker_replaces_the_one_stored_with_the_check() -> None:
    stored_alive = _check(WEBEX_OK, WORKER_OK)

    readiness = _readiness(check=stored_alive, worker=(WORKER_GONE,))

    assert readiness.verdict is Verdict.NOT_READY
    assert _codes(readiness) == ["worker.stale"]


def test_a_failure_stored_for_the_worker_does_not_outlive_the_worker() -> None:
    stored_gone = _check(WEBEX_OK, WORKER_GONE)

    readiness = _readiness(check=stored_gone, worker=(WORKER_OK,))

    assert readiness.verdict is Verdict.READY
    assert readiness.reasons == ()


def test_failed_jobs_are_a_warning() -> None:
    readiness = _readiness(check=_check(WEBEX_OK), worker=(WORKER_OK, WORKER_FAILED_JOBS))

    assert readiness.verdict is Verdict.READY
    assert _codes(readiness) == ["worker.failed_jobs"]


def test_a_reason_carries_a_code_and_a_status_and_never_the_findings_names() -> None:
    readiness = _readiness(check=_check(WEBEX_DOWN))

    (reason,) = readiness.reasons
    assert (reason.code, reason.area, reason.status) == (
        "webex.host.not_found",
        CheckArea.WEBEX,
        CheckStatus.FAIL,
    )
    assert not hasattr(reason, "params")


def test_the_worst_verdict_wins_over_a_missing_check() -> None:
    readiness = _readiness(provider=False, check=None)

    assert readiness.verdict is Verdict.NOT_READY
    assert _codes(readiness) == ["no_provider", "check_never_run"]
