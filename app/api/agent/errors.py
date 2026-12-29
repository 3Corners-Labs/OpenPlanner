"""JSON errors of the machine API (ADR 0023).

Every refusal is ``{"error": "<code>"}`` with the matching status, in the OAuth vocabulary
where one exists (RFC 6749 §5.2, RFC 6750 §3.1). Errors never echo input: FastAPI's default
validation response repeats the submitted values, which could be personal data, so it is
replaced here.
"""

from collections.abc import Callable

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from app.domain.api_clients import ApiAuthError, CallsExceeded
from app.domain.errors import DomainError, ErrorCode
from app.domain.security_log import RATE_LIMITED, TOO_MANY_REQUESTS
from app.web.security_events import report

log = structlog.get_logger()

REALM = 'realm="openplanner"'

_TOKEN_STATUS: dict[str, int] = {
    "invalid_request": 400,
    "unsupported_grant_type": 400,
    "invalid_scope": 400,
    "invalid_client": 401,
    "invalid_token": 401,  # nosec B105 - an OAuth error code, not a secret
    "insufficient_scope": 403,
    "temporarily_unavailable": 503,
}

_DOMAIN_STATUS: dict[ErrorCode, int] = {
    ErrorCode.GROUP_NOT_FOUND: 404,
    ErrorCode.NOT_PERMITTED: 403,
    ErrorCode.INVALID_RANGE: 422,
    ErrorCode.DATABASE_BUSY: 503,
    # ADR 0089 point 7, ADR 0099: the configuration document over the API.
    ErrorCode.CONFIGURATION_PACKAGE_TOO_LARGE: 413,
    # ADR 0099: the configuration document over the API.
    ErrorCode.CONFIGURATION_PLAN_STALE: 409,
    ErrorCode.CONFIGURATION_PLAINTEXT_DISABLED: 403,
    # ADR 0162: a heavy change waits for a person in the portal, so a program cannot make it.
    ErrorCode.APPROVAL_REQUIRED: 403,
    ErrorCode.INTEGRATION_NOT_READY: 503,
    # ADR 0023 step 2: change requests.
    ErrorCode.SLOT_UNAVAILABLE: 409,
    ErrorCode.CHANGE_REQUEST_NOT_FOUND: 404,
    # ADR 0159: the operations client.
    ErrorCode.ORGANISATION_NOT_FOUND: 404,
    ErrorCode.SLUG_TAKEN: 409,
    ErrorCode.ORGANISATION_IN_USE: 409,
    ErrorCode.STAFF_ADDRESS_IN_USE: 409,
    ErrorCode.STAFF_USER_NAME_IN_USE: 409,
    ErrorCode.STAFF_MAIL_FAILED: 502,
    ErrorCode.STAFF_DIRECTORY_UNAVAILABLE: 503,
}


class ApiProblem(Exception):  # noqa: N818 - an answer, like HTTPException
    """Refuse a machine request with an OAuth-style error code.

    Args:
        code: The error code (``invalid_request``, ``invalid_client``, ``invalid_token``, …).
        scope: For ``insufficient_scope``: the scope the call needs.
    """

    def __init__(self, code: str, scope: str | None = None) -> None:
        """Store the code and, if any, the missing scope."""
        super().__init__(code)
        self.code = code
        self.scope = scope


def problem(code: str, status: int, headers: dict[str, str] | None = None) -> JSONResponse:
    """Return ``{"error": code}`` with ``status``; never cached."""
    return JSONResponse(
        {"error": code},
        status_code=status,
        headers={"cache-control": "no-store", **(headers or {})},
    )


def _challenge(code: str, scope: str | None) -> dict[str, str]:
    """Return the ``WWW-Authenticate`` header for an authentication or scope refusal."""
    if code == "invalid_client":
        return {"www-authenticate": f"Basic {REALM}"}
    if code in ("invalid_token", "insufficient_scope"):
        extra = f', scope="{scope}"' if scope else ""
        return {"www-authenticate": f'Bearer {REALM}, error="{code}"{extra}'}
    if code == "temporarily_unavailable":
        return {"retry-after": "300"}
    return {}


def answer(code: str, scope: str | None = None) -> JSONResponse:
    """Return the response for an OAuth-style error code."""
    return problem(code, _TOKEN_STATUS.get(code, 400), _challenge(code, scope))


def register_errors(app: FastAPI) -> None:
    """Install the JSON error handlers on the machine API's application."""

    async def api_problem(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, ApiProblem):  # pragma: no cover - registered for this type
            raise TypeError("expected an ApiProblem")
        return answer(exc.code, exc.scope)

    async def auth_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, ApiAuthError):  # pragma: no cover - registered for this type
            raise TypeError("expected an ApiAuthError")
        return answer(exc.code)

    async def domain_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, DomainError):  # pragma: no cover - registered for this type
            raise TypeError("expected a DomainError")
        if exc.code is ErrorCode.NOT_PERMITTED:
            return answer("insufficient_scope")
        if exc.code is ErrorCode.TENANT_BOUNDARY:  # ADR 0138: never say the object exists
            return problem("not_found", 404)
        return problem(exc.code.value, _DOMAIN_STATUS.get(exc.code, 422))

    async def invalid_input(request: Request, exc: Exception) -> Response:
        # Only the names of the offending parameters, never their values. An unknown field has a
        # name the caller made up, which could be anything, so that name is a value too.
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        fields = sorted(
            {
                "unknown field" if e.get("type") == "extra_forbidden" else str(e["loc"][-1])
                for e in errors
                if e.get("loc")
            }
        )
        log.info("agent_api.invalid_request", fields=",".join(fields)[:200])
        return problem("invalid_request", 422)

    async def http_error(request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        code = {404: "not_found", 405: "method_not_allowed"}.get(status, "invalid_request")
        return problem(code, status)

    async def rate_limited(request: Request, exc: Exception) -> Response:
        await report(request, RATE_LIMITED, TOO_MANY_REQUESTS, detail="surface:agent")
        return problem("rate_limited", 429, {"retry-after": "60"})

    handlers: dict[type[Exception], Callable[[Request, Exception], object]] = {
        ApiProblem: api_problem,
        ApiAuthError: auth_error,
        DomainError: domain_error,
        RequestValidationError: invalid_input,
        HTTPException: http_error,
        RateLimitExceeded: rate_limited,
        CallsExceeded: rate_limited,
    }
    for exc_type, handler in handlers.items():
        app.add_exception_handler(exc_type, handler)  # type: ignore[arg-type]
