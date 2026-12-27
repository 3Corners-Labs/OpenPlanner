"""Admin views of calls (ADR 0010): the agenda rows of bookings and a booking's timeline.

Both need ``bookings.view`` on the group. An agenda row (``agenda_routes`` shows them per
slot) has the first name only (no email or phone), the meeting and work item state in words,
whether the agent joined, the number of participants and a "not picked up" flag. The timeline
lists every recorded event with its reason code; nothing about participants beyond counts.
The booking page shows the answers to the group's form, and the participant's name, email
address and phone number only on request: *Show contact details* opens the page again with
``?contact=show``, and ``ParticipantContactService`` audits each request (ADR 0044 §2, the
product owner's choice of 2026-11-08). Only the button on the page itself counts
(``from_this_page``): the same address shared in a mail or chat, bookmarked, typed, followed
from another site or from another page of the portal, or prefetched, shows the page without
them and writes nothing, so it never puts a request in someone else's name. The button needs
a recent login, as a change does (ADR 0156 step 2): an older one goes past the identity
provider and comes back to the page, where the person chooses the button again. The ``mailto:``
link percent-encodes the address (``Contact.mailto``), so what a participant may type before
the ``@`` cannot fill other fields of the draft.

    GET  /admin/groups/{slug}/bookings/{booking_id}         bookings.view
    GET  /admin/groups/{slug}/bookings/{booking_id}?contact=show   bookings.view (fresh), audited
    POST /admin/groups/{slug}/bookings/{booking_id}/retry   bookings.manage (fresh)

ADR 0068: the page also lists the booking's jobs and every request the platform made to Webex
and WxCC for it (method, path, status, tracking id, version; never a body), shows the version
that wrote each timeline event, and lets whoever holds ``bookings.manage`` plan a failed
meeting or work item job again.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from starlette.responses import HTMLResponse, Response

from app.adapters.live_settings import LiveSettings
from app.admin.authz import (
    AdminContext,
    ProofRequired,
    RequirePermission,
    can_function,
    require_recent_login,
)
from app.admin.forms import moment_label, raise_refusal, read_form, redirect_done
from app.admin.group_routes import group_page
from app.admin.pages import Locale, SameOrigin, admin_moment
from app.admin.session import current_session
from app.admin.simulator_routes import simulator_view
from app.domain.audit import AuditEvent, Outcome
from app.domain.authorization import Permission
from app.domain.booking import Booking
from app.domain.call_retry import CallRetryService
from app.domain.call_service import CallService
from app.domain.calls import (
    BookingEvent,
    BookingOverview,
    CallStatus,
    EventKind,
    not_picked_up,
    trial_unanswered_click,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.form_fields import Purpose, labelled_answers
from app.domain.integration import IntegrationService
from app.domain.job_plan import OPEN_STATUSES, RETRYABLE_JOBS, JobStatus, JobSummary, JobType
from app.domain.journey import JourneyStep, journey, problems_only
from app.domain.participant_contact import LoginProofRequired, ParticipantContactService
from app.domain.ports import Clock
from app.domain.request_log import request_fields
from app.domain.scheduling import Group
from app.domain.services import BookingService
from app.i18n import BoundGettext
from app.i18n.dates import format_clock, format_day
from app.web.call_labels import (
    CALL_STATE_LABELS,
    EVENT_LABELS,
    JOB_STATUS_LABELS,
    JOURNEY_SOURCE_LABELS,
    KIND_LABELS,
    TASK_STATE_LABELS,
    failure_hint,
)
from app.web.gap_labels import gap_view
from app.web.job_labels import JOB_TYPE_LABELS
from app.web.protection import RejectedRequest, from_this_page
from app.web.routing_labels import routing_summary

router = APIRouter(prefix="/admin", include_in_schema=False)

SHOW_CONTACT = "show"
"""The value of ``?contact=`` that asks the booking page for the participant's contact details."""

ViewBookings = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.BOOKINGS_VIEW, group_param="slug")),
]
ManageBookings = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.BOOKINGS_MANAGE, group_param="slug", fresh=True)),
]


@dataclass(frozen=True)
class Chip:
    """A status written out, with a colour tone that is never the only signal."""

    label: str
    tone: str


@dataclass(frozen=True)
class AgendaRow:
    """One booking in the agenda."""

    id: int
    time: str
    kind: str
    first_name: str
    call: Chip
    task: Chip
    host_joined: bool
    participants: int
    not_picked_up: bool
    cancelled: bool
    waiting: bool = False
    meeting_id: str = ""
    """The Webex meeting's id, for support requests; not personal data (the join link is)."""
    routing: str = ""
    """The participant's subject and attributes in words (ADR 0081); not personal data."""
    fallback: bool = False
    """The booking is in the own queue as a fallback (ADR 0082 point 11)."""
    pending_until: str = ""
    """When the booking awaits the participant's confirmation: until when (ADR 0056 point 11);
    empty otherwise."""


