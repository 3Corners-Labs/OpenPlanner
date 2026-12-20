"""The Service App check: ``wxcc-check`` on the command line and the button on *Koppelingen*.

One function runs the probes of ``diagnostics`` with the region check behind them (ADR 0082
point 3), so the portal and the CLI show the same verdicts; the result is stored as the
report ``service_app_check`` for the integrations page. A report holds names, statuses,
verdicts and hints only: never a token, a secret or a response body.
"""

from datetime import datetime
from typing import Any

import httpx

from app.adapters.db.reports import ReportStore
from app.adapters.diagnostics import CheckResult, passed, probes, run_checks
from app.adapters.vendored_files import STATIC_VENDOR, FileTrust, VendoredFile
from app.adapters.webex_auth import WebexTokens
from app.adapters.wxcc_config import REGION_CHECK, region_check
from app.domain.guest_access import GUEST_FACT, GUEST_PROBE
from app.domain.integration_check import SERVICE_APP_REPORT
from app.domain.ports import Clock, IntegrationError

NOT_CONFIGURED = CheckResult(
    "token refresh",
    None,
    False,
    "Webex is not configured (WEBEX_CLIENT_ID, WEBEX_CLIENT_SECRET, WEBEX_REFRESH_TOKEN)",
)
"""The one line of a check without a Service App."""

SDK_FILE_CHECK = "Call page SDK file"
"""The name of the line that reports whether the call page may offer its SDK file."""

SDK_HINTS = {
    FileTrust.TRUSTED: "ok",
    FileTrust.NOT_PLACED: (
        "not placed: participants get the 'not available in this page' state after the device "
        "check; the image carries the file, so install the release image again "
        "(docs/runbook.md, the call page's SDK) or switch "
        "EMBEDDED_CALL_ENABLED off"
    ),
    FileTrust.NO_CHECKSUM: (
        "the manifest has no checksum of the pinned version: the call page does not offer the "
        "file; replace the file and its checksum together (docs/runbook.md)"
    ),
    FileTrust.DIFFERS: (
        "the file differs from the manifest's checksum: the call page does not offer it; "
        "install the release image again, which carries the file the manifest names "
        "(docs/runbook.md)"
    ),
}
"""What an operator reads for each verdict on the SDK file (no path, no hash)."""


def sdk_file_result(trust: FileTrust) -> CheckResult:
    """Return the check's line for the vendored SDK file's ``trust`` (ADR 0123 point 3)."""
    return CheckResult(
        SDK_FILE_CHECK, None, trust is FileTrust.TRUSTED, SDK_HINTS[trust], code=f"sdk.{trust}"
    )


async def service_app_check(
    http: httpx.AsyncClient,
    tokens: WebexTokens | None,
    webex_base_url: str,
    wxcc_base_url: str | None,
    clock: Clock,
    *,
    embedded_call_enabled: bool = False,
    sdk: VendoredFile | None = None,
) -> list[CheckResult]:
    """Run every probe, then the WxCC region check when the token works.

    With ``embedded_call_enabled`` the guest token probe is added and required (ADR 0123
    point 17), and so is the line for the vendored SDK file: whether the call page may offer it
    (placed, checksum of the pinned version, bytes equal to it; point 3). ``sdk`` is the file
    to judge (the application's own by default). Without the switch nothing is asked of the
    guest endpoint and the file is not judged.
    """
    if tokens is None:
        return [NOT_CONFIGURED, *_sdk_lines(embedded_call_enabled, sdk)]
    run = await run_checks(
        http,
        tokens,
        probes(webex_base_url, wxcc_base_url, guest=embedded_call_enabled),
        clock,
    )
    results = run.results
    if wxcc_base_url and run.token is not None:
        results = [*results, await _region_line(http, run.token, wxcc_base_url)]
    return [*results, *_sdk_lines(embedded_call_enabled, sdk)]


async def _region_line(http: httpx.AsyncClient, token: str, wxcc_base_url: str) -> CheckResult:
    """Return the WxCC region check's line, sent with the token the probes ended with.

    A WxCC host that cannot be reached fails the line, as it fails a probe.
    """
    try:
        return (await region_check(http, token, wxcc_base_url))[0]
    except IntegrationError as error:
        return CheckResult(
            REGION_CHECK,
            None,
            False,
            f"WxCC host {error.code}: check WXCC_API_BASE_URL and the network",
        )


def _sdk_lines(embedded_call_enabled: bool, sdk: VendoredFile | None) -> list[CheckResult]:
    """Return the SDK file's line, or none while the embedded call is off."""
    if not embedded_call_enabled:
        return []
    return [sdk_file_result((sdk or VendoredFile(STATIC_VENDOR / "webex")).trust())]


def report_body(results: list[CheckResult], wxcc_checked: bool) -> dict[str, Any]:
    """Return the report stored for the integrations page.

    Besides the lines it carries the typed fact ``GUEST_FACT`` (the guest probe's line is there
    and ok), so no reader has to find a line by its name.
    """
    return {
        "passed": passed(results),
        "wxcc": wxcc_checked,
        GUEST_FACT: any(r.name == GUEST_PROBE and r.ok for r in results),
        "results": [
            {
                "name": r.name,
                "status": r.status,
                "ok": r.ok,
                "required": r.required,
                "hint": r.hint,
            }
            for r in results
        ],
    }


def results_from_report(body: dict[str, Any]) -> list[CheckResult]:
    """Read the stored lines back; a malformed line is left out."""
    results = []
    for item in body.get("results", []):
        if not isinstance(item, dict) or "name" not in item:
            continue
        status = item.get("status")
        results.append(
            CheckResult(
                str(item["name"]),
                int(status) if isinstance(status, int) else None,
                bool(item.get("ok")),
                str(item.get("hint", "")),
                bool(item.get("required", True)),
            )
        )
    return results


async def store_service_app_check(
    reports: ReportStore,
    results: list[CheckResult],
    wxcc_checked: bool,
    now: datetime,
    *,
    name: str = SERVICE_APP_REPORT,
) -> None:
    """Keep the check's outcome for the integrations page.

    ``name`` is the installation's report by default; an organisation's own check keeps its
    own (``organisation_service_app_report``, ADR 0131).
    """
    await reports.put(name, report_body(results, wxcc_checked), now)


async def run_and_store_service_app_check(
    http: httpx.AsyncClient,
    tokens: WebexTokens | None,
    webex_base_url: str,
    wxcc_base_url: str | None,
    clock: Clock,
    reports: ReportStore,
    *,
    embedded_call_enabled: bool,
    name: str = SERVICE_APP_REPORT,
) -> bool:
    """Run the Service App check, keep its outcome under ``name`` and return whether it passed.

    The one run of platform *Koppelingen* (the installation's Service App, ADR 0082) and of an
    organisation's Webex card (its own, ADR 0131 point 10): the same probes, the guest token
    among them when the embedded call is on.
    """
    results = await service_app_check(
        http,
        tokens,
        webex_base_url,
        wxcc_base_url,
        clock,
        embedded_call_enabled=embedded_call_enabled,
    )
    await store_service_app_check(
        reports, results, wxcc_base_url is not None, clock.now(), name=name
    )
    return passed(results)
