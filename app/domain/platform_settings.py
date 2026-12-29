"""Portal values of the platform settings, the environment lock and live reloading (ADR 0042).

A class C or D setting is resolved in this order (§2)::

    code default ──► portal value (if stored and within the rules) ──► environment lock

The environment wins whenever its variable is set; the portal then shows the setting
read-only. A stored value that breaks the registry's rules (a hand-edited row, a bound that
became stricter) is ignored rather than applied, and reported as such.

``PlatformSettingsStore`` keeps the stored values in memory. Each ``refresh`` reads
``settings_version`` and reads the values again only when the counter moved (§6). The web
process refreshes every ``RELOAD_SECONDS``, the worker once per loop.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import cache
from zoneinfo import available_timezones

from app.domain.authorization import Scope
from app.domain.ports import UnitOfWork
from app.domain.privacy_statement import valid_privacy_url
from app.domain.proxy_settings import valid_networks
from app.domain.settings_registry import Kind, SettingSpec, within_bounds
from app.domain.source_networks import valid_source_networks
from app.domain.tenant_context import platform_work
from app.domain.trial_account import valid_trial_host, valid_trial_site
from app.domain.update_policy import valid_line, valid_window
from app.domain.user_names import valid_suffix

RELOAD_SECONDS = 10
"""How stale the web process may be after a change: ADR 0042 §6 sets at most 10 seconds."""


class Source(StrEnum):
    """Where a setting's effective value comes from."""

    DEFAULT = "default"
    PORTAL = "portal"
    ORGANISATION = "organisation"
    ENV = "env"
    FILE = "file"


@dataclass(frozen=True)
class PortalValues:
    """The stored portal values with the ``settings_version`` they were read at.

    Attributes:
        version: The counter at the time of reading; 0 means nothing was ever changed.
        values: Plain JSON values by setting key; secrets are never among them.
        expires: When a value lapses, for the keys that have an expiry (``LOG_LEVEL``).
        organisations: Class D values per organisation id (ADR 0042 step 5).
        organisation_ids: The id of every organisation by slug (the admin's claim names slugs).
        secrets: Class C secrets set in the portal, opened from their sealed store (ADR 0008,
            step 6); never in ``repr``, never logged.
    """

    version: int
    values: Mapping[str, object] = field(default_factory=dict)
    expires: Mapping[str, datetime] = field(default_factory=dict)
    organisations: Mapping[int, Mapping[str, object]] = field(default_factory=dict)
    organisation_ids: Mapping[str, int] = field(default_factory=dict)
    secrets: Mapping[str, str] = field(default_factory=dict, repr=False)

    def applies(self, key: str, now: datetime | None) -> bool:
        """Return whether a value is stored for ``key`` and has not lapsed at ``now``."""
        if key not in self.values:
            return False
        lapse = self.expires.get(key)
        return lapse is None or now is None or now < lapse

    def next_expiry(self, now: datetime) -> datetime | None:
        """Return the next moment after ``now`` at which a stored value lapses, if any."""
        future = [at for at in self.expires.values() if at > now]
        return min(future) if future else None


EMPTY = PortalValues(0)
"""No stored values: what a fresh installation, or one that never read them, has."""


@dataclass(frozen=True)
class Resolved:
    """One setting's effective value and where it came from.

    Attributes:
        spec: The registry entry.
        value: The effective value.
        source: Default, portal, environment or ``X_FILE``.
        locked: Whether the environment locks a portal setting (class C or D).
        outside_bounds: Whether an environment value lies outside the portal bounds; it is
            applied, but flagged (product owner, 2026-10-28).
        portal_ignored: Whether a stored portal value exists but breaks the rules.
    """

    spec: SettingSpec
    value: object
    source: Source
    locked: bool
    outside_bounds: bool = False
    portal_ignored: bool = False


_TYPES: dict[Kind, tuple[type, ...]] = {
    Kind.INT: (int,),
    Kind.FLOAT: (int, float),
    Kind.BOOL: (bool,),
    Kind.ENUM: (str,),
    Kind.STRING: (str,),
    Kind.URL: (str,),
    Kind.RATE: (str,),
}


def _known_zone(value: str) -> bool:
    """Whether ``value`` is an IANA time zone this installation knows."""
    return value in _zones()


CHECKED_KEYS: Mapping[str, Callable[[str], bool]] = {
    "admin_timezone": _known_zone,
    "privacy_statement_url": valid_privacy_url,
    "trial_call_host_email": valid_trial_host,
    "trial_call_site": valid_trial_site,
    "bundled_idp_login_suffix": valid_suffix,
    "update_line": valid_line,
    "update_window": valid_window,
    "webhook_source_networks_video": valid_source_networks,
    "webhook_source_networks_contact_center": valid_source_networks,
    "proxy_untrusted_networks": valid_networks,
}
"""String settings with a format of their own, and the check of it: an IANA time zone this
installation knows, an organisation's privacy statement address (ADR 0123 step 6b), the host
account and the site of the trial calls (ADR 0164), a lower-case
domain name (ADR 0106 point 5), a line ``X.Y`` and an update window (ADR 0116 point 9), and a list
of at most 32 networks (ADR 0124 point 3), and the host's networks the bundled proxy stops
trusting (ADR 0129 step 2)."""

PRODUCTION_REFUSED: Mapping[str, frozenset[object]] = {
    "update_channel": frozenset({"rc"}),
}
"""Portal values that are never usable with ``ENVIRONMENT=prod`` (ADR 0067 point 1).

Production follows releases. A stored value in this table is ignored and flagged, like any
value outside the bounds; the environment may still lock the setting. Auto-apply is usable
in production since ADR 0116, but only takes effect with ``update_window`` set
(``update_policy.auto_apply_effective``).
"""


