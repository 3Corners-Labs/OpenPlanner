"""The two read-only webhook checks, shared by the command line and *Koppelingen*.

``webhooks-list`` and ``webhooks-health`` on the command line and the buttons
*Registraties controleren* and *Aflevering testen* on *Koppelingen* run the same code here
(ADR 0082 point 3 did the same for the Service App probes): list and classify every
registration at Webex and WxCC, and send signed test events through the public webhook
address. Both store their result for the portal and change nothing at a platform; cleaning
up stale registrations stays on the command line (``webhooks-reset``, runbook, *Webex
meetings and Webex Contact Center* step 8).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeGuard

import httpx

from app.adapters.db.reports import HEALTH_REPORT, REGISTRATIONS_REPORT, ReportStore
from app.adapters.registrations import Expected, Listing, list_registrations, listing_to_report
from app.adapters.webex_auth import AuthorizedClient, WebexTokens
from app.adapters.webhook_selftest import Delivery, deliveries_to_report, self_test
from app.adapters.webhooks import WEBEX_PATH, WXCC_INBOUND
from app.config import Settings
from app.domain.scheduling import Group


@dataclass(frozen=True)
class WebhookTargets:
    """Where the platforms are, where they deliver to us, and the webhook secrets.

    The one home of these addresses: the group check, ``register-webhooks``, the two checks
    here and *Koppelingen* all read them from this. Secrets stay plain only in memory.

    Attributes:
        webex_base_url: The Webex API base address.
        wxcc_base_url: The WxCC API base address, ``None`` without a contact center.
        webhook_base: The public webhook base address (``WEBHOOK_BASE_URL``).
        webex_secret: The installation's Webex webhook secret, ``None`` when not set.
        wxcc_secret: The installation's WxCC webhook secret, ``None`` when not set.
    """

    webex_base_url: str
    wxcc_base_url: str | None
    webhook_base: str
    webex_secret: str | None
    wxcc_secret: str | None

    @property
    def base(self) -> str:
        """The webhook base address without a trailing slash."""
        return self.webhook_base.rstrip("/")

    @property
    def https(self) -> bool:
        """Whether the platforms can deliver at all: they only call public https addresses."""
        return self.base.startswith("https://")

    @property
    def webex_target(self) -> str:
        """The address Webex webhooks must point at."""
        return f"{self.base}{WEBEX_PATH}"

    @property
    def wxcc_address(self) -> str:
        """The installation's WxCC webhook address, whether or not WxCC is wired."""
        return f"{self.base}{WXCC_INBOUND.registered_path}"

    @property
    def wxcc_target(self) -> str | None:
        """The address the WxCC subscription must point at, ``None`` when WxCC is not wired."""
        return self.wxcc_address if self.wxcc_base_url and self.wxcc_secret is not None else None

    @property
    def can_test_delivery(self) -> bool:
        """Whether there is an address to test: one without a secret is disabled."""
        return self.webex_secret is not None or self.wxcc_secret is not None


def webhook_targets(settings: Settings) -> WebhookTargets:
    """Return the installation's webhook targets and secrets from ``settings``.

    An empty secret counts as not set, everywhere: the address is disabled, nothing is
    registered with it and nothing is tested.
    """
    webex, wxcc = settings.webex_webhook_secret, settings.wxcc_webhook_secret
    return WebhookTargets(
        webex_base_url=settings.webex_api_base_url,
        wxcc_base_url=settings.wxcc_api_base_url,
        webhook_base=settings.webhook_base,
        webex_secret=(webex.get_secret_value() or None) if webex else None,
        wxcc_secret=(wxcc.get_secret_value() or None) if wxcc else None,
    )


def can_list_registrations(
    tokens: WebexTokens | None, targets: WebhookTargets
) -> TypeGuard[WebexTokens]:
    """Whether the registrations can be listed: it takes the Service App and the Webex secret.

    The one condition for the command line, the button and whether *Koppelingen* offers it.
    """
    return tokens is not None and targets.webex_secret is not None


def video_hosts(groups: Iterable[Group]) -> list[str]:
    """Return the groups' video host accounts (one Webex webhook set per account)."""
    return [g.video_host_email for g in groups if g.video_host_email]


async def check_registrations(
    client: AuthorizedClient,
    targets: WebhookTargets,
    hosts: Iterable[str],
    reports: ReportStore,
    now: datetime,
) -> Listing:
    """List and classify every registration against ``targets`` and store the result.

    Args:
        client: The Service App's authorised HTTP client.
        targets: Where the platforms should deliver.
        hosts: The video host accounts of the groups; each needs its own Webex webhook set.
        reports: Where the result is kept for *Koppelingen*.
        now: The moment of the check.

    Returns:
        The classified registrations, what is missing and which listings failed.
    """
    expected = Expected(
        webex_target=targets.webex_target, wxcc_target=targets.wxcc_target, hosts=tuple(hosts)
    )
    listing = await list_registrations(
        client, targets.webex_base_url, targets.wxcc_base_url, expected
    )
    await reports.put(
        REGISTRATIONS_REPORT, listing_to_report(listing) | {"base": targets.base}, now
    )
    return listing


async def run_delivery_test(
    http: httpx.AsyncClient, targets: WebhookTargets, reports: ReportStore, now: datetime
) -> list[Delivery]:
    """Send a signed and an unsigned test event per configured endpoint and store the result.

    The events carry unknown ids, so no booking or task changes; an endpoint without a secret
    is skipped (it is disabled).

    Args:
        http: An HTTP client that reaches the public webhook address.
        targets: Where the platforms deliver and with which secrets.
        reports: Where the result is kept for *Koppelingen*.
        now: The moment of the test, also the WxCC event time.

    Returns:
        One delivery per endpoint and signing.
    """
    deliveries = await self_test(
        http,
        targets.base,
        webex_secret=targets.webex_secret,
        wxcc_secret=targets.wxcc_secret,
        now=now,
    )
    await reports.put(HEALTH_REPORT, deliveries_to_report(deliveries) | {"base": targets.base}, now)
    return deliveries
