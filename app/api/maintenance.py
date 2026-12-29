"""Participant pages and machine-API writes during maintenance (ADR 0038 §2, MM-3).

A fixed list of rules, keyed by route template, decides what closes while maintenance is on.
``app.main`` installs ``participant_gate`` on every participant router and ``machine_gate`` on the
machine API, and a test checks that every public route is either closed or explicitly open, so
no route can forget it.

    closed    /g/{slug} (and /book, /direct), /b/{token}/cancel, /b/{token}/details,
              /b/{token}/proposal, /b/{token}/change, /b/{token}/reschedule,
              /b/{token}/test, /b/{token}/wait/leave, and under the reference of ADR 0093
              /b/m/{ref}/cancel, /b/m/{ref}/details, /b/m/{ref}/proposal, /b/m/{ref}/change,
              /b/m/{ref}/reschedule,
              /b/m/{ref}/test (and /test/go), /b/m/{ref}/wait/leave
              ─► 503 + Retry-After: the maintenance page instead of the form or the write
    open      the booking page /b/{token} and /b/m/{ref}, the closure page /g/{slug}/closure
              (ADR 0037), waiting, join and call pages (with the call's guest token, ADR 0123),
              health, brand assets, webhooks (they record what
              happens in running calls); confirming by email link and the "check your
              email" page (ADR 0056): the worker lets unconfirmed bookings lapse during
              maintenance too, so the participant must be able to confirm
    widget    the group, availability and booking routes of the embedded widget (ADR 0035)
              ─► 503 ``{"error": "maintenance"}`` + Retry-After, readable by the host page;
              its texts, its script and the CORS preflight stay open
    machine   every request that is not a read, except the token endpoint ─► 503
              ``{"error": "maintenance"}`` + Retry-After

The page of a group shows its organisation's branding, the expected end and the contact block
(the group's own, else the organisation's). A page under a management link does not look the
token up: it shows the installation's page, so maintenance never answers whether a token is
valid.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from app.api.participant import participant_page, templates
from app.domain.errors import DomainError
from app.domain.maintenance_service import MaintenanceService
from app.domain.scheduling import Group
from app.domain.services import BookingService
from app.i18n.dates import format_clock, format_day, local_day
from app.web.contact_labels import contact_service, contact_view
from app.web.locale import RequestLocale, resolve_locale
from app.web.organisation_settings import settings_for
from app.web.templates import render

GROUP_ROUTES = frozenset({"/g/{slug}", "/g/{slug}/book", "/g/{slug}/direct"})
"""Participant routes of a group that show the maintenance page instead of a form or a write."""

BOOKING_ROUTES = frozenset(
    {
        # A screen with a display link (ADR 0117 point 20): the first use writes, so while the
        # installation is in maintenance the screen is told so and its board says the data is old.
        "/display",
        "/display/live",
        "/display/start/{token}",
        "/b/{token}/cancel",
        "/b/{token}/details",
        "/b/{token}/proposal",
        "/b/{token}/change",
        "/b/{token}/reschedule",
        "/b/{token}/test",
        "/b/{token}/test/go",
        "/b/{token}/wait/leave",
        "/b/m/{public_ref}/cancel",
        "/b/m/{public_ref}/details",
        "/b/m/{public_ref}/proposal",
        "/b/m/{public_ref}/change",
        "/b/m/{public_ref}/reschedule",
        "/b/m/{public_ref}/test",
        "/b/m/{public_ref}/test/go",
        # ADR 0136: the test call on the call page closes with the rest of the trial call (ADR
        # 0071 closes it because it schedules a meeting). Unlike the appointment's own call routes
        # below, which stay open, the test call is no confirmed appointment taking place: opening
        # it records an event on the booking.
        "/b/m/{public_ref}/test/call",
        "/b/m/{public_ref}/wait/leave",
        # ADR 0121 step 7: withdrawing an immediate request changes it, like stopping a
        # direct call.
        "/r/{ref}/leave",
    }
)
"""Participant routes under a management link that close (both the form and the write). The trial
call (ADR 0071) schedules a meeting at Webex, which is a write, so its page closes too, and
stopping a direct call (ADR 0019 point 4) cancels a booking like ``/cancel`` does; correcting the
details (ADR 0056 point 10) changes the booking too."""

WIDGET_ROUTES = frozenset(
    {
        "/api/v1/widget/{org}/{group}/",
        "/api/v1/widget/{org}/{group}/availability",
        "/api/v1/widget/{org}/{group}/bookings",
    }
)
"""Routes of the embedded widget that close, as ``/g/{slug}`` does (ADR 0035)."""

OPEN_ROUTES = frozenset(
    {
        "/",
        "/api/v1/instance",
        "/api/v1/widget/texts",
        "/widget/v1/openplanner-booking.js",
        # ADR 0162: a recipient of the alerts confirms, or stops a heavy change.
        # Maintenance is when the alerts matter most, and the write changes no appointment.
        "/alerts/confirm/{token}",
        "/alerts/confirmed",
        "/alerts/stop/{token}",
        "/alerts/stopped",
        "/b/{token}",
        "/b/{token}/confirm",
        "/g/{slug}/booked",
        "/g/{slug}/closure",
        "/g/{slug}/closure/image",
        "/b/{token}/wait",
        "/b/{token}/wait/status",
        "/b/{token}/join",
        "/b/{token}/join/go",
        "/b/{token}/call",
        "/b/m/{public_ref}",
        "/b/m/{public_ref}/confirm",
        "/b/m/{public_ref}/join",
        "/b/m/{public_ref}/join/status",
        "/b/m/{public_ref}/join/go",
        "/b/m/{public_ref}/call",
        # ADR 0123 step 4a: the guest token of a participant's call. A confirmed appointment
        # takes place during maintenance (ADR 0038), so the way into it stays open. It mints at
        # the video platform and marks the booking, as ``/join/go`` records the click; neither
        # changes what the installation holds about the appointment.
        "/b/m/{public_ref}/call/token",
        # ADR 0123 step 5c: who the participant talks to. The call runs during maintenance, so the
        # page's poll stays open like the token: a read of our own record that changes nothing.
        "/b/m/{public_ref}/call/staff",
        # ADR 0123 step 7c: the chat beside the call. It goes on during maintenance as the call
        # does: the read is of our own record and the send appends to the contact center's task,
        # stored beside the booking like the messages that come in (step 7b).
        "/b/m/{public_ref}/call/chat",
        "/b/m/{public_ref}/wait",
        "/b/m/{public_ref}/wait/status",
        "/r/{ref}",
        "/r/{ref}/status",
        "/healthz",
        "/readyz",
        "/o/{slug}/theme.css",
        "/o/{slug}/logo",
        "/o/{slug}/font/{role}",
        "/o/{slug}/instruction/{locale}/{kind}",
        "/webhooks/contact-center/{kind}",
        "/webhooks/contact-center/{kind}/{org}",
        # ADR 0123 step 7b: the messages of a conversation; platform input like the events.
        "/webhooks/contact-center/{kind}/{org}/messages",
        "/webhooks/webex",
        # ADR 0131 point 7: an organisation's own address for its meetings.
        "/webhooks/webex/{org}",
        "/webhooks/wxcc",
    }
)
"""Public routes that stay open during maintenance (ADR 0038 §2, read-only or platform input)."""

MACHINE_OPEN = frozenset({"/oauth/token"})
"""Machine-API writes that stay open: a token is needed for the reads, which stay open."""

READS = frozenset({"GET", "HEAD", "OPTIONS"})


class MaintenanceClosed(Exception):  # noqa: N818 - control flow, rendered as the 503 page
    """A participant route is closed for maintenance.

    Args:
        slug: The group of the page, when the route names one.
    """

    def __init__(self, slug: str | None) -> None:
        """Store the group slug (not personal data)."""
        super().__init__(slug or "")
        self.slug = slug


class WidgetMaintenance(Exception):  # noqa: N818 - control flow, rendered as JSON 503
    """A widget route is closed for maintenance; the widget API answers it (ADR 0035)."""


class MachineMaintenance(Exception):  # noqa: N818 - control flow, rendered as JSON 503
    """A machine-API write is refused for maintenance."""


def _maintenance(request: Request) -> MaintenanceService:
    """Return the application's maintenance service."""
    service: MaintenanceService = request.app.state.maintenance_service
    return service


