"""What the integrations page shows of the last webhook checks.

``webhooks-list``, ``webhooks-reset`` and ``webhooks-health`` and the buttons of *Koppelingen*
(``app.admin.check_routes``) store their results (``ReportStore``); this module turns them into
rows with translated labels. The catalogue keys are written out literally so the catalogue test
can check them. Cleaning up stays on the command line (runbook, *Webex meetings and Webex
Contact Center* step 8): the page offers no destructive action. The health card
shows the connection health and each platform's last verified webhook (ADR 0082). The overview
gives each organisation one row with the state of each of its services, in words (ADR 0131
point 12).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from starlette.requests import Request

from app.adapters.db.reports import StoredReport
from app.adapters.integrations import Integrations
from app.adapters.registrations import Reason, State, listing_from_report
from app.adapters.service_app_check import results_from_report
from app.adapters.webhook_selftest import Outcome, deliveries_from_report
from app.domain.connection_health import HealthEntry, HealthState, InboundEvent, Platform
from app.domain.integration_overview import Installation, OrganisationRow, Service
from app.domain.webex_connection import ConnectionState

STATE_LABELS: dict[State, tuple[str, str]] = {
    State.CURRENT: ("admin.integrations.state.current", "success"),
    State.STALE: ("admin.integrations.state.stale", "warning"),
    State.FOREIGN: ("admin.integrations.state.foreign", ""),
}
"""Label key and chip tone per state."""

REASON_LABELS: dict[Reason, str] = {
    Reason.NONE: "",
    Reason.FOREIGN: "admin.integrations.reason.foreign",
    Reason.OTHER_ADDRESS: "admin.integrations.reason.other_address",
    Reason.OTHER_TARGET: "admin.integrations.reason.other_target",
    Reason.UNFILTERED: "admin.integrations.reason.unfiltered",
    Reason.UNKNOWN_HOST: "admin.integrations.reason.unknown_host",
    Reason.UNUSED_EVENT: "admin.integrations.reason.unused_event",
    Reason.INACTIVE: "admin.integrations.reason.inactive",
    Reason.DUPLICATE: "admin.integrations.reason.duplicate",
}

SECRET_LABELS: dict[bool | None, str] = {
    True: "admin.integrations.secret.yes",
    False: "admin.integrations.secret.no",
    None: "admin.integrations.secret.unknown",
}

OUTCOME_LABELS: dict[Outcome, str] = {
    Outcome.DELIVERED: "admin.integrations.outcome.delivered",
    Outcome.REFUSED: "admin.integrations.outcome.refused",
    Outcome.SIGNATURE_REFUSED: "admin.integrations.outcome.signature_refused",
    Outcome.UNSIGNED_ACCEPTED: "admin.integrations.outcome.unsigned_accepted",
    Outcome.NOT_FOUND: "admin.integrations.outcome.not_found",
    Outcome.NETWORK_REFUSED: "admin.integrations.outcome.network_refused",
    Outcome.PORTAL_REFUSES: "admin.integrations.outcome.portal_refuses",
    Outcome.PORTAL_SERVES: "admin.integrations.outcome.portal_serves",
    Outcome.RATE_LIMITED: "admin.integrations.outcome.rate_limited",
    Outcome.PROXY_ERROR: "admin.integrations.outcome.proxy_error",
    Outcome.UNREACHABLE: "admin.integrations.outcome.unreachable",
    Outcome.UNEXPECTED: "admin.integrations.outcome.unexpected",
}


@dataclass(frozen=True)
class RegistrationRow:
    """One registration as the page shows it."""

    platform: str
    label: str
    target: str
    filter: str
    status: str
    secret: str
    state: str
    tone: str
    reason: str


@dataclass(frozen=True)
class DeliveryRow:
    """One test delivery as the page shows it."""

    endpoint: str
    kind: str
    status: str
    outcome: str
    ok: bool
    seen: str = ""
    """What the application says it saw the call come from, worded; empty without one."""


@dataclass(frozen=True)
class ProbeRow:
    """One probe of the Service App check as the page shows it (ADR 0082 point 3)."""

    name: str
    status: str
    verdict: str
    tone: str
    hint: str


@dataclass(frozen=True)
class ServiceAppReport:
    """The last Service App check as a card shows it: when, whether it passed, and each probe.

    Attributes:
        checked_at: When it ran, written for the reader; ``None``: not run yet.
        passed: Whether every required probe succeeded.
        probes: One row per probe.
    """

    checked_at: str | None = None
    passed: bool = False
    probes: list[ProbeRow] = field(default_factory=list)


def service_app_report(
    report: StoredReport | None, _: Callable[..., str], moment: Callable[[datetime], str]
) -> ServiceAppReport:
    """Return the card's view of a stored Service App check.

    The installation's, on platform *Koppelingen*, or an organisation's own (ADR 0131).
    """
    if report is None:
        return ServiceAppReport()
    return ServiceAppReport(
        moment(report.checked_at), bool(report.body.get("passed")), probe_rows(report, _)
    )


@dataclass(frozen=True)
class CheckView:
    """The last listing, delivery test and Service App check; ``None`` times mean no run yet."""

    listed_at: str | None
    listed_base: str
    registrations: list[RegistrationRow]
    missing: list[str]
    failed: list[str]
    tested_at: str | None
    tested_base: str
    deliveries: list[DeliveryRow]
    service_app: ServiceAppReport = field(default_factory=ServiceAppReport)


def probe_rows(report: StoredReport | None, _: Callable[..., str]) -> list[ProbeRow]:
    """Turn the stored Service App check into rows; a secondary probe that fails warns."""
    rows = []
    for result in results_from_report(report.body) if report else []:
        if result.ok:
            verdict, tone = "admin.integrations.verdict.ok", "success"
        elif result.required:
            verdict, tone = "admin.integrations.verdict.fail", "danger"
        else:
            verdict, tone = "admin.integrations.verdict.warn", "warning"
        rows.append(ProbeRow(result.name, str(result.status or "–"), _(verdict), tone, result.hint))
    return rows


def check_view(
    listed: StoredReport | None,
    tested: StoredReport | None,
    _: Callable[..., str],
    moment: Callable[[datetime], str],
    service_app: StoredReport | None = None,
) -> CheckView:
    """Build the view from the stored reports with ``_`` (gettext) and ``moment`` (dates)."""
    listing = listing_from_report(listed.body) if listed else None
    deliveries = deliveries_from_report(tested.body) if tested else []
    rows = [
        RegistrationRow(
            platform=r.platform,
            label=r.label,
            target=r.target,
            filter=r.filter,
            status=r.status,
            secret=_(SECRET_LABELS[r.secret]),
            state=_(STATE_LABELS[r.state][0]),
            tone=STATE_LABELS[r.state][1],
            reason=_(REASON_LABELS[r.reason]) if REASON_LABELS[r.reason] else "",
        )
        for r in (listing.registrations if listing else [])
    ]
    return CheckView(
        listed_at=moment(listed.checked_at) if listed else None,
        listed_base=str(listed.body.get("base", "")) if listed else "",
        registrations=rows,
        missing=listing.missing if listing else [],
        failed=[
            _("admin.integrations.listing_failed", platform=e.platform, code=e.code)
            for e in (listing.errors if listing else [])
        ],
        tested_at=moment(tested.checked_at) if tested else None,
        tested_base=str(tested.body.get("base", "")) if tested else "",
        deliveries=[
            DeliveryRow(
                endpoint=d.address,
                kind=_(
                    "admin.integrations.delivery.signed"
                    if d.signed
                    else "admin.integrations.delivery.unsigned"
                ),
                status=str(d.status or "–"),
                outcome=_(OUTCOME_LABELS[d.outcome]),
                ok=d.ok,
                seen=_("admin.integrations.delivery.seen", address=d.seen) if d.seen else "",
            )
            for d in deliveries
        ],
        service_app=service_app_report(service_app, _, moment),
    )


HEALTH_LABELS: dict[HealthState, tuple[str, str]] = {
    HealthState.OK: ("admin.integrations.health.ok", "success"),
    HealthState.UNKNOWN: ("admin.integrations.health.unknown", ""),
    HealthState.DEGRADED: ("admin.integrations.health.degraded", "warning"),
    HealthState.DOWN: ("admin.integrations.health.down", "danger"),
}
"""Label key and chip tone per health state (ADR 0082 point 7); the label is always shown."""

PLATFORM_LABELS: dict[Platform, str] = {
    Platform.WEBEX: "admin.integrations.platform.webex",
    Platform.WXCC: "admin.integrations.platform.wxcc",
}


@dataclass(frozen=True)
class HealthRow:
    """One connection's health on *Koppelingen*: who, which platform, state, since, counts."""

    organisation: str
    platform: str
    state: str
    tone: str
    since: str
    requests: int
    failures: int
    paused: bool = False


