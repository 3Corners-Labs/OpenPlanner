"""Direct video calls for participants (ADR 0019): ``/g/{slug}/direct`` and the waiting page.

Starting a call creates a booking of kind direct, then the meeting and the work item right
away so the participant does not wait for the worker; if Webex or WxCC is slow or down, the
worker's jobs take over (they are idempotent). The waiting page says honestly when no agent
is available and when the meeting could not be set up (``direct_queue.wait_state``, ADR
0072). It never reloads by itself (no time limits, WCAG 2.2.1): ``static/live-region.js``
polls a status fragment and swaps it in, and without the script a button refreshes the page;
the participant can wait in the Webex lobby meanwhile. When the group's cap of open direct calls
is reached the form says all agents are busy; the form and the waiting page show the place
in line and the usual wait from OpenPlanner's own data (ADR 0026).

    GET  /g/{slug}/direct          form (or "not possible now")
    POST /g/{slug}/direct          start, set the participant cookie, 303 to the waiting page
    GET  /b/m/{ref}/wait           status: searching / accepted / in the call / no agent / failed
    GET  /b/m/{ref}/wait/status    the same as a fragment; 204 while ``seen`` is current
    GET  /b/m/{ref}/wait/leave     "stop waiting?": says what happens, with one form
    POST /b/m/{ref}/wait/leave     cancel the call, end the work item, 303 to the waiting page

Stopping (ADR 0019 point 4) works without a script: the waiting page links to the question and
the answer is a plain POST, same-origin and rate limited like a booking. The pages sit under the
booking's public reference and are opened with the participant cookie (ADR 0093); a call started
here sets that cookie in its own response, so no token is ever in a URL. The outcome of stopping
is a fixed word in the query (``status=left`` or ``left_agent``), no personal data.

When the service's on-demand flow draws on a counted pool (ADR 0121 step 7), the same address
takes immediate work instead of a direct call: ``immediate_pages`` renders and handles it.
"""

import hashlib
from dataclasses import dataclass
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, Query, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.api import immediate_pages as immediate
from app.api.call_guards import gets_call_page
from app.api.contact_form import (
    HONEYPOT_FIELD,
    contact_input,
    load_contact_form,
    read_contact,
)
from app.api.flow_choice import checked_flow
from app.api.link_session import authorise, start
from app.api.participant import participant_page, templates
from app.api.trace import bind_group_from_path
from app.domain.booking import BookingKind
from app.domain.call_service import CallService
from app.domain.calls import JOIN_CLOSES_AFTER, JoinState, join_state
from app.domain.direct_queue import DirectAvailability, QueueInfo, WaitState, wait_state
from app.domain.errors import DomainError
from app.domain.event_context import bind_booking
from app.domain.integration import IntegrationService
from app.domain.ports import Clock, IntegrationError
from app.domain.scheduling import Group
from app.domain.service_flows import IntakeMode
from app.domain.services import BookingService
from app.web.errors import status_for
from app.web.locale import RequestLocale, request_locale
from app.web.organisation_settings import follow, follow_group_from_path
from app.web.protection import booking_limit, limiter, read_limit, require_same_origin
from app.web.templates import render

router = APIRouter(
    include_in_schema=False,
    dependencies=[Depends(bind_group_from_path), Depends(follow_group_from_path)],
)
log = structlog.get_logger()

Locale = Annotated[RequestLocale, Depends(request_locale)]
SameOrigin = Annotated[None, Depends(require_same_origin)]
Seen = Annotated[str, Query(max_length=64)]
"""The key of the status the page shows; the fragment answers 204 while it is current."""

POLLING = frozenset({WaitState.SEARCHING, WaitState.ACCEPTED})
"""States that can still change into something the participant must see at once."""
OVER = frozenset({WaitState.UNAVAILABLE, WaitState.FAILED})
"""States in which the page offers to schedule an appointment instead."""
WAIT_TEXT: dict[WaitState, str] = {
    WaitState.SEARCHING: "wait.searching",
    WaitState.ACCEPTED: "wait.accepted",
    WaitState.IN_CALL: "wait.in_call",
    WaitState.UNAVAILABLE: "wait.unavailable",
    WaitState.FAILED: "wait.failed",
    WaitState.INACTIVE: "wait.inactive",
}
"""The one sentence per state: shown in the notice and announced in the page's status region."""
LEFT_TEXT = {"left": "wait.left.waiting", "left_agent": "wait.left.agent"}
"""What the page says right after the participant stopped waiting; the query word picks it."""
LEAVABLE = frozenset({WaitState.SEARCHING, WaitState.ACCEPTED, WaitState.IN_CALL})
"""States in which the page offers to stop waiting; the others are over or already ended."""
LeftStatus = Annotated[Literal["left", "left_agent"] | None, Query()]


