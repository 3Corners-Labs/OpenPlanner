"""Build the integration adapters from the settings (one place for web and worker).

Without a configured Service App the Webex adapters are ``None`` and OpenPlanner runs without
video meetings and work items; bookings keep working. Without a settings key there is no
``SecretBox``, so channel secrets (ADR 0022) can be neither stored nor read.
"""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.crypto import SecretBox
from app.adapters.db.credentials import CredentialStore
from app.adapters.db.probes import ProbeReports
from app.adapters.db.reports import ReportStore
from app.adapters.group_check import PlatformChecker
from app.adapters.organisation_dispatch import OrganisationWxcc, ServiceAppTarget
from app.adapters.organisation_webhooks import OrganisationWebhooks
from app.adapters.webex_auth import AuthorizedClient, ServiceAppConfig, WebexTokens
from app.adapters.webex_connections import SealedWebexConnections, oauth_url_of
from app.adapters.webex_meetings import WebexMeetings
from app.adapters.webhook_checks import webhook_targets
from app.adapters.wxcc import WxccTasks, wxcc_tasks
from app.config import Settings
from app.domain.call_client import UsesCallPage, call_page_rule
from app.domain.contact_center import ContactCenterKind
from app.domain.contact_center_dispatch import DispatcherChoice
from app.domain.ports import (
    Clock,
    ContactCenterDispatchers,
    ContactCenterProvisioning,
    IntegrationChecker,
    OrganisationConnections,
    RequestLog,
    VideoProvider,
)
from app.domain.security_log import SecurityLog
from app.domain.trial_account import TrialAccountOf, no_trial_account
from app.keys import settings_encryption_key, settings_encryption_key_previous

log = structlog.get_logger()


@dataclass(frozen=True)
class Integrations:
    """The configured integration adapters (``None`` or empty when not configured).

    ``dispatchers`` holds the installation's dispatcher per contact-center platform (ADR 0032
    point 5); ``organisations`` builds each organisation's own (point 9), ``None`` without a
    settings key. ``organisation_check`` gives what an organisation's own Service App check runs
    against (ADR 0131): the same token holder as its dispatcher's. It is a handle of its own
    because ``organisations`` is the domain's port, which a test replaces by a fake and which
    cannot name the adapter's token holder.
    ``provisioning`` reads each organisation's tenant for the page *Inrichting* (ADR 0132); the
    same adapter as ``organisations``. ``organisation_webhooks`` registers and checks each
    organisation's own webhooks with the same sign-in (ADR 0131 points 7, 8 and 11).
    """

    tokens: WebexTokens | None = None
    video: VideoProvider | None = None
    dispatchers: ContactCenterDispatchers = field(default_factory=dict)
    checker: IntegrationChecker | None = None
    organisations: OrganisationConnections | None = None
    organisation_check: Callable[[int], Awaitable[ServiceAppTarget | None]] | None = None
    provisioning: ContactCenterProvisioning | None = None
    organisation_webhooks: OrganisationWebhooks | None = None

    @property
    def dispatch_configured(self) -> bool:
        """Whether tasks can go anywhere: the installation's dispatcher or an organisation's."""
        return self.dispatcher_choice().configured

    def dispatcher_choice(self) -> DispatcherChoice:
        """Return the choice between an organisation's own dispatcher and the installation's."""
        return DispatcherChoice(self.dispatchers, self.organisations)


def webex_fingerprint(settings: Settings) -> str:
    """Return a digest of the settings ``build_integrations`` uses, to notice a change.

    Web and worker rebuild their Webex and WxCC adapters when it changes (ADR 0042 step 6b);
    a digest, so no second copy of the secrets is kept.
    """
    parts = (
        settings.webex_client_id or "",
        settings.webex_client_secret.get_secret_value() if settings.webex_client_secret else "",
        settings.webex_refresh_token.get_secret_value() if settings.webex_refresh_token else "",
        settings.wxcc_api_base_url or "",
        settings.webex_api_base_url,
        # The group check's guest finding follows the platform switch (ADR 0123 point 17).
        str(settings.embedded_call_enabled),
    )
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def secret_box(settings: Settings) -> SecretBox | None:
    """Return the box for integration secrets, or ``None`` when no settings key is available.

    In production that means ``SETTINGS_ENCRYPTION_KEY`` is unset; organisations can then only
    use channels without a secret (and the environment's SMTP fallback).
    """
    try:
        return installation_box(settings)
    except RuntimeError:
        log.warning("settings_key.missing")
        return None


def sealed_store(engine: AsyncEngine, settings: Settings) -> CredentialStore | None:
    """Return the encrypted credential store, or ``None`` without a settings key.

    The one home of "sealed per-organisation records need a key": the alert bot tokens and the
    contact-center connections both start from it.
    """
    box = secret_box(settings)
    return CredentialStore(engine, box) if box is not None else None


def webex_oauth_url(settings: Settings) -> str:
    """Return the Webex token endpoint the installation's Service App signs in at."""
    return oauth_url_of(settings.webex_api_base_url.rstrip("/"))


def sealed_connections(engine: AsyncEngine, settings: Settings) -> SealedConnections | None:
    """Return the organisations' contact-center connections, or ``None`` without a key."""
    store = sealed_store(engine, settings)
    return SealedConnections(store) if store is not None else None


def webex_connections(engine: AsyncEngine, settings: Settings) -> SealedWebexConnections | None:
    """Return the organisations' own Webex connections (ADR 0131), or ``None`` without a key."""
    store = sealed_store(engine, settings)
    return SealedWebexConnections(store, ReportStore(engine)) if store is not None else None


