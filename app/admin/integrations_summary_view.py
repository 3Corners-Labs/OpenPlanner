"""The read-only *Koppelingen* page of an organisation admin (ADR 0131 O2).

Whoever holds ``integrations.view`` but not ``integrations.manage`` gets this page at the same
address as the forms: for each service its state and what uses it, written as labels, and
nothing else. The server decides what the browser sees: this module never builds a form, an
address, a time of a check or a secret, and it asks the summary service, which reads one
organisation only. The catalogue keys are written out literally so the catalogue test can
check them.
"""

from fastapi import Request
from starlette.responses import HTMLResponse

from app.admin.authz import AdminContext
from app.admin.channel_fields import integrations_url
from app.admin.integration_views import CONNECTION_STATE_LABELS, SERVICE_LABELS, installation_of
from app.admin.pages import organisation_header
from app.admin.pages import page as _page
from app.domain.integration_overview import Service
from app.domain.integrations_summary import (
    IntegrationRow,
    IntegrationsSummary,
    IntegrationsSummaryService,
)
from app.i18n import BoundGettext
from app.web.locale import RequestLocale

LEAD_LABELS: dict[Service, str] = {
    Service.WEBEX: "admin.org_integrations.view.webex_lead",
    Service.CONTACT_CENTER: "admin.org_integrations.view.contact_center_lead",
    Service.EMAIL: "admin.org_integrations.view.email_lead",
    Service.SMS: "admin.org_integrations.view.sms_lead",
    Service.ALERT_BOT: "admin.org_integrations.view.alerts_lead",
}
"""The one-line explanation of each service; its heading and the states are those of platform
*Koppelingen* (``integration_views``), so the two pages say the same."""


def summary_service(request: Request) -> IntegrationsSummaryService:
    """Return the application's read-only integrations service (ADR 0131 O2)."""
    service: IntegrationsSummaryService = request.app.state.integrations_summary_service
    return service


def _row(row: IntegrationRow, _: BoundGettext) -> dict[str, object]:
    """Return one service as the template shows it: labels, tone and the groups with a link."""
    state, tone = CONNECTION_STATE_LABELS[row.state]
    return {
        "key": row.service.value,
        "title": _(SERVICE_LABELS[row.service]),
        "lead": _(LEAD_LABELS[row.service]),
        "state": _(state),
        "tone": tone,
        "groups": [
            {"name": g.name, "href": f"/admin/groups/{g.slug}/settings"} for g in row.groups
        ],
    }


def view_of(summary: IntegrationsSummary, _: BoundGettext) -> list[dict[str, object]]:
    """Return the rows of ``summary`` for the template."""
    return [_row(row, _) for row in summary.rows]


async def summary_page(
    request: Request, locale: RequestLocale, context: AdminContext, org: str
) -> HTMLResponse:
    """Render the read-only page of organisation ``org``.

    Raises:
        DomainError: ``not_permitted`` or ``organisation_not_found``.
    """
    summary = await summary_service(request).summary(
        context.principal, org, installation_of(request)
    )
    organisation = summary.organisation
    return _page(
        request,
        locale,
        "admin/organisation_integrations_view.html",
        context.principal,
        {
            "organisation": organisation,
            "base": integrations_url(org),
            "org_header": organisation_header(
                request, locale, context.principal, organisation.name, organisation.slug
            ),
            "services": view_of(summary, locale.gettext),
        },
    )
