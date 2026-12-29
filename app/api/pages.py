"""Public server-rendered pages that belong to no group.

    GET  /                          what the service is
    GET  /alerts/confirm/{token}    a recipient of the alerts: one button (ADR 0162); a GET never
                                    confirms, mail scanners open links in advance
    POST /alerts/confirm/{token}    confirm ─► 303 /alerts/confirmed
    GET  /alerts/confirmed          thanks; no token in its address
    GET  /alerts/stop/{token}       a recipient stops a heavy change: one button, as above
    POST /alerts/stop/{token}       stop ─► 303 /alerts/stopped
    GET  /alerts/stopped            it is stopped

A link that is used, replaced, over time or made up gets one answer, and it counts against the
caller's budget for links that match nothing (ADR 0011).
"""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.domain.alert_recipients import RecipientCheck
from app.domain.held_change_service import HeldChangeService
from app.web.alert_text import CONFIRM_PATH, STOP_PATH
from app.web.error_pages import refuse_unknown_link
from app.web.held_change_labels import HELD_LABELS
from app.web.locale import RequestLocale, request_locale
from app.web.protection import (
    booking_limit,
    limiter,
    read_limit,
    require_same_origin,
)
from app.web.templates import create_templates, render

router = APIRouter(include_in_schema=False)
templates = create_templates([Path(__file__).parent / "templates"])

Locale = Annotated[RequestLocale, Depends(request_locale)]
SameOrigin = Annotated[None, Depends(require_same_origin)]


@router.get("/", response_class=HTMLResponse)
async def home(request: Request, locale: Locale) -> HTMLResponse:
    """Explain the service; visitors normally arrive on a group page via their organisation."""
    return render(templates, request, "home.html", locale)


def _check(request: Request) -> RecipientCheck:
    """Return the application's recipient check."""
    check: RecipientCheck = request.app.state.alert_target_service.check
    return check


def _held(request: Request) -> HeldChangeService:
    """Return the application's service of the heavy changes that wait."""
    service: HeldChangeService = request.app.state.held_change_service
    return service


async def _gone(
    request: Request, locale: RequestLocale, template: str = "alert_confirm.html"
) -> Response:
    """Answer a link that no longer works, and count it against the caller's budget."""
    limited = await refuse_unknown_link(request)
    if limited is not None:
        return limited
    page = render(templates, request, template, locale, {"state": "gone"})
    page.status_code = 404
    return page


@router.get(CONFIRM_PATH + "/{token}", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def alert_confirm_page(request: Request, token: str, locale: Locale) -> Response:
    """Ask the recipient to confirm with one button; opening the page confirms nothing."""
    if not await _check(request).is_open(token):
        return await _gone(request, locale)
    return render(templates, request, "alert_confirm.html", locale, {"state": "ask"})


@router.post(CONFIRM_PATH + "/{token}", response_class=HTMLResponse)
@limiter.limit(booking_limit)
async def alert_confirm(request: Request, token: str, locale: Locale, _: SameOrigin) -> Response:
    """Confirm the recipient that got this link."""
    if not await _check(request).confirm(token):
        return await _gone(request, locale)
    return RedirectResponse("/alerts/confirmed", status_code=303)


@router.get("/alerts/confirmed", response_class=HTMLResponse)
async def alert_confirmed(request: Request, locale: Locale) -> HTMLResponse:
    """Thank the recipient."""
    return render(templates, request, "alert_confirm.html", locale, {"state": "done"})


STOP_TEMPLATE = "alert_stop.html"


@router.get(STOP_PATH + "/{token}", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def alert_stop_page(request: Request, token: str, locale: Locale) -> Response:
    """Ask whether the heavy change must stop; opening the page stops nothing (ADR 0162)."""
    change = await _held(request).by_link(token)
    if change is None:
        return await _gone(request, locale, STOP_TEMPLATE)
    shown = {
        "state": "ask",
        "change": locale.gettext(HELD_LABELS[change.kind]),
        "organisation": change.organisation,
    }
    return render(templates, request, STOP_TEMPLATE, locale, shown)


@router.post(STOP_PATH + "/{token}", response_class=HTMLResponse)
@limiter.limit(booking_limit)
async def alert_stop(request: Request, token: str, locale: Locale, _: SameOrigin) -> Response:
    """Stop the heavy change this link is for."""
    if not await _held(request).stop_by_link(token):
        return await _gone(request, locale, STOP_TEMPLATE)
    return RedirectResponse("/alerts/stopped", status_code=303)


@router.get("/alerts/stopped", response_class=HTMLResponse)
async def alert_stopped(request: Request, locale: Locale) -> HTMLResponse:
    """Say that the change is stopped."""
    return render(templates, request, STOP_TEMPLATE, locale, {"state": "done"})
