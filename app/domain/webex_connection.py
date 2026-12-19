"""An organisation's own Webex connection: one Service App for its services (ADR 0131 points 1-3).

This module is the model; ``webex_connection_service`` changes it. An organisation that runs on a
Webex organisation of its own authorises one Service App there and enters it once, on its
*Koppelingen*: the client id, the client secret and the refresh token its Webex administrator
received, and optionally the Webex API host. The secrets are sealed and
write-only (ADR 0008); the portal sees ``WebexConnection`` only, which says whether a secret is
set. A contact center of kind ``webex_cc`` takes its tokens from this connection; Meetings follow
in a later step of the ADR.

``state_of`` is the one rule for what the card says about it (point 10), and
``signs_in_with_webex`` the one rule for whether a contact center signs in with it (points 2-3).
"""

from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.contact_center import ContactCenterKind, check_service_app

WEBEX_FIELD = "webex_connection."
"""Prefix of the field a refusal names: ``webex_connection.<field>``."""


@dataclass(frozen=True)
class WebexConnection:
    """An organisation's Webex connection as the portal shows it: never a secret.

    Attributes:
        client_id: The Service App's client id.
        api_base_url: The Webex API host; ``None`` uses the installation's (the public one by
            default).
        has_client_secret: Whether a client secret is stored.
        has_refresh_token: Whether a refresh token is stored.
    """

    client_id: str
    api_base_url: str | None
    has_client_secret: bool
    has_refresh_token: bool

    @property
    def complete(self) -> bool:
        """Whether tokens can be had: both secrets are stored."""
        return self.has_client_secret and self.has_refresh_token


class ConnectionState(StrEnum):
    """What the card says about the organisation's Webex connection (ADR 0131 point 10).

    Always written as a label, never only shown by colour.
    """

    OWN = "own"
    """The organisation's own connection, with both secrets."""
    INCOMPLETE = "incomplete"
    """A connection is stored, but a secret is missing: no token can be had."""
    INSTALLATION = "installation"
    """No connection of its own: the installation's Service App is used, for one minor (point 4)."""
    UNUSED = "unused"
    """No connection of its own and no Service App of the installation either."""


class MovePlan(StrEnum):
    """What the start-up move does for one organisation's contact center (ADR 0131 point 3)."""

    MAKE = "make"
    """A ``webex_cc`` record not moved yet, and no connection: its OAuth fields and tokens
    become the connection, then the record is marked as moved."""
    MARK = "mark"
    """Not moved yet, but a connection was made in the portal first: it is kept, and the record
    is only marked, so a removal later sticks."""
    NOTHING = "nothing"
    """Moved before, of another kind, without a client id, or no contact center at all."""


def signs_in_with_webex(kind: ContactCenterKind, connection: WebexConnection | None) -> bool:
    """Whether a contact center of ``kind`` signs in with the organisation's Webex connection.

    ADR 0131 points 2-3: a ``webex_cc`` contact center takes its tokens from the connection once
    it is complete; before that, and for another kind, it keeps its own OAuth fields. The one
    rule the contact-center service, its card and the dispatcher follow.
    """
    return kind is ContactCenterKind.WEBEX_CC and connection is not None and connection.complete


def state_of(connection: WebexConnection | None, installation_configured: bool) -> ConnectionState:
    """Return the state the card shows for ``connection``.

    Args:
        connection: The organisation's connection, or ``None``.
        installation_configured: Whether the installation has a Service App to fall back to.
    """
    if connection is not None:
        return ConnectionState.OWN if connection.complete else ConnectionState.INCOMPLETE
    return ConnectionState.INSTALLATION if installation_configured else ConnectionState.UNUSED


@dataclass(frozen=True)
class WebexConnectionChange:
    """What an administrator submits for the organisation's Webex connection.

    A ``None`` secret keeps the stored one (write-only fields render empty). An empty API host
    means the installation's. The shapes are those of ADR 0032: an https host with at most a port
    and never an internal one, a client id of ``[A-Za-z0-9_.:-]{1,200}``, secrets of printable
    characters without spaces.

    Raises:
        DomainError: ``invalid_configuration`` naming the refused field.
    """

    client_id: str
    api_base_url: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    refresh_token: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Validate every field and drop a trailing slash; secrets are checked for shape only."""
        host = check_service_app(
            WEBEX_FIELD,
            self.api_base_url or None,
            self.client_id,
            self.client_secret,
            self.refresh_token,
        )
        object.__setattr__(self, "api_base_url", host)

    def moves(self, stored: WebexConnection) -> bool:
        """Whether this change names another Service App than ``stored``: client id or host.

        Its stored secrets were given to that one, so they are not sent to another without being
        typed again (ADR 0131 point 1).
        """
        return (stored.client_id, stored.api_base_url) != (self.client_id, self.api_base_url)

    @property
    def sends_both_secrets(self) -> bool:
        """Whether the client secret and the refresh token are both in this change."""
        return bool(self.client_secret and self.refresh_token)

    @property
    def secrets_sent(self) -> tuple[str, ...]:
        """Return the names of the secrets this change replaces (for the audit, never values)."""
        sent = (("client_secret", self.client_secret), ("refresh_token", self.refresh_token))
        return tuple(name for name, value in sent if value)