def installation_box(settings: Settings) -> SecretBox:
    """Return the box under the current ``SETTINGS_ENCRYPTION_KEY``, reading the previous one too.

    Raises:
        RuntimeError: If the current key is missing in production or either key is too short.
    """
    previous = settings_encryption_key_previous(settings)
    return SecretBox(settings_encryption_key(settings), [previous] if previous else [])


def build_integrations(
    settings: Settings,
    engine: AsyncEngine,
    http: httpx.AsyncClient,
    clock: Clock,
    security: SecurityLog | None = None,
    request_log: RequestLog | None = None,
    probe_timeout: Callable[[], timedelta] | None = None,
    uses_page: UsesCallPage | None = None,
    *,
    provider_http: httpx.AsyncClient,
    session_days: Callable[[], int] | None = None,
    trial_account_of: TrialAccountOf = no_trial_account,
) -> Integrations:
    """Return the adapters the settings allow.

    ``security`` records failing token refreshes; ``request_log`` receives every request the
    adapters make (ADR 0068); ``probe_timeout`` is how long the group check waits for its
    probe work item's events (ADR 0082; the settings' value when not given), ``session_days`` how
    many days of staff sessions its chain of a conversation looks at (ADR 0123 step 7d; likewise);
    ``trial_account_of`` gives an organisation's account for trial calls (ADR 0164; none
    for a command-line run, which checks no group);
    ``uses_page`` is the call-page rule of ADR 0123, built once by the caller
    (``call_page_rule``; for a command-line run, the settings' switch as it is now).
    ``provider_http`` is the client of every call to a platform API, whose host an organisation may
    type in the portal: it applies the outbound guard at each use (ADR 0124 point 12,
    ``outbound.provider_client``). The command line, whose hosts come from the environment, passes
    the plain ``http``; ``http`` stays the client of our own public addresses.
    """
    client_id, secret, refresh = (
        settings.webex_client_id,
        settings.webex_client_secret,
        settings.webex_refresh_token,
    )
    organisations = _organisation_dispatchers(
        settings, engine, provider_http, clock, security, request_log
    )
    check = organisations.service_app_target if organisations else None
    webhooks = _organisation_webhooks(settings, engine, provider_http, organisations, request_log)

    def checker_of(tokens: WebexTokens | None, dispatcher: WxccTasks | None) -> PlatformChecker:
        """Return the group check: the installation's sides, and each organisation's own."""
        return PlatformChecker(
            http,
            tokens,
            webhook_targets(settings),
            clock,
            request_log,
            dispatcher=dispatcher,
            probes=ProbeReports(ReportStore(engine)) if dispatcher or organisations else None,
            probe_timeout=probe_timeout
            or (lambda: timedelta(seconds=settings.integration_probe_timeout_seconds)),
            uses_page=uses_page or call_page_rule(lambda: settings.embedded_call_enabled),
            organisations=organisations,
            provider_http=provider_http,
            webhooks=webhooks,
            session_days=session_days or (lambda: settings.contact_center_check_session_days),
            trial_account_of=trial_account_of,
        )

    if not client_id or secret is None or refresh is None:
        return Integrations(
            organisations=organisations,
            organisation_check=check,
            checker=checker_of(None, None) if organisations else None,
            provisioning=organisations,
            organisation_webhooks=webhooks,
        )
    config = ServiceAppConfig(
        client_id=client_id,
        client_secret=secret.get_secret_value(),
        bootstrap_refresh_token=refresh.get_secret_value(),
        oauth_url=webex_oauth_url(settings),
    )
    store = CredentialStore(engine, installation_box(settings))
    tokens = WebexTokens(config, provider_http, store, clock, security)
    tasks = wxcc_tasks(tokens, provider_http, clock, settings.wxcc_api_base_url or "", request_log)
    client = AuthorizedClient(provider_http, tokens, request_log)
    video = WebexMeetings(client, settings.webex_api_base_url, clock)
    dispatcher = tasks if settings.dispatch_configured and settings.wxcc_api_base_url else None
    checker = checker_of(tokens, dispatcher)
    dispatchers: ContactCenterDispatchers = (
        {ContactCenterKind.WEBEX_CC: dispatcher} if dispatcher else {}
    )
    return Integrations(
        tokens,
        video,
        dispatchers,
        checker,
        organisations,
        check,
        provisioning=organisations,
        organisation_webhooks=webhooks,
    )


def _organisation_webhooks(
    settings: Settings,
    engine: AsyncEngine,
    http: httpx.AsyncClient,
    organisations: OrganisationWxcc | None,
    request_log: RequestLog | None,
) -> OrganisationWebhooks | None:
    """Return what registers and checks the organisations' own webhooks; ``None`` without a key."""
    store = sealed_store(engine, settings)
    if store is None or organisations is None:
        return None
    return OrganisationWebhooks(
        organisations,
        SealedWebexConnections(store, ReportStore(engine)),
        SealedConnections(store),
        http,
        settings.webhook_base,
        request_log,
    )


def _organisation_dispatchers(
    settings: Settings,
    engine: AsyncEngine,
    http: httpx.AsyncClient,
    clock: Clock,
    security: SecurityLog | None,
    request_log: RequestLog | None,
) -> OrganisationWxcc | None:
    """Return the organisations' own dispatchers, or ``None`` without a settings key."""
    store = sealed_store(engine, settings)
    if store is None:
        return None
    return OrganisationWxcc(
        SealedConnections(store),
        store,
        http,
        clock,
        settings.webex_api_base_url,
        security,
        request_log,
        settings.webhook_base,
        SealedWebexConnections(store, ReportStore(engine)),
    )
