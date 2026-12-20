"""The *Proxy* sub-tab: the certificate source and the proxy's settings (ADR 0129 step 2).

Two blocks of *Platform › Advanced settings › Proxy* (``platform.settings.proxy``), built here so
``settings_routes`` keeps only the rendering of the sub-tabs:

- the certificate source of ADR 0070: the setting, the key on this host, the uploaded chain and
  a pending signing request (moved here from System status, which keeps the certificate check);
- the proxy's report (ADR 0129 point 3): what it applies of the portal's settings and why not,
  the host's trusted networks with the ones the portal stopped trusting, the timeouts with the
  host's ceiling, and the WAF's mode with the host's floor (step 4).

The timeouts and the WAF mode themselves are ordinary rows of the topic ``proxy``, rendered by
``settings_routes``.
"""

from dataclasses import dataclass

from fastapi import Request

from app.adapters.live_settings import LiveSettings
from app.adapters.settings_report import SettingState
from app.admin.audit_routes import LEVEL_LABELS
from app.admin.pages import admin_moment
from app.domain.audit import Level
from app.domain.errors import ErrorCode
from app.domain.own_certificate import SOURCE_KEY, SOURCES, OwnCertificate, SourceStatus
from app.domain.ports import ProxyLog
from app.domain.proxy_log import parse_lines
from app.domain.proxy_settings import (
    NETWORKS_KEY,
    PORTAL_KEYS,
    TIMEOUTS,
    WAF_KEY,
    Result,
    WafMode,
)
from app.domain.proxy_settings_service import ProxySettingsService
from app.domain.tls_source import CertificateSourceService
from app.web.locale import RequestLocale
from app.web.settings_labels import SETTING_LABELS

CERTIFICATE_FIELDS = ("chain", "key")
"""The files of the upload form."""
REMOVE_KEY = "tls_certificate"
"""The error key of the remove form (the upload's errors sit at ``chain`` or ``key``)."""
CSR_KEY = "tls_csr"
"""The error key of the request form."""
NETWORKS_FIELD = "trusted"
"""The checkboxes of the trusted-networks form: ``trusted-<n>`` per host entry, its value the
entry, ticked while trusted (a form carries one value per name)."""


@dataclass(frozen=True)
class UploadedView:
    """The own certificate uploaded in the portal, as the source form shows it (ADR 0070)."""

    fingerprint: str
    subject: str
    issuer: str
    names: str
    valid_until: str
    uploaded_at: str


@dataclass(frozen=True)
class SourceView:
    """The certificate source block: the setting, the key on this host, the chain, the forms.

    Attributes:
        applicable: Whether the bundled proxy runs; otherwise only a note is shown.
        source: The effective source (``acme`` or ``own``).
        choices: The sources to choose from.
        locked: Whether the environment locks the source (the host manages it).
        variable: The locking variable's name.
        editable: Whether the forms are shown (manage permission, not locked).
        uploaded: The stored chain, if any.
        key_missing: A chain is stored but its key is not on this host (restored elsewhere).
        pending_csr: A signing request waiting for its certificate, if any.
        removable: Whether the chain may be removed (not in use).
        errors: Refusals by field: the source, the chain, the key or the removal.
    """

    applicable: bool
    source: str
    choices: tuple[str, ...]
    locked: bool
    variable: str
    editable: bool
    uploaded: UploadedView | None
    key_missing: bool
    pending_csr: str | None
    removable: bool
    errors: dict[str, str]


@dataclass(frozen=True)
class NetworkRow:
    """One entry of the host's ``PROXY_TRUSTED_NETWORKS``, as the host wrote it."""

    entry: str
    trusted: bool


@dataclass(frozen=True)
class TimeoutRow:
    """One timeout: what the proxy applies and the longest the host allows."""

    label: str
    seconds: int
    host_max: int


