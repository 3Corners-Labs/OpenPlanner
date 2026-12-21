"""Run due jobs: message jobs through a ``MessageSender``, and the PII purge.

Handled: confirmation, change, reminder (email and SMS), cancellation, the emergency closure
messages (suspension, update, reinstatement; ADR 0024), purge, and, when Webex and WxCC are
configured, meetings and work items (``app.jobs.calls``). Jobs of an unconfigured
integration are not claimed; they wait. A message for an organisation without a sender on
its channel fails at once as ``channel_not_configured`` (ADR 0022).

    claim due ─► stale? (pinned start changed / not confirmed / purged) ─► done, nothing sent
             ─► purge ─► NULL PII
             ─► message ─► sender of the group's organisation and the job's channel
                       ─► compose (group texts first) ─► send ─► done
             ─► meeting / work item ─► app.jobs.calls
             failure ─► retry after 1, 5, 15 min ─► failed (refusals fail at once)

Every outcome (sent, skipped with its reason, retry, failed with its error code) is also a
system event in the audit log at the booking's group (ADR 0031), so admins can troubleshoot
their own groups without reading the container logs. Expired events are pruned at most
once an hour. Writing the event never decides the job's fate: if it fails, it is logged.

Each job runs in its own trace, bound to its booking's organisation and group, so its log
lines and its system event share one ``trace.id`` and can be filtered per tenant (ADR 0040).
While that group or its organisation is in diagnostic mode, each job also writes a debug event
``job.run`` with its type, attempt and duration. Pruning removes every category of event after
its own retention period.
"""

from collections.abc import Awaitable, Callable, Collection
from datetime import datetime, timedelta
from functools import partial
from time import perf_counter
from typing import Protocol

import structlog

from app.adapters.db.jobs import ClaimedJob
from app.domain import booking_changes
from app.domain.audit import SYSTEM_ACTOR, Outcome
from app.domain.booking import Booking
from app.domain.booking_video import booking_revision, video_by_flow
from app.domain.call_client import UsesCallPage
from app.domain.call_service import CallService
from app.domain.change_request_service import request_still_open
from app.domain.channels import ChannelKind
from app.domain.diagnostics import DiagnosticLog
from app.domain.errors import DomainError, ErrorCode
from app.domain.event_context import bind_booking, current, trace_scope
from app.domain.fallback import FallbackService
from app.domain.guest_access import GuestKeys
from app.domain.integration import IntegrationService
from app.domain.job_plan import (
    BACKOFF,
    CHANGE_REQUEST_NOTICES,
    PROPOSAL_NOTICES,
    TEAM_INVITES,
    JobType,
    is_stale,
    retry_delay,
)
from app.domain.message_usage import record_message
from app.domain.ports import (
    Clock,
    ContactCenterDispatchers,
    IntegrationError,
    OrganisationDispatchers,
    OrganisationVideo,
    SenderDirectory,
    Transaction,
    UnitOfWork,
    VideoProvider,
)
from app.domain.purge import purge_booking
from app.domain.request_dispatch import RequestDispatch
from app.domain.request_work import RequestWork
from app.domain.security_log import SecurityLog, record_breaches
from app.domain.system_log import EventRetention, SystemLog
from app.domain.tenant_context import TenantGuard, tenant_scope
from app.domain.tunable import value_of
from app.i18n import DEFAULT_LOCALE
from app.i18n.dates import clock_scope, use_clock
from app.jobs.calls import CALL_JOBS, STALE, CallJobs
from app.jobs.messages import MESSAGE_KINDS, MessageComposer
from app.logging import tracer
from app.web.call_labels import agent_start_label
from app.web.conversation_opening import conversation_opening

log = structlog.get_logger()


PRUNE_EVERY = timedelta(hours=1)
"""How often the runner prunes expired events."""


class JobQueue(Protocol):
    """The subset of ``SqlJobQueue`` the runner uses (a fake in tests)."""

    async def claim_due(
        self,
        now: datetime,
        types: Collection[JobType],
        channels: Collection[ChannelKind],
        limit: int = 20,
    ) -> list[ClaimedJob]:
        """Claim due jobs."""
        ...

    async def complete(self, job_id: int) -> None:
        """Mark a job done."""
        ...

    async def retry(self, job_id: int, run_at: datetime, error: str) -> None:
        """Schedule another attempt."""
        ...

    async def fail(self, job_id: int, error: str) -> None:
        """Give up on a job."""
        ...


