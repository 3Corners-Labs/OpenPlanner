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

import httpx

from app.adapters.db.reports import HEALTH_REPORT, REGISTRATIONS_REPORT, ReportStore
from app.adapters.registrations import Expected, Listing, list_registrations, listing_to_report
from app.adapters.webex_auth import AuthorizedClient
from app.adapters.webhook_selftest import Delivery, deliveries_to_report, self_test
from app.adapters.webhooks import WXCC_INBOUND
from app.config import Settings


@dataclass(frozen=True)
class WebhookTargets:
    """Where the platforms deliver and with which secrets; secrets stay plain only in memory.

    Attributes:
        base: The public webhook base address (``WEBHOOK_BASE_URL``), without a trailing slash.
        webex_api: The Webex API base address.
        wxcc_api: The WxCC API base address, ``None`` without a contact center.
        webex_secret: The installation's Webex webhook secret, ``None`` when not set.
        wxcc_secret: The installation's WxCC webhook secret, ``None`` when not set.
    """

    base: str
    webex_api: str
    wxcc_api: str | None
    webex_secret: str | None
    wxcc_secret: str | None

    @property
    def webex_target(self) -> str:
        """The address Webex webhooks must point at."""
        return f"{self.base}/webhooks/webex"

    @property
    def wxcc_target(self) -> str | None:
        """The address the WxCC subscription must point at, ``None`` when WxCC is not wired."""
        if self.wxcc_api and self.wxcc_secret is not None:
            return f"{self.base}{WXCC_INBOUND.registered_path}"
        return None


def webhook_targets(settings: Settings) -> WebhookTargets:
    """Return the installation's webhook targets and secrets from ``settings``."""
    webex, wxcc = settings.webex_webhook_secret, settings.wxcc_webhook_secret
    return WebhookTargets(
        base=settings.webhook_base,
        webex_api=settings.webex_api_base_url,
        wxcc_api=settings.wxcc_api_base_url,
        webex_secret=webex.get_secret_value() if webex else None,
        wxcc_secret=wxcc.get_secret_value() if wxcc else None,
    )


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
    listing = await list_registrations(client, targets.webex_api, targets.wxcc_api, expected)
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
