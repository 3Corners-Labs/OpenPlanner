"""The one way into machine API routes: ``RequireScope`` (ADR 0023).

Every route except the token endpoint and the documentation depends on exactly one
``RequireScope``. It reads the bearer token, lets ``ApiAccessService`` authenticate it (switches,
expiry, client enabled, network) and checks the scope through the matrix, on the route's group
when it has one. The dependency object is inspectable, so a test can prove that no route lacks
it, as for admin routes (``RequirePermission``).

It is also the one place a call is counted against the machine API's limit, so no route can
forget it and a refusal of a client costs as much as an answer (a body that is no JSON is refused
by the framework before any dependency runs, without a decision, a query or an audit event):

    token refused     ─► counted per address ─► over it: 429, else 401 (audited if known)
    token accepted    ─► counted per client  ─► over it: 429, no decision, no audit event
                                             ─► else the scope decision (denials audited)

A route with a limit of its own (usage, change requests) puts ``@limiter.limit`` on top.
"""

from dataclasses import dataclass
from functools import partial
from typing import Annotated

import structlog
from fastapi import Depends, Request
from fastapi.openapi.models import OAuthFlowClientCredentials, OAuthFlows
from fastapi.security import OAuth2

from app.api.agent.errors import ApiProblem
from app.config import AGENT_API_PREFIX
from app.domain.api_access import ApiAccessService
from app.domain.api_clients import ApiAuthError, ApiCaller, CallsExceeded
from app.domain.authorization import API_SCOPES, ApiScope
from app.domain.scheduling import GroupSummary
from app.domain.security_log import TOKEN_REJECTED, UNKNOWN_TOKEN
from app.domain.tenant_context import TenantContext, narrow_tenant
from app.web.caller import caller_of, client_address
from app.web.protection import within_agent_call_limit
from app.web.security_events import report

log = structlog.get_logger()

TOKEN_PATH = f"{AGENT_API_PREFIX}/oauth/token"

SCOPE_DESCRIPTIONS: dict[ApiScope, str] = {
    ApiScope.AVAILABILITY_READ: "Read groups and their free appointment times (no personal data).",
    ApiScope.REPORTS_READ: (
        "Read the hourly usage figures of the client's groups: counts and sums per cut, small "
        "counts left out, no personal data (ADR 0117)."
    ),
    ApiScope.READINESS_READ: (
        "Read whether a group can take video appointments, as a verdict and codes: the Webex "
        "host, the connection, the latest check and the worker. No personal data and no "
        "names of hosts or queues (ADR 0139)."
    ),
    ApiScope.CONFIGURATION_TRANSFER: (
        "Export, plan and apply the configuration of the whole installation (ADR 0099). The "
        "client is not bound by per-object rights: it can change anything a superuser can "
        "configure, so grant it to a provisioning pipeline only."
    ),
    ApiScope.BOOKINGS_REQUEST_CHANGE: (
        "Ask to cancel or move an appointment named by phone number and appointment code; the "
        "participant confirms it through their own message. Reads no personal data and never "
        "says whether the pair matched (ADR 0023 step 2)."
    ),
    ApiScope.INSTALLATION_STATUS: (
        "Read the status of the installation: version, update, migrations, worker, job queue, "
        "update back-ups, certificate, storage. Counts and codes only (ADR 0159). Held by the "
        "operations client alone."
    ),
    ApiScope.ORGANISATIONS_MANAGE: (
        "Create an organisation, read its name, language and administrator's state, and invite "
        "its first administrator while it is empty; never changes one that exists (ADR 0159). "
        "Held by the operations client alone."
    ),
}
"""Shown in the OpenAPI spec; the admin portal has its own translated labels."""

oauth2 = OAuth2(
    flows=OAuthFlows(
        clientCredentials=OAuthFlowClientCredentials(
            tokenUrl=TOKEN_PATH, scopes={s.value: SCOPE_DESCRIPTIONS[s] for s in API_SCOPES}
        )
    ),
    scheme_name="clientCredentials",
    auto_error=False,
)
"""Declares the security scheme in the spec; the token itself is checked by ``RequireScope``."""


