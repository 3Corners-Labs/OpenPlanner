"""The bundled proxy's settings from the portal, and what the proxy reports back (ADR 0129 step 2).

::

    portal values ─► ``render_document`` ─► text on the shared volume (``ProxyVolume``)
                                           ─► the proxy's watcher: floors, locks, reload
    the proxy's report ─► ``read_report`` ─► ``ProxyReport`` for the portal's *Proxy* sub-tab

The superuser edits structured fields only, never a Caddyfile (ADR 0129 point 3, as admins never
edit templates, ADR 0009). The proxy reads the document, keeps every value within the floor that
the host's ``proxy.env`` sets, ignores what the host locks, and reloads; when the document is
refused or the reload fails it keeps the last good configuration and says so in its report. The
portal can therefore only tighten what the host allows:

- **trusted networks**: the host's ``PROXY_TRUSTED_NETWORKS`` is the widest trust there is; the
  portal names entries of it the proxy stops trusting (``proxy_untrusted_networks``), never one
  it adds. Entries are compared as the host wrote them, so only the host's own spelling matches.
- **timeouts**: the host's ``PROXY_MAX_*_SECONDS`` is the longest a timeout may be; a portal
  value is used only when it is shorter.
- **WAF mode** (step 4): the host's ``PROXY_MIN_WAF_MODE`` is the floor; the portal can raise detect
  to block, never lower a mode, so ``off`` is no value it can choose.

The document and the report are plain ``key=value`` lines, because the proxy's entrypoint reads
and writes them in POSIX shell without a JSON tool. A report that cannot be read is never taken
for a proxy that applied nothing: it is ``None``, and the page says the report is unreadable.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.domain.errors import DomainError
from app.domain.networks import networks_of

DOCUMENT_NAME = "proxy-settings"
"""The document's file name on the volume web writes and the proxy reads (``portal-certs``)."""

REPORT_NAME = "state"
"""The report's file name on the volume the proxy writes and web reads (``proxy-status``)."""

DOCUMENT_VERSION = 1
"""The document's format; the proxy refuses another one and keeps what it had."""

NETWORKS_KEY = "proxy_untrusted_networks"
"""The setting that names the host's trusted networks the proxy stops trusting."""

MAX_NETWORKS = 32
"""The most entries ``PROXY_TRUSTED_NETWORKS`` holds (ADR 0129 point 2), so the most the portal
can name; a fixed rule, as for the source networks of ADR 0124."""

TIMEOUTS: Mapping[str, str] = {
    "proxy_read_header_timeout_seconds": "read_header_timeout",
    "proxy_read_body_timeout_seconds": "read_body_timeout",
    "proxy_write_timeout_seconds": "write_timeout",
    "proxy_idle_timeout_seconds": "idle_timeout",
}
"""Each timeout setting and its name in the document and the report."""

WAF_KEY = "proxy_waf_mode"
"""The setting that raises the WAF's mode above the host's floor (ADR 0129 step 4)."""

WAF_NAME = "waf_mode"
"""The WAF mode's name in the document and the report."""

PORTAL_KEYS = (NETWORKS_KEY, *TIMEOUTS, WAF_KEY)
"""Every setting the document carries, in its order."""

LOCK_NETWORKS = "networks"
"""What ``PROXY_PORTAL_LOCKED`` names to keep the trusted networks the host's alone."""

LOCK_TIMEOUTS = "timeouts"
"""What ``PROXY_PORTAL_LOCKED`` names to keep the timeouts the host's alone."""

LOCK_WAF = "waf"
"""What ``PROXY_PORTAL_LOCKED`` names to keep the WAF's mode the host's alone."""

LOCKS_OF: Mapping[str, str] = {
    NETWORKS_KEY: LOCK_NETWORKS,
    **dict.fromkeys(TIMEOUTS, LOCK_TIMEOUTS),
    WAF_KEY: LOCK_WAF,
}
"""The lock that governs each setting."""


class WafMode(StrEnum):
    """The bundled proxy's WAF mode (ADR 0129 point 5), weakest first."""

    OFF = "off"
    """No WAF: the image's Coraza is not loaded."""
    DETECT = "detect"
    """Findings are logged; no request is refused."""
    BLOCK = "block"
    """A request whose anomaly score reaches the threshold is refused (403)."""


PORTAL_WAF_MODES = (WafMode.DETECT.value, WafMode.BLOCK.value)
"""The modes the portal can choose: a protection is never switched off from it (ADR 0042)."""


class Result(StrEnum):
    """What the proxy did with the document it saw last."""

    APPLIED = "applied"
    """It runs with that document."""
    REFUSED = "refused"
    """The document broke a rule of the proxy (``reason`` names the line); the last good stays."""
    RELOAD_FAILED = "reload_failed"
    """Caddy refused the configuration; the last good stays."""
    NONE = "none"
    """There was no document: the proxy runs with the host's settings."""


@dataclass(frozen=True)
class Timeout:
    """One timeout as the proxy applies it.

    Attributes:
        name: Its name in the document (``read_header_timeout``).
        seconds: What the proxy applies now.
        host_max: The longest the host allows (``PROXY_MAX_*_SECONDS``).
    """

    name: str
    seconds: int
    host_max: int


