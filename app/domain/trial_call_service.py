"""Opening and joining a trial call on Webex (ADR 0071); the rules are in ``trial_call``.

    view   ─► state of the booking's trial call (read only)
    open   ─► AVAILABLE: schedule the meeting at Webex ─► locked tx: store, count, plan the
              delete job ─► record ``trial_created``; ACTIVE: reuse; anything else: unchanged
              (ACTIVE on the trial account, asked for ``again``: a new meeting, ADR 0164)
    join   ─► the link of an ACTIVE trial call, recorded as ``trial_joined``
    enter  ─► for a service that uses the call page (ADR 0136): the test call has no meeting;
              opening it in our page is recorded once as ``trial_joined`` (detail ``own_page``)

The meeting is scheduled outside the write lock (a slow Webex must not hold the database). If
two requests race, the second finds the first one stored and deletes its own meeting again. A
failure at Webex is recorded on the booking's timeline with Webex's reason and shown to the
participant as "not possible now"; it does not count as a trial call.
"""

from dataclasses import dataclass, replace
from datetime import datetime

from app.domain.booking import Booking, TrialCall
from app.domain.booking_video import booking_revision
from app.domain.call_client import UsesCallPage, never_call_page, redirect_client
from app.domain.calls import OWN_PAGE, EventKind
from app.domain.calls import join_link as client_link
from app.domain.errors import DomainError, ErrorCode
from app.domain.integration import IntegrationService
from app.domain.job_plan import JobType, PlannedJob
from app.domain.participant_links import PublicRef
from app.domain.ports import (
    Clock,
    IntegrationError,
    OrganisationVideo,
    Transaction,
    UnitOfWork,
    VideoProvider,
)
from app.domain.scheduling import Group
from app.domain.service_flows import FlowRevision
from app.domain.tokens import hash_token, token_matches
from app.domain.trial_account import TrialAccountOf, no_trial_account
from app.domain.trial_call import (
    CLEANUP_DELAY,
    TrialState,
    can_start_again,
    page_test_state,
    trial_request,
    trial_state,
)
from app.domain.video_choice import VideoChoice, joins


@dataclass(frozen=True)
class TrialView:
    """What the trial call page shows: the group, the state and, while open, when it closes.

    ``failed`` is set when this very request tried to open one and Webex refused or could not
    be reached. ``calls_left`` counts the trial calls the booking may still open. ``call_page``
    says that the booking's service uses the call page of our own (ADR 0136): its test call
    runs in this browser and has no meeting, so ``expires_at`` and ``calls_left`` do not apply
    and its button leads to the call page. ``flow`` is the booking's flow revision, for the
    choices of the call it carries (ADR 0123 step 12). ``separate`` says that the trial call is
    held on the organisation's trial account and not where the appointment is (ADR 0164);
    ``can_start_again`` that the open one may be replaced by a new one.
    """

    group: Group
    booking: Booking
    state: TrialState
    expires_at: datetime | None = None
    calls_left: int = 0
    failed: bool = False
    call_page: bool = False
    flow: FlowRevision | None = None
    separate: bool = False
    can_start_again: bool = False


