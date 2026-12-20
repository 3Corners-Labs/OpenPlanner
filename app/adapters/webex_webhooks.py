"""An organisation's own webhooks at its own Webex organisation (ADR 0131 points 7, 8, 11).

One class, one organisation's addresses and tokens: what ``register-webhooks``, the two checks of
platform *Koppelingen* and ``webhooks-reset`` do for the installation, done with the
organisation's Webex connection, at its own addresses and with its own secrets.

    register     the missing Webex webhooks, one set per host account of the groups; with a new
                 secret the existing ones are updated in place (``update_webex_secrets``)
    check        the registration listing, classified against the organisation's own addresses
    test         signed and unsigned test events through the public address of the organisation
    reset        the stale registrations among its own, never another address's

It only creates and updates, except ``reset``, which deletes the registrations it classifies as
stale at the organisation's own addresses (a dry run unless confirmed). A registration at the
installation's address or another organisation's is foreign to it (``Expected.own``): a Webex
organisation can hold all of them, and none is touched from here.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.db.reports import ReportStore
from app.adapters.group_check import OrganisationProbe
from app.adapters.organisation_dispatch import OrganisationWxcc, ServiceAppTarget
from app.adapters.registrations import Expected, Listing, delete_stale, list_registrations
from app.adapters.webex_auth import AuthorizedClient
from app.adapters.webex_connections import SealedWebexConnections
from app.adapters.webhook_checks import WebhookTargets, check_registrations, run_delivery_test
from app.adapters.webhook_registration import update_webex_secrets
from app.adapters.webhook_selftest import Delivery, self_test
from app.domain.contact_center import ContactCenterKind, Registration
from app.domain.integration_check import (
    organisation_health_report,
    organisation_registrations_report,
)
from app.domain.ports import IntegrationError, RequestLog


@dataclass(frozen=True)
class _Side:
    """What one run needs: the Webex client, the targets and the other WxCC client, if any."""

    client: AuthorizedClient
    targets: WebhookTargets
    wxcc_client: AuthorizedClient | None


class OrganisationWebexWebhooks:
    """The organisation's webhook registration, checks and cleaning (``WebexRegistrar``).

    Args:
        organisations: Each organisation's own tokens (its Webex connection and contact center).
        webex: The organisations' Webex connections, for their webhook secrets.
        contact_centers: The organisations' contact-center connections, for theirs.
        http: Shared HTTP client.
        reports: Where the checks keep their result for the organisation's page.
        webhook_base: Where the platforms call back (``Settings.webhook_base``).
        request_log: Receives every request (ADR 0068).
        slug_of: Looks up an organisation's slug by id, for the group check.
    """

    def __init__(
        self,
        organisations: OrganisationWxcc,
        webex: SealedWebexConnections,
        contact_centers: SealedConnections,
        http: httpx.AsyncClient,
        reports: ReportStore,
        webhook_base: str,
        request_log: RequestLog | None = None,
        slug_of: Callable[[int], Awaitable[str | None]] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._slug_of = slug_of
        self._organisations = organisations
        self._webex = webex
        self._contact_centers = contact_centers
        self._http = http
        self._reports = reports
        self._webhook_base = webhook_base
        self._request_log = request_log

    async def register(
        self,
        organisation_id: int,
        organisation: str,
        hosts: Sequence[str],
    ) -> Registration:
        """Create the missing Webex webhooks at the organisation's address, update the others.

        Returns:
            ``REGISTERED`` when no webhook was refused; ``REFUSED`` when Webex refused one (the
            registration check names which); ``FAILED`` when Webex could not be reached;
            ``NOT_READY`` without a complete connection or a secret.
        """
        side = await self._side(organisation_id, organisation)
        if side is None or side.targets.webex_secret is None:
            return Registration.NOT_READY
        try:
            lines = await update_webex_secrets(
                side.client,
                side.targets.webex_base_url,
                side.targets.webex_target,
                side.targets.webex_secret,
                hosts=hosts,
            )
        except IntegrationError:
            return Registration.FAILED
        return (
            Registration.REFUSED
            if any(": refused" in line for line in lines)
            else Registration.REGISTERED
        )

    async def check(
        self, organisation_id: int, organisation: str, hosts: Sequence[str], now: datetime
    ) -> Listing | None:
        """List and classify the organisation's registrations and keep the result for its page.

        ``None`` without a complete Webex connection or a webhook secret.
        """
        side = await self._side(organisation_id, organisation)
        if side is None or side.targets.webex_secret is None:
            return None
        return await check_registrations(
            side.client,
            side.targets,
            hosts,
            self._reports,
            now,
            organisation_registrations_report(organisation_id),
            side.wxcc_client,
        )

    async def test(
        self, organisation_id: int, organisation: str, now: datetime
    ) -> list[Delivery] | None:
        """Send the test events to the organisation's own addresses and keep the result.

        ``None`` when there is no secret at all to test with.
        """
        side = await self._side(organisation_id, organisation)
        if side is None or not side.targets.can_test_delivery:
            return None
        return await run_delivery_test(
            self._http,
            side.targets,
            self._reports,
            now,
            organisation_health_report(organisation_id),
        )

    async def probe(
        self, organisation_id: int, host: str, now: datetime
    ) -> OrganisationProbe | None:
        """Return what the organisation's own Meetings address shows for one host account.

        What the group check reports (``OrganisationWebhooks``, point 13): the listing for the one
        account and the test events, both at the organisation's own address and secret, and
        nothing kept as the organisation's stored result. ``None`` without a lookup of the slug,
        a complete connection or a webhook secret.
        """
        slug = await self._slug_of(organisation_id) if self._slug_of else None
        side = await self._side(organisation_id, slug) if slug else None
        if side is None or side.targets.webex_secret is None:
            return None
        targets = side.targets
        expected = Expected(targets.webex_target, None, (host,) if host else (), own=True)
        listing = await list_registrations(side.client, targets.webex_base_url, None, expected)
        deliveries = await self_test(
            self._http,
            targets.base,
            webex_secret=targets.webex_secret,
            wxcc_secret=None,
            now=now,
            webex_path=targets.webex_path,
        )
        return OrganisationProbe(listing, deliveries, targets.https, targets.base)

    async def reset(
        self,
        organisation_id: int,
        organisation: str,
        hosts: Sequence[str],
        now: datetime,
        *,
        confirmed: bool,
    ) -> list[str] | None:
        """Delete the stale registrations at the organisation's own addresses; one line each.

        A dry run unless ``confirmed``. Foreign registrations (anyone else's, and OpenPlanner's at
        another address) are never deleted. ``None`` without a complete Webex connection.
        """
        side = await self._side(organisation_id, organisation)
        if side is None or side.targets.webex_secret is None:
            return None
        listing = await self.check(organisation_id, organisation, hosts, now)
        if listing is None:  # pragma: no cover - the side above is the same one
            return None
        lines = [f"{len(listing.stale)} stale registration(s)."]
        lines += [f"{e.platform} listing: refused ({e.code})" for e in listing.errors]
        base, wxcc_base = side.targets.webex_base_url, side.targets.wxcc_base_url
        stale = {
            p: Listing([r for r in listing.stale if r.platform == p]) for p in ("webex", "wxcc")
        }
        lines += await delete_stale(side.client, base, None, stale["webex"], confirmed=confirmed)
        if wxcc_base:
            wxcc = side.wxcc_client or side.client
            lines += await delete_stale(wxcc, base, wxcc_base, stale["wxcc"], confirmed=confirmed)
        if confirmed:
            await self.check(organisation_id, organisation, hosts, now)
        return lines

    async def _side(self, organisation_id: int, organisation: str) -> _Side | None:
        """Return the organisation's clients and addresses, or ``None`` without a connection."""
        target = await self._organisations.service_app_target(organisation_id)
        if target is None:
            return None
        secrets = await self._webex.webhook_secrets(organisation_id)
        wxcc_secret = await self._contact_centers.webhook_secret(
            organisation_id, ContactCenterKind.WEBEX_CC
        )
        wxcc_client, wxcc_base = await self._wxcc(organisation_id, target)
        targets = WebhookTargets(
            webex_base_url=target.webex_api_base,
            wxcc_base_url=wxcc_base if wxcc_secret is not None else None,
            webhook_base=self._webhook_base,
            webex_secret=secrets.current if secrets else None,
            wxcc_secret=wxcc_secret,
            organisation=organisation,
        )
        client = AuthorizedClient(self._http, target.tokens, self._request_log)
        return _Side(client, targets, wxcc_client)

    async def _wxcc(
        self, organisation_id: int, target: ServiceAppTarget
    ) -> tuple[AuthorizedClient | None, str | None]:
        """Return the WxCC client when it is not the Webex one, and the contact center's host.

        A contact center that signs in with the Webex connection is listed with the same client
        (``target.wxcc_api_base``); one with OAuth fields of its own needs its own.
        """
        if target.wxcc_api_base is not None:
            return None, target.wxcc_api_base
        side = await self._organisations.wxcc_side(organisation_id)
        if side is None:
            return None, None
        return AuthorizedClient(self._http, side.tokens, self._request_log), side.wxcc_base_url