@dataclass(frozen=True)
class ProxyView:
    """The proxy block: its report, the trusted networks and the timeouts.

    Attributes:
        applicable: Whether the bundled proxy runs; otherwise only a note is shown.
        reported: Whether the proxy wrote a report that could be read.
        chip: The tone of the finding (``success``, ``warning``, ``danger``).
        finding: What the proxy did with the portal's settings, in a sentence.
        written_at: When the proxy wrote its report.
        networks: The host's trusted networks, each trusted or not.
        networks_locked: Whether the host keeps the networks to itself (``PROXY_PORTAL_LOCKED``)
            or web's environment locks the setting.
        timeouts: Every timeout the proxy applies.
        editable: Whether the networks form is shown.
        error: A refusal of the networks form.
        protocol_networks: The load balancers whose PROXY protocol header is read (step 2b).
        waf: The WAF's mode and the host's floor in a sentence (step 4); empty for a proxy
            image without a WAF.
        held: The topic's setting keys the host keeps to itself (``PROXY_PORTAL_LOCKED``):
            their rows are shown without a form.
    """

    applicable: bool
    reported: bool
    chip: str
    finding: str
    written_at: str
    networks: list[NetworkRow]
    networks_locked: bool
    timeouts: list[TimeoutRow]
    editable: bool
    error: str | None
    protocol_networks: tuple[str, ...] = ()
    waf: str = ""
    held: frozenset[str] = frozenset()

    @property
    def timeouts_locked(self) -> bool:
        """Whether the host keeps the timeouts to itself."""
        return not self.held.isdisjoint(TIMEOUTS)

    @property
    def waf_locked(self) -> bool:
        """Whether the host keeps the WAF's mode to itself."""
        return WAF_KEY in self.held


_FINDINGS = {
    Result.APPLIED: ("success", "admin.proxy.finding.applied"),
    Result.NONE: ("success", "admin.proxy.finding.none"),
    Result.REFUSED: ("danger", "admin.proxy.finding.refused"),
    Result.RELOAD_FAILED: ("danger", "admin.proxy.finding.reload_failed"),
}
_LABEL_OF = {name: SETTING_LABELS[key] for key, name in TIMEOUTS.items()}
_WAF_LABELS = {
    WafMode.OFF: "admin.proxy.waf.mode.off",
    WafMode.DETECT: "admin.proxy.waf.mode.detect",
    WafMode.BLOCK: "admin.proxy.waf.mode.block",
}


async def certificate_source(request: Request) -> CertificateSourceService:
    """Return the certificate source service (ADR 0070), with the portal values reloaded first.

    A change in the portal applies to the processes within ten seconds; the service's rules
    (``own`` in use, the lock) must see it at once, so the reload happens here.
    """
    live: LiveSettings = request.app.state.live_settings
    await live.refresh()
    service: CertificateSourceService = request.app.state.certificate_source
    return service


async def source_view(
    request: Request,
    locale: RequestLocale,
    states: list[SettingState],
    *,
    manage: bool,
    errors: dict[str, str],
) -> SourceView:
    """Describe the certificate source block (ADR 0070) from the setting's state."""
    service = await certificate_source(request)
    state = next(s for s in states if s.spec.key == SOURCE_KEY)
    status = await service.status() if service.applicable() else SourceStatus(None, False, None)
    uploaded = status.uploaded
    keys = (SOURCE_KEY, REMOVE_KEY, CSR_KEY, *CERTIFICATE_FIELDS)
    return SourceView(
        service.applicable(),
        str(state.value),
        state.spec.choices,
        state.locked,
        state.spec.env,
        manage and not state.locked,
        None if uploaded is None else _uploaded_view(request, locale, uploaded),
        status.key_missing,
        status.pending_csr,
        uploaded is not None and state.value != SOURCES[1],
        {k: v for k, v in errors.items() if k in keys},
    )