@dataclass(frozen=True)
class PausedRow:
    """An organisation whose contact-center address is paused (ADR 0124 point 9).

    Attributes:
        organisation: Its slug.
        dropped: Verified events this web process dropped while it was paused, in the window.
    """

    organisation: str
    dropped: int


@dataclass(frozen=True)
class InboundRow:
    """One platform's last verified webhook: when, which event, what came of it."""

    platform: str
    at: str
    kind: str
    outcome: str


@dataclass(frozen=True)
class HealthView:
    """The health card of *Koppelingen* (ADR 0082 points 5 and 7)."""

    rows: list[HealthRow]
    inbound: list[InboundRow]
    paused: list[PausedRow] = field(default_factory=list)


def health_view(
    entries: tuple[HealthEntry, ...],
    inbound: tuple[InboundEvent, ...],
    gettext: Callable[..., str],
    moment: Callable[[datetime], str],
    organisations: Callable[[str | None], bool],
    paused: Mapping[tuple[Platform, str], int] | None = None,
) -> HealthView:
    """Return the health rows the reader may see (``organisations``) and the last webhooks.

    Args:
        entries: The stored health of every connection.
        inbound: Each platform's last verified webhook.
        gettext: The request's translator.
        moment: Writes a time in the reader's zone.
        organisations: Whether the reader may see an organisation's rows.
        paused: The paused addresses by platform and organisation, with the events the gate
            dropped at each (ADR 0124 point 9). A paused address is shown as paused: its
            platform's last event stands still while it lasts, which is not health.
    """
    paused = paused or {}
    rows = [
        HealthRow(
            entry.organisation or gettext("admin.integrations.health.platform_wide"),
            gettext(PLATFORM_LABELS[entry.platform]),
            gettext(HEALTH_LABELS[entry.state][0]),
            HEALTH_LABELS[entry.state][1],
            moment(entry.since),
            entry.requests,
            entry.failures,
            (entry.platform, entry.organisation or "") in paused,
        )
        for entry in entries
        if organisations(entry.organisation)
    ]
    return HealthView(
        rows,
        [
            InboundRow(gettext(PLATFORM_LABELS[e.platform]), moment(e.at), e.kind, e.outcome)
            for e in inbound
        ],
        [
            PausedRow(slug, dropped)
            for (_, slug), dropped in sorted(paused.items(), key=lambda p: p[0][1])
        ],
    )


