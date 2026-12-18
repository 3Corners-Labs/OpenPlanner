"""The "Koppeling controleren" button of a group (verify button for its integration chain).

    POST /admin/groups/{slug}/check   group.edit (fresh)   run the check, then back to settings
    POST /admin/integrations/service-app-check   integrations.manage (fresh)
                                      the probes of ``wxcc-check``, then back to Koppelingen
    POST /admin/integrations/registrations-check integrations.manage (fresh)
                                      what ``webhooks-list`` lists, then back to Koppelingen
    POST /admin/integrations/delivery-test       integrations.manage (fresh)
                                      what ``webhooks-health`` sends, then back to Koppelingen

The group check reads Webex and WxCC, creates a probe meeting and a probe work item (ADR
0065, 0082) and sends signed test events to our own webhook endpoints; the latest result is
shown on the group's settings page (``check_view``). The Service App check (ADR 0082 point
3) makes every kind of call OpenPlanner makes, harmlessly, and stores its verdicts for the
integrations page. The registration check and the delivery test run the code of
``webhooks-list`` and ``webhooks-health`` (``app.adapters.webhook_checks``), so nobody has to
open a shell in the web container to see whether the platforms can reach this installation.
Platforms can be slow, so every button is limited per address.

All write nothing but their own report, so they are ``maintenance_safe``: during
maintenance the superuser can still check a repaired integration (ADR 0038).
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import RedirectResponse, Response

from app.adapters.db.reports import ReportStore
from app.adapters.integrations import Integrations
from app.adapters.service_app_check import service_app_check, store_service_app_check
from app.adapters.webex_auth import AuthorizedClient
from app.adapters.webhook_checks import (
    can_list_registrations,
    check_registrations,
    run_delivery_test,
    video_hosts,
    webhook_targets,
)
from app.adapters.webhook_selftest import Outcome, deliveries_passed
from app.admin.authz import AdminContext, RequirePermission, admin_service
from app.admin.forms import raise_refusal, redirect_done
from app.admin.integration_views import OUTCOME_LABELS
from app.admin.pages import SameOrigin, admin_moment
from app.domain.audit import Outcome as AuditOutcome
from app.domain.authorization import Permission
from app.domain.checks import Finding, GroupCheck
from app.domain.errors import DomainError
from app.domain.integration_check import (
    DELIVERY_TEST_EVENT,
    REGISTRATIONS_CHECK_EVENT,
    SERVICE_APP_CHECK_EVENT,
    IntegrationCheckService,
)
from app.domain.ports import Clock
from app.i18n import BoundGettext
from app.web.check_labels import (
    AREA_LABELS,
    FINDING_HELP,
    FINDING_LABELS,
    STATUS_LABELS,
    UNKNOWN_FINDING,
)
from app.web.help import HELP_PATH
from app.web.locale import RequestLocale
from app.web.protection import check_limit, limiter

router = APIRouter(prefix="/admin", include_in_schema=False)

TESTED = ("passed", "failed")
"""Audit reasons of the Service App check and the delivery test: passed, or not."""
LISTED = ("current", "attention")
"""Audit reasons of the registration check: all current, or something stale or missing."""

Edit = Annotated[
    AdminContext,
    Depends(
        RequirePermission(
            Permission.GROUP_EDIT, group_param="slug", fresh=True, maintenance_safe=True
        )
    ),
]
Manage = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.INTEGRATIONS_MANAGE, fresh=True, maintenance_safe=True)),
]


@dataclass(frozen=True)
class FindingRow:
    """One finding as the page shows it."""

    status: str
    tone: str
    text: str
    help: str | None = None


@dataclass(frozen=True)
class AreaRows:
    """The findings of one part of the chain."""

    label: str
    rows: list[FindingRow]


@dataclass(frozen=True)
class CheckView:
    """The latest check: when, overall status and the findings per area."""

    at: str
    status: str
    tone: str
    areas: list[AreaRows]


def check_service(request: Request) -> IntegrationCheckService:
    """Return the application's integration check service."""
    service: IntegrationCheckService = request.app.state.integration_check_service
    return service


def _view(request: Request, locale: RequestLocale, check: GroupCheck) -> CheckView:
    """Translate a stored check for the page."""
    _ = locale.gettext
    areas: dict[str, list[FindingRow]] = {}
    for finding in check.findings:
        status_key, tone = STATUS_LABELS[finding.status]
        text = _finding_text(finding, _)
        areas.setdefault(_(AREA_LABELS[finding.area]), []).append(
            FindingRow(_(status_key), tone, text, _help_link(finding.code))
        )
    status_key, tone = STATUS_LABELS[check.overall]
    return CheckView(
        at=admin_moment(request, locale, check.checked_at),
        status=_(status_key),
        tone=tone,
        areas=[AreaRows(label, rows) for label, rows in areas.items()],
    )


