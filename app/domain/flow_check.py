"""The synthetic booking of a test group, as a report and a watch (ADR 0139 points 11 and 12).

A real environment proves it works by doing what a participant does: book a slot of a test
group, confirm through the mailbox, see that a meeting and a join link exist, and cancel. This
module holds what does not depend on HTTP: the steps and their codes, the report, the target,
the ``Mailbox`` port of the environment's test mailbox and ``FlowWatch``, which the worker runs
after an update and on an interval and which writes the result as a system event.

    FlowWatch.check ─► due (never, older than the interval, or another version)? ─► the run
                    ─► system event ``flow.check``: success, or failure with the step's code

The run is an adapter (``app.adapters.flow_check``). Only a test group and test addresses are
ever booked; a code names a step, never a person.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.domain.audit import AuditFilter, Outcome, Source
from app.domain.authorization import Scope
from app.domain.ports import Clock, UnitOfWork
from app.domain.system_log import SystemLog

FLOW_EVENT = "flow.check"
"""System event of one synthetic run: a success clears the alert, a failure raises it."""

DEFAULT_WAIT = timedelta(seconds=90)
"""How long a run waits for the mail and for the meeting (the worker makes it within a minute)."""


class FlowStep(StrEnum):
    """The steps of the run, in order; a failure reports the first that went wrong."""

    SLOT = "slot"
    BOOK = "book"
    MAIL = "mail"
    CONFIRM = "confirm"
    MEETING = "meeting"
    LAUNCH_APP = "launch_app"
    CANCEL = "cancel"
    RUN = "run"
    """The run itself broke (an answer it could not read), not one of the steps."""


@dataclass(frozen=True)
class FlowTarget:
    """What one run books and where.

    Attributes:
        base_url: The environment's public address.
        group: The test group's slug.
        address: The test address; its mail arrives in the mailbox at ``mail_url``.
        mail_url: The test mailbox's API (Mailpit), never published.
        expect_launch_app: Whether the group joins by the browser (ADR 0075): then the join
            redirect must keep ``launchApp=true``.
        wait: How long to wait for the mail and for the meeting.
    """

    base_url: str
    group: str
    address: str
    mail_url: str
    expect_launch_app: bool = False
    wait: timedelta = DEFAULT_WAIT


@dataclass(frozen=True)
class FlowReport:
    """What one run found.

    Attributes:
        passed: The steps that went well, in order.
        failed: The step that went wrong, or ``None`` when all went well.
        code: Why it went wrong, a stable machine code (``no_slot``, ``video_unavailable``,
            ``no_mail``, ``no_meeting``, ``http_500``, ``crashed_valueerror`` ...); empty on
            success.
        skipped: Steps left out on purpose (the join link opens only shortly before the start).
    """

    passed: tuple[FlowStep, ...] = ()
    failed: FlowStep | None = None
    code: str = ""
    skipped: tuple[FlowStep, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether every step that ran went well."""
        return self.failed is None

    def line(self) -> str:
        """Return one line of codes: ``ok slot,book,..`` or ``failed mail no_mail``."""
        steps = ",".join(step.value for step in self.passed)
        if self.failed is None:
            skipped = f" skipped={','.join(s.value for s in self.skipped)}" if self.skipped else ""
            return f"ok {steps}{skipped}"
        return f"failed {self.failed.value} {self.code} after={steps or '-'}"


class Mailbox(Protocol):
    """The test mailbox of an environment: where the confirmation of the test address arrives."""

    async def management_token(self, address: str) -> str | None:
        """Return the token in the newest mail to exactly ``address``, ``None`` if none came."""
        ...

    async def clear(self, address: str) -> None:
        """Delete the mails to exactly ``address``; the test mailbox keeps nothing of a run."""
        ...


FlowRun = Callable[[FlowTarget], Awaitable[FlowReport]]
"""One run against the environment; the worker is handed the adapter's."""


def encode_detail(version: str, report: FlowReport) -> str:
    """Return the event's detail: the version that ran and the step that failed."""
    return f"version:{version},step:{report.failed.value if report.failed else ''}"


def ran_version(detail: str, version: str) -> bool:
    """Return whether an event's ``detail`` (``encode_detail``) is of ``version``."""
    return detail.startswith(f"version:{version},")


class FlowWatch:
    """Runs the synthetic booking when it is due and records the result.

    It is due when no run is on record, the last is older than the interval, or the last ran on
    another version: so a new image is tried at once (ADR 0116), a steady one once per interval.
    A run that breaks is recorded as a failure, so it backs off like any other and never books
    again at every poll. The watch also remembers when it last started a run, before the run
    begins: a second call while one is under way, or after the event could not be written, waits
    for the interval too. Two processes (a second worker, the CLI) share only the recorded
    events, so they stay apart by the runbook's rule of one run at a time.

    Args:
        uow: Reads the latest run.
        clock: Current time.
        system_log: Where the event goes.
        run: The run against the environment.
        target: The test group's target; ``None`` switches the watch off.
        interval: How old the last run may be.
        version: The running version.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        system_log: SystemLog,
        run: FlowRun,
        target: Callable[[], FlowTarget | None],
        interval: Callable[[], timedelta],
        version: str,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._system_log = system_log
        self._run = run
        self._target = target
        self._interval = interval
        self._version = version
        self._started: datetime | None = None
        self._busy = False

    async def check(self) -> FlowReport | None:
        """Run the synthetic booking if due; return its report, ``None`` when it was not due."""
        target = self._target()
        if target is None or self._busy:
            return None
        self._busy = True  # before the first await: a second call meanwhile finds it taken
        try:
            if not await self._due(target.group):
                return None
            self._started = self._clock.now()
            try:
                report = await self._run(target)
            except Exception as exc:  # the run's own bug or an answer it could not read
                code = f"crashed_{type(exc).__name__.lower()}"
                report = FlowReport(failed=FlowStep.RUN, code=code)
            await self._system_log.record(
                FLOW_EVENT,
                Outcome.SUCCESS if report.ok else Outcome.FAILURE,
                group_slug=target.group,
                reason=report.code,
                detail=encode_detail(self._version, report),
            )
            return report
        finally:
            self._busy = False

    async def _due(self, slug: str) -> bool:
        """Whether no run of this version is on record, or started here, within the interval."""
        if self._started is not None and self._clock.now() - self._started < self._interval():
            return False
        async with self._uow.read() as tx:
            events = await tx.list_audit_events(
                Scope(everything=True),
                1,
                AuditFilter(source=Source.SYSTEM, group=slug, action=FLOW_EVENT),
            )
        if not events:
            return True
        last = events[0].event
        return (
            not ran_version(last.detail, self._version)
            or self._clock.now() - last.at >= self._interval()
        )
