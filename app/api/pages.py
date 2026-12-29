"""Public server-rendered pages that belong to no group.

    GET  /                          what the service is
    GET  /alerts/confirm/{token}    a recipient of the alerts: one button (ADR 0162); a GET never
                                    confirms, mail scanners open links in advance
    POST /alerts/confirm/{token}    confirm ─► 303 /alerts/confirmed
    GET  /alerts/confirmed          thanks; no token in its address

A link that is used, replaced, over time or made up gets one answer, and it counts against the
caller's budget for links that match nothing (ADR 0011).
"""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.domain.alert_recipients import RecipientCheck
from app.web.alert_text import CONFIRM_PATH
from app.web.error_pages import refuse_rate_limited
from app.web.locale import RequestLocale, request_locale
from app.web.protection import (
    booking_limit,
    count_unknown_link,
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


async def _gone(request: Request, locale: RequestLocale) -> Response:
    """Answer a link that no longer works, and count it against the caller's budget."""
    if count_unknown_link(request):
        return await refuse_rate_limited(request)
    page = render(templates, request, "alert_confirm.html", locale, {"state": "gone"})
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