def _uploaded_view(
    request: Request, locale: RequestLocale, uploaded: OwnCertificate
) -> UploadedView:
    """Write the uploaded certificate's public data for the page."""
    days = uploaded.certificate.days_left(request.app.state.clock.now())
    return UploadedView(
        uploaded.fingerprint_text(),
        uploaded.certificate.subject,
        uploaded.certificate.issuer,
        ", ".join(uploaded.certificate.names),
        f"{admin_moment(request, locale, uploaded.certificate.not_after)} "
        f"({locale.gettext('admin.settings.tls.days_left', days=days)})",
        admin_moment(request, locale, uploaded.uploaded_at),
    )


def proxy_view(
    request: Request,
    locale: RequestLocale,
    states: list[SettingState],
    *,
    manage: bool,
    errors: dict[str, str],
) -> ProxyView:
    """Describe the proxy block from the proxy's report and the networks setting's state."""
    _ = locale.gettext
    service: ProxySettingsService = request.app.state.proxy_settings
    state = service.state()
    report = state.report
    env_locked = next(s for s in states if s.spec.key == NETWORKS_KEY).locked
    error = errors.get(NETWORKS_KEY)
    if not state.applicable or report is None:
        finding = _("admin.proxy.finding.no_report") if state.applicable else ""
        return ProxyView(
            state.applicable, False, "warning", finding, "", [], env_locked, [], False, error
        )
    chip, key = _FINDINGS[report.result]
    finding = _(key, reason=report.reason)
    if state.pending:
        chip, finding = "warning", _("admin.proxy.finding.pending")
    networks_locked = env_locked or state.networks_refusal is ErrorCode.SETTING_LOCKED
    trusted = set(report.trusted_networks)
    waf = ""
    if report.waf_mode is not None and report.waf_floor is not None:
        waf = _(
            "admin.proxy.waf.applied",
            mode=_(_WAF_LABELS[report.waf_mode]),
            floor=_(_WAF_LABELS[report.waf_floor]),
        )
    return ProxyView(
        True,
        True,
        chip,
        finding,
        admin_moment(request, locale, report.written_at),
        [NetworkRow(entry, entry in trusted) for entry in report.host_networks],
        networks_locked,
        [TimeoutRow(_(_LABEL_OF[t.name]), t.seconds, t.host_max) for t in report.timeouts],
        manage and state.networks_refusal is None and not env_locked and bool(report.host_networks),
        error,
        report.protocol_networks,
        waf,
        frozenset(key for key in PORTAL_KEYS if key != NETWORKS_KEY and report.locks(key)),
    )


@dataclass(frozen=True)
class ProxyLineRow:
    """One of the proxy's latest log lines on System status (ADR 0129 step 3), masked.

    Attributes:
        at: When the proxy wrote it, in the viewer's time zone.
        level: Its level, in the viewer's language.
        chip: The chip's kind for that level.
        logger: The proxy's logger that wrote it.
        message: The masked message.
    """

    at: str
    level: str
    chip: str
    logger: str
    message: str


_CHIPS = {Level.WARNING: "warning", Level.ERROR: "danger", Level.CRITICAL: "danger"}


def proxy_lines(request: Request, locale: RequestLocale, count: int) -> list[ProxyLineRow] | None:
    """Return the proxy's latest ``count`` lines, newest first; ``None`` without a bundled proxy.

    The lines are masked as the worker masks them before they reach the logs: addresses become
    caller pseudonyms, paths and URLs are left out (``app.domain.proxy_log``).
    """
    if not request.app.state.settings.tls_proxy_bundled:
        return None
    source: ProxyLog = request.app.state.proxy_log
    pseudonyms = request.app.state.client_pseudonyms
    lines = parse_lines(source.tail(count), pseudonyms, request.app.state.clock.now())
    return [
        ProxyLineRow(
            admin_moment(request, locale, line.at),
            locale.gettext(LEVEL_LABELS[line.level]),
            _CHIPS.get(line.level, ""),
            line.logger,
            line.message,
        )
        for line in reversed(lines)
    ]
