"""The webhooks of the organisation's own Webex connection (ADR 0131 points 7, 8 and 11).

    POST /admin/organisations/{org}/integrations/webex/webhooks             integrations.manage
                                      *Webhooks registreren*: its own addresses, create or update
    POST /admin/organisations/{org}/integrations/webex/webhook-secret       integrations.manage
                                      a new secret, given to its webhooks in place
    POST /admin/organisations/{org}/integrations/webex/inbound              integrations.manage
                                      pause or resume its address (ADR 0124 point 9)
    POST /admin/organisations/{org}/integrations/webex/registrations-check  integrations.manage
                                      what ``webhooks-list`` lists, for its own addresses
    POST /admin/organisations/{org}/integrations/webex/delivery-test        integrations.manage
                                      what ``webhooks-health`` sends, to its own addresses

The buttons of the part *Webhooks* of the Webex card; the part itself (the organisation's own
address for the video platform, when its secret was made and until when the previous one
verifies, whether it is paused and what the gate has seen there) is drawn with the card by
``app.admin.webex_routes``. Registering never deletes a webhook of the video platform and
never touches another address (point 8); a ``webex_cc`` subscription is renewed at the
organisation's own address as *Opslaan* does (ADR 0124 point 8). Cleaning up stays on the
command line (``webhooks-reset --organisation``).
The checks run the code of ``app.adapters.webhook_checks`` with the organisation's targets and
clients (``OrganisationWebhooks.side``), are limited by the ``checks`` rate limit and audited
with the organisation, and keep their result under the organisation's report names.
"""

from fastapi import APIRouter, Request
from starlette.responses import Response

from app.adapters.db.reports import (
    ReportStore,
)
from app.adapters.integrations import Integrations
from app.adapters.organisation_webhooks import OrganisationWebhooks
from app.adapters.webhook_checks import WebhookSide, check_registrations, run_delivery_test
from app.adapters.webhook_selftest import deliveries_passed
from app.admin import forms
from app.admin.authz import admin_service
from app.admin.channel_fields import Manage, integrations_url
from app.admin.check_audit import LISTED, TESTED, record_check
from app.admin.pages import Locale, SameOrigin
from app.admin.webex_routes import webex_service
from app.domain.contact_center import Registration
from app.domain.errors import DomainError
from app.domain.integration_check import DELIVERY_TEST_EVENT, REGISTRATIONS_CHECK_EVENT
from app.domain.ports import Clock
from app.web.protection import check_limit, limiter

router = APIRouter(prefix="/admin", include_in_schema=False)

WEBHOOKS_ANCHOR = "webex-webhooks"
"""The id of the card's part *Webhooks*, so a confirmation scrolls to it."""


REGISTERED_DONE = {
    Registration.REGISTERED: "webex_webhooks_registered",
    Registration.UNTOUCHED: "webex_webhooks_registered",
    Registration.NOT_READY: "webex_webhooks_not_ready",
    Registration.REPLACED: "webex_webhooks_replaced",
    Registration.GONE: "webex_webhooks_gone",
    Registration.REFUSED: "webex_webhooks_refused",
    Registration.FAILED: "webex_webhooks_refused",
}
"""The confirmation after *Webhooks registreren*, by the worst of what it came to."""

ROTATED_DONE = {
    Registration.REGISTERED: "webex_secret_rotated",
    Registration.UNTOUCHED: "webex_secret_rotated",
    Registration.NOT_READY: "webex_secret_rotated_not_registered",
    Registration.REPLACED: "webex_secret_rotated_not_registered",
    Registration.GONE: "webex_secret_rotated_not_registered",
    Registration.REFUSED: "webex_secret_rotated_not_registered",
    Registration.FAILED: "webex_secret_rotated_not_registered",
}
"""The confirmation after a new secret: whether the video platform's webhooks were given it."""


def _back(org: str, done: str) -> Response:
    """Return to the card's part *Webhooks* with confirmation ``done``."""
    return forms.redirect_done(integrations_url(org), done, anchor=WEBHOOKS_ANCHOR)


def _webhooks(request: Request) -> OrganisationWebhooks | None:
    """Return what reaches the platforms for the organisations' own addresses, if wired."""
    wired: Integrations = request.app.state.integrations
    return wired.organisation_webhooks


async def _side(request: Request, org: str) -> WebhookSide | None:
    """Return the organisation's own webhook side; ``None`` without one."""
    organisation_id = await admin_service(request).organisation_id(org)
    webhooks = _webhooks(request)
    if organisation_id is None or webhooks is None:
        return None
    return await webhooks.side(organisation_id, org)


@router.post("/organisations/{org}/integrations/webex/webhooks")
async def register_webex_webhooks(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Register or update the organisation's own webhooks (*Webhooks registreren*, point 8).

    One set of the video platform's webhooks per host account of its groups with video, at its
    own address, given the current secret; for a ``webex_cc`` contact center its subscription is
    renewed (made anew before the old one at the same address is removed). Nothing at another
    address is touched.
    """
    try:
        outcome = await webex_service(request).register_webhooks(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "webex_refused")
    return _back(org, REGISTERED_DONE[outcome.outcome])


@router.post("/organisations/{org}/integrations/webex/webhook-secret")
async def rotate_webex_secret(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Make a new secret for the organisation's address; its webhooks are given it in place."""
    try:
        outcome = await webex_service(request).rotate_webhook_secret(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "webex_refused")
    return _back(org, ROTATED_DONE[outcome.outcome])


@router.post("/organisations/{org}/integrations/webex/inbound")
async def set_webex_inbound(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Pause or resume the organisation's address (ADR 0124 point 9), as the contact center's.

    The button's value says which state is wanted, so a stale page never toggles.
    """
    enabled = await forms.wanted_inbound(request, locale)
    try:
        await webex_service(request).set_inbound(context.principal, org, enabled=enabled)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "webex_refused")
    return _back(org, "contact_center_resumed" if enabled else "contact_center_paused")


@router.post("/organisations/{org}/integrations/webex/registrations-check")
@limiter.limit(check_limit)
async def check_webex_registrations(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """List the registrations at the organisation's platforms and classify them for its scope.

    Its own addresses are current or stale; another organisation's and the installation's are
    shown as another address and never touched. Without a connection nothing is listed.
    """
    side = await _side(request, org)
    if side is None:
        return _back(org, "webex_not_ready")
    clock: Clock = request.app.state.clock
    hosts = await webex_service(request).meeting_hosts(context.principal, org)
    listing = await check_registrations(
        side, hosts, ReportStore(request.app.state.engine), clock.now()
    )
    await record_check(
        request, context, REGISTRATIONS_CHECK_EVENT, listing.in_order, LISTED, organisation=org
    )
    return _back(org, "checked")


@router.post("/organisations/{org}/integrations/webex/delivery-test")
@limiter.limit(check_limit)
async def run_webex_delivery_test(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Send signed and wrongly signed test events to the organisation's own addresses.

    Through the gate, which records a verified test as a test (point 11). Without a secret
    there is nothing to test, and the last result stays as it is.
    """
    side = await _side(request, org)
    if side is None or not side.targets.can_test_delivery:
        return _back(org, "webex_not_ready")
    clock: Clock = request.app.state.clock
    deliveries = await run_delivery_test(
        request.app.state.http,
        side.targets,
        ReportStore(request.app.state.engine),
        clock.now(),
        name=side.health_report,
    )
    await record_check(
        request,
        context,
        DELIVERY_TEST_EVENT,
        deliveries_passed(deliveries),
        TESTED,
        organisation=org,
    )
    return _back(org, "checked")
