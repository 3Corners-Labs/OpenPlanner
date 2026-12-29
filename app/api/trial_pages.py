"""The participant's trial call (ADR 0071) and test call (ADR 0136): ``/b/m/{ref}/test``.

Participants, often first-timers, can try camera, microphone, speakers and browser well before the
appointment. For a service whose participants join through the platform's own page this is a real
meeting on the group's site: the page offers a button that opens it, it stays open for a few
minutes and nobody from the team is waiting in it. For a service that uses the call page of our
own the test call runs in that page, in the participant's browser, with no meeting: the page
offers a link to it (``/b/m/{ref}/test/call``, ``app.api.call_pages``). Like the join page it
never reloads by itself (WCAG 2.2.1).

    GET  /b/m/{ref}/test       status page: what the call is, the button or link, or why not
    POST /b/m/{ref}/test       open a trial call ─► 303 back to the status page (a service that
                               uses the call page has no meeting: there is nothing to open);
                               ``again`` replaces an open one on the trial account (ADR 0164)
    GET  /b/m/{ref}/test/go    record the click, 303 to the trial meeting (else back); for a
                               service that uses the call page, 303 to its test call
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.api.labels import slot_label
from app.api.link_session import authorise, lang_query
from app.api.participant import participant_page
from app.domain.call_client import redirect_client
from app.domain.trial_call import TrialState
from app.domain.trial_call_service import TrialCallService, TrialView
from app.i18n.dates import format_clock
from app.web.branding import branding_service
from app.web.instruction_view import instruction_view
from app.web.locale import RequestLocale, request_locale
from app.web.organisation_settings import follow
from app.web.protection import limiter, read_limit, require_same_origin
from app.web.security_policy import PageKind

router = APIRouter(include_in_schema=False)

Locale = Annotated[RequestLocale, Depends(request_locale)]
SameOrigin = Annotated[None, Depends(require_same_origin)]


def _service(request: Request) -> TrialCallService:
    """Return the trial call service."""
    service: TrialCallService = request.app.state.trial_call_service
    return service


def _context(view: TrialView, public_ref: str, locale: RequestLocale) -> dict[str, object]:
    """Context of the trial call page: names, times and the state, never contact details."""
    group, booking = view.group, view.booking
    return {
        "ref": public_ref,
        "redirect": redirect_client(group, view.flow).value,
        "call_page": view.call_page,
        "state": view.state.value,
        "failed": view.failed,
        "calls_left": view.calls_left,
        "separate": view.separate,
        "can_start_again": view.can_start_again,
        "minutes": group.trial_call_minutes,
        "closes_at": (
            format_clock(view.expires_at, group.tz, locale.code) if view.expires_at else None
        ),
        "slot_label": slot_label(booking.start, booking.end, group, locale),
    }


async def _page(
    request: Request, view: TrialView, public_ref: str, locale: RequestLocale, status: int = 200
) -> HTMLResponse:
    """Render the page; with the organisation's instruction video for a meeting that is on offer.

    The test call in our own page shows that video itself (ADR 0136), so its way in does not.
    """
    offered = view.state in (TrialState.AVAILABLE, TrialState.ACTIVE) and not view.call_page
    instruction = (
        await instruction_view(
            request, await branding_service(request).for_group(view.group), locale.code
        )
        if offered
        else None
    )
    context = {**_context(view, public_ref, locale), "instruction": instruction}
    kind = PageKind.VIDEO if instruction else PageKind.SCRIPTED
    return await participant_page(
        request, locale, "trial.html", view.group, context, status, kind=kind
    )


@router.get("/b/m/{public_ref}/test", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def trial_page(request: Request, public_ref: str, locale: Locale) -> HTMLResponse:
    """Show what the trial call is and the button that opens it."""
    view = await _service(request).view(await authorise(request, public_ref))
    follow(request, view.group.organisation_id)
    return await _page(request, view, public_ref, locale)


@router.post("/b/m/{public_ref}/test", response_class=HTMLResponse)
@limiter.limit(read_limit)
async def open_trial(
    request: Request,
    public_ref: str,
    locale: Locale,
    _: SameOrigin,
    again: Annotated[bool, Form()] = False,
) -> Response:
    """Open a trial call. A refusal by Webex is shown on the page; it does not count.

    ``again`` asks for a new one in the place of the open one, which on the organisation's trial
    account cannot be entered twice (ADR 0164); the service decides whether that is allowed.
    """
    view = await _service(request).open(await authorise(request, public_ref), again=again)
    follow(request, view.group.organisation_id)
    if view.failed:
        return await _page(request, view, public_ref, locale, 503)
    return RedirectResponse(f"/b/m/{public_ref}/test", status_code=303)


@router.get("/b/m/{public_ref}/test/go")
@limiter.limit(read_limit)
async def trial_go(request: Request, public_ref: str) -> Response:
    """Send the participant into the open trial meeting, or back to the page when there is none."""
    ref = await authorise(request, public_ref)
    service = _service(request)
    if (await service.view(ref)).call_page:
        # The test call is in our page and has no meeting to go around it to (ADR 0136).
        # The language of the link goes along, as it does through the emailed link's own redirect.
        return RedirectResponse(
            f"/b/m/{public_ref}/test/call{lang_query(request)}", status_code=303
        )
    link = await service.join_link(ref)
    return RedirectResponse(link or f"/b/m/{public_ref}/test", status_code=303)
