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
from app.adapters.registrations import (
    Expected,
    Listing,
    list_registrations,
    list_wxcc_subscriptions,
    listing_to_report,
    merged,
)
from app.adapters.webex_auth import AuthorizedClient, WebexTokens
from app.adapters.webhook_selftest import Delivery, deliveries_to_report, self_test
from app.adapters.webhooks import WEBEX_PATH as WEBEX_INBOUND_PATH
from app.adapters.webhooks import WXCC_INBOUND, webex_organisation_path
from app.config import Settings


@dataclass(frozen=True)
class WebhookTargets:
    """Where the platforms are, where they deliver to us, and the webhook secrets.

    The one home of these addresses: the group check, ``register-webhooks``, the two checks
    here and *Koppelingen* all read them from this. Secrets stay plain only in memory.

    Attributes:
        webex_base_url: The Webex API base address.
        wxcc_base_url: The WxCC API base address, ``None`` without a contact center.
        webhook_base: The public webhook base address (``WEBHOOK_BASE_URL``).
        webex_secret: The Webex webhook secret, ``None`` when not set.
        wxcc_secret: The WxCC webhook secret, ``None`` when not set.
        organisation: The organisation's slug when these are its own addresses and secrets
            (ADR 0131 point 11); ``None``: the installation's.
    """

    webex_base_url: str
    wxcc_base_url: str | None
    webhook_base: str
    webex_secret: str | None
    wxcc_secret: str | None
    organisation: str | None = None

    @property
    def base(self) -> str:
        """The webhook base address without a trailing slash."""
        return self.webhook_base.rstrip("/")

    @property
    def https(self) -> bool:
        """Whether the platforms can deliver at all: they only call public https addresses."""
        return self.base.startswith("https://")

    @property
    def webex_path(self) -> str:
        """The path Webex webhooks point at: the organisation's own, else the installation's."""
        if self.organisation is None:
            return WEBEX_INBOUND_PATH
        return webex_organisation_path(self.organisation)

    @property
    def wxcc_path(self) -> str:
        """The path the WxCC subscription points at (the installation's alias while it has one)."""
        if self.organisation is None:
            return WXCC_INBOUND.registered_path
        return WXCC_INBOUND.organisation_path(self.organisation)

    @property
    def webex_target(self) -> str:
        """The address Webex webhooks must point at."""
        return f"{self.base}{self.webex_path}"

    @property
    def wxcc_address(self) -> str:
        """The WxCC webhook address, whether or not WxCC is wired."""
        return f"{self.base}{self.wxcc_path}"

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


async def check_registrations(
    client: AuthorizedClient,
    targets: WebhookTargets,
    hosts: Iterable[str],
    reports: ReportStore,
    now: datetime,
    report: str = REGISTRATIONS_REPORT,
    wxcc_client: AuthorizedClient | None = None,
) -> Listing:
    """List and classify every registration against ``targets`` and store the result.

    Args:
        client: The Service App's authorised HTTP client.
        targets: Where the platforms should deliver.
        hosts: The video host accounts of the groups; each needs its own Webex webhook set.
        reports: Where the result is kept for *Koppelingen*.
        now: The moment of the check.
        report: The name the result is kept under (an organisation's own, ADR 0131 point 11).
        wxcc_client: The client that signs in to WxCC when it is not ``client``: a contact center
            with OAuth fields of its own, beside the organisation's Webex connection.

    Returns:
        The classified registrations, what is missing and which listings failed.
    """
    expected = Expected(
        webex_target=targets.webex_target,
        wxcc_target=targets.wxcc_target,
        hosts=tuple(hosts),
        own=targets.organisation is not None,
    )
    if wxcc_client is None:
        listing = await list_registrations(
            client, targets.webex_base_url, targets.wxcc_base_url, expected
        )
    else:
        listing = await list_registrations(client, targets.webex_base_url, None, expected)
        if targets.wxcc_base_url:
            listing = merged(
                listing, await list_wxcc_subscriptions(wxcc_client, targets.wxcc_base_url, expected)
            )
    await reports.put(report, listing_to_report(listing) | {"base": targets.base}, now)
    return listing


async def run_delivery_test(
    http: httpx.AsyncClient,
    targets: WebhookTargets,
    reports: ReportStore,
    now: datetime,
    report: str = HEALTH_REPORT,
) -> list[Delivery]:
    """Send a signed and an unsigned test event per configured endpoint and store the result.

    The events carry unknown ids, so no booking or task changes; an endpoint without a secret
    is skipped (it is disabled).

    Args:
        http: An HTTP client that reaches the public webhook address.
        targets: Where the platforms deliver and with which secrets.
        reports: Where the result is kept for *Koppelingen*.
        now: The moment of the test, also the WxCC event time.
        report: The name the result is kept under (an organisation's own, ADR 0131 point 11).

    Returns:
        One delivery per endpoint and signing.
    """
    deliveries = await self_test(
        http,
        targets.base,
        webex_secret=targets.webex_secret,
        wxcc_secret=targets.wxcc_secret,
        now=now,
        webex_path=targets.webex_path,
        wxcc_path=targets.wxcc_path,
    )
    await reports.put(report, deliveries_to_report(deliveries) | {"base": targets.base}, now)
    return deliveries
