"""The organisation's own Webex connection on its *Koppelingen* page (ADR 0131 points 1, 10, 11).

    POST /admin/organisations/{org}/integrations/webex         integrations.manage  the form
                                      (in ``channel_routes``, with the page)
    POST /admin/organisations/{org}/integrations/webex/check   integrations.manage  the probes
                                      of ``wxcc-check`` with the organisation's own tokens
    POST /admin/organisations/{org}/integrations/webex/delete  integrations.manage

The card shows the connection's state as a written label, what uses it, the form with its
write-only secrets, its webhooks (their address, secret, pause and buttons are in
``webex_webhook_routes``), and its test: the Service App check with the organisation's tokens, whose
verdicts are stored as the organisation's report. Saving the form re-renders the whole page with
its errors, so that route lives with the page in ``channel_routes``. Every route depends on
``integrations.manage`` for the organisation, which ADR 0039 keeps for the superuser.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from starlette.responses import Response

from app.adapters.db.reports import (
    HEALTH_REPORT,
    REGISTRATIONS_REPORT,
    ReportStore,
    organisation_report,
)
from app.adapters.integrations import Integrations
from app.adapters.service_app_check import run_and_store_service_app_check
from app.adapters.webhooks import WEBEX_INBOUND, webex_organisation_path
from app.admin import forms
from app.admin.authz import AdminContext, admin_service
from app.admin.channel_fields import Manage, integrations_url, secret_field, value_of
from app.admin.check_audit import TESTED, record_check
from app.admin.contact_center_routes import connection_service
from app.admin.delivery_status import delivery_view
from app.admin.forms import Field, FormData, moment_label
from app.admin.integration_views import CheckView, check_view, service_app_report
from app.admin.pages import SameOrigin
from app.domain.errors import DomainError
from app.domain.integration_check import SERVICE_APP_CHECK_EVENT, organisation_service_app_report
from app.domain.ports import Clock
from app.domain.webex_connection import (
    ConnectionState,
    WebexConnection,
    signs_in_with_webex,
    state_of,
)
from app.domain.webex_connection_service import WebexConnectionService
from app.domain.webhook_ledger import AddressKey
from app.domain.webhook_secrets import shown_previous_until
from app.i18n import BoundGettext
from app.web.locale import RequestLocale
from app.web.protection import check_limit, limiter
from app.web.webhook_ledger import ledger_view

router = APIRouter(prefix="/admin", include_in_schema=False)

WEBEX_ANCHOR = "webex"
"""The id of the Webex card, so a confirmation scrolls to it."""

STATE_LABELS = {
    ConnectionState.OWN: ("admin.webex.state.own", "success"),
    ConnectionState.INCOMPLETE: ("admin.webex.state.incomplete", "warning"),
    ConnectionState.INSTALLATION: ("admin.webex.state.installation", ""),
    ConnectionState.UNUSED: ("admin.webex.state.unused", ""),
}
"""The written label of each state and the chip's tone; the label is the signal, not the colour."""


def webex_service(request: Request) -> WebexConnectionService:
    """Return the application's Webex connection service (ADR 0131 point 1)."""
    service: WebexConnectionService = request.app.state.webex_connection_service
    return service


def _back(org: str, done: str) -> Response:
    """Return to the card on the organisation's *Koppelingen* page with confirmation ``done``."""
    return forms.redirect_done(integrations_url(org), done, anchor=WEBEX_ANCHOR)


