"""Admin routes for alert targets, the test alert and the Webex bot token (ADR 0082 point 9).

Two homes, one per scope (ADR 0047): the platform's targets on *Koppelingen*
(``settings.platform.manage``), an organisation's on its *Kanalen* page
(``integrations.manage`` on it). Both render the same card (``alert_view``) and post to the same
handlers. ``AlertTargetService`` authorises again, validates and audits; a target's address and
the bot token are never written to the audit log, a log line or a URL.

    POST /admin/integrations/alerts/targets                          add a platform target
    POST /admin/integrations/alerts/targets/{target_id}/remove       remove one
    POST /admin/integrations/alerts/targets/{target_id}/test         send a test alert
    POST /admin/integrations/alerts/bot                              set or clear the bot token
    POST /admin/organisations/{org}/integrations/alerts/...          the same for an organisation
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from app.admin.approval_gate import wait_for_approval
from app.admin.authz import AdminContext, Proof, RequirePermission
from app.admin.channel_fields import integrations_url
from app.admin.forms import raise_refusal, read_form, redirect_done
from app.admin.pages import Locale, SameOrigin, admin_moment
from app.domain.alert_delivery import AlertTargetService
from app.domain.alert_model import TARGET_LEVELS, AlertChannelKind
from app.domain.alert_recipients import (
    RecipientState,
)
from app.domain.authorization import Permission, Principal
from app.domain.errors import DomainError
from app.domain.held_changes import HeldKind, Line
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

Platform = Annotated[
    AdminContext,
    Depends(
        RequirePermission(
            Permission.SETTINGS_PLATFORM_MANAGE,
            proof=Proof.EVERYONE,
        )
    ),
]
"""The platform's alert targets and bot (ADR 0082 *Settings*)."""
Organisation = Annotated[
    AdminContext,
    Depends(
        RequirePermission(
            Permission.INTEGRATIONS_MANAGE,
            organisation_param="org",
            proof=Proof.EVERYONE,
        )
    ),
]
"""An organisation's alert targets and bot."""

KIND_LABELS: dict[AlertChannelKind, str] = {
    AlertChannelKind.EMAIL: "admin.alerts.target.kind.email",
    AlertChannelKind.WEBEX_SPACE: "admin.alerts.target.kind.webex_space",
}
LEVEL_LABELS: dict[str, str] = {
    "warning": "admin.alerts.target.level.warning",
    "outage": "admin.alerts.target.level.outage",
}
STATE_LABELS: dict[RecipientState, tuple[str, str]] = {
    RecipientState.UNCONFIRMED: ("admin.alerts.target.state.unconfirmed", "warning"),
    RecipientState.ASKED: ("admin.alerts.target.state.asked", "accent"),
    RecipientState.CONFIRMED: ("admin.alerts.target.state.confirmed", "success"),
    RecipientState.LAPSED: ("admin.alerts.target.state.lapsed", "warning"),
}
"""Label and tone per state of a recipient (ADR 0162)."""


def alert_service(request: Request) -> AlertTargetService:
    """Return the application's alert target service."""
    service: AlertTargetService = request.app.state.alert_target_service
    return service


def _page(organisation: str | None) -> str:
    """Return the page that shows the card of the scope."""
    return integrations_url(organisation) if organisation else "/admin/integrations"


def _action(organisation: str | None) -> str:
    """Return the base path the card's forms post to."""
    return f"{_page(organisation)}/alerts"


async def alert_view(
    request: Request, locale: RequestLocale, principal: Principal, organisation: str | None
) -> dict[str, object]:
    """Return the alert card of the scope: its targets, whether a bot is set, the form choices.

    The address is shown to who may manage it: it is an administrator's own address or a room
    id, never a participant's. The platform's card also says how many recipients confirmed, and
    while that is too few it proposes the first superuser's address (ADR 0162).
    """
    _ = locale.gettext
    service = alert_service(request)
    targets = await service.targets(principal, organisation)
    rows = []
    for t in targets:
        state, until = service.check.state(t)
        label, tone = STATE_LABELS[state]
        rows.append(
            {
                "id": t.id,
                "kind": _(KIND_LABELS[t.kind]),
                "address": t.address,
                "level": _(LEVEL_LABELS[t.min_level]),
                "state": _(label),
                "tone": tone,
                "until": admin_moment(request, locale, until)
                if until and state is RecipientState.CONFIRMED
                else "",
            }
        )
    # The finding is about the platform's recipients only.
    coverage = service.check.coverage(targets) if organisation is None else None
    return {
        "action": _action(organisation),
        "targets": rows,
        "coverage": coverage,
        "proposal": await service.proposal(principal) if coverage and coverage.lacking else None,
        "has_bot": await service.has_bot(principal, organisation),
        "kinds": [(k.value, _(KIND_LABELS[k])) for k in AlertChannelKind],
        "levels": [(level, _(LEVEL_LABELS[level])) for level in TARGET_LEVELS],
    }


