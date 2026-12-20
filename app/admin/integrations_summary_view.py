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
from app.admin.pages import organisation_header
from app.admin.pages import page as _page
from app.domain.integrations_summary import (
    IntegrationKind,
    IntegrationRow,
    IntegrationsSummary,
    IntegrationsSummaryService,
    IntegrationState,
)
from app.i18n import BoundGettext
from app.web.locale import RequestLocale

SERVICE_LABELS: dict[IntegrationKind, tuple[str, str]] = {
    IntegrationKind.WEBEX: ("admin.webex.title", "admin.org_integrations.view.webex_lead"),
    IntegrationKind.CONTACT_CENTER: (
        "admin.channels.cc_title",
        "admin.org_integrations.view.contact_center_lead",
    ),
    IntegrationKind.EMAIL: ("admin.channels.email", "admin.org_integrations.view.email_lead"),
    IntegrationKind.SMS: ("admin.channels.sms", "admin.org_integrations.view.sms_lead"),
    IntegrationKind.ALERTS: (
        "admin.alerts.targets.title",
        "admin.org_integrations.view.alerts_lead",
    ),
}
"""The heading and the one-line explanation of each service."""

STATE_LABELS: dict[IntegrationState, tuple[str, str]] = {
    IntegrationState.OWN: ("admin.webex.state.own", "success"),
    IntegrationState.INCOMPLETE: ("admin.webex.state.incomplete", "warning"),
    IntegrationState.DEFAULT: ("admin.org_integrations.view.state.default", ""),
    IntegrationState.UNUSED: ("admin.webex.state.unused", ""),
}
"""The written label of each state and the chip's tone; the label is the signal, not the colour."""


def summary_service(request: Request) -> IntegrationsSummaryService:
    """Return the application's read-only integrations service (ADR 0131 O2)."""
    service: IntegrationsSummaryService = request.app.state.integrations_summary_service
    return service


def _row(row: IntegrationRow, _: BoundGettext) -> dict[str, object]:
    """Return one service as the template shows it: labels, tone and the groups with a link."""
    heading, lead = SERVICE_LABELS[row.service]
    state, tone = STATE_LABELS[row.state]
    return {
        "key": row.service.value,
        "title": _(heading),
        "lead": _(lead),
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
    wired = request.app.state.integrations
    summary = await summary_service(request).summary(
        context.principal,
        org,
        installation_webex=wired.tokens is not None,
        installation_mail=bool(request.app.state.settings.smtp_host),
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
