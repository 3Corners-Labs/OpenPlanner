"""The organisation's own Webex connection on its *Koppelingen* page (ADR 0131 points 1, 10, 11).

    POST /admin/organisations/{org}/integrations/webex         integrations.manage  the form
                                      (in ``channel_routes``, with the page)
    POST /admin/organisations/{org}/integrations/webex/check   integrations.manage  the probes
                                      of ``wxcc-check`` with the organisation's own tokens
    POST /admin/organisations/{org}/integrations/webex/delete  integrations.manage
    POST /admin/organisations/{org}/integrations/webex/register  integrations.manage  the missing
                                      webhooks, Meetings and (when it signs in with this
                                      connection) the contact center's (ADR 0131 point 8)
    POST /admin/organisations/{org}/integrations/webex/webhook-secret  integrations.manage  a new
                                      secret for the Meetings address, registered in place
    POST /admin/organisations/{org}/integrations/webex/registrations-check  integrations.manage
                                      what ``webhooks-list`` lists, for the organisation's own
                                      addresses only
    POST /admin/organisations/{org}/integrations/webex/delivery-test  integrations.manage
                                      what ``webhooks-health`` sends, to the organisation's own
                                      addresses

The card shows the connection's state as a written label, what uses it, the form with its
write-only secrets, its address with the age of its secret, and its tests: the Service App check
with the organisation's tokens, the registration check and the delivery test (point 11), whose
verdicts are stored as the organisation's reports. Saving the form re-renders the whole page with
its errors, so that route lives with the page in ``channel_routes``. Every route depends on
``integrations.manage`` for the organisation, which ADR 0039 keeps for the superuser.
"""

from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from starlette.responses import Response

from app.adapters.db.reports import ReportStore, StoredReport
from app.adapters.integrations import Integrations
from app.adapters.service_app_check import run_and_store_service_app_check
from app.adapters.webex_webhooks import OrganisationWebexWebhooks
from app.adapters.webhook_selftest import deliveries_passed
from app.adapters.webhooks import WEBEX_INBOUND, webex_organisation_path
from app.admin import forms
from app.admin.authz import AdminContext, admin_service
from app.admin.channel_fields import (
    Manage,
    integrations_url,
    secret_field,
    secret_state,
    value_of,
)
from app.admin.check_audit import TESTED, record_check
from app.admin.contact_center_routes import connection_service
from app.admin.delivery_status import delivery_view
from app.admin.forms import Field, FormData, moment_label
from app.admin.integration_views import check_view, service_app_report
from app.admin.pages import SameOrigin
from app.domain.contact_center import Registration
from app.domain.errors import DomainError
from app.domain.integration_check import (
    DELIVERY_TEST_EVENT,
    REGISTRATIONS_CHECK_EVENT,
    SERVICE_APP_CHECK_EVENT,
    organisation_health_report,
    organisation_registrations_report,
    organisation_service_app_report,
)
from app.domain.ports import Clock
from app.domain.webex_connection import (
    ConnectionState,
    WebexConnection,
    signs_in_with_webex,
    state_of,
)
from app.domain.webex_connection_service import WebexConnectionService
from app.domain.webhook_ledger import AddressKey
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

LISTED = ("current", "attention")
"""Audit reasons of the registration check: all current, or something stale or missing."""

REGISTERED_DONE = {
    Registration.REGISTERED: "webex_webhooks_registered",
    Registration.UNTOUCHED: "webex_webhooks_registered",
    Registration.REPLACED: "webex_webhooks_registered",
    Registration.NOT_READY: "webex_webhooks_not_ready",
}
"""The confirmation after *Webhooks registreren*; anything else is ``webex_webhooks_failed``."""

ROTATED_DONE = {
    Registration.REGISTERED: "webex_secret_rotated",
    Registration.NOT_READY: "webex_webhooks_not_ready",
}
"""The confirmation after a new secret; a registration that did not happen says so, as above."""