@dataclass(frozen=True)
class WaitView:
    """The waiting page's status: what the page and its fragment render."""

    group: Group
    ref: str
    state: WaitState
    queue: QueueInfo | None
    joinable: bool
    call_page: bool
    left: Literal["left", "left_agent"] | None = None

    @property
    def key(self) -> str:
        """A short digest of what is shown, so the poller can ask "still this?"."""
        shown = (self.state, self.joinable, self.call_page, self.queue)
        return hashlib.sha256(repr(shown).encode()).hexdigest()[:16]

    def context(self, request: Request, locale: RequestLocale) -> dict[str, object]:
        """Return the template context, with the poll URL while the state can still change."""
        polling = self.state in POLLING
        text = LEFT_TEXT[self.left] if self.left and self.state is WaitState.INACTIVE else None
        return {
            "group": self.group,
            "ref": self.ref,
            "state": self.state.value,
            "status_text": locale.gettext(text or WAIT_TEXT[self.state]),
            "queue": self.queue,
            "joinable": self.joinable,
            "call_page": self.call_page,
            "refresh": polling,
            "over": self.state in OVER,
            "schedule": self.state in OVER or self.state is WaitState.INACTIVE,
            "leavable": self.state in LEAVABLE,
            "poll": f"/b/m/{self.ref}/wait/status?seen={self.key}" if polling else None,
            "poll_seconds": follow(request, self.group.organisation_id).queue_refresh_seconds,
        }


def _bookings(request: Request) -> BookingService:
    """Return the booking service."""
    service: BookingService = request.app.state.booking_service
    return service


async def _form_page(
    request: Request,
    locale: RequestLocale,
    group: Group,
    *,
    availability: DirectAvailability,
    error: DomainError | None = None,
    values: dict[str, str] | None = None,
    flow: str | None = None,
) -> HTMLResponse:
    """Render the direct-call form with the queue, or the page saying it is not possible now."""
    service = _bookings(request)
    clock: Clock = request.app.state.clock
    contact = await load_contact_form(service, group, clock.now())
    errors = contact.errors(error, locale) if error else []
    available = availability is DirectAvailability.AVAILABLE
    context: dict[str, object] = {
        "group": group,
        "availability": availability.value,
        "queue": await service.direct_queue(group) if available else None,
        "fields": contact.fields(locale, errors, values or {}),
        "errors": errors,
        "honeypot": HONEYPOT_FIELD,
        "flow": flow,
    }
    status = status_for(error) if error else 200
    return await participant_page(request, locale, "direct.html", group, context, status)


