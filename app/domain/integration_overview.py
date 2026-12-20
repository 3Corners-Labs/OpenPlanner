"""Platform *Koppelingen*: one row per organisation with the state of each service (ADR 0131).

Point 12: the platform page is the installation and an overview. Per organisation it shows the
state of each of its connections to an outside platform, in the four words of point 10, and a
link to that organisation's *Koppelingen*; never an edit form (ADR 0047). The rules here are the
ones the organisation's own cards and the adapters follow:

- **Webex** (Meetings): ``state_of``, as the organisation's Webex card says it.
- **Contact center**: a connection of the organisation's own signs in with its Webex connection
  (``signs_in_with_webex``) or with both OAuth secrets of its own; without both it gives no
  dispatcher and its tasks wait (``app.adapters.organisation_dispatch``), so it is incomplete.
  Without a connection the installation's dispatcher takes its tasks, for one minor (ADR 0032
  point 11).
- **Email**: the organisation's SMTP server, or the installation's fallback server
  (``SMTP_HOST``), which is no migration window and so is a state of its own.
- **SMS** and the **alert bot**: the organisation's own credentials only; nothing falls back.

    rows   integrations.manage   the organisations in the reader's scope, each with its states

The service reads; it changes nothing and records nothing. What the installation has (its
Service App, its dispatcher, its mail server) is passed per call, as the wiring is rebuilt when
the settings change.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.domain.authorization import Permission, Principal, scope_for
from app.domain.channel_settings import ChannelSettings
from app.domain.channels import ChannelKind
from app.domain.contact_center import OrganisationConnection
from app.domain.ports import BotTokenStore, ContactCenterConnections, UnitOfWork, WebexConnections
from app.domain.scheduling import Organisation
from app.domain.webex_connection import (
    ConnectionState,
    WebexConnection,
    signs_in_with_webex,
    state_of,
)


class Service(StrEnum):
    """A column of the overview: one service an organisation reaches an outside platform for."""

    WEBEX = "webex"
    CONTACT_CENTER = "contact_center"
    EMAIL = "email"
    SMS = "sms"
    ALERT_BOT = "alert_bot"


class ServiceState(StrEnum):
    """What the overview says about one service of one organisation (ADR 0131 point 10).

    Always written as a label, never only shown by colour.
    """

    OWN = "own"
    """The organisation's own connection, complete."""
    INCOMPLETE = "incomplete"
    """A connection of its own is stored, but it cannot be used yet."""
    INSTALLATION = "installation"
    """None of its own: the installation's, for one minor (ADR 0131 point 4, ADR 0032 point 11)."""
    FALLBACK = "fallback"
    """None of its own: the installation's mail server, which stays (no migration window)."""
    UNUSED = "unused"
    """None of its own and nothing of the installation's to fall back to."""


_FROM_CONNECTION = {
    ConnectionState.OWN: ServiceState.OWN,
    ConnectionState.INCOMPLETE: ServiceState.INCOMPLETE,
    ConnectionState.INSTALLATION: ServiceState.INSTALLATION,
    ConnectionState.UNUSED: ServiceState.UNUSED,
}
"""The Webex card's state as the overview writes it: the same four words."""


@dataclass(frozen=True)
class Installation:
    """What the installation itself has to fall back to, read when the page is shown.

    Attributes:
        service_app: Whether it has a Webex Service App (``WEBEX_CLIENT_*``).
        contact_center: Whether it has a contact-center dispatcher of its own.
        mail: Whether it has a fallback mail server (``SMTP_HOST``).
    """

    service_app: bool
    contact_center: bool
    mail: bool


@dataclass(frozen=True)
class OrganisationRow:
    """One organisation on the overview, with the state of each service."""

    organisation: Organisation
    states: dict[Service, ServiceState]


def webex_state(connection: WebexConnection | None, installation: Installation) -> ServiceState:
    """Return the state of the organisation's Webex connection, as its card says it."""
    return _FROM_CONNECTION[state_of(connection, installation.service_app)]


def contact_center_state(
    stored: OrganisationConnection | None,
    webex: WebexConnection | None,
    installation: Installation,
) -> ServiceState:
    """Return the state of the organisation's contact center.

    Args:
        stored: Its own contact-center connection, or ``None``.
        webex: Its own Webex connection, which a ``webex_cc`` one signs in with once complete.
        installation: What the installation falls back to.
    """
    if stored is None:
        return ServiceState.INSTALLATION if installation.contact_center else ServiceState.UNUSED
    if signs_in_with_webex(stored.kind, webex) or (
        stored.has_client_secret and stored.has_refresh_token
    ):
        return ServiceState.OWN
    return ServiceState.INCOMPLETE


def channel_state(stored: ChannelSettings | None, *, fallback: bool) -> ServiceState:
    """Return the state of a message channel; ``fallback``: the installation has one for it."""
    if stored is not None:
        return ServiceState.OWN if stored.ready else ServiceState.INCOMPLETE
    return ServiceState.FALLBACK if fallback else ServiceState.UNUSED


def bot_state(has_bot: bool) -> ServiceState:
    """Return the state of the alert bot: the organisation's own token, or none."""
    return ServiceState.OWN if has_bot else ServiceState.UNUSED


class IntegrationOverviewService:
    """Reads the overview of platform *Koppelingen* (ADR 0131 point 12).

    Args:
        uow: Opens database transactions (the organisations and their channel settings).
        contact_centers: The organisations' contact-center connections; ``None`` without a
            settings key, when none can be kept.
        webex: The organisations' Webex connections; ``None`` likewise.
        bots: The bot tokens; ``None`` likewise.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        contact_centers: ContactCenterConnections | None,
        webex: WebexConnections | None,
        bots: BotTokenStore | None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._contact_centers = contact_centers
        self._webex = webex
        self._bots = bots

    async def rows(self, principal: Principal, installation: Installation) -> list[OrganisationRow]:
        """Return one row per organisation whose integrations ``principal`` may manage."""
        async with self._uow.read() as tx:
            organisations = await tx.list_organisations(
                scope_for(principal, Permission.INTEGRATIONS_MANAGE)
            )
            channels = {
                o.id: {s.channel: s for s in await tx.get_channel_settings(o.id)}
                for o in organisations
            }
        return [await self._row(o, channels[o.id], installation) for o in organisations]

    async def _row(
        self,
        organisation: Organisation,
        channels: dict[ChannelKind, ChannelSettings],
        installation: Installation,
    ) -> OrganisationRow:
        """Return the states of one organisation."""
        webex = await self._webex.get(organisation.id) if self._webex else None
        stored = await self._contact_centers.get(organisation.id) if self._contact_centers else None
        has_bot = await self._bots.has_token(organisation.id) if self._bots else False
        return OrganisationRow(
            organisation,
            {
                Service.WEBEX: webex_state(webex, installation),
                Service.CONTACT_CENTER: contact_center_state(stored, webex, installation),
                Service.EMAIL: channel_state(
                    channels.get(ChannelKind.EMAIL), fallback=installation.mail
                ),
                Service.SMS: channel_state(channels.get(ChannelKind.SMS), fallback=False),
                Service.ALERT_BOT: bot_state(has_bot),
            },
        )