def pending_until(booking: Booking, tz: tzinfo, code: str) -> str:
    """Return until when a booking awaits confirmation (ADR 0056 point 11); else ``""``."""
    if not booking.awaits_confirmation or booking.confirm_by is None:
        return ""
    return moment_label(booking.confirm_by, tz, code)


def integration_service(request: Request) -> IntegrationService:
    """Return the integration service."""
    service: IntegrationService = request.app.state.integration_service
    return service


def _bookings(request: Request) -> BookingService:
    """Return the application's booking service (for the group's form definition)."""
    service: BookingService = request.app.state.booking_service
    return service


def _chips(status: CallStatus, _: BoundGettext) -> tuple[Chip, Chip]:
    """Return the meeting and task state as chips."""
    call_key, call_tone = CALL_STATE_LABELS[status.call]
    task_key, task_tone = TASK_STATE_LABELS[status.task]
    return Chip(_(call_key), call_tone), Chip(_(task_key), task_tone)


def agenda_row(
    item: BookingOverview, group: Group, now: datetime, _: BoundGettext, code: str
) -> AgendaRow:
    """Turn a booking and its status into an agenda row."""
    booking, status, tz = item.booking, item.status, group.tz
    call, task = _chips(status, _)
    limit = timedelta(minutes=group.not_picked_up_minutes)
    return AgendaRow(
        id=booking.id or 0,
        time=f"{format_clock(booking.start, tz, code)}–{format_clock(booking.end, tz, code)}",
        kind=_(KIND_LABELS[booking.kind]),
        first_name=booking.contact.first_name if booking.contact else "–",
        call=call,
        task=task,
        host_joined=status.host_joined,
        participants=status.participants,
        not_picked_up=booking.is_active and not_picked_up(status, booking.start, now, limit),
        cancelled=not booking.is_active
        and not booking.awaits_rebook
        and not booking.awaits_confirmation,
        waiting=booking.awaits_rebook,
        meeting_id=booking.meeting.id if booking.meeting else "",
        routing=routing_summary(group.routing, booking.routing, _, code),
        fallback=status.fallback,
        pending_until=pending_until(booking, tz, code),
    )


@dataclass(frozen=True)
class EventView:
    """One timeline entry; ``hint`` says what to check after a failure.

    ``message`` is the provider's own reason (ADR 0065), already translated into a sentence.
    """

    time: str
    label: str
    detail: str
    hint: str
    message: str = ""
    version: str = ""


@dataclass(frozen=True)
class JobView:
    """One of the booking's jobs (ADR 0068); ``retry`` is the job type a button plans again."""

    label: str
    when: str
    status: str
    tone: str
    attempts: int
    error: str
    retry: str = ""


@dataclass(frozen=True)
class RequestView:
    """One request to Webex or WxCC made for the booking (ADR 0068)."""

    when: str
    method: str
    path: str
    status: str
    tone: str
    error: str
    tracking: str
    ms: str
    version: str


def _job_views(
    request: Request,
    locale: Locale,
    jobs: list[JobSummary],
    can_retry: bool,
) -> list[JobView]:
    """Turn the booking's jobs into rows; a failed retryable job carries its retry button.

    Only the newest job of a type gets the button, and only while no job of that type is
    pending or running, so the page never offers to plan what is planned already.
    """
    _ = locale.gettext
    open_types = {j.type for j in jobs if j.status in OPEN_STATUSES}
    last_failed: dict[JobType, int] = {
        j.type: i for i, j in enumerate(jobs) if j.status is JobStatus.FAILED
    }
    rows = []
    for index, job in enumerate(jobs):
        key, tone = JOB_STATUS_LABELS[job.status]
        retry = (
            job.type.value
            if can_retry
            and job.type in RETRYABLE_JOBS
            and last_failed.get(job.type) == index
            and job.type not in open_types
            else ""
        )
        rows.append(
            JobView(
                _(JOB_TYPE_LABELS[job.type]),
                admin_moment(request, locale, job.run_at),
                _(key),
                tone,
                job.attempts,
                job.last_error,
                retry,
            )
        )
    return rows


def _request_status(fields: dict[str, str]) -> str:
    """Return the HTTP status of a logged request, or an empty string when it never got one."""
    status = fields.get("status", "")
    return "" if status == "0" else status


