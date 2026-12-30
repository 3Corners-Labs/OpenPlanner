"""Creating a booking's meeting and contact-center task, used by the worker and by direct calls.

Every step is idempotent: a booking that already has its meeting or task is left alone, and
a group without the integration is skipped. The task goes to the dispatcher of the group's
platform (``ContactCenterKind``, ADR 0032); it is ended by the dispatcher of the platform that
holds it. Each success is recorded on the booking's
timeline. How the start time reads for agents is decided at the edge (``start_label``).

Ending a cancelled booking's task (ADR 0021), the cancellation message first:

    end_task ─► mark_cancelled ─► task_marked_cancelled   (refused: integration_error)
             ─► end_task       ─► task_end_requested      (refused: end_not_possible, code)
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import datetime

from app.domain.authorization import Scope
from app.domain.booking import Booking
from app.domain.booking_video import booking_revision, flow_has_video, video_by_flow
from app.domain.call_client import UsesCallPage, never_call_page
from app.domain.calls import (
    ContactCenterTask,
    EventKind,
    OpeningTextError,
    TaskState,
    contact_center_task,
    meeting_request,
)
from app.domain.contact_center import TaskKind
from app.domain.contact_center_attempts import OUTCOME_UNKNOWN, refuse_second_task
from app.domain.contact_center_dispatch import DispatcherChoice
from app.domain.errors import DomainError, ErrorCode
from app.domain.fallback import FallbackService
from app.domain.guest_access import NEUTRAL_TERM, GuestKeys, guest_subject
from app.domain.integration import IntegrationService
from app.domain.interaction import InteractionKind
from app.domain.job_plan import JobSummary, JobType
from app.domain.meeting_gap import MeetingGap, meeting_gap
from app.domain.ports import (
    ContactCenterDispatcher,
    ContactCenterDispatchers,
    IntegrationError,
    OrganisationDispatchers,
    OrganisationVideo,
    UnitOfWork,
    VideoProvider,
)
from app.domain.scheduling import Group
from app.domain.service_flows import FlowRevision, interaction_of, requirement_of
from app.domain.skills import mapped_skill_codes
from app.domain.video_choice import VideoChoice, joins

StartLabel = Callable[[Booking, Group], str]
OpeningText = Callable[[str | None, ContactCenterTask], str]
"""Composes the first message of a conversation task from the organisation's default language
(``None`` when it cannot be read: the edge applies the installation's default) and the task
(ADR 0123 step 7a); the catalogue and the translator are the edge's, so the domain is handed
the function."""
CHAT_OPTIONS_REFUSED = "rejected_400"
"""The ``IntegrationError`` code of a request the platform did not accept (HTTP 400)."""
CHAT_KEPT = "chat_options_refused"
"""The timeline warning's detail: the meeting for the call page was created with the platform's
chat because the platform refused the options that turn it off (a warning, not a failure)."""
CONNECTION_CHANGED = "video_connection_changed"
"""Why a new meeting was deleted again: a trial call of the booking came through the other
connection meanwhile (ADR 0131 point 5). Retried, the meeting then follows the trial call's. A
meeting that lost to a deleted booking or to another run's meeting is deleted without it."""
NO_CONNECTION = "no_video_connection"
"""Why a video job did nothing: no Webex connection reaches the meeting (ADR 0131 point 5). The
one that made it was removed, or the organisation has none and the installation no Service App;
a meeting or a guest left at the platform this way is the runbook's to clean up."""
NO_GUEST_KEY = "no_guest_key"
"""Why the guest's rename did nothing: there is no key to work out the guest's subject."""
OPENING_MESSAGE = "opening_message"
"""What a refusal names when a conversation task cannot be given its first message."""


class CallService:
    """Creates and removes meetings and contact-center tasks for bookings.

    Args:
        uow: Stores meeting and task ids.
        integration: Records events on the booking's timeline.
        video: The installation's video provider, or ``None`` without its Service App.
        dispatchers: The dispatcher per contact-center platform; empty when none is configured.
        start_label: Formats the start time for agents.
        opening: Composes the first message of a conversation task (ADR 0123 step 7a); without
            it a conversation task cannot be built and is refused as not ready.
        uses_page: Whether a service's participant gets the call page now
            (``app.domain.call_client.call_page_rule``, the platform switch included). A
            booking's meeting is created without the platform's own chat, and a routing's
            conversation is in force, only for such a service (ADR 0123 step 6b). Without it,
            never.
        guest_keys: The keys a guest's subject may have been derived under, the current one
            first (ADR 0123 point 7); only the worker's rename of a guest needs them.
        organisation_video: Each organisation's own meetings (ADR 0131): a new meeting goes
            through the organisation's complete Webex connection, the installation's otherwise,
            and every later step through the connection the booking records (``VideoChoice``).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        integration: IntegrationService,
        video: VideoProvider | None,
        dispatchers: ContactCenterDispatchers,
        start_label: StartLabel,
        fallback: FallbackService | None = None,
        organisations: OrganisationDispatchers | None = None,
        opening: OpeningText | None = None,
        uses_page: UsesCallPage | None = None,
        guest_keys: GuestKeys | None = None,
        organisation_video: OrganisationVideo | None = None,
    ) -> None:
        """Store the collaborators; ``fallback`` diverts dispatches to the own queue (ADR 0082).

        ``organisations`` gives each organisation's own dispatcher (ADR 0032 point 9); the
        installation's ``dispatchers`` serve the organisations without one.
        """
        self._uow = uow
        self._integration = integration
        self._video = VideoChoice(video, organisation_video)
        self._dispatchers = DispatcherChoice(dispatchers, organisations)
        self._start_label = start_label
        self._fallback = fallback
        self._opening = opening
        self._uses_page = uses_page or never_call_page
        self._guest_keys = guest_keys

    @property
    def video_available(self) -> bool:
        """Whether meetings can be created, by the installation or an organisation."""
        return self._video.configured

    @property
    def dispatch_available(self) -> bool:
        """Whether tasks can be created (needs video for the meeting link)."""
        return self._video.configured and self._dispatchers.configured

    async def meeting_gap(
        self, booking: Booking, group: Group, jobs: Sequence[JobSummary]
    ) -> MeetingGap | None:
        """Return why ``booking`` has no meeting yet (ADR 0139 point 1), or ``None``.

        The provider question is answered by ``VideoChoice.for_booking``, as ``ensure_meeting``
        asks it (a booking whose trial call went through a connection keeps that connection);
        the flow question by ``flow_has_video``. So the page reads what the worker acts on.
        """
        return meeting_gap(
            booking,
            group,
            video_flow=await self.flow_has_video(booking),
            provider=await self._video.for_booking(booking, group.organisation_id) is not None,
            jobs=jobs,
        )

    async def can_make_meetings(self, group: Group) -> bool:
        """Return whether a new meeting could be made for ``group``'s organisation now.

        True with the organisation's own complete Webex connection or the installation's Service
        App (``VideoChoice.for_new``), the question a new booking asks (ADR 0139 point 5).
        """
        return await self._video.for_new(group.organisation_id) is not None

    async def flow_has_video(self, booking: Booking) -> bool:
        """Return whether ``booking`` is a video call by its flow (ADR 0121 row 36)."""
        async with self._uow.read() as tx:
            return await flow_has_video(tx, booking)

    async def ensure_meeting(self, booking: Booking, group: Group) -> Booking:
        """Create the booking's meeting if it gets one and has none yet.

        It gets one when the group has video and the booking's flow is a video flow (no flow, a
        legacy flow or a new video flow: ``app.domain.booking_video``, ADR 0121 row 36).
        """
        if not group.video_enabled or booking.meeting is not None:
            return booking
        async with self._uow.read() as tx:
            flow = await booking_revision(tx, booking)
        if not video_by_flow(booking, flow):
            return booking
        chosen = await self._video.for_booking(booking, group.organisation_id)
        if chosen is None:
            return booking
        request = meeting_request(booking, group, call_page=self._uses_page(group, flow))
        booking_id = _id(booking)
        try:
            meeting = await chosen.provider.create_meeting(request)
        except IntegrationError as error:
            if request.chat_enabled or error.code != CHAT_OPTIONS_REFUSED:
                raise
            # The platform refused the meeting without its own chat (ADR 0123 step 6b). The
            # adapter's error does not name the options, so any ``400`` of such a request is read
            # as this refusal: one retry with the chat on, so the participant has a link, and a
            # warning on the timeline (a code, no provider text, no personal data).
            await self._integration.record(
                booking_id, EventKind.INTEGRATION_ERROR, detail=CHAT_KEPT
            )
            meeting = await chosen.provider.create_meeting(replace(request, chat_enabled=True))
        async with self._uow.locked() as tx:
            current = await tx.get_booking(booking_id)
            stored = (
                current is not None
                and current.meeting is None
                and joins(current, chosen.connection)
            )
            if stored:
                await tx.save_meeting(booking_id, meeting, connection=chosen.connection)
        if not stored:  # the meeting lost a race: it is never kept where nothing points at it
            await chosen.delete_quietly(meeting.id, group.video_host_email)
            if current is None or current.meeting is not None:
                return current or booking  # the booking went, or another run made its meeting
            raise IntegrationError(CONNECTION_CHANGED, retryable=True)
        await self._integration.record(booking_id, EventKind.MEETING_CREATED)
        return _with(booking, meeting=meeting, video_connection=chosen.connection)

    async def ensure_task(self, booking: Booking, group: Group) -> Booking:
        """Create the booking's task if the group dispatches and the booking has none yet.

        The task goes to the dispatcher of the group's platform; a group whose platform has
        no dispatcher configured is skipped like a group without a contact center.

        The interaction kind is read before the meeting is waited for: only a video task waits
        for one (ADR 0121 step 6b).

        One task, of one kind, per booking (ADR 0123 point 8): the kind the create is tried as
        is stored first, under the lock and only while the booking has no task and no create
        pending (``refuse_second_task``). A create whose outcome is unknown (the platform may
        have made the task) is never tried again: the booking keeps that kind, the job ends
        (``app.jobs.calls``) and the task that shows up later is adopted by its origin
        (``AttemptEvents.adopt``). A create that failed for good forgets the kind.

        Raises:
            IntegrationError: ``meeting_missing`` (retryable) while a video task's meeting is
                not there; the platform's refusal or unreachability, unless the outcome is
                unknown.
        """
        routing = group.contact_center
        if routing is None or not group.dispatch_enabled or booking.contact_center_task:
            return booking
        dispatcher = await self._dispatchers.for_organisation(group.organisation_id, routing.kind)
        if dispatcher is None:
            return booking
        if await self.diverts(booking, group):
            return booking
        built = await self.task_for(booking, group)
        booking_id = _id(booking)
        async with self._uow.locked() as tx:
            current = await tx.get_booking(booking_id)
            try:
                refuse_second_task(
                    holds_task=current is None or current.contact_center_task is not None,
                    pending=current is not None and current.attempted_task_kind is not None,
                )
            except DomainError:
                return current or booking
            await tx.save_task_attempt(booking_id, built.task_kind)
        try:
            task_id = await dispatcher.create_task(built)
        except Exception as error:
            if isinstance(error, IntegrationError) and error.ambiguous:
                await self._integration.record(
                    booking_id, EventKind.INTEGRATION_ERROR, detail=OUTCOME_UNKNOWN
                )
                return _with(booking, attempted_task_kind=built.task_kind)
            # Any other failure made no task: forget the mark before it propagates.
            async with self._uow.locked() as tx:
                await tx.save_task_attempt(booking_id, None)
            raise
        task = built.ref(task_id)
        async with self._uow.locked() as tx:
            await tx.save_task(booking_id, task)
        await self._integration.record(booking_id, EventKind.TASK_CREATED)
        return _with(booking, contact_center_task=task, attempted_task_kind=None)

    async def task_for(self, booking: Booking, group: Group) -> ContactCenterTask:
        """Return the neutral task of ``booking``: its flow's interaction kind and skill codes.

        Raises:
            IntegrationError: ``meeting_missing`` (retryable) while a video task's meeting is
                not there.
            DomainError: ``integration_not_ready`` (``skill_codes``, ``interaction_kind``,
                ``task_kind``, ``opening_message``, ...).
        """
        flow, interaction, skills = await self._flow_terms(booking, group)
        if interaction is InteractionKind.VIDEO and booking.meeting is None:
            raise IntegrationError("meeting_missing", retryable=True)
        task = contact_center_task(
            booking,
            group,
            start_label=self._start_label(booking, group),
            skills=skills,
            interaction=interaction,
            uses_call_page=self._uses_page(group, flow),
            flow_task_kind=flow.task_kind if flow is not None else None,
        )
        if task.task_kind is not TaskKind.CONVERSATION:
            return task
        if self._opening is None:
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, OPENING_MESSAGE)
        async with self._uow.read() as tx:
            organisation = await tx.get_organisation_by_id(group.organisation_id)
        locale = organisation.default_locale if organisation else None
        try:
            text = self._opening(locale, task)
        except OpeningTextError as error:  # a catalogue mistake: never retried, shown with its code
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, OPENING_MESSAGE) from error
        return replace(task, first_message=text)

    async def dispatcher_of(self, group: Group) -> ContactCenterDispatcher | None:
        """Return the dispatcher of the group's contact-center platform, ``None`` without one."""
        routing = group.contact_center
        if routing is None or not routing.complete:
            return None
        return await self._dispatchers.for_organisation(group.organisation_id, routing.kind)

    async def _flow_terms(
        self, booking: Booking, group: Group
    ) -> tuple[FlowRevision | None, InteractionKind, tuple[str, ...]]:
        """Return the flow revision of ``booking``, its interaction kind and its skills' codes.

        All come from the flow revision recorded on the booking, read once: the revision itself
        (its own client and task kind, ADR 0123 step 12, so a request keeps the kind of the
        revision it was made under), its interaction kind (ADR 0121 step 6) and the
        contact-center codes of its required skills (step 4b). A booking without a flow is a
        video booking that requires nothing, and a flow without skills (every legacy flow)
        reads no skill.

        Raises:
            DomainError: ``integration_not_ready`` (``skill_codes``) for a required skill
                without a code: an unmapped requirement is never dropped; (``interaction_kind``)
                for a recorded flow whose revision is gone or names no interaction kind.
        """
        if booking.flow is None:
            return None, interaction_of(None, recorded=False), ()
        async with self._uow.read() as tx:
            revision = await booking_revision(tx, booking)
            interaction = interaction_of(revision, recorded=True)
            subject = booking.routing.subject if booking.routing else None
            required = requirement_of(revision, subject)
            if not required:
                return revision, interaction, ()
            summary = await tx.get_group_summary(group.slug)
            scope = Scope(organisations=frozenset({summary.organisation_slug} if summary else ()))
            skills = {i: s for i in required if (s := await tx.get_skill(scope, i)) is not None}
        return revision, interaction, mapped_skill_codes(required, skills)

    async def diverts(self, booking: Booking, group: Group) -> bool:
        """Put a booking due for dispatch in the own queue while its group is in fallback."""
        return self._fallback is not None and await self._fallback.diverts(booking, group)

    async def dispatch_failed(self, booking_id: int) -> None:
        """Hand a dispatch that failed for good to the fallback (ADR 0082 point 11)."""
        if self._fallback is not None:
            await self._fallback.dispatch_failed(booking_id)

    async def create_now(self, booking: Booking, group: Group, now: datetime) -> None:
        """Create the meeting and task of a direct call in the request, not the worker.

        Each step first takes the booking's pending job the way the worker claims it, so the
        worker leaves it alone and only one side makes the external resource. A step the
        worker holds is skipped; a failed step puts its job back for the worker to retry.

        Raises:
            IntegrationError: From the step that failed, after its job was put back.
        """
        booking_id = _id(booking)
        booking = await self._claimed(
            booking_id, JobType.CREATE_VIDEO_ROOM, now, lambda: self.ensure_meeting(booking, group)
        )
        await self._claimed(
            booking_id,
            JobType.DISPATCH_CONTACT_CENTER_TASK,
            now,
            lambda: self.ensure_task(booking, group),
        )

    async def _claimed(
        self,
        booking_id: int,
        job_type: JobType,
        now: datetime,
        step: Callable[[], Awaitable[Booking]],
    ) -> Booking:
        """Run ``step`` while holding the booking's ``job_type`` job; ``step``'s booking back."""
        async with self._uow.locked() as tx:
            if not await tx.claim_booking_job(booking_id, job_type, now):
                return await self._reload(booking_id)
        done = False
        try:
            result = await step()
            done = True
            return result
        finally:
            async with self._uow.locked() as tx:
                await tx.finish_booking_job(booking_id, job_type, done=done)

    async def _reload(self, booking_id: int) -> Booking:
        """Return the stored booking when the worker holds the step, so the next sees its result."""
        async with self._uow.read() as tx:
            stored = await tx.get_booking(booking_id)
        if stored is None:
            raise IntegrationError("booking_missing", retryable=False)
        return stored

    @property
    def end_available(self) -> bool:
        """Whether tasks can be ended (needs only a contact center)."""
        return self._dispatchers.configured

    async def end_task(self, booking: Booking, group: Group) -> None:
        """Mark a cancelled booking's task cancelled, then try to end it.

        Also the end of a contact-center attempt the request watchdog expired or cancelled
        (ADR 0121 step 27): the work is over, so no agent may keep the task.

        Nothing happens without a task, without a dispatcher for the platform that holds it, or
        once the platform reported it ended or failed. A retry after a successful mark does not
        mark again. A conversation task (ADR 0123 step 7a) is never marked: the mark is the work
        item's cancellation form, which is not a message of a conversation, so it is ended at
        once and a failed mark can never leave it open with the meeting link in it.

        Raises:
            IntegrationError: Retryable failures, so the job tries again.
        """
        task = booking.contact_center_task
        if task is None:
            return
        dispatcher = await self._dispatchers.for_organisation(group.organisation_id, task.kind)
        if dispatcher is None:
            return
        task_id, booking_id = task.id, _id(booking)
        status = await self._integration.status(booking_id)
        if status.task in (TaskState.ENDED, TaskState.FAILED):
            return
        if task.task_kind is TaskKind.FORM and status.task is not TaskState.CANCELLED:
            try:
                await dispatcher.mark_cancelled(task_id, booking.reference, group.contact_center)
            except IntegrationError as error:
                if error.retryable:
                    raise
                await self._integration.record(
                    booking_id, EventKind.INTEGRATION_ERROR, detail=error.code
                )
            else:
                await self._integration.record(booking_id, EventKind.TASK_MARKED_CANCELLED)
        try:
            await dispatcher.end_task(task_id)
        except IntegrationError as error:
            if error.retryable:
                raise
            await self._integration.record(
                booking_id, EventKind.END_NOT_POSSIBLE, detail=error.code
            )
            return
        await self._integration.record(booking_id, EventKind.TASK_END_REQUESTED)

    async def delete_meeting(self, booking: Booking, group: Group) -> str | None:
        """Delete the booking's meeting, if it has one, through the connection that made it.

        Returns:
            ``NO_CONNECTION`` when that connection is gone, else ``None``.
        """
        if booking.meeting is None or group.video_host_email is None:
            return None
        chosen = await self._video.for_connection(booking.video_connection)
        if chosen is None:
            return NO_CONNECTION
        await chosen.provider.delete_meeting(booking.meeting.id, group.video_host_email)
        await self._integration.record(_id(booking), EventKind.MEETING_DELETED)
        return None

    async def delete_trial_call(self, booking: Booking, group: Group) -> str | None:
        """Delete the booking's trial meeting, if it has one, and forget it (ADR 0071).

        Runs after the trial call closed, and at once when the booking is cancelled or moved.

        Returns:
            ``NO_CONNECTION`` when the connection that made it is gone, else ``None``.
        """
        if booking.trial is None:
            return None
        host = booking.trial.held_by(group.video_host_email)
        if host is None:
            return None
        chosen = await self._video.for_connection(booking.video_connection)
        if chosen is None:
            return NO_CONNECTION
        booking_id = _id(booking)
        await chosen.provider.delete_meeting(booking.trial.meeting.id, host)
        async with self._uow.locked() as tx:
            await tx.clear_trial_call(booking_id)
        await self._integration.record(booking_id, EventKind.TRIAL_DELETED)
        return None

    async def rename_guest(self, booking: Booking) -> str | None:
        """Mint the booking's guest again under the neutral term, so its name is no first name.

        The subject is worked out again from the booking and each key in force (the current one
        and, during a rotation, the previous one), so the guest is renamed whichever key it was
        minted under. The token that comes back is dropped unread. Nothing of the booking is
        sent but the subject and the neutral word (ADR 0123 point 7).

        Returns:
            Why nothing was done: ``NO_GUEST_KEY`` without keys, ``NO_CONNECTION`` when the
            connection that made the booking's meetings is gone (``VideoChoice.for_connection``);
            ``None`` once the guest is renamed.

        Raises:
            IntegrationError: The provider refuses or cannot be reached; the job is retried when
                the error is retryable. Every subject is minted again on a retry, which names
                the same guest and changes nothing.
        """
        keys = self._guest_keys() if self._guest_keys is not None else ()
        if not keys:
            return NO_GUEST_KEY
        chosen = await self._video.for_connection(booking.video_connection)
        if chosen is None:
            return NO_CONNECTION
        for key in dict.fromkeys(keys):
            await chosen.provider.guest_access(guest_subject(_id(booking), key), NEUTRAL_TERM)
        return None

    async def record_failure(
        self, booking_id: int, code: str, kind: EventKind, message: str = ""
    ) -> None:
        """Put a final failure of kind ``kind`` with reason ``code`` on the booking's timeline.

        ``message`` is the provider's own reason (ADR 0065), shown under the event.
        """
        await self._integration.record(booking_id, kind, detail=code, message=message)


def _with(booking: Booking, **changes: object) -> Booking:
    """Return ``booking`` with ``changes`` applied."""
    return replace(booking, **changes)  # type: ignore[arg-type]


def _id(booking: Booking) -> int:
    """Return the id of a stored booking."""
    if booking.id is None:  # pragma: no cover - stored bookings always have an id
        raise ValueError("booking has no id")
    return booking.id