def api_access(request: Request) -> ApiAccessService:
    """Return the application's machine API service."""
    service: ApiAccessService = request.app.state.api_access
    return service


@dataclass(frozen=True)
class AgentContext:
    """What a machine API route gets: the caller and, for group routes, the group."""

    caller: ApiCaller
    group: GroupSummary | None = None


def bearer_token(request: Request) -> str:
    """Return the bearer token of ``request``.

    Raises:
        ApiProblem: ``invalid_token`` without an ``Authorization: Bearer`` header.
    """
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > 256:
        raise ApiProblem("invalid_token")
    return token


class RequireScope:
    """FastAPI dependency: allow the request only for a valid token holding ``scope``.

    Args:
        scope: The one scope this route needs, or ``None`` for routes any valid token may
            use (``/me``).
        group_param: Name of the path parameter with the group slug; the scope is then
            checked on that group (organisation and the client's groups).
    """

    def __init__(self, scope: ApiScope | None, group_param: str | None = None) -> None:
        """Store the declaration; it is also read by the route-coverage test."""
        self.scope = scope
        self.group_param = group_param

    async def __call__(
        self, request: Request, _: Annotated[str | None, Depends(oauth2)] = None
    ) -> AgentContext:
        """Authenticate and authorise (the ``oauth2`` parameter only documents the scheme).

        Raises:
            ApiProblem: ``invalid_token`` without a bearer token.
            ApiAuthError: ``invalid_token`` or ``temporarily_unavailable`` from the service.
            CallsExceeded: The client, or the address of a refused token, is over the limit.
            DomainError: ``group_not_found`` or ``not_permitted``.
        """
        service = api_access(request)
        caller = await _authenticated(request, service)
        request.state.agent_client_id = caller.client.client_id
        _count(client_key(request))  # before the decision, so a refusal over it is not audited
        group = None
        if self.scope is not None:
            try:
                if self.group_param is not None:
                    slug = str(request.path_params[self.group_param])
                    group = await service.authorize(caller, self.scope, slug)
                else:
                    await service.require_scope(caller, self.scope)
            except Exception:
                log.info(
                    "agent_api.decision",
                    client=caller.client.client_id,
                    scope=self.scope.value,
                    allowed=False,
                )
                raise
        log.info(
            "agent_api.decision",
            client=caller.client.client_id,
            scope=self.scope.value if self.scope else "",
            allowed=True,
        )
        # ADR 0138 point 6: from here the second lock admits the client's one organisation, as
        # ``RequirePermission`` narrows an admin's request after an allowed decision.
        narrow_tenant(TenantContext.for_client(caller.client), caller.client.client_id)
        return AgentContext(caller, group)


async def _authenticated(request: Request, service: ApiAccessService) -> ApiCaller:
    """Return the caller behind the request's token; a refusal is counted by address.

    Only refusals draw on the address's bucket, so guesses from an address that several bots
    share (a contact center's egress) never use up the budget of a client with a valid token.

    Raises:
        ApiProblem: ``invalid_token`` without a bearer token.
        ApiAuthError: The service's refusal.
        CallsExceeded: The address is over the limit of refused calls.
    """
    # By /64 for an IPv6 caller, so a prober cannot rotate addresses to get a fresh bucket.
    count_refusal = partial(_count, f"agent-ip:{caller_of(request)}")
    try:
        token = bearer_token(request)
    except ApiProblem:
        count_refusal()
        raise
    try:
        return await service.authenticate(token, client_address(request), count_refusal)
    except ApiAuthError as error:
        log.info("agent_api.refused", reason=error.reason)
        if error.reason == UNKNOWN_TOKEN:  # a guess: no client to audit it under (ADR 0053)
            await report(request, TOKEN_REJECTED, UNKNOWN_TOKEN)
        raise


def _count(caller: str) -> None:
    """Count one call of ``caller``; raise ``CallsExceeded`` when that is over the limit."""
    if not within_agent_call_limit(caller):
        raise CallsExceeded


def client_key(request: Request) -> str:
    """Rate-limit key of an authenticated call: the client id (set by ``RequireScope``)."""
    return f"agent:{request.state.agent_client_id}"
