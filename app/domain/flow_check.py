"""The synthetic booking of a test group, as a report and a watch (ADR 0139 points 11 and 12).

A real environment proves it works by doing what a participant does: book a slot of a test
group, confirm through the mailbox, see that a meeting and a join link exist, and cancel. This
module holds what does not depend on HTTP: the steps and their codes, the report, the
``Mailbox`` port of the environment's test mailbox and ``FlowWatch``, which the worker runs after
an update and on an interval and which writes the result as a system event.

    FlowWatch.run ─► due (never, older than the interval, or another version)? ─► the run
                  ─► system event ``flow.check``: success, or failure with the step's code

The run is an adapter (``app.adapters.flow_check``). Only a test group and test addresses are
ever booked; a code names a step, never a person.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Protocol
from urllib.parse import parse_qs, urlparse

from app.domain.audit import AuditFilter, Outcome, Source
from app.domain.authorization import Scope
from app.domain.ports import Clock, UnitOfWork
from app.domain.system_log import SystemLog

FLOW_EVENT = "flow.check"
"""System event of one synthetic run: a success clears the alert, a failure raises it."""

BROWSER_JOIN_PARAMS = ("launchApp", "true")
"""The parameter a browser-direct join link must still carry after Webex's redirect (ADR 0075)."""


class FlowStep(StrEnum):
    """The steps of the run, in order; a failure reports the first that went wrong."""

    SLOT = "slot"
    BOOK = "book"
    MAIL = "mail"
    CONFIRM = "confirm"
    MEETING = "meeting"
    LAUNCH_APP = "launch_app"
    CANCEL = "cancel"


@dataclass(frozen=True)
class FlowReport:
    """What one run found.

    Attributes:
        passed: The steps that went well, in order.
        failed: The step that went wrong, or ``None`` when all went well.
        code: Why it went wrong, a stable machine code (``no_slot``, ``video_unavailable``,
            ``no_mail``, ``no_meeting``, ``http_500`` ...); empty on success.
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
        """Return the token in the newest mail to ``address``, or ``None`` when none came."""
        ...

    async def clear(self, address: str) -> None:
        """Delete the mails to ``address``; the test mailbox keeps nothing of a run."""
        ...


FlowRun = Callable[[], Awaitable[FlowReport]]
"""One run against the environment; the worker is handed the adapter's."""


def keeps_launch_app(location: str) -> bool:
    """Return whether a redirect ``location`` still carries ``launchApp=true`` (ADR 0075)."""
    name, value = BROWSER_JOIN_PARAMS
    return value in parse_qs(urlparse(location).query).get(name, [])


class FlowWatch:
    """Runs the synthetic booking when it is due and records the result.

    It is due when no run is on record, the last is older than the interval, or the last ran on
    another version: so a new image is tried at once (ADR 0116), a steady one once per interval.

    Args:
        uow: Reads the latest run.
        clock: Current time.
        system_log: Where the event goes.
        run: The run against the environment.
        group: The test group's slug; empty switches the watch off.
        interval: How old the last run may be.
        version: The running version.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        system_log: SystemLog,
        run: FlowRun,
        group: Callable[[], str],
        interval: Callable[[], timedelta],
        version: str,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._system_log = system_log
        self._run = run
        self._group = group
        self._interval = interval
        self._version = version

    async def check(self) -> FlowReport | None:
        """Run the synthetic booking if due; return its report, ``None`` when it was not due."""
        slug = self._group()
        if not slug or not await self._due(slug):
            return None
        report = await self._run()
        await self._system_log.record(
            FLOW_EVENT,
            Outcome.SUCCESS if report.ok else Outcome.FAILURE,
            group_slug=slug,
            reason=report.code,
            detail=f"version:{self._version},step:{report.failed.value if report.failed else ''}",
        )
        return report

    async def _due(self, slug: str) -> bool:
        """Whether no run of this version is on record within the interval."""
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
            f"version:{self._version}," not in last.detail
            or self._clock.now() - last.at >= self._interval()
        )
