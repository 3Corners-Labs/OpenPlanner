"""The admin pages' choices of the call (ADR 0123 steps 6a and 12), for the HTTP tests.

A stored Service App check with or without a minted guest, and readers of a select's options and
of the chosen one, shared by the service's settings form and the flow editor.
"""

from datetime import UTC, datetime

from app.adapters.db.reports import ReportStore
from app.adapters.diagnostics import CheckResult
from app.adapters.service_app_check import report_body
from app.domain.guest_access import GUEST_PROBE
from app.domain.integration_check import SERVICE_APP_REPORT
from tests.support.admin_site import Site

CHECKED_AT = datetime(2026, 1, 1, tzinfo=UTC)


async def store_check(site: Site, *, guest: bool | None, name: str = SERVICE_APP_REPORT) -> None:
    """Store a service-app check: with the guest line passed or failed, or without one.

    ``name`` is the installation's check by default, or an organisation's own (ADR 0131).
    """
    lines = [CheckResult("GET /meetings", 200, True, "")]
    if guest is not None:
        lines.append(CheckResult(GUEST_PROBE, 200 if guest else 403, guest, "scope"))
    await ReportStore(site.app.state.engine).put(
        name, report_body(lines, wxcc_checked=False), CHECKED_AT
    )


def _select(page: str, name: str) -> str:
    return page.split(f'name="{name}"', 1)[1].split("</select>", 1)[0]


def select_options(page: str, name: str) -> list[str]:
    """Return the values of the options of the select ``name``, in order."""
    return [part.split('"', 1)[0] for part in _select(page, name).split('<option value="')[1:]]


def selected_option(page: str, name: str) -> str:
    """Return the value of the chosen option of the select ``name``."""
    before = _select(page, name).split(" selected", 1)[0]
    return before.rsplit('<option value="', 1)[1].split('"', 1)[0]
