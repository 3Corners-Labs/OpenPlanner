"""An organisation's own webhook address: whether it exists, and its pause (ADR 0124, 0131).

An organisation has addresses of its own for its platforms: its contact center's
(``/webhooks/contact-center/{kind}/{org}``, ADR 0032 point 10), the deliveries of that contact
center's conversation messages (ADR 0124 point 15) and its Webex connection's
(``/webhooks/webex/{org}``, ADR 0131 point 7). The gate asks each the same question, through
``find_target``: does the organisation exist, does its connection hold a secret for this
address, and which networks and pause apply. The connection's service supplies only how its
secrets and its state are read. The pause of each connection follows one rule,
``set_pause``: the state wanted is given, never toggled, and only a change is audited.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.domain.errors import DomainError, ErrorCode
from app.domain.networks import NetworkList
from app.domain.scheduling import is_slug
from app.domain.webhook_secrets import WebhookSecrets

PAUSE_AUDIT = {True: "resume", False: "pause"}
"""The audit action of setting the pause (``<connection>.pause`` or ``.resume``), written only
when the state changes; never a value."""


@dataclass(frozen=True)
class AddressState:
    """What applies to a connection's addresses besides their secret.

    Attributes:
        allowed_networks: The connection's own list of source networks (ADR 0124 point 3);
            empty: the installation's default applies.
        inbound_enabled: Whether its addresses handle their events (ADR 0124 point 9).
    """

    allowed_networks: NetworkList = NetworkList()
    inbound_enabled: bool = True


@dataclass(frozen=True)
class WebhookTarget:
    """Where an organisation's own webhook address stands: found, or missing.

    Attributes:
        organisation_id: The organisation's id; ``None`` when the address does not exist.
        secrets: The webhook secrets its events are signed with: the current one, the previous
            one inside its overlap and the time of the rotation (ADR 0124 point 8); ``None``
            when missing.
        organisation: The organisation's slug, set only when that organisation exists (and has
            no connection); ``None`` when it does not, so a slug a caller made up is never
            handed on.
        allowed_networks: The connection's own list of source networks (ADR 0124 point 3);
            empty: the installation's default applies; unreadable: no call is accepted.
        inbound_enabled: Whether the address handles its events (ADR 0124 point 9); off: a
            verified event is dropped.
    """

    organisation_id: int | None = None
    secrets: WebhookSecrets | None = None
    organisation: str | None = None
    allowed_networks: NetworkList = NetworkList()
    inbound_enabled: bool = True

    @property
    def secret(self) -> str | None:
        """The current webhook secret; ``None`` when missing."""
        return self.secrets.current if self.secrets else None

    @property
    def found(self) -> bool:
        """Whether the address exists: an organisation connected to the platform, with a secret."""
        return self.organisation_id is not None and self.secrets is not None


async def find_target(
    slug: str,
    organisation_id_of: Callable[[str], Awaitable[int | None]],
    secrets_of: Callable[[int], Awaitable[WebhookSecrets | None]],
    state_of: Callable[[int], Awaitable[AddressState]],
) -> WebhookTarget:
    """Return whether the organisation ``slug`` has this address, and what applies to it.

    No permission is asked: the caller is a platform, authenticated by the signature that the
    secret found here verifies.

    Args:
        slug: The organisation's slug as it came in the address; any text.
        organisation_id_of: Looks up an organisation's id by its slug.
        secrets_of: Reads the address's secrets of a connection; ``None`` without them.
        state_of: Reads the connection's networks and pause.

    Returns:
        The organisation's id, secrets and state when the address exists. Otherwise ``found``
        is false, and ``organisation`` names the slug only when that organisation exists.
    """
    if not is_slug(slug):
        return WebhookTarget()
    organisation_id = await organisation_id_of(slug)
    if organisation_id is None:
        return WebhookTarget()
    secrets = await secrets_of(organisation_id)
    if secrets is None:
        return WebhookTarget(organisation=slug)
    state = await state_of(organisation_id)
    return WebhookTarget(
        organisation_id, secrets, slug, state.allowed_networks, state.inbound_enabled
    )


class _Pausable(Protocol):
    """A connection's view: whether its addresses handle their events."""

    @property
    def inbound_enabled(self) -> bool:
        """Whether the addresses handle their events."""
        ...


class PausableConnections(Protocol):
    """The part of a connection store that the pause reads and changes."""

    async def get(self, organisation_id: int) -> _Pausable | None:
        """Return the organisation's connection, or ``None``."""
        ...

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        """Pause or resume the connection's addresses; nothing else changes."""
        ...


async def set_pause(
    connections: PausableConnections,
    organisation_id: int,
    *,
    enabled: bool,
    now: datetime,
    audit: Callable[[str], Awaitable[None]],
    missing: str,
) -> bool:
    """Pause or resume an organisation's connection's addresses (ADR 0124 point 9).

    The one rule of both connections' pause, after the caller authorised: the state wanted is
    given, never toggled, so a stale page that presses the same button twice does the same thing
    twice; ``audit`` is called with the action (``pause`` or ``resume``) before the change, and
    only when the state changes. It never makes a secret and never registers.

    Args:
        connections: The connection store.
        organisation_id: The organisation.
        enabled: Whether the addresses should handle their events.
        now: The moment of the change.
        audit: Records the change; called with ``pause`` or ``resume``.
        missing: The field the refusal names without a connection.

    Returns:
        Whether the state changed.

    Raises:
        DomainError: ``invalid_configuration`` naming ``missing`` without a connection.
    """
    stored = await connections.get(organisation_id)
    if stored is None:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, missing)
    if stored.inbound_enabled == enabled:
        return False
    await audit(PAUSE_AUDIT[enabled])
    await connections.set_inbound_enabled(organisation_id, enabled, now)
    return True