def webex_fields(form: FormData, stored: WebexConnection | None, _: BoundGettext) -> list[Field]:
    """Return the Webex connection's inputs; the secrets are write-only."""
    secret_hint = _("admin.channels.secret_hint_set")
    return [
        Field(
            "wx_client_id",
            _("admin.webex.client_id"),
            value=value_of(form, "wx_client_id", stored.client_id if stored else None),
            hint=_("admin.webex.client_id_hint"),
            error=form.error_for("wx_client_id"),
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
        secret_field(
            "wx_client_secret",
            _("admin.webex.client_secret"),
            secret_hint
            if stored and stored.has_client_secret
            else _("admin.webex.client_secret_hint"),
            form,
            required=not (stored and stored.has_client_secret),
        ),
        secret_field(
            "wx_refresh_token",
            _("admin.webex.refresh_token"),
            secret_hint
            if stored and stored.has_refresh_token
            else _("admin.webex.refresh_token_hint"),
            form,
            required=not (stored and stored.has_refresh_token),
        ),
        Field(
            "wx_api_base_url",
            _("admin.webex.api_base_url"),
            "url",
            value_of(form, "wx_api_base_url", stored.api_base_url if stored else None),
            hint=_("admin.webex.api_base_url_hint"),
            error=form.error_for("wx_api_base_url"),
            required=False,
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
    ]


async def webex_view(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    form: FormData,
    tz: ZoneInfo,
) -> dict[str, object]:
    """Return the Webex card: its state, what uses it, its form and its last check."""
    _ = locale.gettext
    service = webex_service(request)
    stored = await service.view(context.principal, org)
    wired: Integrations = request.app.state.integrations
    installation = wired.tokens is not None
    label, tone = STATE_LABELS[state_of(stored, installation)]
    contact_center = await connection_service(request).view(context.principal, org)
    report = None
    organisation_id = await admin_service(request).organisation_id(org)
    if stored is not None and organisation_id is not None:
        report = await ReportStore(request.app.state.engine).get(
            organisation_service_app_report(organisation_id)
        )
    return {
        "available": service.available,
        "stored": stored is not None,
        "complete": stored is not None and stored.complete,
        "state": _(label),
        "tone": tone,
        "contact_center": contact_center is not None
        and signs_in_with_webex(contact_center.kind, stored),
        "installation": installation,
        "usage": await service.usage(context.principal, org, installation=installation),
        "fields": webex_fields(form, stored, _),
        "report": service_app_report(report, _, lambda at: moment_label(at, tz, locale.code)),
        "webhooks": await _webhooks_view(request, locale, org, stored, tz),
    }


async def _webhooks_view(
    request: Request,
    locale: RequestLocale,
    org: str,
    stored: WebexConnection | None,
    tz: ZoneInfo,
) -> dict[str, object] | None:
    """Return the card's part *Webhooks* (ADR 0131 point 7); ``None`` without a connection.

    The secret is never shown: ``shown_previous_until`` says until when the previous one
    verifies (ADR 0124 point 8).
    """
    if stored is None:
        return None
    _ = locale.gettext
    wired: Integrations = request.app.state.integrations
    settings = request.app.state.settings
    now = request.app.state.clock.now()
    made = stored.webhook_secret_at
    overlap = timedelta(minutes=settings.webhook_secret_overlap_minutes)
    until = shown_previous_until(made, stored.has_previous_webhook_secret, now, overlap)
    organisation_id = await admin_service(request).organisation_id(org)
    checks: CheckView | None = None

    def moment(at: datetime) -> str:
        return moment_label(at, tz, locale.code)

    if organisation_id is not None:
        reports = ReportStore(request.app.state.engine)
        listed = await reports.get(organisation_report(REGISTRATIONS_REPORT, organisation_id))
        tested = await reports.get(organisation_report(HEALTH_REPORT, organisation_id))
        checks = check_view(listed, tested, _, moment)
    return {
        "address": f"{settings.webhook_base}{webex_organisation_path(org)}",
        "secret_made": moment(made) if made else "",
        "previous_until": moment(until) if until else "",
        "overlap_minutes": settings.webhook_secret_overlap_minutes,
        "complete": stored.complete,
        "wired": wired.organisation_webhooks is not None,
        "paused": not stored.inbound_enabled,
        "delivery": delivery_view(
            _, ledger_view(request, AddressKey(WEBEX_INBOUND.source, org)), moment
        ),
        "checks": checks,
    }


@router.post("/organisations/{org}/integrations/webex/check")
@limiter.limit(check_limit)
async def check_webex(request: Request, org: str, _: SameOrigin, context: Manage) -> Response:
    """Run the probes of ``wxcc-check`` with the organisation's tokens and keep the verdicts.

    The adapter resolves what it runs against (``ServiceAppTarget``): the WxCC probes run only
    when the organisation's contact center signs in with this connection. Without a complete
    connection nothing runs and the card says why.
    """
    wired: Integrations = request.app.state.integrations
    organisation_id = await admin_service(request).organisation_id(org)
    target = (
        await wired.organisation_check(organisation_id)
        if wired.organisation_check is not None and organisation_id is not None
        else None
    )
    if target is None or organisation_id is None:
        return _back(org, "webex_not_ready")
    clock: Clock = request.app.state.clock
    ok = await run_and_store_service_app_check(
        request.app.state.http,
        target.tokens,
        target.webex_api_base,
        target.wxcc_api_base,
        clock,
        ReportStore(request.app.state.engine),
        embedded_call_enabled=request.app.state.settings.embedded_call_enabled,
        name=organisation_service_app_report(organisation_id),
    )
    await record_check(request, context, SERVICE_APP_CHECK_EVENT, ok, TESTED, organisation=org)
    return _back(org, "checked")


@router.post("/organisations/{org}/integrations/webex/delete")
async def remove_webex(request: Request, org: str, _: SameOrigin, context: Manage) -> Response:
    """Remove the organisation's Webex connection with its tokens and its last check."""
    try:
        await webex_service(request).remove(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "webex_refused")
    return _back(org, "removed")