def worse(meetings: Registration, contact_center: Registration | None) -> Registration:
    """Return the outcome the one confirmation shows for the Meetings and the contact center.

    A failure or refusal of either is shown. Where Meetings had nothing to register (no host
    account yet) the contact center's result stands, so a subscription that was made is not
    reported as "not ready".
    """
    failed = (Registration.FAILED, Registration.REFUSED)
    if contact_center is None or meetings in failed:
        return meetings
    if contact_center in failed:
        return contact_center
    return meetings if meetings is not Registration.NOT_READY else contact_center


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
    organisation_id = await admin_service(request).organisation_id(org)
    reports = ReportStore(request.app.state.engine)

    async def kept(name: Callable[[int], str]) -> StoredReport | None:
        """Return the stored report ``name`` of this organisation, if there is a connection."""
        if stored is None or organisation_id is None:
            return None
        return await reports.get(name(organisation_id))

    def moment(at: datetime) -> str:
        """Write a moment in the organisation's timezone."""
        return moment_label(at, tz, locale.code)

    report = await kept(organisation_service_app_report)
    checks = check_view(
        await kept(organisation_registrations_report),
        await kept(organisation_health_report),
        _,
        moment,
    )
    made, previous_until = secret_state(
        request,
        locale,
        tz,
        stored.webhook_secret_at if stored else None,
        has_previous=bool(stored and stored.has_previous_webhook_secret),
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
        "report": service_app_report(report, _, moment),
        "webhook": (
            f"{request.app.state.settings.webhook_base}{webex_organisation_path(org)}"
            if stored
            else ""
        ),
        "secret_made": made,
        "previous_until": previous_until,
        "overlap_minutes": request.app.state.settings.webhook_secret_overlap_minutes,
        "checks": checks,
        "delivery": delivery_view(
            _, ledger_view(request, AddressKey(WEBEX_INBOUND.source, org)), moment
        )
        if stored
        else None,
        "can_test": stored is not None and stored.webhook_secret_at is not None,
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


async def _webhooks(
    request: Request, org: str, context: AdminContext
) -> tuple[OrganisationWebexWebhooks, int, list[str]] | None:
    """Return the organisation's webhook adapter, its id and its video hosts, or ``None``.

    ``None`` when the installation has no settings key (nothing is sealed, so no connection) or
    the organisation does not exist; the routes then answer with the card's not-ready message.
    """
    wired: Integrations = request.app.state.integrations
    organisation_id = await admin_service(request).organisation_id(org)
    if wired.webex_webhooks is None or organisation_id is None:
        return None
    hosts = await webex_service(request).video_hosts(context.principal, org)
    return wired.webex_webhooks, organisation_id, hosts


@router.post("/organisations/{org}/integrations/webex/register")
@limiter.limit(check_limit)
async def register_webex_webhooks(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Create the organisation's missing webhooks at its own Webex organisation.

    The Meetings webhooks, one set per host account of its groups, and, when its contact center
    signs in with this connection, the contact center's subscription. It only creates: nothing
    is deleted (``webhooks-reset --organisation`` is the one way to remove stale ones).
    """
    try:
        outcome = await webex_service(request).register_webhooks(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "webex_refused")
    try:
        wxcc = await connection_service(request).register_when_signed_in_by_webex(
            context.principal, org
        )
    except DomainError as error:  # the Meetings result stands: it was done
        forms.raise_refusal(error)
        wxcc = None
    return _back(org, REGISTERED_DONE.get(worse(outcome, wxcc), "webex_webhooks_failed"))


@router.post("/organisations/{org}/integrations/webex/webhook-secret")
@limiter.limit(check_limit)
async def rotate_webex_secret(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Generate a new secret for the organisation's Meetings address and tell Webex in place."""
    try:
        outcome = await webex_service(request).rotate_webhook_secret(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "webex_refused")
    return _back(org, ROTATED_DONE.get(outcome, "webex_webhooks_failed"))


@router.post("/organisations/{org}/integrations/webex/registrations-check")
@limiter.limit(check_limit)
async def check_webex_registrations(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """List the webhooks at the organisation's Webex organisation, for its own addresses only."""
    wired = await _webhooks(request, org, context)
    clock: Clock = request.app.state.clock
    listing = await wired[0].check(wired[1], org, wired[2], clock.now()) if wired else None
    if listing is None:
        return _back(org, "webex_not_ready")
    await record_check(
        request, context, REGISTRATIONS_CHECK_EVENT, listing.in_order, LISTED, organisation=org
    )
    return _back(org, "checked")


@router.post("/organisations/{org}/integrations/webex/delivery-test")
@limiter.limit(check_limit)
async def run_webex_delivery_test(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Send signed and unsigned test events through the organisation's public addresses."""
    wired = await _webhooks(request, org, context)
    clock: Clock = request.app.state.clock
    deliveries = await wired[0].test(wired[1], org, clock.now()) if wired else None
    if deliveries is None:
        return _back(org, "webex_not_ready")
    await record_check(
        request,
        context,
        DELIVERY_TEST_EVENT,
        deliveries_passed(deliveries),
        TESTED,
        organisation=org,
    )
    return _back(org, "checked")
