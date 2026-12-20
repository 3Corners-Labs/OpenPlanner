"""The bundled proxy's settings in the portal: hand them to the proxy, read what it applied.

::

    portal values change ─► ``sync`` ─► ``render_document`` ─► ``ProxyVolume.write_document``
    page ─► ``state`` ─► ``ProxyVolume.read_report`` ─► ``read_report`` ─► ``ProxyState``
    superuser ─► ``keep_networks(kept)`` ─► the host's list minus ``kept`` ─► SettingsService

The values are ordinary class C settings (ADR 0042): bounds, the environment lock and the audit
event of every change are ``SettingsService``'s, so this module adds only what the proxy needs.
Whether a value is applied is the proxy's word, not this module's: the host's ``proxy.env`` is the
floor (ADR 0129 point 3), and the report says what the proxy really runs with.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from app.domain.admin import AdminService, require
from app.domain.audit import Outcome
from app.domain.authorization import Permission, Principal
from app.domain.errors import DomainError, ErrorCode
from app.domain.platform_settings import Source
from app.domain.ports import ProxyVolume
from app.domain.proxy_settings import (
    NETWORKS_KEY,
    PORTAL_KEYS,
    ProxyReport,
    document_serial,
    read_report,
    render_document,
    untrusted_text,
)
from app.domain.settings_registry import SettingSpec
from app.domain.settings_service import SettingsService

_PERMISSION = Permission.SETTINGS_PLATFORM_MANAGE


class Chosen(Protocol):
    """A setting with its effective value and where that comes from (a host's or portal's state)."""

    @property
    def spec(self) -> SettingSpec:
        """The registry entry."""
        ...

    @property
    def value(self) -> object:
        """The effective value."""
        ...

    @property
    def source(self) -> Source:
        """Where the value comes from."""
        ...


def chosen_values(states: Iterable[Chosen]) -> dict[str, object]:
    """Return the proxy settings someone chose: in the portal, or locked in web's environment.

    A code default is left out of the document on purpose: the host's ``proxy.env`` then decides,
    so a host that allows a longer timeout gets it until the portal asks for a shorter one.
    """
    return {
        state.spec.key: state.value
        for state in states
        if state.spec.key in PORTAL_KEYS and state.source is not Source.DEFAULT
    }


@dataclass(frozen=True)
class ProxyState:
    """What the page shows of the proxy.

    Attributes:
        applicable: Whether the bundled proxy runs; otherwise nothing here applies.
        report: What the proxy wrote last, or ``None`` when it wrote nothing readable.
        serial: The serial of the document web wrote for the current values.
        networks_refusal: Why the trusted networks cannot be narrowed now, or ``None``: the
            one rule the page shows and ``keep_networks`` refuses by.
    """

    applicable: bool
    report: ProxyReport | None
    serial: str
    networks_refusal: ErrorCode | None

    @property
    def pending(self) -> bool:
        """Whether the proxy has not looked at the current document yet."""
        return self.report is not None and self.report.pending(self.serial)


class ProxySettingsService:
    """Hands the portal's proxy settings to the bundled proxy and reads its report back.

    Args:
        admin: Authorises the superuser and audits refusals.
        settings: Changes the settings (lock, bounds and audit are its job).
        volume: The document out, the report in.
        bundled: Returns whether the bundled proxy runs.
        values: Returns the effective portal values of the proxy's settings, by key.
    """

    def __init__(
        self,
        admin: AdminService,
        settings: SettingsService,
        volume: ProxyVolume,
        *,
        bundled: Callable[[], bool],
        values: Callable[[], Mapping[str, object]],
    ) -> None:
        """Store the collaborators."""
        self._admin = admin
        self._settings = settings
        self._volume = volume
        self._bundled = bundled
        self._values = values

    def sync(self) -> None:
        """Write the document for the current values; called at start-up and on every change.

        A reset, a CLI change or an environment lock reach the proxy the same way as a change
        in the portal. Without the bundled proxy nothing is written.
        """
        if self._bundled():
            self._volume.write_document(render_document(self._values()))

    def state(self) -> ProxyState:
        """Return the proxy's report and whether it has seen the current document."""
        serial = document_serial(render_document(self._values()))
        if not self._bundled():
            return ProxyState(False, None, serial, ErrorCode.TLS_SOURCE_NOT_APPLICABLE)
        report = read_report(self._volume.read_report())
        if report is None:
            return ProxyState(True, None, serial, ErrorCode.PROXY_NOT_REPORTING)
        locked = ErrorCode.SETTING_LOCKED if report.locks(NETWORKS_KEY) else None
        return ProxyState(True, report, serial, locked)

    async def keep_networks(self, principal: Principal, kept: set[str]) -> None:
        """Trust only ``kept`` of the host's networks; the rest the proxy stops trusting.

        The host's list comes from the proxy's report, so the portal never names a network
        the host does not trust: it can only narrow the host's list (ADR 0129 point 3).

        Raises:
            DomainError: ``not_permitted``, ``tls_source_not_applicable`` (no bundled proxy),
                ``proxy_not_reporting``, ``setting_locked`` (the host locks the networks), and
                what ``SettingsService.change`` raises.
        """
        require(await self._admin.authorize(principal, _PERMISSION))
        state = self.state()
        if state.networks_refusal is not None or state.report is None:
            code = state.networks_refusal or ErrorCode.PROXY_NOT_REPORTING
            await self._admin.record(
                principal.subject,
                _PERMISSION.value,
                Outcome.FAILURE,
                reason=code.value,
                detail=f"set:{NETWORKS_KEY}",
            )
            raise DomainError(code, NETWORKS_KEY)
        await self._settings.change(
            principal, NETWORKS_KEY, untrusted_text(state.report.host_networks, kept)
        )
