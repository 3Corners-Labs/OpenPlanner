"""HTML error pages for domain errors, refused requests and rate limits.

Error pages never repeat submitted input or internal details; they show a translated message
and a way back. Rate-limit hits, refused attempts and unknown management links are also
security events (ADR 0053).
"""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import DBAPIError
from starlette.responses import JSONResponse, Response

from app.domain.errors import DomainError, ErrorCode
from app.domain.security_log import (
    DATABASE_ERROR,
    DATABASE_FAILED,
    LINK_REQUIRED,
    RATE_LIMITED,
    REQUEST_REJECTED,
    TOKEN_REJECTED,
    TOO_MANY_REQUESTS,
    UNKNOWN_MANAGEMENT_LINK,
)
from app.web.errors import ERROR_KEYS, status_for
from app.web.locale import resolve_locale
from app.web.protection import RejectedRequest, count_unknown_link
from app.web.security_events import report, report_failure
from app.web.templates import create_templates, render
from app.web.webhook_gate import (
    WebhookPaused,
    WebhookRefused,
    WebhookTested,
    webhook_paused_response,
    webhook_refused_response,
)

templates = create_templates([])
MANAGEMENT_LINK_PREFIX = "/b/"
MACHINE_PREFIXES = ("/api/", "/webhooks/")
"""Paths whose callers are programs: they keep FastAPI's JSON validation answer, which the
OpenAPI spec documents (``HTTPValidationError``)."""
"""Path prefix of the participant's management link; a 404 under it matches no link."""

_LINK_MISSES = {ErrorCode.BOOKING_NOT_FOUND, ErrorCode.LINK_REQUIRED}
"""Errors under a management link that count against the budget for links that match nothing."""

_NOT_FOUND = {
    ErrorCode.TENANT_BOUNDARY,  # ADR 0138 point 6: another organisation's row is not there
    ErrorCode.GROUP_NOT_FOUND,
    ErrorCode.BOOKING_NOT_FOUND,
    ErrorCode.SCHEDULE_ITEM_NOT_FOUND,
    ErrorCode.ORGANISATION_NOT_FOUND,
    ErrorCode.API_CLIENT_NOT_FOUND,
    ErrorCode.UPDATE_REQUEST_NOT_FOUND,
    ErrorCode.QUEUE_NOT_ENABLED,
    ErrorCode.STAFF_VIEW_OFF,
}


def _page(request: Request, status: int, title_key: str, message_key: str) -> Response:
    """Render the generic error page."""
    locale = resolve_locale(request)
    response = render(
        templates,
        request,
        "error.html",
        locale,
        {"title": locale.gettext(title_key), "message": locale.gettext(message_key)},
    )
    response.status_code = status
    return response


async def _too_many_unknown_links(request: Request) -> Response:
    """Answer 429 to a caller who tried too many links that match no booking (ADR 0011)."""
    await report(request, RATE_LIMITED, TOO_MANY_REQUESTS, detail="surface:links")
    return _rate_limited_response(request)


async def refuse_unknown_link(
    request: Request, reason: str = UNKNOWN_MANAGEMENT_LINK
) -> Response | None:
    """Count and report a link that matched nothing; return the 429 of a caller over the bound."""
    if count_unknown_link(request):
        return await _too_many_unknown_links(request)
    await report(request, TOKEN_REJECTED, reason)
    return None


JSON_ROUTES = frozenset(
    {
        "/b/m/{public_ref}/call/token",
        "/b/m/{public_ref}/call/staff",
        "/b/m/{public_ref}/call/chat",
    }
)
"""Routes a script calls: a limited call is answered as JSON like their other refusals, not as a
page (ADR 0123 points 6, 8 and 10). The event it leaves is the same."""

RETRY_AFTER = "60"
"""The ``Retry-After`` seconds of a rate-limit answer."""


def _rate_limited_response(request: Request) -> Response:
    """The rate-limit answer with a ``Retry-After`` hint: JSON for a script's route, else a page."""
    route = str(getattr(request.scope.get("route"), "path", ""))
    if route in JSON_ROUTES:
        return JSONResponse(
            {"error": "rate_limited"},
            status_code=429,
            headers={"retry-after": RETRY_AFTER, "cache-control": "no-store"},
        )
    response = _page(request, 429, "error.title", "error.rate_limited")
    response.headers["retry-after"] = RETRY_AFTER
    return response