@dataclass(frozen=True)
class ProxyReport:
    """What the proxy wrote after its last start or reload.

    Attributes:
        written_at: When it wrote this.
        result: What it did with the document it saw last.
        reason: For a refusal, the document line it refused; empty otherwise.
        seen: The serial of the document it saw last (empty: none).
        applied: The serial of the document it runs with (empty: none, the host's settings).
        host_networks: ``PROXY_TRUSTED_NETWORKS`` as the host wrote it.
        trusted_networks: The networks it trusts now.
        locked: What the host keeps to itself (``networks``, ``timeouts``).
        timeouts: Every timeout it applies, with the host's ceiling.
        protocol_networks: ``PROXY_PROTOCOL_NETWORKS``: the load balancers at layer 4 whose
            PROXY protocol header names the visitor (step 2b); the host's alone.
        waf_mode: The WAF mode it runs with (step 4); ``None`` for a proxy image without one.
        waf_floor: The host's ``PROXY_MIN_WAF_MODE``; ``None`` for a proxy image without a WAF.
    """

    written_at: datetime
    result: Result
    reason: str
    seen: str
    applied: str
    host_networks: tuple[str, ...]
    trusted_networks: tuple[str, ...]
    locked: frozenset[str]
    timeouts: tuple[Timeout, ...] = field(default=())
    protocol_networks: tuple[str, ...] = field(default=())
    waf_mode: WafMode | None = None
    waf_floor: WafMode | None = None

    def locks(self, key: str) -> bool:
        """Whether the host keeps setting ``key`` to itself, so the portal's value is ignored."""
        return LOCKS_OF.get(key, "") in self.locked

    def pending(self, serial: str) -> bool:
        """Whether the proxy has not looked at the document with ``serial`` yet."""
        return serial != self.seen


def serial_of(lines: list[str]) -> str:
    """Return the serial of a document's setting lines: their SHA-256, in hex."""
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def render_document(values: Mapping[str, object]) -> str:
    """Return the document for the portal values ``values`` (keyed by setting, ``None``: unset).

    The serial comes first after the version, so the proxy sees a change by one line. An unset
    value is left out; the proxy then applies the host's. The trusted networks are written as
    entered, one space between them, because the proxy matches them against the host's spelling.
    """
    lines: list[str] = []
    entered = _as_entered(str(values.get(NETWORKS_KEY) or ""))
    if entered and valid_networks(", ".join(entered)):
        lines.append(f"untrusted_networks={' '.join(entered)}")
    for key, name in TIMEOUTS.items():
        seconds = values.get(key)
        if isinstance(seconds, int) and not isinstance(seconds, bool):
            lines.append(f"{name}={seconds}")
    if (mode := values.get(WAF_KEY)) in PORTAL_WAF_MODES:
        lines.append(f"{WAF_NAME}={mode}")
    head = [
        "# The bundled proxy's settings from the portal (ADR 0129). Written by web; read by the",
        "# proxy's watcher, which keeps every value within proxy.env. Do not edit.",
        f"version={DOCUMENT_VERSION}",
        f"serial={serial_of(lines)}",
    ]
    return "\n".join([*head, *lines]) + "\n"


def document_serial(text: str) -> str:
    """Return the serial a document carries (empty when it has none)."""
    for line in text.splitlines():
        if line.startswith("serial="):
            return line.removeprefix("serial=")
    return ""


def valid_networks(text: str) -> bool:
    """Whether ``text`` is an acceptable value of ``proxy_untrusted_networks`` (may be empty).

    At most ``MAX_NETWORKS`` addresses or CIDR ranges, comma, space or line separated. They are
    stored as entered, so they can match the host's own spelling of its list.
    """
    try:
        networks_of("\n".join(_as_entered(text)), maximum=MAX_NETWORKS)
    except DomainError:
        return False
    return True


def _as_entered(text: str) -> list[str]:
    """Return the entries of a list as written: comma, space or line separated, blanks dropped."""
    return text.replace(",", " ").split()


def read_report(text: str | None) -> ProxyReport | None:
    """Read the proxy's report; ``None`` when there is none or it cannot be read.

    Every line the proxy writes is ``key=value``. A report with another version, without a
    readable time or result, or with a timeout that is no number, is unreadable as a whole. A
    report without the WAF's lines comes from an image before step 4: it has no WAF mode.
    """
    if not text:
        return None
    pairs = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if pairs.get("version") != str(DOCUMENT_VERSION):
        return None
    try:
        written_at = datetime.strptime(pairs.get("written_at", ""), "%Y-%m-%dT%H:%M:%SZ")
        result = Result(pairs.get("result", ""))
        timeouts = tuple(
            Timeout(name, int(pairs[name]), int(pairs[f"{name}_max"])) for name in TIMEOUTS.values()
        )
        waf_mode = WafMode(pairs[WAF_NAME]) if WAF_NAME in pairs else None
        waf_floor = WafMode(pairs[f"{WAF_NAME}_floor"]) if waf_mode else None
    except (KeyError, ValueError):
        return None
    return ProxyReport(
        written_at.replace(tzinfo=UTC),
        result,
        pairs.get("reason", ""),
        pairs.get("seen", ""),
        pairs.get("applied", ""),
        tuple(pairs.get("host_networks", "").split()),
        tuple(pairs.get("trusted_networks", "").split()),
        frozenset(pairs.get("locked", "").split()),
        timeouts,
        tuple(pairs.get("proxy_protocol_networks", "").split()),
        waf_mode,
        waf_floor,
    )


def untrusted_text(host_networks: tuple[str, ...], kept: set[str]) -> str:
    """Return the setting's text for keeping only ``kept`` of the host's networks.

    Entries are kept as the host wrote them; an entry in ``kept`` that the host does not trust is
    ignored, because the portal can only narrow the host's list.
    """
    return ", ".join(entry for entry in host_networks if entry not in kept)