@router.get("/g/{slug}/direct", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def direct_form(
    request: Request, slug: str, locale: Locale, flow: str | None = None
) -> Response:
    """Show the form to start a call now.

    An optional ``flow`` (ADR 0121 step 3a) must resolve for the on-demand path, else the page
    is refused; the form posts it back.
    """
    service = _bookings(request)
    group = await service.get_group(slug)
    chosen = await checked_flow(service, slug, IntakeMode.ON_DEMAND, flow)
    offer = await immediate.service(request).offer(slug, chosen)
    if offer is not None:  # ADR 0121 step 7: the flow takes immediate work on a pool
        held = await immediate.open_request_of(request, slug)
        if held is not None:  # choice I12: one open request per browser and service
            return RedirectResponse(f"/r/{held}", status_code=303)
        return await immediate.form_page(request, locale, offer, flow=chosen)
    return await _form_page(
        request,
        locale,
        group,
        availability=await service.direct_call_availability(slug),
        flow=chosen,
    )


@router.post("/g/{slug}/direct", response_class=HTMLResponse)
@limiter.limit(booking_limit)
async def start_direct(request: Request, slug: str, locale: Locale, _: SameOrigin) -> Response:
    """Start the call: booking, meeting and work item; then the waiting page."""
    service = _bookings(request)
    group = await service.get_group(slug)
    form = await request.form()
    chosen = await checked_flow(service, slug, IntakeMode.ON_DEMAND, form.get("flow"))
    offer = await immediate.service(request).offer(slug, chosen)
    if offer is not None:  # ADR 0121 step 7: the flow takes immediate work on a pool
        values = read_contact(form)  # the honeypot first, before anything is stored
        held = await immediate.open_request_of(request, slug)
        if held is not None:  # choice I12
            return RedirectResponse(f"/r/{held}", status_code=303)
        return await immediate.accept(request, locale, slug, form, values, offer, chosen)
    values = read_contact(form)
    try:
        receipt = await service.start_direct(
            group_slug=slug,
            contact=contact_input(values),
            locale=locale.code,
            flow=chosen,
        )
    except DomainError as error:
        return await _form_page(
            request,
            locale,
            group,
            availability=await service.direct_call_availability(slug),
            error=error,
            values=values,
            flow=chosen,
        )
    calls: CallService = request.app.state.call_service
    bind_booking(receipt.booking.id)  # ADR 0068: the request events belong to this booking
    try:
        await calls.create_now(receipt.booking, group, request.app.state.clock.now())
    except (IntegrationError, DomainError) as exc:  # the worker's jobs will retry
        log.warning("direct.deferred", booking_id=receipt.booking.id, error=type(exc).__name__)
    return await start(request, receipt.booking.id or 0, f"/b/m/{receipt.booking.public_ref}/wait")


async def _wait_view(
    request: Request, public_ref: str, left: Literal["left", "left_agent"] | None = None
) -> WaitView | None:
    """Load the direct call behind ``public_ref`` and decide what its page says.

    Returns ``None`` for a scheduled booking, whose management page is the place to be.
    """
    details = await _bookings(request).find(await authorise(request, public_ref))
    follow(request, details.group.organisation_id)
    booking, group = details.booking, details.group
    if booking.kind is not BookingKind.DIRECT or booking.id is None:
        return None
    clock: Clock = request.app.state.clock
    now = clock.now()
    integration: IntegrationService = request.app.state.integration_service
    state = wait_state(booking, await integration.status(booking.id), group, now)
    queue = (
        await _bookings(request).direct_queue(group, booking.id)
        if state is WaitState.SEARCHING
        else None
    )
    # A direct call keeps its own window whatever the organisation's setting (``join_state``).
    open_now = join_state(booking, now, closes_after=JOIN_CLOSES_AFTER) is JoinState.OPEN
    joinable = state not in OVER and open_now
    call_page = gets_call_page(request, details)
    return WaitView(group, public_ref, state, queue, joinable, call_page, left)


@router.get("/b/m/{public_ref}/wait", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def wait_page(
    request: Request, public_ref: str, locale: Locale, status: LeftStatus = None
) -> Response:
    """Show the status of a direct call, with the join button while it is open.

    ``status`` is set by the redirect after stopping, so the page says what happened.
    """
    view = await _wait_view(request, public_ref, status)
    if view is None:
        return RedirectResponse(f"/b/m/{public_ref}", status_code=303)
    context = view.context(request, locale)
    return await participant_page(request, locale, "wait.html", view.group, context)


@router.get("/b/m/{public_ref}/wait/status", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def wait_status(
    request: Request, public_ref: str, locale: Locale, seen: Seen = ""
) -> Response:
    """Return the status fragment for the page's poller; 204 while ``seen`` is current."""
    view = await _wait_view(request, public_ref)
    if view is None:
        return RedirectResponse(f"/b/m/{public_ref}", status_code=303)
    if view.key == seen:
        return Response(status_code=204, headers={"cache-control": "no-store"})
    return render(templates, request, "_wait_status.html", locale, view.context(request, locale))


@router.get("/b/m/{public_ref}/wait/leave", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def leave_page(request: Request, public_ref: str, locale: Locale) -> Response:
    """Ask whether the participant wants to stop waiting, and say what that does."""
    view = await _wait_view(request, public_ref)
    if view is None:
        return RedirectResponse(f"/b/m/{public_ref}", status_code=303)
    if view.state is WaitState.INACTIVE:
        return RedirectResponse(f"/b/m/{public_ref}/wait", status_code=303)
    context = {
        "group": view.group,
        "ref": public_ref,
        "agent": view.state in (WaitState.ACCEPTED, WaitState.IN_CALL),
    }
    return await participant_page(request, locale, "wait_leave.html", view.group, context)


@router.post("/b/m/{public_ref}/wait/leave", response_class=HTMLResponse)
@limiter.limit(booking_limit)
async def leave(request: Request, public_ref: str, locale: Locale, _: SameOrigin) -> Response:
    """Stop waiting: cancel the call and end its work item (ADR 0019 point 4).

    Repeating it, or leaving a call that already ended, only shows the waiting page again.
    """
    ref = await authorise(request, public_ref)
    details = await _bookings(request).find(ref)
    follow(request, details.group.organisation_id)
    if details.booking.kind is not BookingKind.DIRECT:
        return RedirectResponse(f"/b/m/{public_ref}", status_code=303)
    bind_booking(details.booking.id or 0)
    left = await _bookings(request).leave_direct(ref)
    if left.changed:
        meeting = left.booking.meeting
        log.info(
            "direct.left",
            booking_id=left.booking.id,
            meeting_id=meeting.id if meeting else None,
            agent_present=left.agent_present,
        )
    outcome = "left_agent" if left.agent_present else "left"
    target = (
        f"/b/m/{public_ref}/wait?status={outcome}" if left.changed else f"/b/m/{public_ref}/wait"
    )
    return RedirectResponse(target, status_code=303)