async def domain_error_page(request: Request, exc: Exception) -> Response:
    """Render a domain error that a route did not handle itself."""
    if not isinstance(exc, DomainError):  # pragma: no cover - registered for DomainError only
        raise TypeError("expected a DomainError")
    if exc.code in _LINK_MISSES and request.url.path.startswith(MANAGEMENT_LINK_PREFIX):
        missed = exc.code is ErrorCode.BOOKING_NOT_FOUND
        limited = await refuse_unknown_link(
            request, UNKNOWN_MANAGEMENT_LINK if missed else LINK_REQUIRED
        )
        if limited is not None:
            return limited
    if exc.code in _NOT_FOUND:
        return _page(request, 404, "error.not_found.title", "error.not_found.text")
    return _page(request, status_for(exc), "error.title", ERROR_KEYS[exc.code])


async def rejected_request_page(request: Request, exc: Exception) -> Response:
    """Render a refused request (cross-site POST, honeypot, malformed input, an unknown object).

    A 404 is the house's not-found page, the same as a domain error for a missing object.
    """
    status = exc.status if isinstance(exc, RejectedRequest) else 400
    if isinstance(exc, RejectedRequest) and exc.reason:
        await report(request, REQUEST_REJECTED, exc.reason)
    if status == HTTPStatus.NOT_FOUND:
        return _page(request, status, "error.not_found.title", "error.not_found.text")
    return _page(request, status, "error.title", "error.invalid_request")


async def validation_error_page(request: Request, exc: Exception) -> Response:
    """Render a page's malformed query or path parameter as the generic error page.

    FastAPI's default answer repeats the submitted value in JSON; a page never echoes what
    was typed into its address (ADR 0063 §3), so admin and participant pages get the error page
    with a catalogue text only. Machine paths keep the documented JSON answer.
    """
    if not isinstance(exc, RequestValidationError):  # pragma: no cover - registered for it only
        raise TypeError("expected a RequestValidationError")
    if request.url.path.startswith(MACHINE_PREFIXES):
        return await request_validation_exception_handler(request, exc)
    return _page(request, 422, "error.title", "error.invalid_request")


async def refuse_rate_limited(request: Request) -> Response:
    """Answer 429 as every limited participant route does, after leaving the security event.

    For a route that counts a limit of its own (a bucket per booking) and so cannot let slowapi
    raise ``RateLimitExceeded``.
    """
    await report(request, RATE_LIMITED, TOO_MANY_REQUESTS, detail="surface:web")
    return _rate_limited_response(request)


async def rate_limited_page(request: Request, exc: Exception) -> Response:
    """Render the rate-limit page with a ``Retry-After`` hint."""
    return await refuse_rate_limited(request)


async def database_error_page(request: Request, exc: Exception) -> Response:
    """Answer a database error with 503 and a catalogue text, after leaving a coded event.

    The transaction has been rolled back by then. The exception is not logged with its text
    (ASVS V16.2.5); the event carries the code ``database_error`` and the surface only.
    """
    machine = request.url.path.startswith(MACHINE_PREFIXES)
    await report_failure(
        request,
        DATABASE_ERROR,
        DATABASE_FAILED,
        detail="surface:agent" if machine else "surface:web",
    )
    if machine:
        response: Response = JSONResponse({"error": "database_unavailable"}, status_code=503)
    else:
        response = _page(request, 503, "error.title", "error.database_unavailable")
    response.headers["retry-after"] = "60"
    return response


def register_error_pages(app: FastAPI) -> None:
    """Install the handlers on ``app``."""
    app.add_exception_handler(DomainError, domain_error_page)
    app.add_exception_handler(RejectedRequest, rejected_request_page)
    app.add_exception_handler(RateLimitExceeded, rate_limited_page)
    app.add_exception_handler(WebhookRefused, webhook_refused_response)
    app.add_exception_handler(WebhookPaused, webhook_paused_response)
    app.add_exception_handler(WebhookTested, webhook_paused_response)
    app.add_exception_handler(RequestValidationError, validation_error_page)
    app.add_exception_handler(DBAPIError, database_error_page)
