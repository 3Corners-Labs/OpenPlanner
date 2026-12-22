"""The participant's way into the video call (ADR 0017): ``/b/m/{ref}/join``.

The email links here, not to Webex: the link never expires, nothing about the participant is sent
to Webex for it, and opening and clicking are recorded on the booking's timeline. The page
opens 15 minutes before the start and closes ``join_closes_after_minutes`` after the end (class D).
Before it opens, and while the meeting is being prepared, it shows the time and a button to check
again; ``static/live-region.js`` polls a status fragment meanwhile and swaps in the button as soon
as the call can be joined. It never reloads by itself (WCAG 2.2.1).

    GET /b/m/{ref}/join      status page (too early / open / ended / not active)
    GET /b/m/{ref}/join/status  the status as a fragment for ``live-region.js``; 204 while
                             ``seen`` is current
    GET /b/m/{ref}/join/go   record the click, 303 to the meeting's Webex link

For a booking whose service, or whose flow revision (ADR 0123 step 12), uses the call page of its
own (``call_client``) the join page's button leads to ``/b/m/{ref}/call``, and ``/join/go`` leads
the participant there too, unless the ``embedded_call_webex_option`` that holds for the booking
allows another way: only then is the address that sends the participant to the video platform
open for such a booking.
"""

import hashlib
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Query, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.api.call_guards import gets_call_page
from app.api.labels import slot_label
from app.api.link_session import authorise
from app.api.participant import participant_page, templates
from app.domain.call_client import (
    allows_other_way,
    call_client,
    other_way_offer,
    redirect_client,
)
from app.domain.calls import JOIN_OPENS_BEFORE, EventKind, JoinState, join_link, join_state
from app.domain.integration import IntegrationService
from app.domain.ports import Clock
from app.domain.scheduling import Group
from app.domain.services import BookingService
from app.i18n.dates import format_clock
from app.web.locale import RequestLocale, resolve_locale
from app.web.organisation_settings import closes_after, follow
from app.web.protection import limiter, read_limit
from app.web.templates import render

router = APIRouter(include_in_schema=False)

REFRESHING = frozenset({JoinState.TOO_EARLY, JoinState.NO_MEETING})
"""States in which the page offers a button to check again, and its fragment is polled."""
Seen = Annotated[str, Query(max_length=64)]
"""The key of the status the page shows; the fragment answers 204 while it is current."""


def _services(request: Request) -> tuple[BookingService, IntegrationService, Clock]:
    """Return the booking service, the integration service and the clock."""
    state = request.app.state
    return state.booking_service, state.integration_service, state.clock


JOIN_TEXT: dict[JoinState, str] = {
    JoinState.OPEN: "join.ready",
    JoinState.TOO_EARLY: "join.too_early",
    JoinState.NO_MEETING: "join.preparing",
    JoinState.CLOSED: "join.closed",
    JoinState.INACTIVE: "manage.inactive",
}
"""The one sentence per state: shown in the notice and announced in the page's status region."""


@dataclass(frozen=True)
class JoinView:
    """What the join page and its fragment render, with the key the poller compares."""

    group: Group
    key: str
    context: dict[str, object]


async def _join_context(request: Request, public_ref: str, locale: RequestLocale) -> JoinView:
    """Load the booking behind ``public_ref`` and decide what its join page says."""
    bookings, integration, clock = _services(request)
    details = await bookings.find(await authorise(request, public_ref))
    current = follow(request, details.group.organisation_id)
    booking, group = details.booking, details.group
    state = join_state(booking, clock.now(), closes_after=closes_after(current))
    enabled = request.app.state.settings.embedded_call_enabled
    client = call_client(group, details.flow, platform_enabled=enabled)
    opens_at = format_clock(booking.start - JOIN_OPENS_BEFORE, group.tz, locale.code)
    shown = (state, client, group.trial_call_enabled and details.video)
    key = hashlib.sha256(repr(shown).encode()).hexdigest()[:16]
    refresh = state in REFRESHING
    context = {
        "group": group,
        "ref": public_ref,
        "state": state.value,
        "client": client.value,
        "refresh": refresh,
        "status_text": locale.for_scope(group.organisation_id, group.id).gettext(
            JOIN_TEXT[state], time=opens_at
        ),
        "trial_offered": shown[2],
        "slot_label": slot_label(booking.start, booking.end, group, locale),
        "poll": f"/b/m/{public_ref}/join/status?seen={key}" if refresh else None,
        "poll_seconds": current.queue_refresh_seconds,
    }
    if state is JoinState.OPEN and booking.id is not None:
        await integration.record(booking.id, EventKind.JOIN_PAGE_OPENED)
    return JoinView(group, key, context)


@router.get("/b/m/{public_ref}/join", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def join_page(request: Request, public_ref: str) -> HTMLResponse:
    """Show whether the call can be joined now, and the button when it can."""
    locale = resolve_locale(request)
    view = await _join_context(request, public_ref, locale)
    return await participant_page(request, locale, "join.html", view.group, view.context)


@router.get("/b/m/{public_ref}/join/status", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def join_status(request: Request, public_ref: str, seen: Seen = "") -> Response:
    """Return the status fragment for the page's poller; 204 while ``seen`` is current."""
    locale = resolve_locale(request)
    view = await _join_context(request, public_ref, locale)
    if view.key == seen:
        return Response(status_code=204, headers={"cache-control": "no-store"})
    return render(templates, request, "_join_status.html", locale, view.context)


@router.get("/b/m/{public_ref}/join/go")
@limiter.limit(read_limit)
async def join_go(request: Request, public_ref: str) -> Response:
    """Send the participant to the meeting, or back to the status page when it is not open."""
    bookings, integration, clock = _services(request)
    details = await bookings.find(await authorise(request, public_ref))
    current = follow(request, details.group.organisation_id)
    booking, group = details.booking, details.group
    # The link comes from Webex: ``join_link`` refuses anything but https and sets the group's
    # client (ADR 0075), so nothing else can ever become a redirect.
    shape = redirect_client(group, details.flow)
    link = join_link(booking.meeting.link if booking.meeting else None, shape)
    state = join_state(booking, clock.now(), closes_after=closes_after(current))
    if state is not JoinState.OPEN or not link or booking.id is None:
        return RedirectResponse(f"/b/m/{public_ref}/join", status_code=303)
    offer = other_way_offer(group, current.embedded_call_webex_option, details.flow)
    if gets_call_page(request, details) and not allows_other_way(offer):
        # The call is in our page; the platform's address stays closed around it (point 11).
        return RedirectResponse(f"/b/m/{public_ref}/call", status_code=303)
    await integration.record(booking.id, EventKind.JOIN_CLICKED, detail=shape.value)
    return RedirectResponse(link, status_code=303)
