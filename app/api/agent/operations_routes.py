"""The routes of the operations client: who runs the installation, by script (ADR 0159).

    GET /installation                                 installation:status
    GET /organisations/{organisation}                 organisations:manage
    PUT /organisations/{organisation}                 organisations:manage, create, repeatable
    PUT /organisations/{organisation}/administrator   organisations:manage, only while empty

No other client can hold these scopes. No route reads a team, a booking or a participant, and
none changes an organisation that exists. During maintenance the ``PUT``s are refused like every
write of this API (ADR 0038).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from starlette.responses import JSONResponse

from app.api.agent.auth import AgentContext, RequireScope
from app.api.agent.operations_schemas import (
    AdministratorBody,
    AdministratorInfo,
    BackupInfo,
    CertificateInfo,
    DataMigrationInfo,
    InstallationInfo,
    OrganisationBody,
    OrganisationInfo,
    QueueInfo,
    StorageInfo,
    UpdateInfo,
    UpdateRequestInfo,
    WorkerInfo,
)
from app.api.agent.schemas import ErrorResponse
from app.domain.authorization import ApiScope
from app.domain.installation_status import InstallationStatus, InstallationStatusService
from app.domain.organisations import NewOrganisation, OrganisationService
from app.domain.scheduling import Organisation
from app.domain.staff_directory import AdministratorState, NewStaffMember
from app.domain.staff_directory_service import StaffDirectoryService
from app.domain.update_service import UpdateOverview
from app.domain.updates import UpdateRequest

router = APIRouter(tags=["operations"])

Status = Annotated[AgentContext, Depends(RequireScope(ApiScope.INSTALLATION_STATUS))]
Manage = Annotated[AgentContext, Depends(RequireScope(ApiScope.ORGANISATIONS_MANAGE))]

_REFUSALS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "`invalid_token`: missing, expired, revoked."},
    403: {"model": ErrorResponse, "description": "`insufficient_scope`."},
    429: {"model": ErrorResponse, "description": "`rate_limited`."},
    503: {
        "model": ErrorResponse,
        "description": "`temporarily_unavailable`: switched off; `maintenance` for a change; "
        "`staff_directory_unavailable`: no bundled identity provider, or it does not answer.",
    },
}
_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "`organisation_not_found`."}
}


def _organisations(request: Request) -> OrganisationService:
    """Return the application's organisation service."""
    service: OrganisationService = request.app.state.organisation_service
    return service


def _directory(request: Request) -> StaffDirectoryService:
    """Return the application's staff directory service."""
    service: StaffDirectoryService = request.app.state.staff_directory_service
    return service


def _request_info(request: UpdateRequest | None) -> UpdateRequestInfo | None:
    """Describe an update request; who asked for it stays in the portal."""
    if request is None:
        return None
    return UpdateRequestInfo(
        action=request.action,
        target=str(request.target),
        status=request.status,
        step=request.step,
        reason=request.reason,
        requested_at=request.requested_at,
        finished_at=request.finished_at,
    )


def _update_info(updates: UpdateOverview, latest: UpdateRequest | None) -> UpdateInfo:
    """Describe what is known about newer versions."""
    support = updates.support
    return UpdateInfo(
        channel=updates.channel.value,
        checked_at=updates.check.checked_at if updates.check else None,
        available=str(updates.available.version) if updates.available else None,
        support=support.status if support else None,
        supported_until=support.until if support else None,
        open=_request_info(updates.open),
        latest=_request_info(latest),
    )


def _status_info(status: InstallationStatus, context: AgentContext) -> InstallationInfo:
    """Describe the installation: every field a count, code, version or time."""
    beat, certificate, storage = status.worker.heartbeat, status.certificate, status.storage
    seen = certificate.certificate if certificate else None
    attention = list(status.attention)
    return InstallationInfo(
        verdict="attention" if attention else "ok",
        attention=attention,
        at=status.at,
        version=status.version,
        commit=status.commit,
        maintenance=status.maintenance.active,
        update=_update_info(status.updates, status.latest_outcome),
        data_migrations=[
            DataMigrationInfo(name=m.name, state=m.state, percent=m.percent, error=m.error)
            for m in status.updates.data_migrations
        ],
        worker=WorkerInfo(
            alive=status.worker.alive,
            seen_at=beat.seen_at if beat else None,
            version=beat.version if beat else None,
        ),
        queue=QueueInfo(
            pending=status.queue.pending,
            overdue=status.queue.overdue,
            running=status.queue.running,
            failed=status.queue.failed,
        ),
        certificate=CertificateInfo(
            finding=certificate.finding,
            checked_at=certificate.checked_at,
            valid_until=seen.not_after if seen else None,
        )
        if certificate
        else None,
        update_backups=BackupInfo(
            count=status.backups.count if status.backups else 0,
            oldest_at=status.backups.oldest_since if status.backups else None,
            grade=status.backup_grade,
        ),
        storage=StorageInfo(
            grade=storage.grade,
            free_percent=int(storage.usage.free_percent),
            database_bytes=storage.usage.database_bytes,
        )
        if storage
        else None,
        client_secret_expires_at=context.caller.client.secret_expires_at,
    )


