"""Whether a group can take video bookings, as one answer in codes (ADR 0139 point 5).

A video booking needs a chain to hold: the group's Webex host, a connection that makes the
meeting, a connection check that did not fail and a worker that runs the jobs. Each link
already has its own check (the group check of ADR 0065, the worker check of ADR 0068); this
module adds none. It reads their findings and the one rule for the first links
(``meeting_blocker``) and says in one place whether the group is ready, so a person, a monitor
or a session of Claude does not have to open four screens.

The answer is codes and a verdict, never text and never the names inside a finding (a host
address, a queue): the portal and the API choose their own words (CLAUDE.md).

    chain_readiness(group, provider=..., check=..., worker=..., now=...) ─► ChainReadiness
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.checks import CheckArea, CheckStatus, Finding, GroupCheck
from app.domain.meeting_gap import MeetingGap, meeting_blocker
from app.domain.scheduling import Group

VIDEO_AREAS = frozenset({CheckArea.PLATFORM, CheckArea.WEBEX})
"""The links of a connection check that decide whether a meeting can be made. A fault of the
contact-center routing or of its webhooks stops a task, not a video booking, so it is not a
reason here (the group check and its readiness checklist still show it)."""

NOT_VIDEO_CODES = frozenset({"worker.no_dispatch_jobs"})
"""Worker findings about the contact-center jobs, left out for the same reason."""

CHECK_NEVER_RUN = "check_never_run"
"""The reason of a group that has no connection check yet: the worker makes the first one."""


class Verdict(StrEnum):
    """Where a group stands; the value is what the API says."""

    READY = "ready"
    """Nothing blocks a video booking."""

    NOT_READY = "not_ready"
    """A link of the chain failed: a meeting would not be made."""

    UNVERIFIED = "unverified"
    """Nothing failed, but the chain was never checked."""

    NOT_APPLICABLE = "not_applicable"
    """The group has no Webex host and takes no video bookings; there is no chain to hold."""


@dataclass(frozen=True)
class Reason:
    """One link of the chain that is not as it should be.

    Attributes:
        code: A stable code: a finding's code (``webex.host.not_found``), ``no_provider`` or
            ``check_never_run``.
        area: Which part of the chain it is about.
        status: ``FAIL`` blocks video bookings, ``WARN`` is worth a look.
    """

    code: str
    area: CheckArea
    status: CheckStatus


@dataclass(frozen=True)
class ChainReadiness:
    """What a group's chain says right now.

    Attributes:
        verdict: Ready, not ready, unverified or not applicable.
        reasons: Everything that is not fine, failures first; empty for ``READY`` and
            ``NOT_APPLICABLE`` apart from warnings.
        checked_at: When the group was last checked, ``None`` when never.
        check_age: How long ago that was; ``None`` when never. A caller that wants a stricter
            reading than the verdict (a freshness limit) decides on this.
    """

    verdict: Verdict
    reasons: tuple[Reason, ...]
    checked_at: datetime | None
    check_age: timedelta | None


def _reason(finding: Finding) -> Reason:
    """Return the finding as a reason: its code, area and status, without its names."""
    return Reason(finding.code, finding.area, finding.status)


def chain_readiness(
    group: Group,
    *,
    provider: bool,
    check: GroupCheck | None,
    worker: Sequence[Finding],
    now: datetime,
) -> ChainReadiness:
    """Return whether ``group`` can take video bookings.

    Only the links of a video booking count (``VIDEO_AREAS``, ``NOT_VIDEO_CODES``). The worker
    is read live (``worker``), so the findings of the worker that were stored with the group's
    check are left out: a worker that came back must not stay a failure until the
    next check, nor one that died a success.

    Args:
        group: The group.
        provider: Whether a meeting could be made for its organisation now.
        check: Its latest connection check, ``None`` when it was never checked.
        worker: The worker and queue findings as they are now (``worker_findings``).
        now: Current time.
    """
    checked_at = check.checked_at if check else None
    age = max(now - checked_at, timedelta(0)) if checked_at else None  # a skewed clock: never < 0
    blocker = meeting_blocker(group, video_flow=True, provider=provider)
    if blocker is MeetingGap.NO_VIDEO_HOST:
        return ChainReadiness(Verdict.NOT_APPLICABLE, (), checked_at, age)
    reasons: list[Reason] = []
    if blocker is MeetingGap.NO_PROVIDER:
        reasons.append(Reason(blocker.value, CheckArea.PLATFORM, CheckStatus.FAIL))
    if check is None:
        reasons.append(Reason(CHECK_NEVER_RUN, CheckArea.PLATFORM, CheckStatus.WARN))
    stored = [f for f in (check.findings if check else ()) if f.area in VIDEO_AREAS]
    live = [f for f in worker if f.code not in NOT_VIDEO_CODES]
    for finding in (*stored, *live):
        if finding.status in (CheckStatus.FAIL, CheckStatus.WARN):
            reasons.append(_reason(finding))
    reasons.sort(key=lambda r: r.status is not CheckStatus.FAIL)  # failures first, order kept
    if any(r.status is CheckStatus.FAIL for r in reasons):
        verdict = Verdict.NOT_READY
    elif check is None:
        verdict = Verdict.UNVERIFIED
    else:
        verdict = Verdict.READY
    return ChainReadiness(verdict, tuple(reasons), checked_at, age)
