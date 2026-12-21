"""An organisation's own webhooks at its platforms (ADR 0131 points 7, 8, 11 and 13).

Each organisation with a Webex connection has an address of its own for the video platform,
``/webhooks/webex/{organisation}``; its ``webex_cc`` contact center has had one since ADR 0032,
``/webhooks/contact-center/webex_cc/{organisation}``. This module is what reaches the platforms
for those addresses, with the organisation's own connections:

    register_meetings(org, hosts) ─► the video platform's webhooks per host account at its own
                                     address, signed with its own secret (created, or given
                                     the current secret in place; never deleted)
    side(org)                     ─► its targets and clients, for the registration check and
                                     the delivery test on its *Koppelingen* and in the group
                                     check (``WebhookSide``)

The addresses are built from ``WEBHOOK_BASE_URL`` and the organisation's slug only (ADR 0124
point 12). Who signs in is the dispatcher's decision (``OrganisationWxcc``): the one token holder
per Service App, so registering never refreshes a token beside the meetings. The contact
center's subscription is registered by its own service (``ContactCenterConnectionService``),
which remembers the outcome for its card.
"""

from collections.abc import Sequence

import httpx
import structlog

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.organisation_dispatch import OrganisationWxcc
from app.adapters.webex_auth import AuthorizedClient, WebexTokens
from app.adapters.webex_connections import SealedWebexConnections
from app.adapters.webhook_checks import WebhookSide, organisation_side, organisation_targets
from app.adapters.webhook_registration import update_webex_webhooks
from app.domain.contact_center import ContactCenterKind, Registration
from app.domain.ports import IntegrationError, RequestLog

log = structlog.get_logger()


class OrganisationWebhooks:
    """``OrganisationWebhooks`` and the organisations' webhook sides, on their own connections.

    Args:
        sign_in: The organisations' dispatchers, which decide who signs in for each.
        webex: The organisations' Webex connections (their webhook secrets).
        contact_centers: The organisations' contact-center connections (their webhook secrets).
        http: Shared HTTP client.
        webhook_base: Where the platforms call back (``Settings.webhook_base``).
        request_log: Receives every request (ADR 0068).
    """

    def __init__(
        self,
        sign_in: OrganisationWxcc,
        webex: SealedWebexConnections,
        contact_centers: SealedConnections,
        http: httpx.AsyncClient,
        webhook_base: str,
        request_log: RequestLog | None = None,
    ) -> None:
        """Store the collaborators."""
        self._sign_in = sign_in
        self._webex = webex
        self._contact_centers = contact_centers
        self._http = http
        self._webhook_base = webhook_base
        self._request_log = request_log

    async def side(self, organisation_id: int, organisation: str) -> WebhookSide | None:
        """Return the organisation's own webhook side; ``None`` without a connection of its own.

        The video platform's part needs a complete Webex connection: its client lists the
        webhooks, and its address is tested once its secret is made. The contact center's part
        needs a ``webex_cc`` connection: the client it signs in with lists the subscription,
        and its address is tested with its own secret. Either part may be missing. The message
        address's secret goes with the contact center's part, for the group check's chain of a
        conversation (ADR 0123 step 7d).
        """
        meetings = await self._sign_in.service_app_target(organisation_id)
        wxcc = await self._sign_in.wxcc_side(organisation_id)
        if meetings is None and wxcc is None:
            return None
        webex_secrets = await self._webex.webhook_secrets(organisation_id)
        wxcc_secret = await self._contact_centers.webhook_secret(
            organisation_id, ContactCenterKind.WEBEX_CC
        )
        messages = await self._contact_centers.message_secrets(
            organisation_id, ContactCenterKind.WEBEX_CC
        )
        targets = organisation_targets(
            self._webhook_base,
            organisation,
            meetings.webex_api_base if meetings else "",
            wxcc.wxcc_base_url if wxcc else None,
            webex_secret=webex_secrets.current if meetings and webex_secrets else None,
            wxcc_secret=wxcc_secret if wxcc else None,
            message_secret=messages.current if wxcc and messages else None,
        )
        return organisation_side(
            targets,
            organisation_id,
            self._client(meetings.tokens) if meetings else None,
            self._client(wxcc.tokens) if wxcc else None,
        )

    async def register_meetings(
        self,
        organisation_id: int,
        organisation: str,
        hosts: Sequence[str],
    ) -> Registration:
        """Register the video platform's webhooks of ``hosts`` at the organisation's own address.

        Each host account gets its set of webhooks, filtered on that account (``hostEmail``) and
        signed with the organisation's secret. A webhook that exists is given the current secret
        in place (ADR 0124 point 8: the previous one keeps verifying meanwhile), so webhooks of a
        previous Service App or host that still sign with an older secret are healed too.
        Nothing is deleted and nothing at another address is touched. The report lines name host
        accounts, so only their counts are logged.
        """
        side = await self.side(organisation_id, organisation)
        secret = side.targets.webex_secret if side is not None else None
        if side is None or side.webex is None or secret is None or not hosts:
            return Registration.NOT_READY
        targets = side.targets
        if not targets.https:
            return Registration.REFUSED
        try:
            report = await update_webex_webhooks(
                side.webex, targets.webex_base_url, targets.webex_target, secret, hosts=hosts
            )
        except IntegrationError as error:
            return Registration.FAILED if error.retryable else Registration.REFUSED
        refused = sum(item.refused for item in report)
        log.info(
            "webhook.organisation_registered",
            organisation=organisation,
            webhooks=sum(item.webhook for item in report),
            refused=refused,
        )
        return Registration.REFUSED if refused else Registration.REGISTERED

    def _client(self, tokens: WebexTokens) -> AuthorizedClient:
        """Return an authorised client on one of the organisation's token holders."""
        return AuthorizedClient(self._http, tokens, self._request_log)