def _organisation_info(
    organisation: Organisation, administrator: AdministratorState | None
) -> OrganisationInfo:
    """Describe an organisation by its slug, name, language and administrator's state."""
    return OrganisationInfo(
        organisation=organisation.slug,
        name=organisation.name,
        default_locale=organisation.default_locale,
        administrator=administrator,
    )


@router.get(
    "/installation",
    response_model=InstallationInfo,
    responses=_REFUSALS,
    summary="How the installation stands",
)
async def installation(request: Request, context: Status) -> InstallationInfo:
    """Return the status and a verdict. Scope `installation:status`.

    `attention` lists codes; `verdict` is `ok` when it is empty. The call checks nothing itself:
    it reads the latest check of the certificate and of releases, and the worker's last
    heartbeat. `update_backups` are the copies made before an update; the application cannot see
    the back-ups that the host makes.
    """
    service: InstallationStatusService = request.app.state.installation_status_service
    return _status_info(await service.current(), context)


@router.get(
    "/organisations/{organisation}",
    response_model=OrganisationInfo,
    responses={**_REFUSALS, **_NOT_FOUND},
    summary="An organisation and where its administrator stands",
)
async def read_organisation(
    request: Request, organisation: str, context: Manage
) -> OrganisationInfo:
    """Return name, language and the administrator's state. Scope `organisations:manage`."""
    found = await _organisations(request).described(organisation)
    return _organisation_info(found, await _directory(request).administrator_state(found.slug))


@router.put(
    "/organisations/{organisation}",
    response_model=OrganisationInfo,
    responses={
        **_REFUSALS,
        201: {"model": OrganisationInfo, "description": "Created by this call."},
        409: {
            "model": ErrorResponse,
            "description": "`slug_taken`: it exists with another name or language.",
        },
        422: {
            "model": ErrorResponse,
            "description": "`invalid_request`, or `invalid_configuration`: no valid slug, name or "
            "language.",
        },
    },
    summary="Create an organisation",
)
async def create_organisation(
    request: Request, organisation: str, body: OrganisationBody, context: Manage
) -> JSONResponse:
    """Create an organisation. Scope `organisations:manage`.

    Safe to repeat: `201` when this call created it, `200` when it exists with the same name and
    language. An existing organisation is never changed.
    """
    stored, created = await _organisations(request).ensure(
        context.caller.client.client_id,
        NewOrganisation(body.name, organisation, body.default_locale),
    )
    info = _organisation_info(stored, await _directory(request).administrator_state(stored.slug))
    return JSONResponse(info.model_dump(mode="json"), status_code=201 if created else 200)


@router.put(
    "/organisations/{organisation}/administrator",
    response_model=AdministratorInfo,
    responses={
        **_REFUSALS,
        **_NOT_FOUND,
        409: {
            "model": ErrorResponse,
            "description": "`organisation_in_use`: it has a team or staff already; "
            "`staff_address_in_use`: the address belongs to another account.",
        },
        422: {
            "model": ErrorResponse,
            "description": "`invalid_request`, or `invalid_configuration`: no valid address.",
        },
        502: {
            "model": ErrorResponse,
            "description": "`staff_mail_failed`: the account exists, the invitation was not sent; "
            "repeat with `resend`.",
        },
    },
    summary="Invite the first administrator of an empty organisation",
)
async def invite_administrator(
    request: Request, organisation: str, body: AdministratorBody, context: Manage
) -> AdministratorInfo:
    """Create the administrator and mail the invitation. Scope `organisations:manage`.

    Works only while the organisation has no team and no staff; from then on its own
    administrator invites people in the portal. Safe to repeat for the same address: the answer
    is the state, and nothing is sent unless `resend` is true and the person never logged in.
    """
    state = await _directory(request).first_administrator(
        context.caller.client.client_id,
        organisation,
        NewStaffMember(body.email, body.first_name, body.last_name),
        resend=body.resend,
    )
    return AdministratorInfo(organisation=organisation, state=state)