NO_RECIPIENT = "no_recipient"
"""Skip reason: the booking, its group, its contact details or (for SMS) its phone is gone."""

NO_TEAM_INVITE = "no_team_invite"
"""Skip reason: the group no longer has an own queue with an invite address (ADR 0043)."""

LAPSES: dict[JobType, Callable[[Transaction, Booking, datetime], Awaitable[bool]]] = {
    JobType.LAPSE_REBOOK: booking_changes.lapse,
    JobType.EXPIRE_UNCONFIRMED: booking_changes.lapse_unconfirmed,
    JobType.EXPIRE_PROPOSAL: booking_changes.expire_proposal,
}
"""Jobs that end what was left unanswered: a request to rebook (ADR 0044) or to confirm (ADR
0056) cancels the booking; a proposed new time (ADR 0057) releases its held place. Each re-reads
the booking and does nothing when it was answered in time."""

MESSAGE_CHANNELS = frozenset({ChannelKind.EMAIL, ChannelKind.SMS})
"""Channels whose message jobs are claimed when a sender directory is available."""


class JobRunner:
    """Claims and executes due jobs.

    Args:
        queue: The job queue.
        uow: Reads bookings and groups; purges personal data.
        clock: Current time.
        senders: Finds the sender per organisation and channel; ``None`` claims no messages.
        composer: Builds messages.
        video: Webex meetings, or ``None`` when not configured.
        dispatchers: The installation's dispatcher per contact-center platform; empty when none
            is configured.
        organisations: Each organisation's own dispatcher (ADR 0032 point 9), or ``None``.
        integration: Records call events; required when ``video`` is set.
        retention: How long each category of event is kept (ADR 0040, part 4).
        clock_style: The time format of an organisation by id (ADR 0042 step 5); messages
            write times in their group's organisation's format.
        product_footer: Whether an organisation (by id) keeps "Appointments via OpenPlanner"
            in its emails (ADR 0060 §6); ``None`` keeps it.
        change_requests: Whether an organisation (by id) takes a bot's change requests
            (``agent_change_requests_enabled``, ADR 0023 step 2): its messages show the
            appointment code, and a change request's message goes out only while it is on.
            ``None`` is off. The worker passes it only where the deployment runs the API.
        request_work: The request work of new flows (ADR 0121 step 6b); with it, a dispatch
            job of request work goes to ``RequestDispatch`` and ``requests`` fences attempts.
        reconcile_minutes: ``contact_center_reconcile_minutes`` (class C), read when called.
        uses_page: Whether a service's participant gets the call page now (``call_page_rule``, the
            platform switch included); a meeting is created without the platform's chat and a
            routing's conversation task is made only for such a service (ADR 0123 steps 6b, 7a).
        guest_keys: The keys of the guest subjects now in force, the current one first (ADR 0123
            point 7); with them a ``rename_guest`` job can run.
        after_purge: Called once after a round that ran ``purge_pii`` jobs (the worker passes
            the WAL checkpoint, WP-A3); a failure is logged and never fails the round.
        organisation_video: Each organisation's own meetings (ADR 0131), or ``None``.
        meeting_retries: ``meeting_retry_attempts`` (class C), read when a meeting fails: how
            often the worker tries again before it reports the failure (ADR 0139 point 9);
            ``None`` keeps the three retries of ``BACKOFF``.
    """

    def __init__(
        self,
        queue: JobQueue,
        uow: UnitOfWork,
        clock: Clock,
        senders: SenderDirectory | None,
        composer: MessageComposer,
        *,
        video: VideoProvider | None = None,
        dispatchers: ContactCenterDispatchers | None = None,
        integration: IntegrationService | None = None,
        retention: EventRetention | Callable[[], EventRetention] | None = None,
        clock_style: Callable[[int], str] | None = None,
        product_footer: Callable[[int], bool] | None = None,
        change_requests: Callable[[int], bool] | None = None,
        after_purge: Callable[[], Awaitable[None]] | None = None,
        fallback: FallbackService | None = None,
        organisations: OrganisationDispatchers | None = None,
        request_work: RequestWork | None = None,
        reconcile_minutes: Callable[[], int] | None = None,
        uses_page: UsesCallPage | None = None,
        guest_keys: GuestKeys | None = None,
        organisation_video: OrganisationVideo | None = None,
        security: SecurityLog | None = None,
        meeting_retries: Callable[[], int] | None = None,
    ) -> None:
        """Store the collaborators and decide which job types this worker can handle."""
        self._queue = queue
        self._meeting_retries = meeting_retries
        self._security = security
        self._after_purge = after_purge
        self._system_log = SystemLog(uow, clock)
        self._retention = retention or EventRetention()
        self._clock_style = clock_style
        self._product_footer = product_footer
        self._change_requests = change_requests
        self._diagnostics = DiagnosticLog(uow, clock)
        self._pruned_at: datetime | None = None
        self._uow = uow
        self._clock = clock
        self._senders = senders
        self._composer = composer
        self._types: set[JobType] = {JobType.PURGE_PII, *LAPSES}
        if senders is not None:
            self._types |= set(MESSAGE_KINDS) | TEAM_INVITES
        calls = (
            CallService(
                uow,
                integration,
                video,
                dispatchers or {},
                agent_start_label,
                fallback,
                organisations,
                partial(conversation_opening, composer.translator),
                uses_page,
                guest_keys,
                organisation_video,
            )
            if integration is not None
            else None
        )
        self.requests = (
            RequestDispatch(
                uow,
                request_work,
                clock,
                task_of=calls.task_for,
                dispatcher_of=calls.dispatcher_of,
                integration=integration,
                window_minutes=reconcile_minutes,
                fallback=fallback,
            )
            if calls is not None and integration is not None and request_work and reconcile_minutes
            else None
        )
        """Dispatches request work and fences attempts in doubt (ADR 0121 step 6b), if wired."""
        self._calls = CallJobs(uow, calls, self.requests) if calls is not None else None
        if self._calls is not None:
            self._types |= self._calls.types

    async def run_due(self) -> int:
        """Run every due job once; return how many were claimed."""
        now = self._clock.now()
        await self._prune(now)
        jobs = await self._queue.claim_due(now, self._types, MESSAGE_CHANNELS)
        await self._run_jobs(jobs, now)
        if self._after_purge is not None and any(j.type is JobType.PURGE_PII for j in jobs):
            try:
                await self._after_purge()
            except Exception as exc:  # the data is purged; the next checkpoint finishes the job
                log.warning("job.checkpoint_failed", error=type(exc).__name__)
        return len(jobs)

    async def _run_jobs(self, jobs: list[ClaimedJob], now: datetime) -> None:
        """Run the claimed jobs one by one, each in its own trace and tenant context.

        A job's context is unbound: its booking binds it to the booking's organisation, and a
        row of another organisation is refused (ADR 0138 point 6).
        """
        for job in jobs:
            with trace_scope(), tenant_scope() as guard:
                guard.actor = SYSTEM_ACTOR  # a job's breach is the system's
                await self._bind(job)
                started = self._clock.now()
                ticks = perf_counter()
                await self._handle(job, now)
                tracer.trace(
                    "job.run",
                    type=job.type.value,
                    attempt=job.attempts,
                    ms=int((perf_counter() - ticks) * 1000),
                )
                await self._debug(job, self._clock.now() - started)
                await self._record_breaches(guard)

    async def _record_breaches(self, guard: TenantGuard) -> None:
        """Write the rows the second lock refused during a job as security events (ADR 0138)."""
        if not guard.breaches or self._security is None:
            return
        try:
            await record_breaches(guard, self._security)
        except Exception as exc:  # the job is settled; the stdout line remains
            log.warning("security_log.failed", error=type(exc).__name__)

    async def _debug(self, job: ClaimedJob, took: timedelta) -> None:
        """Write a debug event for the job when its group is in diagnostic mode (ADR 0040)."""
        context = current()
        detail = (
            f"type:{job.type.value},attempt:{job.attempts},ms:{took // timedelta(milliseconds=1)}"
        )
        try:
            await self._diagnostics.debug(
                "job.run",
                context.organisation,
                context.group,
                booking_id=job.booking_id,
                detail=detail,
            )
        except Exception as exc:  # debug detail never stops a job
            log.warning("diagnostics.failed", job_id=job.id, error=type(exc).__name__)

    async def _handle(self, job: ClaimedJob, now: datetime) -> None:
        """Run one job and settle it: done, skipped, retried or failed, with its event."""
        try:
            skipped = await self._run(job, now)
        except IntegrationError as exc:
            await self._handle_failure(
                job, now, exc.code, retryable=exc.retryable, message=exc.reason
            )
        except DomainError as exc:  # e.g. integration_not_ready: retrying will not help
            await self._handle_failure(job, now, exc.code.value, retryable=False)
        except Exception as exc:  # any failure is retried; the type is logged, not the text
            await self._handle_failure(job, now, type(exc).__name__)
        else:
            await self._queue.complete(job.id)
            outcome = Outcome.SUCCESS if skipped is None else Outcome.SKIPPED
            await self._record(job, outcome, skipped or "")

    @property
    def types(self) -> frozenset[JobType]:
        """The job types this worker claims with its adapters (the heartbeat row, ADR 0068)."""
        return frozenset(self._types)

    async def _bind(self, job: ClaimedJob) -> None:
        """Tag the job's trace with its booking's level and id; a failure is logged."""
        bind_booking(job.booking_id)
        try:
            await self._system_log.bind_level(job.booking_id)
        except Exception as exc:  # tagging helps troubleshooting; it never stops a job
            log.warning("system_log.bind_failed", job_id=job.id, error=type(exc).__name__)

    async def _run(self, job: ClaimedJob, now: datetime) -> str | None:
        """Execute one job; return why it was skipped, or ``None`` when it was done."""
        if job.type in CALL_JOBS and self._calls is not None:
            return await self._calls.run(job)
        if job.type is JobType.PURGE_PII:
            async with self._uow.locked() as tx:
                await purge_booking(tx, job.booking_id, now)
            log.info("job.purged", job_id=job.id, booking_id=job.booking_id)
            return None
        if job.type in LAPSES:  # ADR 0044 / 0056: no new time chosen, or not confirmed
            lapse = LAPSES[job.type]
            async with self._uow.locked() as tx:
                booking = await tx.get_booking(job.booking_id)
                lapsed = booking is not None and await lapse(tx, booking, now)
            if not lapsed:
                log.info("job.skipped", job_id=job.id, reason=STALE)
                return STALE
            log.info("job.lapsed", job_id=job.id, booking_id=job.booking_id)
            return None
        channel = job.channel or ChannelKind.EMAIL
        step = perf_counter()
        async with self._uow.read() as tx:
            booking = await tx.get_booking(job.booking_id)
            group = await tx.get_group_by_id(booking.group_id) if booking else None
            closure = (
                await tx.get_closure(booking.closure_id)
                if booking and booking.closure_id is not None
                else None
            )
            texts = await tx.get_group_texts(group.id) if group else {}
            proposal = (
                await tx.get_open_proposal(booking.id)
                if booking and booking.id is not None and job.type in PROPOSAL_NOTICES
                else None
            )
            change = (
                await tx.get_latest_change_request(booking.id)
                if booking and booking.id is not None and job.type in CHANGE_REQUEST_NOTICES
                else None
            )
            if (
                change is not None
                and booking is not None
                and group is not None
                and not await request_still_open(
                    tx,
                    change,
                    booking,
                    group,
                    self._takes_change_requests(group.organisation_id),
                    now,
                )
            ):
                change = None  # no longer open (ADR 0023 step 2b): ``is_stale`` stops the message
            organisation = (
                await tx.get_organisation_by_id(group.organisation_id)
                if group and job.type in TEAM_INVITES
                else None
            )
            flow = await booking_revision(tx, booking) if booking is not None else None
            video = booking is None or video_by_flow(booking, flow)
        step = self._step(job, "load", step)
        contact = booking.contact if booking else None
        if (
            booking is None
            or group is None
            or contact is None
            or (channel is ChannelKind.SMS and contact.phone is None)
        ):
            log.info("job.skipped", job_id=job.id, reason=NO_RECIPIENT)
            return NO_RECIPIENT
        if is_stale(job.pinned_start, booking, job.type, proposal=proposal, change=change, now=now):
            log.info("job.skipped", job_id=job.id, reason=STALE)
            return STALE
        if job.type in TEAM_INVITES and not group.sends_team_invite:
            log.info("job.skipped", job_id=job.id, reason=NO_TEAM_INVITE)
            return NO_TEAM_INVITE
        if self._senders is None:  # pragma: no cover - message jobs are not claimed then
            raise RuntimeError("no sender directory")
        sender = await self._senders.sender(group.organisation_id, channel)
        if sender is None:
            raise DomainError(ErrorCode.CHANNEL_NOT_CONFIGURED)
        await self._composer.refresh()
        with clock_scope():
            if self._clock_style is not None:
                use_clock(self._clock_style(group.organisation_id))
            if job.type in TEAM_INVITES:
                locale = organisation.default_locale if organisation else DEFAULT_LOCALE
                message = self._composer.compose_team_invite(job.type, booking, group, now, locale)
            else:
                message = self._composer.compose(
                    job.type,
                    booking,
                    group,
                    now,
                    channel=channel,
                    texts=texts,
                    closure=closure,
                    product_footer=self._product_footer is None
                    or self._product_footer(group.organisation_id),
                    proposal=proposal,
                    change=change,
                    show_code=self._takes_change_requests(group.organisation_id),
                    video=video,
                    flow=flow,
                )
        step = self._step(job, "compose", step)
        await sender.send(message)
        self._step(job, "send", step)
        log.info("job.sent", job_id=job.id, type=job.type.value, channel=channel.value)
        await self._usage(job, now, sent=True)
        return None

    def _takes_change_requests(self, organisation_id: int) -> bool:
        """Whether the organisation takes a bot's change requests now (ADR 0023 step 2)."""
        return self._change_requests is not None and self._change_requests(organisation_id)

    @staticmethod
    def _step(job: ClaimedJob, name: str, since: float) -> float:
        """Trace one step of a message job (ADR 0085); return the start of the next."""
        now = perf_counter()
        tracer.trace("job.step", type=job.type.value, step=name, ms=int((now - since) * 1000))
        return now

    def _retries(self, job: ClaimedJob) -> int:
        """Return how many retries ``job`` may have: a meeting's are a setting (ADR 0139)."""
        if job.type is JobType.CREATE_VIDEO_ROOM and self._meeting_retries is not None:
            return self._meeting_retries()
        return len(BACKOFF)

    async def _handle_failure(
        self,
        job: ClaimedJob,
        now: datetime,
        error: str,
        *,
        retryable: bool = True,
        message: str = "",
    ) -> None:
        """Retry with backoff, or fail after the last attempt (refusals fail at once).

        ``message`` is the provider's own reason (ADR 0065); it goes with the event.
        """
        delay = retry_delay(job.attempts, self._retries(job)) if retryable else None
        if delay is not None:
            await self._queue.retry(job.id, now + delay, error)
            log.warning("job.retry", job_id=job.id, attempt=job.attempts, error=error)
            await self._record(job, Outcome.RETRY, error, message)
            return
        await self._queue.fail(job.id, error)
        log.error("job.failed", job_id=job.id, type=job.type.value, error=error)
        await self._record(job, Outcome.FAILURE, error, message)
        await self._usage(job, now, sent=False)
        if job.type in CALL_JOBS and self._calls is not None:
            await self._calls.record_failure(job, error, message)

    async def _usage(self, job: ClaimedJob, at: datetime, *, sent: bool) -> None:
        """Write the usage fact of a message job; a failure here is only logged (ADR 0117)."""
        try:
            await record_message(
                self._uow, job.type, job.channel or ChannelKind.EMAIL, job.booking_id, at, sent=sent
            )
        except Exception as exc:  # the message is sent (or given up on); reporting never changes it
            log.warning("usage.message_failed", job_id=job.id, error=type(exc).__name__)

    async def _record(
        self, job: ClaimedJob, outcome: Outcome, reason: str, message: str = ""
    ) -> None:
        """Write the job's outcome as a system event; a failure here is only logged."""
        detail = f"attempt:{job.attempts}"
        if job.channel is not None:
            detail += f",channel:{job.channel.value}"
        try:
            await self._system_log.record(
                f"job.{job.type.value}",
                outcome,
                booking_id=job.booking_id,
                reason=reason,
                detail=detail,
                message=message,
            )
        except Exception as exc:  # the job's own outcome is already settled
            log.warning("system_log.failed", job_id=job.id, error=type(exc).__name__)

    async def _prune(self, now: datetime) -> None:
        """Delete expired events of every category, at most once per ``PRUNE_EVERY``."""
        if self._pruned_at is not None and now - self._pruned_at < PRUNE_EVERY:
            return
        self._pruned_at = now
        try:
            removed = await self._system_log.prune(value_of(self._retention))
        except Exception as exc:  # pruning is housekeeping; jobs come first
            log.warning("system_log.prune_failed", error=type(exc).__name__)
            return
        if removed:
            log.info("system_log.pruned", removed=removed)