class TrialCallService:
    """Opens trial calls for participants.

    Args:
        uow: Reads and writes bookings and jobs.
        video: The installation's video provider, or ``None`` without its Service App.
        integration: Records events on the booking's timeline.
        clock: Source of the current time.
        uses_page: Whether a service's participant gets the call page now
            (``app.domain.call_client.call_page_rule``, ADR 0123 step 6b). Without it, never.
        organisation_video: Each organisation's own meetings (ADR 0131): the trial call goes
            through the booking's connection while it has a meeting, else the choice for a new
            one (``VideoChoice.for_booking``).
        account_of: Each organisation's trial account (ADR 0164); without it, none has one and
            a trial call is held by the group's own host.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        video: VideoProvider | None,
        integration: IntegrationService,
        clock: Clock,
        uses_page: UsesCallPage | None = None,
        organisation_video: OrganisationVideo | None = None,
        account_of: TrialAccountOf = no_trial_account,
    ) -> None:
        """Store the collaborators."""
        self._uses_page = uses_page or never_call_page
        self._uow = uow
        self._video = VideoChoice(video, organisation_video)
        self._integration = integration
        self._account_of = account_of
        self._clock = clock

    async def view(self, management_token: str | PublicRef) -> TrialView:
        """Return the state of the booking's trial call.

        Raises:
            DomainError: ``booking_not_found``.
        """
        async with self._uow.read() as tx:
            booking, group, flow = await self._load(tx, management_token)
        return self._view(booking, group, flow, can_open=await self._can_open(booking, group, flow))

    async def open(self, management_token: str | PublicRef, *, again: bool = False) -> TrialView:
        """Open a trial call when the booking may have one, else return its state unchanged.

        ``again`` replaces the open one where that is allowed (``can_start_again``).

        A service that uses the call page makes no meeting (ADR 0136): there is nothing to open.

        Raises:
            DomainError: ``booking_not_found``.
        """
        async with self._uow.read() as tx:
            booking, group, flow = await self._load(tx, management_token)
        view = self._view(booking, group, flow)
        restart = again and view.can_start_again
        if view.call_page or not (view.state is TrialState.AVAILABLE or restart):
            return view
        chosen = await self._video.for_booking(booking, group.organisation_id)
        if chosen is None:  # no connection can make it
            return self._view(booking, group, flow, can_open=False)
        now = self._clock.now()
        account = self._account_of(group.organisation_id)
        request = trial_request(group, now, account)
        try:
            meeting = await chosen.provider.create_meeting(request)
        except IntegrationError as error:
            await self._integration.record(
                _id(booking), EventKind.TRIAL_FAILED, detail=error.code, message=error.reason
            )
            return replace(view, failed=True)
        trial = TrialCall(meeting, request.end, account.host_email if account else None)
        replaced: TrialCall | None = None
        async with self._uow.locked() as tx:
            current, _, _ = await self._load(tx, management_token)
            # A restart replaces the very call the participant saw, never one opened meanwhile.
            may_store = trial_state(current, group, now) is TrialState.AVAILABLE or (
                restart and current.trial == booking.trial and can_start_again(current, group, now)
            )
            if not may_store or not joins(current, chosen.connection):
                stored = False
            else:
                replaced = current.trial
                await tx.save_trial_call(_id(current), trial, connection=chosen.connection)
                # Pinned to this trial: a cleanup that finds another trial leaves it alone.
                await tx.add_jobs(
                    _id(current),
                    [
                        PlannedJob(
                            JobType.DELETE_TRIAL_CALL,
                            trial.expires_at + CLEANUP_DELAY,
                            trial.expires_at,
                        )
                    ],
                )
                stored = True
        if not stored:
            await chosen.delete_quietly(meeting.id, request.host_email)
        else:
            if replaced is not None:  # its cleanup job no longer finds it: remove it here
                # The booking had a meeting, so ``chosen`` is the connection that made it.
                host = replaced.held_by(group.video_host_email)
                await chosen.delete_quietly(replaced.meeting.id, host)
            await self._integration.record(_id(booking), EventKind.TRIAL_CREATED)
        async with self._uow.read() as tx:
            booking, group, flow = await self._load(tx, management_token)
        return self._view(booking, group, flow)

    async def join_link(self, management_token: str | PublicRef) -> str | None:
        """Return the link into the open trial call and record that it was followed.

        ``None`` when there is no open trial call (the caller sends the participant back).

        Raises:
            DomainError: ``booking_not_found``.
        """
        async with self._uow.read() as tx:
            booking, group, flow = await self._load(tx, management_token)
        # Same builder as the appointment's link (ADR 0075): https only, the redirect's shape for
        # the group's client. The event records the shape the participant really got.
        shape = redirect_client(group, flow)
        link = client_link(booking.trial.meeting.link if booking.trial else None, shape)
        if trial_state(booking, group, self._clock.now()) is not TrialState.ACTIVE or not link:
            return None
        await self._integration.record(_id(booking), EventKind.TRIAL_JOINED, detail=shape.value)
        return link

    async def enter_test_call(self, management_token: str | PublicRef) -> TrialView | None:
        """Record, once per booking, that the participant opened the test call in the page.

        For a service that uses the call page only (ADR 0136). The event is written the first
        time and carries no content, so a reload adds no row. ``None`` when the test call is not
        on offer or the service does not use the page: the caller sends the participant back to
        the trial page.

        Raises:
            DomainError: ``booking_not_found``.
        """
        async with self._uow.read() as tx:
            booking, group, flow = await self._load(tx, management_token)
            events = await tx.get_booking_events(_id(booking))
        view = self._view(booking, group, flow)
        if not view.call_page or view.state is not TrialState.AVAILABLE:
            return None
        if not any(e.kind is EventKind.TRIAL_JOINED and e.detail == OWN_PAGE for e in events):
            await self._integration.record(_id(booking), EventKind.TRIAL_JOINED, detail=OWN_PAGE)
        return view

    async def _can_open(self, booking: Booking, group: Group, flow: FlowRevision | None) -> bool:
        """Whether a connection could make the trial call; asked only when one may be opened."""
        if self._uses_page(group, flow) or (
            trial_state(booking, group, self._clock.now()) is not TrialState.AVAILABLE
        ):
            return True
        return await self._video.for_booking(booking, group.organisation_id) is not None

    def _view(
        self,
        booking: Booking,
        group: Group,
        flow: FlowRevision | None,
        *,
        can_open: bool = True,
    ) -> TrialView:
        """Return the page's view of ``booking`` now; ``can_open`` from ``_can_open``."""
        if self._uses_page(group, flow):  # the test call of ADR 0136: no meeting, no count
            state = page_test_state(booking, group, self._clock.now())
            return TrialView(group, booking, state, call_page=True, flow=flow)
        state = trial_state(booking, group, self._clock.now())
        # Only opening a new trial call needs Webex; one that is already open keeps its way in.
        if state is TrialState.AVAILABLE and not can_open:
            state = TrialState.OFF
        expires = booking.trial.expires_at if booking.trial and state is TrialState.ACTIVE else None
        left = max(0, group.trial_calls_per_booking - booking.trial_count)
        separate = (
            booking.trial.host_email is not None
            if booking.trial and state is TrialState.ACTIVE
            else self._account_of(group.organisation_id) is not None
        )
        return TrialView(
            group,
            booking,
            state,
            expires,
            left,
            flow=flow,
            separate=separate,
            can_start_again=can_start_again(booking, group, self._clock.now()),
        )

    async def _load(
        self, tx: Transaction, management_token: str | PublicRef
    ) -> tuple[Booking, Group, FlowRevision | None]:
        """Return the booking behind a token or an authorised reference, its group and flow.

        The flow is the revision the booking was made under (``booking_revision``), whose own
        client may give the participant the call page (ADR 0123 step 12).

        Raises:
            DomainError: ``booking_not_found``.
        """
        if isinstance(management_token, PublicRef):
            booking = await tx.get_booking_by_public_ref(management_token.value)
        else:
            booking = await tx.get_booking_by_token_hash(hash_token(management_token))
            if booking is not None and not token_matches(management_token, booking.token_hash):
                booking = None
        if booking is None:
            raise DomainError(ErrorCode.BOOKING_NOT_FOUND)
        group = await tx.get_group_by_id(booking.group_id)
        if group is None:
            raise DomainError(ErrorCode.BOOKING_NOT_FOUND)
        return booking, group, await booking_revision(tx, booking)


def _id(booking: Booking) -> int:
    """Return the id of a stored booking."""
    if booking.id is None:  # pragma: no cover - stored bookings always have an id
        raise ValueError("booking has no id")
    return booking.id