def _help_link(code: str) -> str | None:
    """Return the manual section that explains how to fix a finding, if there is one."""
    target = FINDING_HELP.get(code)
    return f"{HELP_PATH}/{target[0]}#field-{target[1]}" if target else None


def _finding_text(finding: Finding, _: BoundGettext) -> str:
    """Return the translated sentence of a finding; delivery outcomes are translated too."""
    params = dict(finding.params)
    if "outcome" in params:
        try:
            params["outcome"] = _(OUTCOME_LABELS[Outcome(params["outcome"])])
        except ValueError:
            pass  # an outcome code from a newer version: shown as it is
    key = FINDING_LABELS.get(finding.code)
    if key:
        try:
            return _(key, **params)
        except KeyError:
            pass  # stored by another version without a value the text needs
    return _(UNKNOWN_FINDING, code=finding.code)


async def check_view(
    request: Request, locale: RequestLocale, context: AdminContext
) -> CheckView | None:
    """Return the latest check of the context's group for its settings page, if any."""
    check = await check_service(request).last(context.principal, context.group.group.slug)
    return _view(request, locale, check) if check else None


@router.post("/groups/{slug}/check")
@limiter.limit(check_limit)
async def run_check(request: Request, slug: str, _: SameOrigin, context: Edit) -> Response:
    """Check the group's Webex, WxCC and webhook configuration now."""
    try:
        await check_service(request).run(context.principal, slug)
    except DomainError as error:
        raise_refusal(error)
        raise
    return redirect_done(f"/admin/groups/{slug}/settings", "checked", anchor="check")


@router.post("/integrations/service-app-check")
@limiter.limit(check_limit)
async def run_service_app_check(request: Request, _: SameOrigin, context: Manage) -> Response:
    """Run the probes of ``wxcc-check`` with the Service App's tokens and keep the verdicts."""
    settings = request.app.state.settings
    wired: Integrations = request.app.state.integrations
    clock: Clock = request.app.state.clock
    wxcc = settings.wxcc_api_base_url if wired.dispatchers else None
    results = await service_app_check(
        request.app.state.http,
        wired.tokens,
        settings.webex_api_base_url,
        wxcc,
        clock,
        embedded_call_enabled=settings.embedded_call_enabled,
    )
    await store_service_app_check(
        ReportStore(request.app.state.engine), results, wxcc is not None, clock.now()
    )
    ok = all(r.ok or not r.required for r in results)
    await _recorded(request, context, SERVICE_APP_CHECK_EVENT, ok, TESTED)
    return redirect_done("/admin/integrations", "checked", anchor="service-app")


async def _recorded(
    request: Request, context: AdminContext, event: str, ok: bool, reasons: tuple[str, str]
) -> None:
    """Audit a check of *Koppelingen*: ``reasons`` is the reason when it passed, and when not."""
    await admin_service(request).record(
        context.principal.subject,
        event,
        AuditOutcome.SUCCESS if ok else AuditOutcome.FAILURE,
        reasons[0] if ok else reasons[1],
    )


@router.post("/integrations/registrations-check")
@limiter.limit(check_limit)
async def run_registrations_check(request: Request, _: SameOrigin, context: Manage) -> Response:
    """List every webhook and subscription at Webex and WxCC and keep the classification.

    Without the Service App or the Webex webhook secret there is nothing to list: the page
    says so instead of offering the button, and a post returns to it without running.
    """
    wired: Integrations = request.app.state.integrations
    targets = webhook_targets(request.app.state.settings)
    if not can_list_registrations(wired.tokens, targets):
        return RedirectResponse("/admin/integrations#registrations", status_code=303)
    clock: Clock = request.app.state.clock
    groups = await admin_service(request).groups(context.principal, Permission.INTEGRATIONS_MANAGE)
    listing = await check_registrations(
        AuthorizedClient(request.app.state.http, wired.tokens),
        targets,
        video_hosts(summary.group for summary in groups),
        ReportStore(request.app.state.engine),
        clock.now(),
    )
    await _recorded(request, context, REGISTRATIONS_CHECK_EVENT, listing.in_order, LISTED)
    return redirect_done("/admin/integrations", "checked", anchor="registrations")


@router.post("/integrations/delivery-test")
@limiter.limit(check_limit)
async def run_delivery_self_test(request: Request, _: SameOrigin, context: Manage) -> Response:
    """Send signed and unsigned test events through the public webhook address and keep them.

    Without a webhook secret both addresses are disabled and there is nothing to test; the
    last result stays as it is.
    """
    targets = webhook_targets(request.app.state.settings)
    if targets.webex_secret is None and targets.wxcc_secret is None:
        return RedirectResponse("/admin/integrations#delivery", status_code=303)
    clock: Clock = request.app.state.clock
    deliveries = await run_delivery_test(
        request.app.state.http, targets, ReportStore(request.app.state.engine), clock.now()
    )
    await _recorded(request, context, DELIVERY_TEST_EVENT, deliveries_passed(deliveries), TESTED)
    return redirect_done("/admin/integrations", "checked", anchor="delivery")
