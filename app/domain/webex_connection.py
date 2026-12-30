"""An organisation's own Webex connection: one Service App for its services (ADR 0131 points 1-3).

This module is the model; ``webex_connection_service`` changes it. An organisation that runs on a
Webex organisation of its own authorises one Service App there and enters it once, on its
*Koppelingen*: the client id, the client secret and the refresh token its Webex administrator
received, and optionally the Webex API host. The secrets are sealed and
write-only (ADR 0008); the portal sees ``WebexConnection`` only, which says whether a secret is
set. A contact center of kind ``webex_cc`` takes its tokens from this connection, and the
organisation's groups meet through it once it is complete.

The connection also has an address of its own for the video platform's webhooks,
``/webhooks/webex/{organisation}`` (point 7), signed with a secret the server makes and never
shows; ``WebhookRegistration`` is what registering it came to (point 8).

``state_of`` is the one rule for what the card says about it (point 10),
``signs_in_with_webex`` the one rule for whether a contact center signs in with it (points 2-3),
and ``meets_through_own`` the one rule for whether its new meetings, and so the guests of its call
page (ADR 0123 point 17), go through it (point 4).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.contact_center import (
    ContactCenterKind,
    OrganisationConnection,
    Registration,
    check_service_app,
)
from app.domain.scheduling import Group
from app.domain.trial_account import TrialAccountOf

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
        webhook_secret_at: When the secret of its webhook address was made (point 7); ``None``
            before one exists.
        has_previous_webhook_secret: Whether the secret before the last rotation is still held;
            whether it still verifies is the clock's decision (ADR 0124 point 8).
        inbound_enabled: Whether its address handles its events (the pause of ADR 0124 point
            9); off: a verified event is answered 204 and dropped.
    """

    client_id: str
    api_base_url: str | None
    has_client_secret: bool
    has_refresh_token: bool
    webhook_secret_at: datetime | None = None
    has_previous_webhook_secret: bool = False
    inbound_enabled: bool = True

    @property
    def complete(self) -> bool:
        """Whether tokens can be had: both secrets are stored."""
        return self.has_client_secret and self.has_refresh_token


class ConnectionState(StrEnum):
    """What a card says about one of the organisation's connections (ADR 0131 point 10).

    The Webex connection, the contact center and the mail and SMS channels, on the
    organisation's *Koppelingen* and on the platform's overview (point 12). Always written as a
    label, never only shown by colour.
    """

    OWN = "own"
    """The organisation's own connection, with both secrets."""
    INCOMPLETE = "incomplete"
    """A connection is stored, but a secret is missing: no token can be had."""
    INSTALLATION = "installation"
    """No connection of its own: the installation's, for one minor (the contact center, ADR 0032
    point 11); a migration window that a later version closes."""
    FALLBACK = "fallback"
    """No connection of its own: the installation's default, which stays (its Service App for
    Meetings, point 4 as decided on 2026-12-20, or its mail server)."""
    UNUSED = "unused"
    """No connection of its own and nothing of the installation's to fall back to."""


class MeetingsVia(StrEnum):
    """Which connection makes the organisation's new meetings (``VideoChoice.for_new``)."""

    OWN = "own"
    """Its own Webex connection, which is complete."""
    INSTALLATION = "installation"
    """The installation's Service App: the fallback of point 4."""
    NONE = "none"
    """Neither: its groups get no meetings."""


@dataclass(frozen=True)
class GroupLink:
    """A group the card links to: its slug and its name."""

    slug: str
    name: str


@dataclass(frozen=True)
class WebexUsage:
    """What uses an organisation's Webex connection, for its card (ADR 0131 points 6, 10).

    Attributes:
        via: Which connection makes the organisation's new meetings.
        groups: The organisation's groups with video, whose new meetings go through ``via``.
        elsewhere: How many of the organisation's upcoming meetings another connection made:
            they stay there (point 6), so the card names them.
    """

    via: MeetingsVia
    groups: tuple[GroupLink, ...]
    elsewhere: int

    @property
    def names_meetings(self) -> bool:
        """Whether the card's list says something about meetings."""
        return self.via is MeetingsVia.INSTALLATION or (
            self.via is MeetingsVia.OWN and bool(self.groups)
        )