def _request_views(request: Request, locale: Locale, events: list[AuditEvent]) -> list[RequestView]:
    """Turn the booking's request events into rows, oldest first."""
    rows = []
    for event in events:
        fields = request_fields(event.detail)
        status = _request_status(fields)
        rows.append(
            RequestView(
                admin_moment(request, locale, event.at),
                fields.get("method", ""),
                fields.get("path", ""),
                status or "–",
                "success" if event.outcome is Outcome.SUCCESS else "danger",
                event.reason,
                fields.get("tracking", ""),
                fields.get("ms", ""),
                fields.get("version", "") or "–",
            )
        )
    return rows


def retry_service(request: Request) -> CallRetryService:
    """Return the application's call retry service."""
    service: CallRetryService = request.app.state.call_retry_service
    return service


def participant_contacts(request: Request) -> ParticipantContactService:
    """Return the application's service for participants' contact details (ADR 0044 §2)."""
    service: ParticipantContactService = request.app.state.participant_contact_service
    return service


def _trial_wait(request: Request, group: Group) -> timedelta:
    """Return how long the group's organisation waits for an entry into the trial call.

    The period is ``trial_entry_wait_minutes`` (class D, ADR 0076 step 2), read without changing
    the settings or the time format the request follows.
    """
    live: LiveSettings = request.app.state.live_settings
    return timedelta(minutes=live.for_organisation(group.organisation_id).trial_entry_wait_minutes)


PROBLEMS_ONLY = "problems"
"""The value of ``?journey=`` that keeps only the steps that went wrong (ADR 0076 step 3)."""


@dataclass(frozen=True)
class JourneyRow:
    """One step of the merged journey (ADR 0076 step 3), already translated.

    ``problem`` marks a step that went wrong; the page says so in words, not only in colour.
    ``hint`` and ``message`` are those of the timeline event, so a failure explains itself here.
    """

    time: str
    source: str
    text: str
    detail: str
    hint: str
    message: str
    problem: bool


def _event_view(event: BookingEvent, tz: tzinfo, code: str, _: BoundGettext) -> EventView:
    """Turn one call event into its timeline entry, in the group's time zone."""
    return EventView(
        _moment(event.at, tz, code),
        _(EVENT_LABELS[event.kind]),
        event.detail,
        _(hint)
        if (hint := failure_hint(event.kind, event.detail, explained=bool(event.message)))
        else "",
        _("admin.booking.provider_message", message=event.message) if event.message else "",
        event.version,
    )


def _moment(at: datetime, tz: tzinfo, code: str) -> str:
    """Return a day and clock time in the group's time zone."""
    return f"{format_day(at.astimezone(tz).date(), code)}, {format_clock(at, tz, code)}"


def _journey_rows(
    steps: list[JourneyStep], tz: tzinfo, code: str, _: BoundGettext
) -> list[JourneyRow]:
    """Turn the steps of the journey into rows, every time in the group's time zone."""
    rows = []
    for step in steps:
        entry, source = step.entry, _(JOURNEY_SOURCE_LABELS[step.source])
        time = _moment(step.at, tz, code)
        if isinstance(entry, BookingEvent):
            view = _event_view(entry, tz, code, _)
            row = JourneyRow(
                time, source, view.label, view.detail, view.hint, view.message, step.problem
            )
        elif isinstance(entry, JobSummary):
            status = _(JOB_STATUS_LABELS[entry.status][0])
            detail = " ".join(filter(None, [status, entry.last_error]))
            row = JourneyRow(
                time, source, _(JOB_TYPE_LABELS[entry.type]), detail, "", "", step.problem
            )
        elif isinstance(entry, AuditEvent):
            fields = request_fields(entry.detail)
            detail = " ".join(filter(None, [_request_status(fields), entry.reason]))
            text = f"{fields.get('method', '')} {fields.get('path', '')}".strip()
            row = JourneyRow(time, source, text, detail, "", "", step.problem)
        else:
            row = JourneyRow(time, source, _("admin.booking.journey.signal"), "", "", "", True)
        rows.append(row)
    return rows