def _route_path(request: Request) -> str:
    """Return the template of the matched route (``/g/{slug}/book``)."""
    return str(getattr(request.scope.get("route"), "path", ""))


async def participant_gate(request: Request) -> None:
    """Router dependency: close the participant routes of the rules while maintenance is on.

    Raises:
        MaintenanceClosed: For a route in ``GROUP_ROUTES`` or ``BOOKING_ROUTES``.
        WidgetMaintenance: For a route in ``WIDGET_ROUTES``, except the CORS preflight.
    """
    route = _route_path(request)
    widget = route in WIDGET_ROUTES and request.method != "OPTIONS"
    if route not in GROUP_ROUTES and route not in BOOKING_ROUTES and not widget:
        return
    if not (await _maintenance(request).status()).active:
        return
    if widget:
        raise WidgetMaintenance
    raise MaintenanceClosed(request.path_params.get("slug") if route in GROUP_ROUTES else None)


async def machine_gate(request: Request) -> None:
    """Dependency of the machine API: refuse writes while maintenance is on.

    Raises:
        MachineMaintenance: For any request that is not a read, except ``MACHINE_OPEN``.
    """
    if request.method in READS or _route_path(request) in MACHINE_OPEN:
        return
    if (await _maintenance(request).status()).active:
        raise MachineMaintenance


