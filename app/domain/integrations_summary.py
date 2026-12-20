"""What an organisation admin may read of *Koppelingen*: the state of each connection (ADR 0131 O2).

    summary(org) ─► ``integrations.view`` on the organisation ─► one row per service:
                    its state and the groups that use it

The product owner decided on 2026-12-20 that an organisation admin reads the connections the
organisation set up itself, and nothing else: no form, no test, no secret, no address, no other
organisation and nothing of the installation. The states are the ones of the organisation's cards
and of platform *Koppelingen* (``ConnectionState``, ADR 0131 point 10, with the rules of
``integration_overview``): where the organisation uses the installation's default the row says so
with the one label *via de installatie*, never what the default is. Every read here is scoped to
the one organisation and goes through the stores' ``get`` of that organisation; a secret is never
read, because the stores' domain types hold none.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from app.domain.admin import AdminService
from app.domain.authorization import Permission, Principal, Scope
from app.domain.channels import ChannelKind
from app.domain.integration_overview import (
    Installation,
    Service,
    bot_state,
    channel_state,
    contact_center_state,
)
from app.domain.organisations import organisation_by_slug
from app.domain.ports import BotTokenStore, ContactCenterConnections, UnitOfWork, WebexConnections
from app.domain.scheduling import GroupSummary, Organisation
from app.domain.webex_connection import (
    ConnectionState,
    GroupLink,
    MeetingsVia,
    meetings_via,
    state_of,
)

PERMISSION = Permission.INTEGRATIONS_VIEW


@dataclass(frozen=True)
class IntegrationRow:
    """One service on the page.

    Attributes:
        service: Which service.
        state: Its state, in the words of point 10.
        groups: The groups whose work goes through it; empty for a service the whole
            organisation shares (mail, SMS, alerts).
    """

    service: Service
    state: ConnectionState
    groups: tuple[GroupLink, ...] = ()


@dataclass(frozen=True)
class IntegrationsSummary:
    """The read-only page of one organisation."""

    organisation: Organisation
    rows: tuple[IntegrationRow, ...]


class IntegrationsSummaryService:
    """Reads the state of an organisation's connections for who holds ``integrations.view``.

    Args:
        uow: Opens database transactions.
        admin: Decides permissions.
        webex: The organisations' own Webex connections; ``None`` without a settings key.
        contact_center: The organisations' contact-center connections; ``None`` without one.
        bots: The sealed bot tokens, only asked whether one is set; ``None`` without a key.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        admin: AdminService,
        webex: WebexConnections | None,
        contact_center: ContactCenterConnections | None,
        bots: BotTokenStore | None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._admin = admin
        self._webex = webex
        self._contact_center = contact_center
        self._bots = bots

    async def summary(
        self, principal: Principal, organisation: str, installation: Installation
    ) -> IntegrationsSummary:
        """Return the rows of the organisation's page.

        Args:
            principal: Who asks.
            organisation: The organisation's slug.
            installation: What the installation itself has to fall back to; it only decides
                whether a row says *via de installatie*, never what the installation has.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        organisation_id = await self._admin.authorize_organisation(
            principal, PERMISSION, organisation
        )
        webex = await self._webex.get(organisation_id) if self._webex else None
        center = await self._contact_center.get(organisation_id) if self._contact_center else None
        has_bot = await self._bots.has_token(organisation_id) if self._bots else False
        async with self._uow.read() as tx:
            found = await organisation_by_slug(tx, organisation)
            stored = {s.channel: s for s in await tx.get_channel_settings(organisation_id)}
            targets = await tx.alert_targets_of(organisation_id)
            groups = await tx.list_groups(Scope(organisations=frozenset({organisation})))
        meeting_groups = _links(s for s in groups if s.group.video_enabled)
        center_groups = _links(s for s in groups if s.group.dispatch_enabled)
        has_meetings = meetings_via(webex, installation.service_app) is not MeetingsVia.NONE
        rows = (
            IntegrationRow(
                Service.WEBEX,
                state_of(webex, installation.service_app),
                meeting_groups if has_meetings else (),
            ),
            IntegrationRow(
                Service.CONTACT_CENTER,
                contact_center_state(center, webex, installation),
                center_groups if center is not None else (),
            ),
            *(
                IntegrationRow(service, channel_state(stored.get(kind), kind, installation))
                for service, kind in (
                    (Service.EMAIL, ChannelKind.EMAIL),
                    (Service.SMS, ChannelKind.SMS),
                )
            ),
            IntegrationRow(Service.ALERT_BOT, bot_state(has_bot or bool(targets))),
        )
        return IntegrationsSummary(found, rows)


def _links(summaries: Iterable[GroupSummary]) -> tuple[GroupLink, ...]:
    """Return the groups as the page links them."""
    return tuple(GroupLink(s.group.slug, s.group.name) for s in summaries)
