"""Booking use cases: availability, book, find, cancel, reschedule.

Every write runs in one locked transaction, so slot creation, the capacity check, the
booking and its jobs commit together or not at all (CLAUDE.md architecture rules).

    book ─► locked tx ─► _place: window ─► offered? ─► slot (create, snapshot capacity)
                                ─► capacity (minus overlapping old-grid bookings)
                                ─► address limit (same slot, max per group; ADR 0066)
                                ─► booking (pending) + token ─► jobs: request to confirm
    confirm ─► locked tx ─► pending and before confirm_by? ─► confirmed ─► jobs as booked
                                                    else ─► lapses (ADR 0056)
    reschedule ─► locked tx ─► cancel old (jobs: purge only) ─► _place new in the SAME group

A flow on a counted pool (ADR 0122, only while the rollback gate ``ROLLBACK_SAFE`` is open)
takes its times and its place from the pool instead: ``pool_booking.Placements`` is the one
switch; a booking that exists is judged by its own slot, so one on a pool is moved on it.

A participant's new booking awaits confirmation by email link (ADR 0056): it holds its place but
gets no meeting, reminders or task until confirmed; its deadline ``confirm_by`` follows the
organisation's ``ConfirmPolicy``. A booking that is moved or rescheduled keeps the
confirmation it had (the address was already verified), so it is placed confirmed.

A participant can move a booking until its change deadline (``Group.change_deadline``: the group's
``participant_change_lead_minutes`` before the start, 60 by default) and cancel it until its start
(``Group.cancel_deadline``, ADR 0069); after that, reschedule and cancel raise
``booking_locked``. A booking suspended by an emergency closure (ADR 0024) has no deadline:
the participant can move or cancel it until it is resolved. No slot inside a closure is offered
or booked (``group_closed``), and no direct call starts while one is active. A direct call
also needs room under the group's cap of open direct calls (``direct_call_full``, ADR 0026).
"""

