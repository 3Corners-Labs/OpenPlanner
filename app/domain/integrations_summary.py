"""What an organisation admin may read of *Koppelingen*: the state of each connection (ADR 0131 O2).

    summary(org) ─► ``integrations.view`` on the organisation ─► one row per service:
                    its state and the groups that use it

The product owner decided on 2026-12-20 that an organisation admin reads the connections the
organisation set up itself, and nothing else: no form, no test, no secret, no address, no other
organisation and nothing of the installation. Where the organisation uses the installation's
default (the Service App, the fallback mail server) the row says so with one neutral state,
``DEFAULT``, never what the default is. Every read here is scoped to the one organisation and
goes through the stores' ``get`` of that organisation; a secret is never read, because the
stores' domain types hold none.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from app.domain.admin import AdminService
from app.domain.authorization import Permission, Principal, Scope
from app.domain.channels import ChannelKind
from app.domain.contact_center import OrganisationConnection
from app.domain.organisations import organisation_by_slug
from app.domain.ports import BotTokenStore, ContactCenterConnections, UnitOfWork, WebexConnections
from app.domain.scheduling import GroupSummary, Organisation
from app.domain.webex_connection import (
    ConnectionState,
    GroupLink,
    MeetingsVia,
    WebexConnection,
    meetings_via,
    signs_in_with_webex,
    state_of,
)

PERMISSION = Permission.INTEGRATIONS_VIEW


class IntegrationKind(StrEnum):
    """The services of the page, in the order the page shows them."""

    WEBEX = "webex"
    CONTACT_CENTER = "contact_center"
    EMAIL = "email"
    SMS = "sms"
    ALERTS = "alerts"


class IntegrationState(StrEnum):
    """What a row says about a service; always written as a label, never only by colour."""

    OWN = "own"
    """The organisation set the connection up itself and it is complete."""
    INCOMPLETE = "incomplete"
    """The organisation stored a connection, but something it needs is missing."""
    DEFAULT = "default"
    """The organisation has none of its own and the installation's default is used."""
    UNUSED = "unused"
    """Neither a connection of its own nor a default."""


@dataclass(frozen=True)
class IntegrationRow:
    """One service on the page.

    Attributes:
        service: Which service.
        state: Its state.
        groups: The groups whose work goes through it; empty for a service the whole
            organisation shares (mail, SMS, alerts).
    """

    service: IntegrationKind
    state: IntegrationState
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
        self,
        principal: Principal,
        organisation: str,
        *,
        installation_webex: bool,
        installation_mail: bool,
    ) -> IntegrationsSummary:
        """Return the rows of the organisation's page.

        Args:
            principal: Who asks.
            organisation: The organisation's slug.
            installation_webex: Whether the installation has a Service App to fall back to.
            installation_mail: Whether the installation has a mail server to fall back to.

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
        email, sms = stored.get(ChannelKind.EMAIL), stored.get(ChannelKind.SMS)
        meeting_groups = _links(s for s in groups if s.group.video_enabled)
        center_groups = _links(s for s in groups if s.group.dispatch_enabled)
        rows = (
            IntegrationRow(
                IntegrationKind.WEBEX,
                _webex_state(webex, installation_webex),
                meeting_groups
                if meetings_via(webex, installation_webex) is not MeetingsVia.NONE
                else (),
            ),
            IntegrationRow(
                IntegrationKind.CONTACT_CENTER,
                _contact_center_state(center, webex),
                center_groups if center is not None else (),
            ),
            IntegrationRow(
                IntegrationKind.EMAIL,
                _channel_state(email.ready if email else None, installation_mail),
            ),
            IntegrationRow(IntegrationKind.SMS, _channel_state(sms.ready if sms else None, False)),
            IntegrationRow(
                IntegrationKind.ALERTS,
                IntegrationState.OWN if targets or has_bot else IntegrationState.UNUSED,
            ),
        )
        return IntegrationsSummary(found, rows)


def _links(summaries: Iterable[GroupSummary]) -> tuple[GroupLink, ...]:
    """Return the groups as the page links them."""
    return tuple(GroupLink(s.group.slug, s.group.name) for s in summaries)


_FROM_CONNECTION = {
    ConnectionState.OWN: IntegrationState.OWN,
    ConnectionState.INCOMPLETE: IntegrationState.INCOMPLETE,
    ConnectionState.INSTALLATION: IntegrationState.DEFAULT,
    ConnectionState.UNUSED: IntegrationState.UNUSED,
}
"""The card's states (ADR 0131 point 10) in the page's neutral words: the installation's Service App
is only ever *default*."""


def _webex_state(stored: WebexConnection | None, installation: bool) -> IntegrationState:
    """Return the state of the Webex connection, by the rule the organisation's card follows."""
    return _FROM_CONNECTION[state_of(stored, installation)]


def _contact_center_state(
    stored: OrganisationConnection | None, webex: WebexConnection | None
) -> IntegrationState:
    """Return the state of the contact-center connection.

    Complete when both OAuth secrets are stored or, for a ``webex_cc`` connection, when the
    organisation's own Webex connection is complete and signs it in (ADR 0131 point 2).
    """
    if stored is None:
        return IntegrationState.UNUSED
    own_secrets = stored.has_client_secret and stored.has_refresh_token
    if own_secrets or signs_in_with_webex(stored.kind, webex):
        return IntegrationState.OWN
    return IntegrationState.INCOMPLETE


def _channel_state(ready: bool | None, fallback: bool) -> IntegrationState:
    """Return the state of a message channel: ``ready`` is ``None`` when nothing is stored."""
    if ready is None:
        return IntegrationState.DEFAULT if fallback else IntegrationState.UNUSED
    return IntegrationState.OWN if ready else IntegrationState.INCOMPLETE
