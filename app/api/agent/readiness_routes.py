"""Whether a group can take video appointments, for monitors and scripts (ADR 0139 point 6).

    GET /api/agent/v1/groups/{slug}/readiness   readiness:read on that group

The answer is a verdict and codes, read from the checks the admin portal already has (the group
check of ADR 0065, the worker check of ADR 0068): no personal data, no names of hosts or queues,
no secrets. The call checks nothing and changes nothing; it reads the latest check and the
worker's heartbeat. A token with the scope is how a session of Claude, a monitor or a release
step asks, without a login.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from app.api.agent.auth import AgentContext, RequireScope, client_key
from app.api.agent.errors import ApiProblem
from app.api.agent.schemas import ErrorResponse, ReadinessReason, ReadinessResponse
from app.domain.authorization import ApiScope
from app.domain.chain_readiness import ChainReadiness
from app.domain.chain_readiness_service import ChainReadinessService
from app.web.protection import agent_call_limit, limiter

router = APIRouter(tags=["readiness"])

_REFUSALS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "`invalid_token`: missing, expired, revoked."},
    403: {"model": ErrorResponse, "description": "`insufficient_scope`."},
    404: {"model": ErrorResponse, "description": "`group_not_found`."},
    429: {"model": ErrorResponse, "description": "`rate_limited`."},
    503: {"model": ErrorResponse, "description": "`temporarily_unavailable`: switched off."},
}

Read = Annotated[AgentContext, Depends(RequireScope(ApiScope.READINESS_READ, group_param="slug"))]


def _service(request: Request) -> ChainReadinessService:
    """Return the application's chain readiness service."""
    service: ChainReadinessService = request.app.state.chain_readiness_service
    return service


def _response(slug: str, readiness: ChainReadiness) -> ReadinessResponse:
    """Describe the readiness: verdict, codes and the age of the check, never a name."""
    age = readiness.check_age
    return ReadinessResponse(
        group=slug,
        verdict=readiness.verdict,
        reasons=[
            ReadinessReason(code=r.code, area=r.area, status=r.status) for r in readiness.reasons
        ],
        checked_at=readiness.checked_at,
        check_age_minutes=None if age is None else int(age.total_seconds() // 60),
    )


@router.get(
    "/groups/{slug}/readiness",
    response_model=ReadinessResponse,
    responses=_REFUSALS,
    summary="Whether a group can take video appointments",
)
@limiter.limit(agent_call_limit, key_func=client_key)
async def readiness(request: Request, slug: str, context: Read) -> ReadinessResponse:
    """Return the group's verdict and the reasons behind it. Scope `readiness:read`.

    `ready` means nothing blocks a video appointment; `not_ready` that a link of the chain
    failed (the reasons say which, by code); `unverified` that nothing failed but the group
    was never checked; `not_applicable` that the group has no Webex host.
    """
    if context.group is None:  # pragma: no cover - RequireScope with a group returns it
        raise ApiProblem("invalid_request")
    return _response(slug, await _service(request).of(context.group.group))