import contextlib
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from app.domain import booking_changes
from app.domain.audit import Outcome
from app.domain.availability import (
    AvailableSlot,
    available_slots,
    booking_window,
    offered_slot,
    overlapping_active,
    utc_bounds,
    validate_range,
)
from app.domain.bookability import Decision, GateOutcome, VideoGate
from app.domain.booking import (
    DEFAULT_PHONE_REGION,
    Booking,
    BookingKind,
    BookingStatus,
    ChangeReason,
    Contact,
    Slot,
)
from app.domain.booking_changes import ProposalTiming, lapse_unconfirmed
from app.domain.booking_video import booking_revision, gets_meeting
from app.domain.call_usage import record_call_event
from app.domain.calls import apply_event, new_status
from app.domain.channels import ChannelKind
from app.domain.closure import Closure, covering
from app.domain.confirmation import DEFAULT_CONFIRM_POLICY, ConfirmPolicy, confirm_window
from app.domain.direct_leave import DirectLeft, plan_leave
from app.domain.direct_queue import (
    ESTIMATE_WINDOW,
    DirectAvailability,
    QueueInfo,
    has_room,
    load_since,
    queue_info,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.flow_resolution import FlowRef, OfferedFlow, ResolvedFlow
from app.domain.flow_resolver import flow_for, flows_offered, resolve_flow
from app.domain.form_fields import FormDefinition, Purpose, validate_answers
from app.domain.holiday_service import effective_schedule
from app.domain.images import ImageFile
from app.domain.job_plan import (
    JobType,
    PlannedJob,
    plan_for_booking,
    plan_for_cancellation,
    plan_for_direct,
    plan_for_pending,
    plan_for_refusal,
    plan_for_suspension,
)
from app.domain.participant_links import PublicRef
from app.domain.pool_booking import (
    FreeTimes,
    LegacyPlacement,
    OwnTimes,
    Placement,
    Placements,
    PoolBookings,
)
from app.domain.ports import Clock, Transaction, UnitOfWork
from app.domain.rebooking import DEFAULT_REACH, Reach, may_take, search_window, suggested
from app.domain.reschedule_proposal import HeldProposal
from app.domain.retention_limits import RetentionLimitsOf, default_retention_limits
from app.domain.routing import ANSWER_PREFIX as ROUTING_PREFIX
from app.domain.routing import RoutingChoice
from app.domain.scheduling import Group, open_for_direct
from app.domain.service_flows import FlowRevision, IntakeMode
from app.domain.system_log import SystemLog
from app.domain.tokens import (
    MIN_KEY_BYTES,
    derive_token,
    hash_token,
    new_token_salt,
    token_matches,
)
from app.domain.tunable import value_for
from app.domain.usage import ActorClass, FactKind
from app.domain.usage_recording import (
    record_cancelled,
    record_closure_change,
    record_confirmed,
    record_moved,
    record_placed,
    record_rebook_accepted,
)
from app.domain.video_gate import video_decision

DETAILS_CORRECTED = "booking.details_corrected"
"""The system event of a participant correcting their details (ADR 0056 point 10)."""


@dataclass(frozen=True)
class ContactInput:
    """Raw contact fields from the booking form, validated by ``Contact.create``.

    ``answers`` maps the keys of the group's custom form fields to the submitted strings
    (ADR 0055), validated by ``validate_answers``, and the routing questions keyed
    ``_subject`` and ``_<attribute>`` (ADR 0081), validated by ``GroupRouting.choose``; a custom
    field key starts with a letter, so the two never collide.
    """

    first_name: str = field(repr=False)
    last_name: str = field(repr=False)
    email: str = field(repr=False)
    phone: str | None = field(default=None, repr=False)
    answers: Mapping[str, str | None] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class BookingDetails:
    """What the management page needs: the booking, its group and what it may still do.

    ``changeable`` says whether the participant may move it, ``cancellable`` whether they may
    cancel it (ADR 0069). ``cancellable`` is also true for a booking that awaits confirmation
    ("this was not me", ADR 0056), which cannot be rescheduled. ``closure`` is the closure that
    suspended the booking, for its notice. ``delete_by`` is the moment its personal data is
    deleted at the latest while it is on hold under that closure (ADR 0102), else ``None``.
    """

    booking: Booking
    group: Group
    change_deadline: datetime
    changeable: bool
    closure: Closure | None = None
    cancellable: bool = False
    delete_by: datetime | None = None
    correctable: bool = False
    """Whether the participant may still correct name, phone and answers (ADR 0056 point 10)."""
    proposal: HeldProposal | None = None
    """The proposed new time that still holds its place, before its deadline (ADR 0057)."""
    video: bool = False
    """Whether the booking gets a meeting: its service has a video host and its flow is a video
    call (``app.domain.booking_video``, ADR 0121 row 36); the page offers joining and the trial
    call only then."""
    flow: FlowRevision | None = None
    """The flow revision the booking was made under (``booking_revision``), ``None`` without one:
    its own choices of the call (ADR 0123 step 12) go to ``app.domain.call_client`` with it."""


@dataclass(frozen=True)
class BookingReceipt:
    """A placed booking and its management token, which exists only here and in the mail."""

    booking: Booking
    management_token: str = field(repr=False)


class BookingService:
    """Application service for participants' bookings.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        token_key: Server key for deriving management tokens (ADR 0011).
        confirm_policy: The rules for confirming a new booking (ADR 0056), per organisation
            id when it is a function (class D settings, read live).
        retention_limits: The organisation's maximum for bookings on hold (ADR 0102), to
            tell participants the date their details are deleted by.

    Raises:
        ValueError: If ``token_key`` is shorter than 32 bytes.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        token_key: bytes,
        phone_region: Callable[[int], str] = lambda _organisation_id: DEFAULT_PHONE_REGION,
        confirm_policy: ConfirmPolicy | Callable[[int], ConfirmPolicy] = DEFAULT_CONFIRM_POLICY,
        previous_token_key: bytes | None = None,
        retention_limits: RetentionLimitsOf = default_retention_limits,
        reach: Reach | Callable[[int], Reach] = DEFAULT_REACH,
        *,
        treatment_buffer: int | Callable[[int], int],
        video_gate: VideoGate | None = None,
    ) -> None:
        """Store the collaborators.

        Args:
            uow: The unit of work.
            clock: The clock.
            token_key: Key for management tokens (ADR 0011).
            phone_region: The organisation's default phone region (class D, ADR 0055).
            confirm_policy: The rules for confirming a new booking (ADR 0056), per
                organisation id when it is a function (class D settings, read live).
            previous_token_key: ``MANAGEMENT_TOKEN_KEY_PREVIOUS`` during a rotation (ADR 0094).
            retention_limits: The organisation's maximum for bookings on hold (ADR 0102).
            reach: How far suggested new times may lie (ADR 0057 settings
                ``reschedule_search_days``, ``reschedule_time_tolerance_minutes``), per
                organisation id when it is a function.
            treatment_buffer: The wrap-up added to an appointment on a counted pool (ADR 0122,
                ``treatment_buffer_minutes``), per organisation id when it is a function;
                required, so no wiring forgets the organisation's setting.
            video_gate: The gate in front of a booking for a service with video (ADR 0139
                points 7 and 8); ``None`` takes every booking, as the worker's copy does.
        """
        if len(token_key) < MIN_KEY_BYTES:
            raise ValueError(f"the token key must be at least {MIN_KEY_BYTES} bytes")
        self._uow = uow
        self._clock = clock
        self._events = SystemLog(uow, clock)
        self._token_key = token_key
        self._token_keys = (token_key, *([previous_token_key] if previous_token_key else []))
        self._confirm_policy = confirm_policy
        self._phone_region = phone_region
        self._retention_limits = retention_limits
        self._reach = reach
        self._video_gate = video_gate
        self._placements = Placements(
            LegacyPlacement(self._free_slots, self._reserve),
            PoolBookings(clock, treatment_buffer=treatment_buffer),
        )

    async def get_group(self, group_slug: str) -> Group:
        """Return the group behind a booking page.

        Raises:
            DomainError: ``group_not_found``.
        """
        async with self._uow.read() as tx:
            return await self._group(tx, group_slug)

    async def closure_notice(self, group: Group) -> Closure | None:
        """Return the closure participants of ``group`` must see now (active or upcoming)."""
        async with self._uow.read() as tx:
            closures = await tx.get_closures(group.id, self._clock.now())
        return closures[0] if closures else None

    async def closure_delete_by(self, group: Group, closure: Closure) -> datetime | None:
        """Return the date by which the details of the bookings on hold are deleted.

        The latest of the bookings still on hold in ``closure`` (ADR 0102): the earlier of
        30 days after the closure ends and the maximum after the original appointment. ``None``
        when nothing is on hold, so the page says nothing about data it does not hold.
        """
        if closure.id is None:
            return None
        async with self._uow.read() as tx:
            slot_end = await tx.latest_suspended_end(closure.id)
        if slot_end is None:
            return None
        return closure.purge_at(slot_end, self._retention_limits(group.organisation_id))

    async def closure_image(self, group: Group) -> ImageFile | None:
        """Return the image of the closure participants of ``group`` see now, if it has one.

        Only a visible (active or upcoming) closure's image is public (ADR 0037 §3).
        """
        async with self._uow.read() as tx:
            closures = await tx.get_closures(group.id, self._clock.now())
            if not closures or closures[0].image is None or closures[0].id is None:
                return None
            return await tx.get_closure_image(closures[0].id)

    async def availability(
        self,
        group_slug: str,
        first_day: date,
        last_day: date,
        subject: str | None = None,
        *,
        flow: str | None = None,
    ) -> list[AvailableSlot]:
        """Return the bookable slots of a group between two local dates (inclusive).

        With ``subject`` only the slots whose blocks offer it (ADR 0081 point 4); a code the
        group does not have is ignored, so a crafted query shows the plain agenda.

        The slots of the flow a new booking would be made under (``flow``, else the default of
        the appointment path): a flow on a counted pool offers the pool's times (ADR 0122),
        every other one the service's own. While the rollback gate is shut no flow is read, and
        the answer is the service's own times as before. The times a booking can move to are
        ``move_times``.

        Raises:
            DomainError: ``group_not_found``, ``invalid_range`` or ``flow_not_available``.
        """
        validate_range(first_day, last_day)
        async with self._uow.read() as tx:
            group = await self._group(tx, group_slug)
            known = subject if group.routing.subject(subject) else None
            placement = await self._placements.for_new(tx, group, flow)
            return await placement.free(tx, group, first_day, last_day, known)

    async def video_decision(self, group_slug: str, flow: str | None = None) -> Decision:
        """Return whether a new video booking in the group may be taken now (ADR 0139).

        Raises:
            DomainError: ``group_not_found`` or ``flow_not_available``.
        """
        return await video_decision(self._uow, self._video_gate, group_slug, flow)

    async def own_times(
        self, group_slug: str, first_day: date, last_day: date, subject: str | None = None
    ) -> list[AvailableSlot]:
        """Return the service's own free slots, as ``availability`` does without a flow lookup.

        Raises:
            DomainError: ``group_not_found`` or ``invalid_range``.
        """
        validate_range(first_day, last_day)
        async with self._uow.read() as tx:
            group = await self._group(tx, group_slug)
            known = subject if group.routing.subject(subject) else None
            return await self._free_slots(tx, group, first_day, last_day, known)

    async def move_times(
        self, booking: Booking, first_day: date, last_day: date
    ) -> list[AvailableSlot]:
        """Return the times ``booking`` can move to between two local dates (inclusive).

        From the same source the move itself uses (``Placements.of_booking``): the booking's own
        slot, so a booking on a pool is offered its pool's times and one on the service's own
        staffing the service's own, whatever flow is the default now. For the booking's subject
        (ADR 0081). The caller has checked who may see the booking.

        Raises:
            DomainError: ``group_not_found`` (also for an archived group) or ``invalid_range``.
        """
        validate_range(first_day, last_day)
        async with self._uow.read() as tx:
            group = await self._group_by_id(tx, booking.group_id)
            if group.is_archived:
                raise DomainError(ErrorCode.GROUP_NOT_FOUND)
            return await self._move_free(tx, booking, group, first_day, last_day)

    async def may_move_to(
        self, tx: Transaction, booking: Booking, group: Group, start: datetime
    ) -> bool:
        """Return whether ``start`` is a free time ``booking`` could move to, inside ``tx``.

        Judged as ``move_times`` judges it: on the booking's own slot, so a booking on a pool
        on its pool and one on the service's own staffing on the service's own times (ADR 0122).
        """
        day = group.today(start)
        return any(s.start == start for s in await self._move_free(tx, booking, group, day, day))

    async def offers_somewhere(self, group: Group, start: datetime) -> bool:
        """Return whether ``start`` is a free time of any placement of ``group``.

        The service's own times or the pool of one of its flows (``Placements.every_placement``):
        what a request that does not yet know its booking may ask for (ADR 0023 step 2).
        """
        day = group.today(start)
        async with self._uow.read() as tx:
            for placement in await self._placements.every_placement(tx, group):
                if any(s.start == start for s in await placement.free(tx, group, day, day, None)):
                    return True
        return False

    async def _move_free(
        self, tx: Transaction, booking: Booking, group: Group, first_day: date, last_day: date
    ) -> list[AvailableSlot]:
        """Return the free times of ``booking``'s own placement, for its subject (ADR 0081)."""
        known = booking.subject if group.routing.subject(booking.subject) else None
        placement = await self._placements.of_booking(tx, booking)
        return await placement.free(tx, group, first_day, last_day, known)

    async def free_times(
        self,
        group_slug: str,
        subject: str | None = None,
        *,
        flow: str | None = None,
        booking: Booking | None = None,
    ) -> FreeTimes:
        """Return the free times a calendar reads window by window: a new booking's or a move's.

        For the service's own staffing every window is read as ``availability`` reads it; for a
        pool the pool, its staffing and its commitments are loaded once for the whole booking
        window, so a calendar does not load them again per window (ADR 0122).

        Raises:
            DomainError: ``group_not_found`` or ``flow_not_available``.
        """
        async with self._uow.read() as tx:
            group = await self._group(tx, group_slug)
            placement: Placement = (
                await self._placements.of_booking(tx, booking)
                if booking is not None
                else await self._placements.for_new(tx, group, flow)
            )
            times = await self._placements.window_times(tx, group, placement)
        if times is not None:
            return times
        return OwnTimes(lambda first, last: self.own_times(group_slug, first, last, subject))

    async def suggestions(self, management_token: str | PublicRef) -> list[datetime]:
        """Return the free times the reschedule page marks as suggested (ADR 0057 point 8).

        Only for a booking that awaits a new time: the best free starts by the assistant's
        ranking within the organisation's reach, without the time already proposed (it is held
        for the participant anyway). They are not held.

        Raises:
            DomainError: ``booking_not_found``.
        """
        async with self._uow.read() as tx:
            booking = await self._booking(tx, management_token)
            if not booking.awaits_rebook:
                return []
            group = await self._group_by_id(tx, booking.group_id)
            proposal = await tx.get_open_proposal(_id(booking))
            reach = value_for(self._reach, group.organisation_id)
            old_day = booking.start.astimezone(group.tz).date()
            window = search_window(group, [old_day], reach, self._clock.now())
            if window is None:
                return []
            placement = await self._placements.of_booking(tx, booking)
            free = await placement.free(tx, group, *window, booking.subject)
        held = {proposal.start} if proposal is not None else set()
        return suggested(group, booking.start, [s.start for s in free], reach, held)

    async def _free_slots(
        self,
        tx: Transaction,
        group: Group,
        first_day: date,
        last_day: date,
        subject: str | None,
    ) -> list[AvailableSlot]:
        """Return the group's bookable slots between two local dates, outside any closure."""
        rules, overrides = await effective_schedule(tx, group, first_day, last_day)
        lower, upper = utc_bounds(group, first_day, last_day)
        # One slot length beyond the range, for slots of an old grid overlapping its edges.
        margin = timedelta(minutes=group.slot_minutes)
        usage = await tx.get_slot_usage(group.id, lower - margin, upper + margin)
        closures = await tx.get_closures(group.id, self._clock.now())
        slots = available_slots(
            group=group,
            rules=rules,
            overrides=overrides,
            first_day=first_day,
            last_day=last_day,
            now=self._clock.now(),
            booked={u.start: u.active for u in usage},
            snapshots={u.start: u.capacity_snapshot for u in usage},
            subject=subject,
        )
        return [slot for slot in slots if covering(closures, slot.start) is None]

    async def book(
        self,
        *,
        group_slug: str,
        start: datetime,
        contact: ContactInput,
        locale: str,
        consents: frozenset[ChannelKind] = frozenset(),
        flow: str | None = None,
    ) -> BookingReceipt:
        """Book the slot at ``start`` for a participant; it awaits confirmation (ADR 0056).

        The booking records the flow it is made under (ADR 0121 step 3a): the default flow of
        the appointment path, or the active flow with the code ``flow`` that offers it. A flow on
        a counted pool places it on the pool (``PoolBookings.reserve``, ADR 0122), only while
        the rollback gate is open.

        An address over its limit in the group gets a refused booking instead of an error
        (ADR 0066 step 8): the page answers as for any booking, and only the email to that
        address explains the refusal.

        Raises:
            DomainError: ``group_not_found``, ``invalid_contact``, ``outside_booking_window``,
                ``slot_unavailable``, ``slot_full``, ``flow_not_available`` or
                ``video_unavailable`` (the chain of a video service is down and the organisation
                refuses, ADR 0139; under ``book_and_warn`` the booking is taken and traced).
            ValueError: If ``start`` is naive.
        """
        gate = await self.video_decision(group_slug, flow)
        if gate.refused:
            raise DomainError(ErrorCode.VIDEO_UNAVAILABLE)
        receipt = await self._book(group_slug, start, contact, locale, consents, flow)
        if gate.outcome is GateOutcome.WARNED and self._video_gate is not None:
            await self._trace_warned(group_slug, receipt, gate.reason)
        return receipt

    async def _trace_warned(self, group_slug: str, receipt: BookingReceipt, reason: str) -> None:
        """Leave the trace of a booking taken while the chain was down; never fail the booking."""
        gate = self._video_gate
        if gate is None:
            return
        with contextlib.suppress(Exception):  # placed already; the domain has no logger
            await gate.warn(await self.get_group(group_slug), receipt.booking.id, reason)

    async def _book(
        self,
        group_slug: str,
        start: datetime,
        contact: ContactInput,
        locale: str,
        consents: frozenset[ChannelKind],
        flow: str | None,
    ) -> BookingReceipt:
        """Place the booking under the write lock (``book`` without the video gate)."""
        async with self._uow.locked() as tx:
            group = await self._group(tx, group_slug)
            resolved = await resolve_flow(tx, group.id, IntakeMode.APPOINTMENT, flow)
            details = await self._contact(tx, group, contact)
            routing = _routing(group, contact)
            now = self._clock.now()
            placement = self._placements.for_resolved(resolved)
            slot = await placement.reserve(tx, group, start, routing)
            if not await _address_allows(tx, group, details, slot.start, now):
                return await self._refuse(
                    tx, group, slot, details, locale, routing, resolved.ref if resolved else None
                )
            return await self._store(
                tx,
                group,
                slot,
                details,
                locale,
                consents,
                None,
                pending=True,
                routing=routing,
                flow=resolved.ref if resolved else None,
            )

    async def flow_for(
        self, group_slug: str, mode: IntakeMode, flow: str | None
    ) -> ResolvedFlow | None:
        """Return the flow a page would book under, refusing an explicit ``flow`` that fails.

        A page checks the flow it was opened with before it shows a form, so a participant never
        fills one in for a flow that cannot be booked (ADR 0121 step 3a). See ``resolve_flow``.

        Raises:
            DomainError: ``group_not_found`` or ``flow_not_available``.
        """
        return await flow_for(self._uow, group_slug, mode, flow)

    async def flows_offered(self, group_slug: str, mode: IntakeMode) -> list[OfferedFlow]:
        """Return the flows the participant may choose between on the entry path ``mode``.

        A page shows a choice when there are two or more (ADR 0121 step 5c).

        Raises:
            DomainError: ``group_not_found``.
        """
        return await flows_offered(self._uow, group_slug, mode)

    async def direct_call_availability(self, group_slug: str) -> DirectAvailability:
        """Return whether a direct call can be started now: a block offers it, and room.

        Raises:
            DomainError: ``group_not_found``.
        """
        async with self._uow.read() as tx:
            group = await self._group(tx, group_slug)
            now = self._clock.now()
            if not await self._direct_open(tx, group, now):
                return DirectAvailability.UNAVAILABLE
            if not await self._direct_room(tx, group, now):
                return DirectAvailability.FULL
            return DirectAvailability.AVAILABLE

    async def direct_queue(self, group: Group, booking_id: int | None = None) -> QueueInfo:
        """Return the group's queue of direct calls, with the place of ``booking_id`` (ADR 0026)."""
        now = self._clock.now()
        async with self._uow.read() as tx:
            calls = await tx.get_direct_calls(group.id, now - ESTIMATE_WINDOW)
        return queue_info(calls, group, now, booking_id)

    async def start_direct(
        self, *, group_slug: str, contact: ContactInput, locale: str, flow: str | None = None
    ) -> BookingReceipt:
        """Start a call right away (ADR 0019): a booking in its own slot from now on.

        The booking records the flow it is made under (ADR 0121 step 3a): the default flow of
        the on-demand path, or the active flow with the code ``flow`` that offers it.

        A flow on a counted pool is not a direct call: it is immediate intake
        (``ImmediateRequests``, ADR 0121 step 7) and is refused here.

        Raises:
            DomainError: ``group_not_found``, ``flow_not_available``, ``invalid_contact``,
                ``direct_call_unavailable`` (no staffed block offers direct calls now,
                ADR 0072) or ``direct_call_full`` (the group's cap of open direct calls is
                reached).
        """
        async with self._uow.locked() as tx:
            group = await self._group(tx, group_slug)
            resolved = await resolve_flow(tx, group.id, IntakeMode.ON_DEMAND, flow)
            if resolved is not None and not resolved.legacy:
                # A flow on a pool takes immediate work, never a direct call (ADR 0121 step 7).
                raise DomainError(ErrorCode.FLOW_NOT_AVAILABLE, "flow")
            now = self._clock.now()
            routing = _routing(group, contact)
            subject = routing.subject if routing else None
            if not await self._direct_open(tx, group, now, subject):
                raise DomainError(ErrorCode.DIRECT_CALL_UNAVAILABLE)
            if not await self._direct_room(tx, group, now):
                raise DomainError(ErrorCode.DIRECT_CALL_FULL)
            details = await self._contact(tx, group, contact)
            end = now + timedelta(minutes=group.slot_minutes)
            slot = await tx.add_slot(Slot(None, group.id, now, end, 1, BookingKind.DIRECT))
            salt = new_token_salt()
            token = derive_token(self._token_key, salt)
            booking = await tx.add_booking(
                Booking(
                    id=None,
                    group_id=group.id,
                    slot_id=_id(slot),
                    start=now,
                    end=end,
                    status=BookingStatus.CONFIRMED,
                    contact=details,
                    locale=locale,
                    token_hash=hash_token(token),
                    created_at=now,
                    token_salt=salt,
                    kind=BookingKind.DIRECT,
                    routing=routing,
                    flow=resolved.ref if resolved else None,
                )
            )
            await tx.replace_jobs(_id(booking), plan_for_direct(start=now, end=end))
            await record_placed(tx, booking, group)
        return BookingReceipt(booking, token)

    async def find(self, management_token: str | PublicRef) -> BookingDetails:
        """Return the booking behind a management link, with its group and changeability.

        Raises:
            DomainError: ``booking_not_found``.
        """
        async with self._uow.read() as tx:
            booking = await self._booking(tx, management_token)
            group = await self._group_by_id(tx, booking.group_id)
            closure = (
                await tx.get_closure(booking.closure_id)
                if booking.is_suspended and booking.closure_id is not None
                else None
            )
            proposal = await tx.get_open_proposal(_id(booking))
            flow = await booking_revision(tx, booking)
        now = self._clock.now()
        deadline = group.change_deadline(booking.start)
        changeable = booking.on_hold or (booking.is_active and now < deadline)
        cancellable = booking.on_hold or (
            (booking.is_active or booking.awaits_confirmation)
            and now < group.cancel_deadline(booking.start)
        )
        delete_by = (
            closure.purge_at(booking.end, self._retention_limits(group.organisation_id))
            if closure is not None
            else None
        )
        correctable = _correctable(booking, group, now)
        return BookingDetails(
            booking,
            group,
            deadline,
            changeable,
            closure,
            cancellable,
            delete_by,
            correctable,
            proposal if proposal is not None and not proposal.is_due(now) else None,
            gets_meeting(booking, group, flow),
            flow,
        )

    async def confirm(self, management_token: str | PublicRef) -> Booking:
        """Confirm a booking by its email link (ADR 0056) and return it as it now is.

        A pending booking before its ``confirm_by`` is confirmed: the meeting, reminders,
        task and purge are planned as for any booking, with the full confirmation mail. After
        ``confirm_by`` it lapses here, as the worker would. Any other booking is returned
        unchanged, so a second click shows the booking (idempotent). When a closure covers
        the appointment, the booking is confirmed and put on hold in one step (ADR 0024).

        Raises:
            DomainError: ``booking_not_found`` or ``group_not_found``.
        """
        async with self._uow.locked() as tx:
            booking = await self._booking(tx, management_token)
            if not booking.awaits_confirmation:
                return booking
            group = await self._group_by_id(tx, booking.group_id)
            return await self.confirm_in(tx, booking, group, self._clock.now())

    async def confirm_in(
        self,
        tx: Transaction,
        booking: Booking,
        group: Group,
        now: datetime,
        actor: ActorClass = ActorClass.PARTICIPANT,
    ) -> Booking:
        """Confirm a pending booking inside ``tx``: by its email link, or by a planner (ADR 0056).

        After ``confirm_by`` it lapses instead; under a closure it is confirmed and put on hold.
        The caller has checked that the booking awaits confirmation.
        """
        if booking.confirm_by is not None and now >= booking.confirm_by:
            await lapse_unconfirmed(tx, booking, now)
            return booking.expire(now)
        confirmed = booking.confirm(now)
        closure = covering(await tx.get_closures(group.id, now), booking.start)
        if closure is not None:
            # A closure declared after the booking was made (ADR 0024): confirming puts
            # it on hold at once, as it would have been had it been confirmed before.
            held = confirmed.suspend(_id(closure))
            await tx.save_booking(held)
            await record_confirmed(tx, booking, group, now, actor)
            await record_closure_change(tx, FactKind.BOOKING_SUSPENDED, held, group, now)
            purge_at = closure.purge_at(booking.end, self._retention_limits(group.organisation_id))
            jobs = plan_for_suspension(
                now=now, purge_at=purge_at, team_invite=group.sends_team_invite
            )
            await tx.replace_jobs(_id(booking), jobs)
            return held
        await tx.save_booking(confirmed)
        await record_confirmed(tx, booking, group, now, actor)
        await tx.replace_jobs(_id(booking), await self._booked_jobs(tx, group, confirmed))
        return confirmed

    async def cancel(self, management_token: str | PublicRef) -> Booking:
        """Cancel the booking; its pending jobs become a cancellation mail and the purge.

        Raises:
            DomainError: ``booking_not_found``, ``booking_locked`` (from the start on)
                or ``booking_not_active``.
        """
        async with self._uow.locked() as tx:
            booking = await self._booking(tx, management_token)
            group = await self._group_by_id(tx, booking.group_id)
            return await self.cancel_in(tx, booking, group)

    async def cancel_in(self, tx: Transaction, booking: Booking, group: Group) -> Booking:
        """Cancel as the participant inside the caller's locked transaction (ADR 0069).

        Shared by the participant's own link and a bot's change request they confirmed
        (ADR 0023 step 2).

        Raises:
            DomainError: ``booking_locked`` from the start on, or ``booking_not_active``.
        """
        now = self._clock.now()
        booking_changes.ensure_participant_may_cancel(booking, group, now)
        return await booking_changes.cancel(
            tx,
            booking,
            group,
            now,
            actor=ActorClass.PARTICIPANT,
            team_invite=group.sends_team_invite,
        )

    async def leave_direct(self, management_token: str | PublicRef) -> DirectLeft:
        """Stop waiting for a direct call: cancel it and end its work item (ADR 0019 point 4).

        The pending jobs are replaced in the same transaction by the work item's ending (ADR
        0021) and the purge; the meeting is deleted too unless an agent already took the call.
        The place under the group's cap is free at once. A second request changes nothing.

        Raises:
            DomainError: ``booking_not_found`` for an unknown token, and for a token of a
                scheduled booking, which is cancelled through ``cancel``.
        """
        async with self._uow.locked() as tx:
            booking = await self._booking(tx, management_token)
            if booking.kind is not BookingKind.DIRECT or booking.id is None:
                raise DomainError(ErrorCode.BOOKING_NOT_FOUND)
            if not booking.is_active:
                return DirectLeft(booking, changed=False)
            now = self._clock.now()
            status = await tx.get_call_status(booking.id) or new_status(booking.id)
            plan = plan_leave(booking, status, now)
            await tx.save_booking(plan.booking)
            await record_cancelled(
                tx,
                booking,
                await self._group_by_id(tx, booking.group_id),
                now,
                ActorClass.PARTICIPANT,
            )
            await tx.replace_jobs(booking.id, plan.jobs)
            after = apply_event(status, plan.event.kind, now)
            await record_call_event(
                tx, booking.id, plan.event.kind, status, after, now, plan.event.detail
            )
            await tx.add_booking_event(plan.event)
            await tx.save_call_status(after)
            return DirectLeft(plan.booking, changed=True, agent_present=plan.agent_present)

    async def correct_details(
        self, management_token: str | PublicRef, contact: ContactInput
    ) -> Booking:
        """Correct the participant's name, phone and answers (ADR 0056 point 10).

        With the same validation as the booking form; the email address stays (another address
        is another booking). Allowed until the change deadline, like moving. The change is a
        system event at the booking naming the changed fields, never their values. A task or
        queue entry that already exists keeps the first name it was sent (CLAUDE.md).

        Raises:
            DomainError: ``booking_not_found``, ``booking_locked``, ``booking_not_active``,
                ``invalid_contact`` or ``invalid_answer`` naming the field.
        """
        async with self._uow.locked() as tx:
            booking = await self._booking(tx, management_token)
            group = await self._group_by_id(tx, booking.group_id)
            if booking.contact is None or not _correctable(booking, group, self._clock.now()):
                holds_place = booking.is_active or booking.awaits_confirmation
                raise DomainError(
                    ErrorCode.BOOKING_LOCKED if holds_place else ErrorCode.BOOKING_NOT_ACTIVE
                )
            email = booking.contact.email
            corrected = await self._contact(tx, group, replace(contact, email=email))
            changed = _changed_fields(booking.contact, corrected)
            if not changed:
                return booking
            await tx.save_contact(_id(booking), corrected)
            await self._events.record_in(
                tx,
                DETAILS_CORRECTED,
                Outcome.SUCCESS,
                booking_id=_id(booking),
                detail="fields:" + "+".join(changed),
            )
            return replace(booking, contact=corrected)

    async def reschedule(
        self, management_token: str | PublicRef, new_start: datetime
    ) -> BookingReceipt:
        """Move a booking to another slot of the same group, keeping contact and locale.

        The old booking is cancelled without a cancellation mail; the new one gets a change
        mail and a new management token. A failure anywhere leaves the old booking untouched.

        Raises:
            DomainError: ``booking_not_found``, ``booking_locked``, ``booking_not_active``
                (also while it awaits confirmation), ``same_slot``, ``group_not_found`` (the
                group was archived meanwhile), or any error of ``book`` for the new start.
        """
        async with self._uow.locked() as tx:
            old = await self._booking(tx, management_token)
            group = await self._group_by_id(tx, old.group_id)
            return await self.reschedule_in(tx, old, group, new_start)

    async def reschedule_in(
        self, tx: Transaction, old: Booking, group: Group, new_start: datetime
    ) -> BookingReceipt:
        """Move as the participant inside the caller's locked transaction (ADR 0069).

        Shared by the participant's own link and a bot's change request they confirmed
        (ADR 0023 step 2).

        Raises:
            DomainError: ``booking_not_active`` (also while it awaits confirmation),
                ``booking_locked`` from the change deadline on, or any error of ``relocate``.
        """
        if old.awaits_confirmation:  # ADR 0056 §3: confirm first, then move
            raise DomainError(ErrorCode.BOOKING_NOT_ACTIVE)
        booking_changes.ensure_participant_may_move(old, group, self._clock.now())
        return await self.relocate(tx, old, group, new_start, actor=ActorClass.PARTICIPANT)

    async def relocate(
        self,
        tx: Transaction,
        old: Booking,
        group: Group,
        new_start: datetime,
        *,
        actor: ActorClass,
        sms: bool = False,
    ) -> BookingReceipt:
        """Move ``old`` to ``new_start`` inside the caller's locked transaction.

        Shared by the participant's reschedule, an admin moving a suspended booking
        (``ClosureService.move``) and a planner (``PlannerService.move``, which passes
        ``sms`` so the change also goes out as an SMS where the participant agreed to it); the
        caller checks who may do it. ``actor`` says which of them, as a class, for the usage
        facts (ADR 0117).

        A booking on a counted pool moves on its pool, admitted again at the new time after its
        own place is freed (ADR 0122); one on the service's own staffing stays there. A move
        never crosses from one to the other.

        Raises:
            DomainError: ``booking_not_active``, ``same_slot`` or any error of ``book``.
        """
        if not (old.holds_place or old.awaits_rebook) or old.contact is None:
            raise DomainError(ErrorCode.BOOKING_NOT_ACTIVE)
        if new_start == old.start:
            raise DomainError(ErrorCode.SAME_SLOT)
        placement = await self._placements.of_booking(tx, old)
        now = self._clock.now()
        await booking_changes.answer_proposal(tx, old, now, new_start)  # ADR 0057: frees the hold
        await tx.save_booking(old.cancel(now))
        await record_moved(tx, old, group, now, actor)
        if old.awaits_rebook and actor is ActorClass.PARTICIPANT:
            await record_rebook_accepted(tx, old, group, now)
        jobs = plan_for_cancellation(
            cancelled_at=now,
            notify=False,
            # A pending booking was never sent to the team (ADR 0056): nothing to withdraw.
            team_invite=group.sends_team_invite and not old.awaits_confirmation,
        )
        await tx.replace_jobs(_id(old), jobs)
        return await self._place(
            tx,
            group,
            new_start,
            old.contact,
            old.locale,
            old.consents,
            _id(old),
            sms=sms,
            pending=old.awaits_confirmation,
            confirmed_at=old.confirmed_at,
            routing=old.routing,
            flow=old.flow,  # ADR 0121: a move keeps the flow the booking was made under
            placement=placement,
            calendar=old.successor_calendar(),  # one event in the participant's calendar
        )

    async def _direct_open(
        self, tx: Transaction, group: Group, now: datetime, subject: str | None = None
    ) -> bool:
        """Return whether the group is open for a direct call at ``now`` (for ``subject``).

        That takes a staffed block that offers direct calls (ADR 0072) and the subject
        (ADR 0081 point 4). Holidays count as closed days (ADR 0025), and so does an active
        emergency closure.
        """
        today = group.today(now)
        rules, overrides = await effective_schedule(tx, group, today, today)
        if any(c.is_active(now) for c in await tx.get_closures(group.id, now)):
            return False
        return open_for_direct(group, rules, overrides, now, subject)

    async def _direct_room(self, tx: Transaction, group: Group, now: datetime) -> bool:
        """Return whether another direct call fits under the group's cap at ``now``."""
        if group.direct_call_max_concurrent is None:
            return True
        return has_room(group, await tx.get_direct_calls(group.id, load_since(group, now)), now)

    async def get_form(self, group: Group) -> FormDefinition:
        """Return the custom fields of ``group``'s booking form (ADR 0055)."""
        async with self._uow.read() as tx:
            return await tx.get_form(group.id)

    async def _contact(self, tx: Transaction, group: Group, contact: ContactInput) -> Contact:
        """Validate the contact details and the answers to the group's custom fields.

        Raises:
            DomainError: ``invalid_contact`` or ``invalid_answer`` naming the field.
        """
        region = self._phone_region(group.organisation_id)
        answers = validate_answers(
            await tx.get_form(group.id),
            {k: v for k, v in contact.answers.items() if not k.startswith(ROUTING_PREFIX)},
            today=self._clock.now().astimezone(group.tz).date(),
            region=region,
        )
        return Contact.create(
            first_name=contact.first_name,
            last_name=contact.last_name,
            email=contact.email,
            phone=contact.phone,
            phone_mode=group.phone_mode,
            region=region,
            answers=answers if answers.visible(Purpose.PLANNER_VIEW) else None,
        )

    async def _group(self, tx: Transaction, slug: str) -> Group:
        """Return the group or raise ``group_not_found``.

        An archived group (ADR 0084) is not found either: its page answers 404 and the slug
        tells nothing about what was there.
        """
        group = await tx.get_group(slug)
        if group is None or group.is_archived:
            raise DomainError(ErrorCode.GROUP_NOT_FOUND)
        return group

    async def _group_by_id(self, tx: Transaction, group_id: int) -> Group:
        """Return the booking's group or raise ``group_not_found``."""
        group = await tx.get_group_by_id(group_id)
        if group is None:
            raise DomainError(ErrorCode.GROUP_NOT_FOUND)
        return group

    async def _booking(self, tx: Transaction, management_token: str | PublicRef) -> Booking:
        """Return the booking for a token or an authorised reference, else ``booking_not_found``.

        A ``PublicRef`` names a booking the caller has already checked against the participant
        link session (ADR 0093); it is never read from a request without that check.
        """
        if isinstance(management_token, PublicRef):
            by_ref = await tx.get_booking_by_public_ref(management_token.value)
            if by_ref is None:
                raise DomainError(ErrorCode.BOOKING_NOT_FOUND)
            return by_ref
        booking = await tx.get_booking_by_token_hash(hash_token(management_token))
        if booking is None or not token_matches(management_token, booking.token_hash):
            raise DomainError(ErrorCode.BOOKING_NOT_FOUND)
        return booking

    async def _place(
        self,
        tx: Transaction,
        group: Group,
        start: datetime,
        contact: Contact,
        locale: str,
        consents: frozenset[ChannelKind],
        rescheduled_from: int | None,
        *,
        sms: bool = False,
        pending: bool = False,
        confirmed_at: datetime | None = None,
        routing: RoutingChoice | None = None,
        flow: FlowRef | None = None,
        placement: Placement,
        calendar: tuple[int, int] | None = None,
    ) -> BookingReceipt:
        """Reserve a place at ``start`` and store the booking with its jobs.

        ``routing`` is the participant's subject and attribute codes (ADR 0081); a slot whose
        blocks do not offer the subject is unavailable for it (point 4). ``placement`` is the
        service's own staffing or a counted pool (ADR 0122): the one of the booking moved.
        ``calendar`` is the participant's calendar event and its revision that a moved booking
        carries on (``Booking.successor_calendar``); a new booking starts its own.

        ``pending`` places it awaiting confirmation with its own ``confirm_by`` (a participant's
        new booking, or a moved one that was still pending, ADR 0056); otherwise it is placed
        confirmed and keeps ``confirmed_at`` of the booking it replaces.

        A move over the address limit gets the error: whoever moves already knows the booking
        (ADR 0066). A participant's new booking is refused quietly instead (``book``).

        Raises:
            DomainError: ``group_not_found`` for an archived group (ADR 0084), the window,
                schedule, closure, capacity and address errors of a booking.
        """
        slot = await placement.reserve(tx, group, start, routing)
        if not await _address_allows(tx, group, contact, slot.start, self._clock.now()):
            raise DomainError(ErrorCode.BOOKING_LIMIT_REACHED)
        return await self._store(
            tx,
            group,
            slot,
            contact,
            locale,
            consents,
            rescheduled_from,
            sms=sms,
            pending=pending,
            confirmed_at=confirmed_at,
            routing=routing,
            flow=flow,
            calendar=calendar,
        )

    async def _store(
        self,
        tx: Transaction,
        group: Group,
        slot: Slot,
        contact: Contact,
        locale: str,
        consents: frozenset[ChannelKind],
        rescheduled_from: int | None,
        *,
        sms: bool = False,
        pending: bool = False,
        confirmed_at: datetime | None = None,
        routing: RoutingChoice | None = None,
        flow: FlowRef | None = None,
        calendar: tuple[int, int] | None = None,
    ) -> BookingReceipt:
        """Store the booking in its reserved ``slot`` with its jobs (see ``_place``)."""
        now = self._clock.now()
        window = (
            confirm_window(
                now=now,
                start=slot.start,
                dispatch_lead=group.dispatch_lead,
                policy=value_for(self._confirm_policy, group.organisation_id),
            )
            if pending
            else None
        )
        salt = new_token_salt()
        token = derive_token(self._token_key, salt)
        booking = await tx.add_booking(
            Booking(
                id=None,
                group_id=group.id,
                slot_id=_id(slot),
                start=slot.start,
                end=slot.end,
                status=BookingStatus.PENDING_CONFIRMATION if window else BookingStatus.CONFIRMED,
                contact=contact,
                locale=locale,
                token_hash=hash_token(token),
                created_at=now,
                token_salt=salt,
                consents=consents,
                rescheduled_from_id=rescheduled_from,
                confirm_by=window.confirm_by if window else None,
                confirmed_at=confirmed_at,
                routing=routing,
                flow=flow,
                calendar_origin_id=calendar[0] if calendar else None,
                calendar_sequence=calendar[1] if calendar else 0,
            )
        )
        jobs = (
            plan_for_pending(now=now, window=window)
            if window
            else await self._booked_jobs(tx, group, booking, sms=sms)
        )
        await tx.replace_jobs(_id(booking), jobs)
        await record_placed(tx, booking, group, moved=rescheduled_from is not None)
        return BookingReceipt(booking, token)

    async def _refuse(
        self,
        tx: Transaction,
        group: Group,
        slot: Slot,
        contact: Contact,
        locale: str,
        routing: RoutingChoice | None,
        flow: FlowRef | None,
    ) -> BookingReceipt:
        """Store a refused booking: no place, one email, purged a day later (ADR 0066 step 8).

        The receipt looks like any booking's, so the answer cannot be told from a real one, but
        its token is random and unrelated to the stored hash: no management link can ever
        resolve to this row, whichever resolver looks. Nothing is counted as a booking made
        (``record_placed``).
        """
        now = self._clock.now()
        booking = await tx.add_booking(
            Booking(
                id=None,
                group_id=group.id,
                slot_id=_id(slot),
                start=slot.start,
                end=slot.end,
                status=BookingStatus.REFUSED,
                contact=contact,
                locale=locale,
                token_hash=hash_token(secrets.token_urlsafe(32)),
                created_at=now,
                token_salt=new_token_salt(),
                routing=routing,
                flow=flow,
            )
        )
        await tx.replace_jobs(_id(booking), plan_for_refusal(now=now))
        return BookingReceipt(booking, secrets.token_urlsafe(32))

    async def _reserve(
        self, tx: Transaction, group: Group, start: datetime, routing: RoutingChoice | None
    ) -> Slot:
        """Return the slot at ``start`` with a free place, creating it on first use.

        Shared by a booking (``_place``) and a held proposal (``propose_in``, ADR 0057), so a
        proposal meets every rule a booking meets: the booking window, the schedule and the
        subject's blocks (ADR 0081 point 4), no closure, and room after counting bookings that
        hold a place and open proposals.

        Raises:
            DomainError: ``group_not_found`` for an archived group (ADR 0084),
                ``outside_booking_window``, ``slot_unavailable``, ``group_closed`` or
                ``slot_full``.
        """
        if start.tzinfo is None:
            raise ValueError("start must be timezone-aware")
        if group.is_archived:  # ADR 0084: archiving can pass while a booking awaits a new time
            raise DomainError(ErrorCode.GROUP_NOT_FOUND)
        now = self._clock.now()
        earliest, latest = booking_window(group, now)
        if not earliest <= start <= latest:
            raise DomainError(ErrorCode.OUTSIDE_BOOKING_WINDOW)
        day = start.astimezone(group.tz).date()
        rules, overrides = await effective_schedule(tx, group, day, day)
        offered = offered_slot(group, rules, overrides, start, routing.subject if routing else None)
        if offered is None:
            raise DomainError(ErrorCode.SLOT_UNAVAILABLE)
        if covering(await tx.get_closures(group.id, now), offered.start) is not None:
            raise DomainError(ErrorCode.GROUP_CLOSED)
        slot = await tx.get_slot(group.id, offered.start)
        if slot is None:
            slot = await tx.add_slot(
                Slot(None, group.id, offered.start, offered.end, offered.capacity)
            )
        length = offered.end - offered.start
        usage = await tx.get_slot_usage(group.id, offered.start - length, offered.start + length)
        overlap = overlapping_active(offered.start, length, {u.start: u.active for u in usage})
        if await tx.count_active_bookings(_id(slot)) + overlap >= slot.capacity_snapshot:
            raise DomainError(ErrorCode.SLOT_FULL)
        return slot

    async def propose_in(
        self,
        tx: Transaction,
        booking: Booking,
        group: Group,
        start: datetime,
        *,
        reason: ChangeReason,
        timing: ProposalTiming,
    ) -> HeldProposal:
        """Propose ``start`` as the new time of ``booking`` and hold a place there (ADR 0057).

        Inside the caller's locked transaction; the caller checks who may do it and that the
        planner may ask this booking for a new time
        (``booking_changes.ensure_planner_may_request_rebook``). The proposed slot must be
        another start of the same group that a planner may still fill (``rebooking.may_take``)
        and that has room like a booking would (``_reserve``).

        Raises:
            DomainError: ``same_slot``, ``booking_locked`` (the slot is too close), any error
                of ``_reserve``, or ``booking_not_active`` from ``hold_proposal`` when the
                booking is not confirmed after all.
        """
        now = self._clock.now()
        if start == booking.start:
            raise DomainError(ErrorCode.SAME_SLOT)
        if not may_take(group, start, now):
            raise DomainError(ErrorCode.BOOKING_LOCKED)
        placement = await self._placements.of_booking(tx, booking)
        slot = await placement.reserve(tx, group, start, booking.routing)
        return await booking_changes.hold_proposal(
            tx,
            booking,
            group,
            slot,
            now,
            reason=reason,
            timing=timing,
            team_invite=group.sends_team_invite,
        )

    async def confirm_proposal(self, management_token: str | PublicRef) -> BookingReceipt:
        """Take the proposed new time (ADR 0057 point 8): the booking moves into it.

        Through the same move as a reschedule (``relocate``): a new booking in the proposed slot
        with the usual change message and calendar file; the held place is released in the same
        transaction, so the move never competes with its own hold.

        Raises:
            DomainError: ``booking_not_found``, ``proposal_not_open`` (answered, withdrawn or
                past its deadline) or any error of ``relocate``.
        """
        async with self._uow.locked() as tx:
            booking = await self._booking(tx, management_token)
            group = await self._group_by_id(tx, booking.group_id)
            return await self.confirm_proposal_in(tx, booking, group, ActorClass.PARTICIPANT)

    async def confirm_proposal_in(
        self, tx: Transaction, booking: Booking, group: Group, actor: ActorClass
    ) -> BookingReceipt:
        """Move ``booking`` into its open proposal inside the caller's locked transaction.

        Shared by the participant's link and the planner confirming on their behalf after a
        phone call (ADR 0057 point 10); ``actor`` says which, for the usage facts.

        Raises:
            DomainError: ``proposal_not_open`` or any error of ``relocate``.
        """
        proposal = await tx.get_open_proposal(_id(booking))
        if proposal is None or proposal.is_due(self._clock.now()):
            raise DomainError(ErrorCode.PROPOSAL_NOT_OPEN)
        return await self.relocate(tx, booking, group, proposal.start, actor=actor)

    async def _booked_jobs(
        self, tx: Transaction, group: Group, booking: Booking, *, sms: bool = False
    ) -> list[PlannedJob]:
        """Return the jobs of a booking that goes ahead: meeting, mails, reminders, task, purge.

        The first mail is the change mail for a booking that replaces another, else the
        confirmation.
        """
        if booking.contact is None:
            raise ValueError("booking has no contact details")
        return plan_for_booking(
            start=booking.start,
            end=booking.end,
            contact=booking.contact,
            consents=booking.consents,
            rules=await tx.get_reminder_rules(group.id),
            now=self._clock.now(),
            dispatch_lead=group.dispatch_lead,
            message=JobType.SEND_CHANGE
            if booking.rescheduled_from_id
            else JobType.SEND_CONFIRMATION,
            sms=sms,
            team_invite=group.sends_team_invite,
        )


async def _address_allows(
    tx: Transaction, group: Group, contact: Contact, start: datetime, now: datetime
) -> bool:
    """Return whether the address may take this place: not twice in a slot, not over the limit.

    Runs after the capacity check, so a full slot is reported as full to everyone. The caller
    does not say which rule applied; nothing may reveal that an address already has a booking
    (ADR 0066).
    """
    starts = await tx.upcoming_starts_for_email(group.id, contact.email, now)
    return start not in starts and len(starts) < group.max_bookings_per_email


def _changed_fields(before: Contact, after: Contact) -> list[str]:
    """Return the names of the contact fields that differ (for the event; never values)."""
    pairs = (
        ("first_name", before.first_name != after.first_name),
        ("last_name", before.last_name != after.last_name),
        ("phone", before.phone != after.phone),
        ("answers", before.answers != after.answers),
    )
    return [name for name, changed in pairs if changed]


def _correctable(booking: Booking, group: Group, now: datetime) -> bool:
    """Return whether the participant may still correct their details (ADR 0056 point 10).

    While the booking holds its place (confirmed or awaiting confirmation), still has the
    participant's details, and until the change deadline, like moving (ADR 0069).
    """
    return (
        booking.contact is not None
        and (booking.is_active or booking.awaits_confirmation)
        and now < group.change_deadline(booking.start)
    )


def _id(entity: Booking | Slot | Closure) -> int:
    """Return the ID of a stored entity; a missing ID is a programming error."""
    if entity.id is None:
        raise ValueError("entity has not been stored")
    return entity.id


def _routing(group: Group, contact: ContactInput) -> RoutingChoice | None:
    """Return the participant's subject and attribute codes, or ``None`` when none are asked.

    Raises:
        DomainError: ``invalid_answer`` naming the routing question (ADR 0081).
    """
    choice = group.routing.choose(contact.answers)
    return None if choice.empty else choice
