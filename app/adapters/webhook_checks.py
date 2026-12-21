"""The two read-only webhook checks, shared by the command line and *Koppelingen*.

``webhooks-list`` and ``webhooks-health`` on the command line and the buttons
*Registraties controleren* and *Aflevering testen* on *Koppelingen* run the same code here
(ADR 0082 point 3 did the same for the Service App probes): list and classify every
registration at Webex and WxCC, and send signed test events through the public webhook
address. Both store their result for the portal and change nothing at a platform; cleaning
up stale registrations stays on the command line (``webhooks-reset``, runbook, *Webex
meetings and Webex Contact Center* step 8).

An organisation's own addresses (ADR 0131 points 7 and 11) are checked by the same code, with
its own ``WebhookTargets`` (``organisation_targets``: its paths, its secrets, its platforms)
and its own clients (``WebhookSide``), and stored under its own report names
(``organisation_report``).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TypeGuard

import httpx

from app.adapters.db.reports import (
    HEALTH_REPORT,
    REGISTRATIONS_REPORT,
    ReportStore,
    organisation_report,
)
from app.adapters.registrations import (
    Expected,
    Listing,
    delete_stale,
    lacking_lines,
    list_registrations,
    listing_to_report,
)
from app.adapters.webex_auth import AuthorizedClient, WebexTokens
from app.adapters.webhook_selftest import Delivery, deliveries_to_report, self_test
from app.adapters.webhooks import WEBEX_PATH, WXCC_INBOUND, WXCC_MESSAGES, webex_organisation_path
from app.config import Settings
from app.domain.public_address import webhooks_have_own_origin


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
        webex_path: Where the video platform delivers: the installation's ``/webhooks/webex``,
            or an organisation's own ``/webhooks/webex/{organisation}`` (ADR 0131 point 7).
        wxcc_paths: The contact center's addresses that are this scope's own; the first is
            where it registers (the installation's alias and address, or an organisation's own).
        message_path: An organisation's address of a conversation's messages (ADR 0124 point
            15); ``None`` for the installation, which has none.
        message_secret: That address's secret, ``None`` before one is made. Only the group
            check of a conversation tests it (ADR 0123 step 7d).
        portal_base: The portal's public address (``PUBLIC_BASE_URL``) when the webhooks have a
            name of their own, else ``None``: the delivery test asks it whether it still serves
            them (ADR 0124 point 11). Only the Webex address is asked, so only with its secret.
    """

    webex_base_url: str
    wxcc_base_url: str | None
    webhook_base: str
    webex_secret: str | None
    wxcc_secret: str | None
    webex_path: str = WEBEX_PATH
    wxcc_paths: tuple[str, ...] = (WXCC_INBOUND.registered_path, WXCC_INBOUND.path)
    message_path: str | None = None
    message_secret: str | None = field(default=None, repr=False)
    portal_base: str | None = None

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
        return f"{self.base}{self.webex_path}"

    @property
    def wxcc_address(self) -> str:
        """The WxCC webhook address, whether or not WxCC is wired."""
        return f"{self.base}{self.wxcc_paths[0]}"

    @property
    def wxcc_target(self) -> str | None:
        """The address the WxCC subscription must point at, ``None`` when WxCC is not wired."""
        return self.wxcc_address if self.wxcc_base_url and self.wxcc_secret is not None else None

    @property
    def can_test_delivery(self) -> bool:
        """Whether there is an address to test: one without a secret is disabled."""
        return self.webex_secret is not None or self.wxcc_secret is not None


def organisation_targets(
    webhook_base: str,
    organisation: str,
    webex_base_url: str,
    wxcc_base_url: str | None,
    *,
    webex_secret: str | None,
    wxcc_secret: str | None,
    message_secret: str | None = None,
) -> WebhookTargets:
    """Return an organisation's own webhook targets (ADR 0131 points 7 and 11).

    The addresses are built from ``WEBHOOK_BASE_URL`` and the organisation's slug only (ADR 0124
    point 12); the platforms and the secrets are its own connections'.
    """
    return WebhookTargets(
        webex_base_url=webex_base_url,
        wxcc_base_url=wxcc_base_url,
        webhook_base=webhook_base,
        webex_secret=webex_secret,
        wxcc_secret=wxcc_secret,
        webex_path=webex_organisation_path(organisation),
        wxcc_paths=(WXCC_INBOUND.organisation_path(organisation),),
        message_path=WXCC_MESSAGES.messages_path(organisation),
        message_secret=message_secret,
    )


