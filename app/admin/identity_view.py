"""The *identity provider* part of System status (ADR 0095 point 6, ADR 0106 point 3).

Who signs staff in at the platform, and whether staff can be managed in the portal. The words
come from the catalogues; nothing here shows a secret, a path or a setting's value: only the
names of missing settings and, for an own provider, its host. The bundled provider's admin
console is not published (ADR 0126), so the superuser gets a pointer to the runbook, never a
link.

    identity_view(...)  both sections, for the System status tab
"""

from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Request

from app.admin.staff_directory_routes import directory_service
from app.domain.staff_directory import DirectoryState, ProviderKind, provider_kind
from app.web.locale import RequestLocale

_DIRECTORY_TEXTS = {
    DirectoryState.CONNECTED: "admin.settings.directory.connected",
    DirectoryState.UNREACHABLE: "admin.settings.directory.unreachable",
    DirectoryState.SWITCHED_OFF: "admin.settings.directory.switched_off",
    DirectoryState.INCOMPLETE: "admin.settings.directory.incomplete",
    DirectoryState.ABSENT: "admin.settings.directory.absent",
}
"""The sentence per state of the staff directory (ADR 0106 point 3)."""

_PROVIDER_TEXTS = {
    ProviderKind.BUNDLED: "admin.settings.provider.bundled",
    ProviderKind.OWN: "admin.settings.provider.own",
    ProviderKind.NONE: "admin.settings.provider.none",
}
"""The sentence per kind of platform provider (ADR 0095 point 6)."""


@dataclass(frozen=True)
class DirectoryStatus:
    """The staff directory on System status: its state and the sentence that explains it."""

    state: DirectoryState
    text: str


@dataclass(frozen=True)
class PlatformProviderStatus:
    """The platform's identity provider on System status, and the superuser's console hint."""

    text: str
    console_hint: str | None


@dataclass(frozen=True)
class IdentityView:
    """Both sections of System status that concern who signs staff in."""

    directory: DirectoryStatus
    provider: PlatformProviderStatus


async def identity_view(
    request: Request,
    locale: RequestLocale,
    *,
    discovery_url: str | None,
    issuer: str | None,
    superuser: bool,
) -> IdentityView:
    """Return the platform provider and the staff directory for System status.

    Args:
        request: The request, for the staff directory service.
        locale: The reader's locale.
        discovery_url: ``OIDC_DISCOVERY_URL``; without it nobody can log in, whatever else is set.
        issuer: ``OIDC_ISSUER``, of which only the host of an own provider is shown.
        superuser: Whether the reader may manage platform settings; only then is the console
            hint shown.

    Returns:
        The two sections.
    """
    service = directory_service(request)
    state = await service.state()
    directory = DirectoryStatus(
        state, locale.gettext(_DIRECTORY_TEXTS[state], names=", ".join(service.missing))
    )
    # A directory in any state but ABSENT exists only for the bundled provider (main.py); but
    # without a discovery address there is no login at all, so no provider to name.
    kind = (
        provider_kind(discovery_url, directory_configured=state is not DirectoryState.ABSENT)
        if discovery_url
        else ProviderKind.NONE
    )
    host = _host_of(issuer or discovery_url) if kind is ProviderKind.OWN else ""
    hint = (
        locale.gettext("admin.settings.provider.console")
        if superuser and kind is ProviderKind.BUNDLED
        else None
    )
    text = locale.gettext(_PROVIDER_TEXTS[kind], host=host)
    return IdentityView(directory, PlatformProviderStatus(text, hint))


def _host_of(address: str | None) -> str:
    """Return the host of an address, or ``""`` when it does not parse.

    System status is where an operator diagnoses the login, so a malformed address must not turn
    the page into an error.
    """
    try:
        return urlsplit(address or "").hostname or ""
    except ValueError:
        return ""