def usable(spec: SettingSpec, value: object, *, production: bool = False) -> bool:
    """Return whether ``value`` may be applied as the portal value of ``spec``.

    Only class C and D settings that are not secrets, with a value of the right type within
    the portal bounds. Secrets are stored sealed elsewhere (ADR 0008), never here. With
    ``production``, the values of ``PRODUCTION_REFUSED`` are not usable either.
    """
    if not spec.in_portal or spec.secret:
        return False
    if production and value in PRODUCTION_REFUSED.get(spec.key, frozenset()):
        return False
    if value is None:
        return within_bounds(spec, None)
    types = _TYPES.get(spec.kind, ())
    if isinstance(value, bool) and spec.kind is not Kind.BOOL:
        return False
    if spec.key in CHECKED_KEYS and not (isinstance(value, str) and CHECKED_KEYS[spec.key](value)):
        return False
    return isinstance(value, types) and within_bounds(spec, value)


@cache
def _zones() -> frozenset[str]:
    """Return the IANA time zones this installation knows (read once)."""
    return frozenset(available_timezones())


def resolve(
    spec: SettingSpec,
    env_value: object,
    env_source: Source | None,
    portal: PortalValues,
    now: datetime | None = None,
    *,
    production: bool = False,
    held: Mapping[str, frozenset[object]] | None = None,
) -> Resolved:
    """Resolve one setting: code default, then portal value, then environment lock.

    Args:
        spec: The registry entry.
        env_value: What the environment gave the process: the variable's value, or the
            code default when it is not set.
        env_source: ``ENV`` or ``FILE`` when a variable sets it, else ``None``.
        portal: The stored portal values.
        now: The current time; a value that lapsed before it no longer applies. ``None``
            applies every stored value.
        production: Whether ``ENVIRONMENT=prod``: the values of ``PRODUCTION_REFUSED`` are
            then ignored (ADR 0067).
        held: Portal values this installation holds back, by key, ignored and flagged like
            a value outside the bounds (``Settings.held_portal_values``, ADR 0123 point 18).
    """
    if spec.secret:
        return _resolve_secret(spec, env_value, env_source, portal)
    stored = portal.applies(spec.key, now)
    ignored = (
        stored
        and spec.in_portal
        and (
            not usable(spec, portal.values[spec.key], production=production)
            or portal.values[spec.key] in (held or {}).get(spec.key, frozenset())
        )
    )
    if env_source is not None:
        outside = spec.in_portal and not spec.secret and not within_bounds(spec, env_value)
        return Resolved(spec, env_value, env_source, spec.lockable, outside, ignored)
    if stored and not ignored and spec.in_portal:
        return Resolved(spec, portal.values[spec.key], Source.PORTAL, False)
    return Resolved(spec, env_value, Source.DEFAULT, False, portal_ignored=ignored)


def _resolve_secret(
    spec: SettingSpec, env_value: object, env_source: Source | None, portal: PortalValues
) -> Resolved:
    """Resolve a secret: the environment lock, else the sealed portal value, else unset.

    A secret is never taken from the JSON table of portal values; one found there is ignored.
    """
    ignored = spec.key in portal.values
    if env_source is not None:
        return Resolved(spec, env_value, env_source, spec.lockable, False, ignored)
    sealed = portal.secrets.get(spec.key)
    if spec.in_portal and isinstance(sealed, str) and sealed:
        return Resolved(spec, sealed, Source.PORTAL, False)
    return Resolved(spec, env_value, Source.DEFAULT, False, portal_ignored=ignored)


def resolve_for_organisation(
    spec: SettingSpec,
    platform_value: object,
    platform_source: Source,
    portal: PortalValues,
    organisation_id: int,
) -> Resolved:
    """Resolve a class D setting for one organisation over its platform value (ADR 0042 §2).

    The organisation's own value wins when it is stored and within the rules; the
    environment lock binds only the platform value, never an organisation.
    """
    own = portal.organisations.get(organisation_id, {})
    stored = spec.key in own
    if stored and usable(spec, own[spec.key]):
        return Resolved(spec, own[spec.key], Source.ORGANISATION, False)
    return Resolved(spec, platform_value, platform_source, False, portal_ignored=stored)


class PlatformSettingsStore:
    """Keeps the stored portal values in memory and reloads them when they change (§6).

    Args:
        uow: Opens database transactions.
    """

    def __init__(self, uow: UnitOfWork) -> None:
        """Store the unit of work; nothing is read until the first ``refresh``."""
        self._uow = uow
        self._loaded = False
        self.current = EMPTY

    async def refresh(self) -> bool:
        """Read the stored values again if ``settings_version`` moved; return whether it did.

        The first call always loads. Platform work (ADR 0138 point 6): one copy for the
        process, with every organisation's values; a request reads only its own from it.
        """
        with platform_work():
            async with self._uow.read() as tx:
                version = await tx.settings_version()
                if self._loaded and version == self.current.version:
                    return False
                values = await tx.platform_settings()
                expires = await tx.platform_setting_expiries()
                organisations = await tx.organisation_settings()
                ids = {o.slug: o.id for o in await tx.list_organisations(Scope(everything=True))}
                secrets = await tx.platform_secrets()
            self.current = PortalValues(version, values, expires, organisations, ids, secrets)
            self._loaded = True
            return True