@dataclass(frozen=True)
class WebhookSide:
    """What one scope's webhook checks run with: the installation's or an organisation's.

    An organisation's own (ADR 0131 points 11 and 13) comes from ``OrganisationWebhooks.side``.

    Attributes:
        targets: The addresses, platforms and secrets (an organisation's: ``organisation_targets``).
        webex: The client the video platform is listed with; ``None``: that side is not checked
            here (an organisation without a complete Webex connection).
        wxcc: The client the contact center is listed with; ``None`` without one.
        registrations_report: The name the registration check is kept under.
        health_report: The name the delivery test is kept under.
    """

    targets: WebhookTargets
    webex: AuthorizedClient | None
    wxcc: AuthorizedClient | None
    registrations_report: str = REGISTRATIONS_REPORT
    health_report: str = HEALTH_REPORT


def installation_side(targets: WebhookTargets, client: AuthorizedClient) -> WebhookSide:
    """Return the installation's side: one Service App lists both platforms."""
    return WebhookSide(targets, client, client)


def organisation_side(
    targets: WebhookTargets,
    organisation_id: int,
    webex: AuthorizedClient | None,
    wxcc: AuthorizedClient | None,
) -> WebhookSide:
    """Return an organisation's side, whose checks are kept under its own report names."""
    return WebhookSide(
        targets,
        webex,
        wxcc,
        organisation_report(REGISTRATIONS_REPORT, organisation_id),
        organisation_report(HEALTH_REPORT, organisation_id),
    )


def webhook_targets(settings: Settings) -> WebhookTargets:
    """Return the installation's webhook targets and secrets from ``settings``.

    An empty secret counts as not set, everywhere: the address is disabled, nothing is
    registered with it and nothing is tested.
    """
    webex, wxcc = settings.webex_webhook_secret, settings.wxcc_webhook_secret
    own_name = webhooks_have_own_origin(settings.public_base_url, settings.webhook_base_url)
    return WebhookTargets(
        webex_base_url=settings.webex_api_base_url,
        wxcc_base_url=settings.wxcc_api_base_url,
        webhook_base=settings.webhook_base,
        webex_secret=(webex.get_secret_value() or None) if webex else None,
        wxcc_secret=(wxcc.get_secret_value() or None) if wxcc else None,
        portal_base=settings.public_base_url if own_name else None,
    )


def can_list_registrations(
    tokens: WebexTokens | None, targets: WebhookTargets
) -> TypeGuard[WebexTokens]:
    """Whether the registrations can be listed: it takes the Service App and the Webex secret.

    The one condition for the command line, the button and whether *Koppelingen* offers it.
    """
    return tokens is not None and targets.webex_secret is not None


def expected_of(
    targets: WebhookTargets, hosts: Iterable[str], *, messages: bool = False
) -> Expected:
    """Return what ``targets`` registers for the host accounts ``hosts``.

    With ``messages`` a conversation of the scope also needs the message events (ADR 0123
    step 7d).
    """
    return Expected(
        targets.webex_target,
        targets.wxcc_target,
        tuple(hosts),
        targets.webex_path,
        targets.wxcc_paths,
        messages,
    )


async def check_registrations(
    side: WebhookSide, hosts: Iterable[str], reports: ReportStore, now: datetime
) -> Listing:
    """List and classify every registration of one scope and keep the result as its report.

    Args:
        side: The scope's addresses, clients and report names (the installation's or an
            organisation's).
        hosts: The video host accounts of the scope's groups; each needs its own webhook set.
        reports: Where the result is kept for *Koppelingen*.
        now: The moment of the check.

    Returns:
        The classified registrations, what is missing and which listings failed. A scope with
        a message secret (an organisation that has set up a conversation's chat) is also checked
        for the subscription's message events (``Listing.lacking``).
    """
    listing = await list_side(side, hosts, messages=side.targets.message_secret is not None)
    await reports.put(
        side.registrations_report, listing_to_report(listing) | {"base": side.targets.base}, now
    )
    return listing