@router.get("/groups/{slug}/bookings/{booking_id}", response_class=HTMLResponse)
async def booking_detail(
    request: Request,
    locale: Locale,
    slug: str,
    booking_id: int,
    context: ViewBookings,
    contact: str = "",
    journey_filter: Annotated[str, Query(alias="journey")] = "",
) -> HTMLResponse:
    """Show one booking's call status, journey and timeline, and its contact details on request."""
    _ = locale.gettext
    group = context.group.group
    try:
        timeline = await integration_service(request).timeline(context.principal, slug, booking_id)
    except DomainError as error:
        raise_refusal(error)
        raise
    booking, status = timeline.booking, timeline.status
    call, task = _chips(status, _)
    tz, code = group.tz, locale.code
    events = [_event_view(e, tz, code, _) for e in timeline.events]
    can_retry = booking.is_active and can_function(context.principal)(
        Permission.BOOKINGS_MANAGE, context.group
    )
    clock: Clock = request.app.state.clock
    wait = _trial_wait(request, group)
    unanswered = trial_unanswered_click(timeline.events, clock.now(), wait)
    steps = journey(
        timeline.events,
        timeline.jobs,
        timeline.requests,
        None if unanswered is None else unanswered + wait,
    )
    only_problems = journey_filter == PROBLEMS_ONLY
    journey_rows = _journey_rows(problems_only(steps) if only_problems else steps, tz, code, _)
    calls: CallService = request.app.state.call_service
    gap = await calls.meeting_gap(booking, group, timeline.jobs)
    shown, deleted = None, booking.contact is None
    if contact == SHOW_CONTACT and not deleted and from_this_page(request):
        require_recent_login(request)  # ADR 0156 step 2: as for a change
        session = current_session(request)
        try:
            shown = await participant_contacts(request).reveal(
                context.principal, slug, booking_id, session.proven_at if session else None
            )
        except LoginProofRequired as over:
            raise ProofRequired(f"/admin/groups/{slug}/bookings/{booking_id}") from over
        deleted = shown is None  # deleted since the timeline was read
    return group_page(
        request,
        locale,
        context,
        "admin/booking_detail.html",
        {
            "reference": booking.reference,
            "when": f"{format_day(booking.start.astimezone(tz).date(), code)}, "
            f"{format_clock(booking.start, tz, code)}–{format_clock(booking.end, tz, code)}",
            "kind": _(KIND_LABELS[booking.kind]),
            "routing": routing_summary(group.routing, booking.routing, _, code),
            "pending_until": pending_until(booking, tz, code),
            "call": call,
            "task": task,
            "status": status,
            "meeting_id": booking.meeting.id if booking.meeting else "",
            "gap": gap_view(gap, _),
            "events": events,
            "jobs": _job_views(request, locale, timeline.jobs, can_retry),
            "requests": _request_views(request, locale, timeline.requests),
            "retry_action": f"/admin/groups/{slug}/bookings/{booking_id}/retry",
            "contact": shown,
            "contact_deleted": deleted,
            "contact_ask": "?contact=show" + ("" if contact else "#contact"),
            "contact_hide": f"/admin/groups/{slug}/bookings/{booking_id}#contact",
            "answers": labelled_answers(
                booking.contact.answers if booking.contact else None,
                await _bookings(request).get_form(group),
                Purpose.PLANNER_VIEW,
                code,
            ),
            "end_not_possible": any(e.kind is EventKind.END_NOT_POSSIBLE for e in timeline.events),
            "trial_nobody_entered": unanswered is not None,
            "journey": journey_rows,
            "journey_problems_only": only_problems,
            "journey_all": f"/admin/groups/{slug}/bookings/{booking_id}#journey",
            "journey_problems": f"/admin/groups/{slug}/bookings/{booking_id}"
            f"?journey={PROBLEMS_ONLY}#journey",
            "back": f"/admin/groups/{slug}/agenda?day={booking.start.astimezone(tz).date()}",
            "simulator": simulator_view(
                request,
                slug,
                booking,
                can_function(context.principal)(Permission.GROUP_EDIT, context.group),
                _,
            ),
        },
    )


@router.post("/groups/{slug}/bookings/{booking_id}/retry")
async def retry_job(
    request: Request,
    locale: Locale,
    slug: str,
    booking_id: int,
    _: SameOrigin,
    context: ManageBookings,
) -> Response:
    """Plan a failed meeting or work item job of the booking again (ADR 0068)."""
    form = await read_form(request, locale)
    try:
        job = JobType(form.text("job"))
    except ValueError as exc:
        raise RejectedRequest(400) from exc
    back = f"/admin/groups/{slug}/bookings/{booking_id}"
    try:
        await retry_service(request).retry(context.principal, slug, booking_id, job)
    except DomainError as error:
        if error.code in (ErrorCode.NOTHING_TO_RETRY, ErrorCode.BOOKING_NOT_ACTIVE):
            return redirect_done(back, "retry_not_possible", anchor="jobs")
        raise_refusal(error)
        raise
    return redirect_done(back, "retried", anchor="jobs")