REGISTRATION_ORDER = (
    Registration.FAILED,
    Registration.GONE,
    Registration.REFUSED,
    Registration.NOT_READY,
    Registration.REPLACED,
    Registration.REGISTERED,
    Registration.UNTOUCHED,
)
"""The outcomes of a registration from the worst to the best: the card names the worst."""


@dataclass(frozen=True)
class WebhookRegistration:
    """What registering an organisation's own webhooks came to (ADR 0131 point 8).

    Attributes:
        meetings: The video platform's webhooks, one set per host account of its groups, at its
            own address. ``NOT_READY`` when there is nothing to register them with or for: no
            complete connection, no secret, no host account.
        contact_center: The subscription of its ``webex_cc`` connection; ``None`` when it has
            none or the registration did not touch it (a rotation of the Webex secret).
    """

    meetings: Registration
    contact_center: Registration | None = None

    @property
    def outcome(self) -> Registration:
        """Return the worst of the two outcomes: the one the confirmation names."""
        found = {self.meetings, *([self.contact_center] if self.contact_center else [])}
        return next(o for o in REGISTRATION_ORDER if o in found)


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


def contact_center_signs_in(stored: OrganisationConnection, webex: WebexConnection | None) -> bool:
    """Whether the organisation's contact center can sign in, so that it gets a dispatcher.

    The rule of ``app.adapters.organisation_dispatch``, which decides on the credentials
    themselves: only a ``webex_cc`` connection is dispatched to, with the organisation's complete
    Webex connection (``signs_in_with_webex``) or with both OAuth secrets of its own. Without
    that its tasks wait; they never go to the installation's tenant.
    """
    return stored.kind is ContactCenterKind.WEBEX_CC and (
        signs_in_with_webex(stored.kind, webex)
        or (stored.has_client_secret and stored.has_refresh_token)
    )


def state_of(connection: WebexConnection | None, installation_configured: bool) -> ConnectionState:
    """Return the state the card shows for ``connection``.

    Args:
        connection: The organisation's connection, or ``None``.
        installation_configured: Whether the installation has a Service App to fall back to.
    """
    if connection is not None:
        return ConnectionState.OWN if connection.complete else ConnectionState.INCOMPLETE
    return ConnectionState.FALLBACK if installation_configured else ConnectionState.UNUSED


def meets_through_own(connection: WebexConnection | None) -> bool:
    """Whether the organisation's new meetings go through its own Webex connection (point 4).

    Once it is complete; until then the installation's Service App makes them. The one rule
    ``VideoChoice.for_new`` follows through ``OrganisationVideo``, the card shows
    (``meetings_via``) and the gate of the call page reads (which Service App check counts for
    the guests, ADR 0123 point 17).
    """
    return connection is not None and connection.complete


def meetings_via(connection: WebexConnection | None, installation_configured: bool) -> MeetingsVia:
    """Return which connection makes the organisation's new meetings (``VideoChoice.for_new``).

    Its own once it is complete (``meets_through_own``); until then the installation's Service
    App, when there is one (point 4).
    """
    if meets_through_own(connection):
        return MeetingsVia.OWN
    return MeetingsVia.INSTALLATION if installation_configured else MeetingsVia.NONE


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


def meeting_hosts(groups: Iterable[Group], trial_account_of: TrialAccountOf) -> tuple[str, ...]:
    """Return the host accounts of the groups with video, each once, lower case and sorted.

    With them the trial account of a group's organisation while the group offers a trial call
    (ADR 0164): its events tell that the participant entered.

    Each needs its own set of the video platform's webhooks (``hostEmail`` filter, ADR 0131
    point 8); the registration, its check and ``webhooks-reset --organisation`` go by this list.
    """
    found: set[str | None] = set()
    for group in groups:
        if not group.video_enabled:
            continue
        found.add(group.video_host_email)
        account = trial_account_of(group.organisation_id) if group.trial_call_enabled else None
        found.add(account.host_email if account else None)
    return tuple(sorted({h.strip().lower() for h in found if h and h.strip()}))