async def list_side(side: WebhookSide, hosts: Iterable[str], *, messages: bool = False) -> Listing:
    """List and classify one scope's registrations, each platform with its own client.

    With ``messages`` the current subscription is also checked for the message events.
    """
    targets = side.targets
    return await list_registrations(
        side.webex,
        targets.webex_base_url,
        targets.wxcc_base_url,
        expected_of(targets, hosts, messages=messages),
        wxcc_client=side.wxcc,
    )


async def send_test_events(
    http: httpx.AsyncClient, targets: WebhookTargets, now: datetime, *, messages: bool = False
) -> list[Delivery]:
    """Send a signed and an unsigned test event to each of one scope's addresses with a secret.

    With ``messages`` (the group check of a conversation, ADR 0123 step 7d) also to the
    organisation's message address, when it has one with a secret.
    """
    return await self_test(
        http,
        targets.base,
        webex_secret=targets.webex_secret,
        wxcc_secret=targets.wxcc_secret,
        now=now,
        webex_path=targets.webex_path,
        wxcc_path=targets.wxcc_paths[0],
        message_path=targets.message_path if messages else None,
        message_secret=targets.message_secret if messages else None,
        portal_base=targets.portal_base,
    )


async def reset_stale(
    side: WebhookSide,
    hosts: Iterable[str],
    reports: ReportStore,
    now: datetime,
    *,
    confirmed: bool,
) -> tuple[list[str], bool]:
    """Delete one scope's stale registrations (a dry run unless ``confirmed``) and list again.

    The one reset of ``webhooks-reset``, for the installation and for an organisation (ADR
    0131 point 8). Current, foreign and other addresses' registrations are never deleted.

    Returns:
        The report's lines and whether nothing was refused or failed: neither listing, the one
        before the deletions and the one after them, nor a deletion.
    """
    hosts = tuple(hosts)
    listing = await check_registrations(side, hosts, reports, now)
    lines = [f"{len(listing.stale)} stale registration(s)."]
    lines += [f"{e.platform} listing: refused ({e.code})" for e in listing.errors]
    lines += lacking_lines(listing)
    deleted = await delete_stale(
        side.webex,
        side.targets.webex_base_url,
        side.targets.wxcc_base_url,
        listing,
        confirmed=confirmed,
        wxcc_client=side.wxcc,
    )
    lines += [item.line for item in deleted]
    errors = list(listing.errors)
    if confirmed:
        after = await check_registrations(side, hosts, reports, now)
        lines += [f"{e.platform} listing after the reset: refused ({e.code})" for e in after.errors]
        errors += after.errors
    else:
        lines.append("Dry run: nothing deleted. Run again with --yes to delete.")
    ok = all(item.done for item in deleted) and not errors
    return lines, ok


async def run_delivery_test(
    http: httpx.AsyncClient,
    targets: WebhookTargets,
    reports: ReportStore,
    now: datetime,
    *,
    name: str = HEALTH_REPORT,
) -> list[Delivery]:
    """Send a signed and an unsigned test event per configured endpoint and store the result.

    The events carry unknown ids, so no booking or task changes; an endpoint without a secret
    is skipped (it is disabled).

    Args:
        http: An HTTP client that reaches the public webhook address.
        targets: Where the platforms deliver and with which secrets.
        reports: Where the result is kept for *Koppelingen*.
        now: The moment of the test, also the WxCC event time.
        name: The report's name: the installation's, or an organisation's (``organisation_report``).

    Returns:
        One delivery per endpoint and signing.
    """
    deliveries = await send_test_events(http, targets, now)
    await reports.put(name, deliveries_to_report(deliveries) | {"base": targets.base}, now)
    return deliveries