async def _add(
    request: Request, locale: Locale, principal: Principal, organisation: str | None
) -> Response:
    """Add a target from the posted form; a refusal returns to the page with a message."""
    form = await read_form(request, locale)
    try:
        await alert_service(request).add(
            principal,
            organisation,
            form.text("kind"),
            form.text("address"),
            form.text("min_level"),
        )
    except DomainError as error:
        raise_refusal(error)
        return redirect_done(_page(organisation), "alert_refused", anchor="alerts")
    return redirect_done(_page(organisation), "alert_target_added", anchor="alerts")


async def _remove(
    request: Request, context: AdminContext, organisation: str | None, target_id: int
) -> Response:
    """Remove one target."""
    principal = context.principal
    targets = await alert_service(request).targets(principal, organisation)
    which = [
        Line("admin.alerts.target.address", t.address, about=True)
        for t in targets
        if t.id == target_id
    ]
    if which:  # another id is refused by the service
        kind = HeldKind.ALERT_TARGET_REMOVE
        await wait_for_approval(request, context, kind, which, organisation)
    try:
        await alert_service(request).remove(principal, organisation, target_id)
    except DomainError as error:
        raise_refusal(error)
        return redirect_done(_page(organisation), "alert_refused", anchor="alerts")
    return redirect_done(_page(organisation), "alert_target_removed", anchor="alerts")


async def _test(
    request: Request, principal: Principal, organisation: str | None, target_id: int
) -> Response:
    """Send a test alert to one target and say whether it went out."""
    try:
        error = await alert_service(request).send_test(principal, organisation, target_id)
    except DomainError as refused:
        raise_refusal(refused)
        return redirect_done(_page(organisation), "alert_refused", anchor="alerts")
    done = "alert_test_sent" if error is None else "alert_test_failed"
    return redirect_done(_page(organisation), done, anchor="alerts")


async def _bot(
    request: Request, locale: Locale, context: AdminContext, organisation: str | None
) -> Response:
    """Store or remove the bot token; the token is never shown again.

    The first bot adds a way to be told, so it does not wait; another one or none does.
    """
    principal = context.principal
    form = await read_form(request, locale)
    if form.checked("remove"):
        token = None
    elif (typed := form.secret("token")) is not None:
        token = typed  # as typed: the domain refuses a token of another shape
    else:  # an empty field changes nothing: removing takes the explicit box
        return redirect_done(_page(organisation), "unchanged", anchor="alerts")
    if await alert_service(request).has_bot(principal, organisation):
        line = (
            Line("admin.alerts.bot.token", secret=True)
            if token
            else Line(
                "admin.approvals.line.bot", "admin.approvals.bot.removed", about=True, keys=True
            )
        )
        await wait_for_approval(request, context, HeldKind.ALERT_BOT_CHANGE, [line], organisation)
    try:
        await alert_service(request).set_bot(principal, organisation, token)
    except DomainError as error:
        raise_refusal(error)
        return redirect_done(_page(organisation), "alert_refused", anchor="alerts")
    return redirect_done(
        _page(organisation), "alert_bot_saved" if token else "alert_bot_removed", anchor="alerts"
    )


@router.post("/integrations/alerts/targets")
async def add_platform_target(
    request: Request, locale: Locale, _: SameOrigin, context: Platform
) -> Response:
    """Add an alert target of the platform."""
    return await _add(request, locale, context.principal, None)


@router.post("/integrations/alerts/targets/{target_id}/remove")
async def remove_platform_target(
    request: Request, target_id: int, _: SameOrigin, context: Platform
) -> Response:
    """Remove an alert target of the platform."""
    return await _remove(request, context, None, target_id)


@router.post("/integrations/alerts/targets/{target_id}/test")
async def send_platform_test(
    request: Request, target_id: int, _: SameOrigin, context: Platform
) -> Response:
    """Send a test alert to a target of the platform."""
    return await _test(request, context.principal, None, target_id)


@router.post("/integrations/alerts/bot")
async def platform_bot(
    request: Request, locale: Locale, _: SameOrigin, context: Platform
) -> Response:
    """Set or clear the platform's bot token."""
    return await _bot(request, locale, context, None)


@router.post("/organisations/{org}/integrations/alerts/targets")
async def add_organisation_target(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Organisation
) -> Response:
    """Add an alert target of an organisation."""
    return await _add(request, locale, context.principal, org)


@router.post("/organisations/{org}/integrations/alerts/targets/{target_id}/remove")
async def remove_organisation_target(
    request: Request, org: str, target_id: int, _: SameOrigin, context: Organisation
) -> Response:
    """Remove an alert target of an organisation."""
    return await _remove(request, context, org, target_id)


@router.post("/organisations/{org}/integrations/alerts/targets/{target_id}/test")
async def send_organisation_test(
    request: Request, org: str, target_id: int, _: SameOrigin, context: Organisation
) -> Response:
    """Send a test alert to a target of an organisation."""
    return await _test(request, context.principal, org, target_id)


@router.post("/organisations/{org}/integrations/alerts/bot")
async def organisation_bot(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Organisation
) -> Response:
    """Set or clear an organisation's bot token."""
    return await _bot(request, locale, context, org)