def retry_after(request: Request) -> dict[str, str]:
    """Return the ``Retry-After`` header of a refusal."""
    return {"retry-after": str(request.app.state.settings.maintenance_retry_after_seconds)}


def _moment(moment: datetime, tz: ZoneInfo, locale: str) -> str:
    """Return e.g. ``maandag 5 januari 2026, 09:00`` in ``tz``."""
    return f"{format_day(local_day(moment, tz), locale)}, {format_clock(moment, tz, locale)}"


async def _group(request: Request, slug: str | None) -> Group | None:
    """Return the group of the page, or ``None`` for an unknown slug or a management link."""
    if slug is None:
        return None
    service: BookingService = request.app.state.booking_service
    try:
        return await service.get_group(slug)
    except DomainError:
        return None


async def maintenance_page(request: Request, slug: str | None) -> HTMLResponse:
    """Render the maintenance page: branding, expected end and contact block of the group."""
    locale: RequestLocale = resolve_locale(request)
    status = await _maintenance(request).status()
    group = await _group(request, slug)
    end = status.state.expected_end
    tz = group.tz if group else ZoneInfo(settings_for(request).admin_timezone)
    context: dict[str, object] = {
        "expected_end": _moment(end, tz, locale.code) if end else "",
        "contacts": None,
    }
    if group is None:
        response = render(templates, request, "maintenance.html", locale, context)
        response.status_code = 503
    else:
        block = await contact_service(request).public_for_group(group)
        context["contacts"] = contact_view(block, locale)
        response = await participant_page(request, locale, "maintenance.html", group, context, 503)
    response.headers.update(retry_after(request))
    return response


def register_maintenance(app: FastAPI) -> None:
    """Install the handler that turns ``MaintenanceClosed`` into the maintenance page."""

    async def closed(request: Request, exc: Exception) -> Response:
        slug = exc.slug if isinstance(exc, MaintenanceClosed) else None
        return await maintenance_page(request, slug)

    app.add_exception_handler(MaintenanceClosed, closed)


def register_machine_maintenance(app: FastAPI) -> None:
    """Install the machine API's JSON answer to ``MachineMaintenance``."""

    async def refused(request: Request, exc: Exception) -> Response:
        return JSONResponse(
            {"error": "maintenance"},
            status_code=503,
            headers={**retry_after(request), "cache-control": "no-store"},
        )

    app.add_exception_handler(MachineMaintenance, refused)