def worst_health(entries: tuple[HealthEntry, ...], platform: Platform) -> HealthState | None:
    """Return the worst state of ``platform`` over every organisation, ``None`` without any."""
    states = [e.state for e in entries if e.platform is platform]
    return max(states, key=lambda state: state.severity) if states else None


CONNECTION_STATE_LABELS: dict[ConnectionState, tuple[str, str]] = {
    ConnectionState.OWN: ("admin.webex.state.own", "success"),
    ConnectionState.INCOMPLETE: ("admin.webex.state.incomplete", "warning"),
    ConnectionState.INSTALLATION: ("admin.integrations.overview.installation", ""),
    ConnectionState.FALLBACK: ("admin.integrations.overview.fallback", ""),
    ConnectionState.UNUSED: ("admin.webex.state.unused", ""),
}
"""Label key and chip tone per state (ADR 0131 point 10): the organisation's cards and the
platform's overview use this one table; the label is the signal, not the colour."""


def installation_of(request: Request) -> Installation:
    """Return what the installation itself has to fall back to, from the live wiring.

    The one place that reads it for the cards and the overview: a Service App when the
    installation has Webex tokens, a dispatcher of its own, and the fallback mail server.
    """
    wired: Integrations = request.app.state.integrations
    return Installation(
        service_app=wired.tokens is not None,
        contact_center=bool(wired.dispatchers),
        mail=bool(request.app.state.settings.smtp_host),
    )


SERVICE_LABELS: dict[Service, str] = {
    Service.WEBEX: "admin.integrations.overview.webex",
    Service.CONTACT_CENTER: "admin.channels.cc_title",
    Service.EMAIL: "admin.channels.email",
    Service.SMS: "admin.channels.sms",
    Service.ALERT_BOT: "admin.alerts.bot.title",
}
"""The column heading of each service, in the order of ``Service``."""


@dataclass(frozen=True)
class StateCell:
    """One service's state in the overview: its words and the chip's tone."""

    label: str
    tone: str


@dataclass(frozen=True)
class OverviewRow:
    """One organisation in the overview: its name, its slug for the link, a cell per service."""

    name: str
    slug: str
    cells: list[StateCell]


@dataclass(frozen=True)
class OverviewView:
    """The overview card of platform *Koppelingen* (ADR 0131 point 12)."""

    services: list[str]
    rows: list[OverviewRow]


def overview_view(rows: list[OrganisationRow], gettext: Callable[..., str]) -> OverviewView:
    """Return the overview with translated headings and labels, a column per ``Service``."""

    def cell(state: ConnectionState) -> StateCell:
        key, tone = CONNECTION_STATE_LABELS[state]
        return StateCell(gettext(key), tone)

    return OverviewView(
        [gettext(SERVICE_LABELS[service]) for service in Service],
        [
            OverviewRow(
                row.organisation.name,
                row.organisation.slug,
                [cell(row.states[service]) for service in Service],
            )
            for row in rows
        ],
    )
