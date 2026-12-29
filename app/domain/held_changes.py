"""A heavy change that waits for approval: what it is, and its rules (ADR 0162 step 4).

An installation chooses who approves (``ApprovalMode``). The log always says which it was::

    two people         proposed ─► another superuser approves ─► who proposed it carries it out
    one administrator  proposed ─► every recipient is told ─► the waiting time passes
                                 ─► who proposed it carries it out
    either             a recipient, a superuser or who proposed it stops it ─► over

Nothing happens by itself: the approval only opens the door, and the person who proposed the
change makes it, with the rights they have at that moment. The request is kept as it was sent
(sealed, and deleted as soon as the change is over), so what is carried out is what was approved.

The waiting time runs from the first message that reached a recipient of the platform: a wait
nobody was told about protects nobody.
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from hmac import new as hmac_new
from secrets import token_urlsafe

from app.domain.authorization import Role
from app.domain.staff import StaffMember, StaffStatus
from app.domain.tokens import SALT_BYTES, hash_token, token_matches

MODE_KEY = "heavy_change_approval"
"""The setting that chooses who approves; the environment or the host alone ends it."""
WAIT_KEY = "heavy_change_wait_hours"
"""The setting with the waiting time of one administrator."""

_STOP_PURPOSE = b"stop:"
RETRY_AFTER = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
"""Waits after a message that failed; the last one repeats until the change is over."""


class ApprovalMode(StrEnum):
    """Who approves a heavy change on this installation."""

    NONE = "none"
    """Not chosen yet: no change waits, and *System status* says so."""
    TWO_PEOPLE = "two_people"
    ONE_ADMINISTRATOR = "one_administrator"


class HeldState(StrEnum):
    """Where a held change is."""

    WAITING = "waiting"
    APPROVED = "approved"
    CARRYING_OUT = "carrying_out"
    """Its own route is making it now; for a moment, unless the process stops."""
    CARRIED_OUT = "carried_out"
    INTERRUPTED = "interrupted"
    """The process stopped while it was made: nobody knows whether it was."""
    STOPPED = "stopped"
    LAPSED = "lapsed"

    @property
    def open(self) -> bool:
        """Whether the change can still happen, so also whether it can be stopped."""
        return self in (HeldState.WAITING, HeldState.APPROVED, HeldState.CARRYING_OUT)


class HeldKind(StrEnum):
    """Every heavy change that waits: a closed list, each with a name in the catalogue."""

    LOG_DESTINATION_CREATE = "log_destination.create"
    LOG_DESTINATION_UPDATE = "log_destination.update"
    LOG_DESTINATION_ENABLE = "log_destination.enable"
    LOG_DESTINATION_DISABLE = "log_destination.disable"
    LOG_DESTINATION_DELETE = "log_destination.delete"
    ALERT_TARGET_REMOVE = "alert_target.remove"
    ALERT_BOT_CHANGE = "alert_bot.change"
    PROVIDER_CREATE = "identity_provider.create"
    PROVIDER_UPDATE = "identity_provider.update"
    PROVIDER_ENABLE = "identity_provider.enable"
    PROVIDER_DELETE = "identity_provider.delete"
    LOGIN_DOMAIN_CLAIM = "login_domain.claim"
    LOGIN_DOMAIN_REMOVE = "login_domain.remove"
    LOGIN_MAPPING_CHANGE = "login_mapping.change"
    SUPERUSER_INVITE = "superuser.invite"
    SUPERUSER_GRANT = "superuser.grant"
    SUPERUSER_ENABLE = "superuser.enable"
    SUPERUSER_ADDRESS = "superuser.address"
    SUPERUSER_RESET = "superuser.reset"
    SUPERUSER_REINSTATE = "superuser.reinstate"
    SUPERUSER_ERASE = "superuser.erase"
    ORGANISATION_DELETE = "organisation.delete"
    API_ENABLE = "api.enable"
    API_CLIENT_CREATE = "api_client.create"
    API_CLIENT_UPDATE = "api_client.update"
    API_CLIENT_ROTATE = "api_client.rotate"
    API_CLIENT_ENABLE = "api_client.enable"
    CONFIGURATION_EXPORT = "configuration.export"
    CONFIGURATION_APPLY = "configuration.apply"
    MAIL_SERVER_CHANGE = "mail_server.change"
    APPROVAL_LOOSEN = "approval.loosen"


@dataclass(frozen=True)
class Line:
    """One thing the approver sees of a change.

    Attributes:
        label: The catalogue key of what it is.
        after: What it becomes; a switch is a ``bool``, so a text ``on`` stays a text.
        before: What it is now; empty when it is new.
        secret: A secret is set: that is shown, its value never.
        about: It says what the change is about, and is not a value that changes.
        keys: ``after`` and ``before`` are catalogue keys, with a space between two.
        detail: What stands behind the label, as it is: a part of a configuration document.
        empty: The catalogue key of what an empty ``after`` means, where that is not "nothing":
            a client without networks may come from any address.
    """

    label: str
    after: str | bool = field(default="", repr=False)
    before: str | bool = field(default="", repr=False)
    secret: bool = False
    about: bool = False
    keys: bool = False
    detail: str = field(default="", repr=False)
    empty: str = ""


@dataclass(frozen=True)
class HeldRequest:
    """The request that waits, as it was sent. It can hold a secret or a colleague's address.

    Attributes:
        path: The portal's route it was sent to.
        body: The form, URL-encoded; a passphrase is taken out of it.
        lines: What the approver sees.
        document: The configuration document, for ``configuration.apply``.
        passphrase: Whether the passphrase is typed again when it is carried out.
    """

    path: str
    body: str = field(default="", repr=False)
    lines: tuple[Line, ...] = ()
    document: bytes | None = field(default=None, repr=False)
    passphrase: bool = False


@dataclass(frozen=True)
class HeldChange:
    """A heavy change that waits, or what is left of one that is over.

    Attributes:
        id: Database id; ``None`` before it is stored.
        kind: What it does.
        organisation: The slug of the organisation it is about; ``None`` for the platform.
        mode: Who approves this one: the choice of the installation when it was proposed.
        wait: The waiting time then, for one administrator.
        proposer: Subject of who proposed it.
        proposed_at: When (UTC).
        salt: What its stop link is derived from.
        token_hash: SHA-256 of the token in that link.
        state: Where it is.
        told: Ids of the alert targets that got the message.
        told_at: When the first recipient of the platform got it; the wait starts there.
        tries: How often a message failed.
        tell_at: When the message is tried again.
        approved_at: When it was approved, or the waiting time was over.
        claimed_at: When who proposed it started to carry it out.
        closed_at: When it was over.
        request: What waits; ``None`` once it is over, or when it can no longer be opened.
    """

    id: int | None
    kind: HeldKind
    organisation: str | None
    mode: ApprovalMode
    wait: timedelta
    proposer: str
    proposed_at: datetime
    salt: str = field(repr=False)
    token_hash: str = field(repr=False)
    state: HeldState = HeldState.WAITING
    told: tuple[int, ...] = ()
    told_at: datetime | None = None
    tries: int = 0
    tell_at: datetime | None = None
    approved_at: datetime | None = None
    claimed_at: datetime | None = None
    closed_at: datetime | None = None
    request: HeldRequest | None = field(default=None, repr=False)

    @property
    def ripe_at(self) -> datetime | None:
        """When the waiting time of one administrator is over; ``None`` while it did not start."""
        if self.mode is not ApprovalMode.ONE_ADMINISTRATOR or self.told_at is None:
            return None
        return self.told_at + self.wait

    def lapses_at(self, open_for: timedelta) -> datetime:
        """When it is over by itself: ``open_for`` after it was proposed, or could be made."""
        return (self.approved_at or self.ripe_at or self.proposed_at) + open_for

    def closed(self, state: HeldState, now: datetime) -> "HeldChange":
        """Return it as over: what it held is gone with it."""
        return replace(self, state=state, closed_at=now, request=None)


def stop_token(keys: Sequence[bytes], salt: str, token_hash: str | None = None) -> str:
    """Return the token of the link that stops a change, derived so the worker can send it.

    Hexadecimal, because a Webex space reads ``_`` as markup. ``keys`` is the current management
    token key, then the previous one while a rotation runs (ADR 0094): the first that matches
    ``token_hash`` made the link.
    """
    found = [hmac_new(k, _STOP_PURPOSE + salt.encode(), sha256).hexdigest() for k in keys]
    return next((t for t in found if token_hash and token_matches(t, token_hash)), found[0])


def new_stop_link(keys: Sequence[bytes]) -> tuple[str, str]:
    """Return the salt and the token hash of a new change."""
    salt = token_urlsafe(SALT_BYTES)
    return salt, hash_token(stop_token(keys, salt))


def loosens(key: str, old: object, new: object) -> bool:
    """Whether a changed setting makes a heavy change easier to get through.

    From two people to one administrator, and a shorter wait. Ending the approval is not in it:
    the portal never does that.
    """
    if key == MODE_KEY:
        return (old, new) == (ApprovalMode.TWO_PEOPLE, ApprovalMode.ONE_ADMINISTRATOR)
    return key == WAIT_KEY and int(str(new)) < int(str(old))


def mailbox(member: StaffMember | None) -> str | None:
    """Return the verified address of a person, as compared; ``None`` when there is none."""
    return member.email.strip().casefold() if member is not None and member.email else None


def two_people(proposer: StaffMember | None, approver: StaffMember | None) -> bool:
    """Whether two accounts can be two people: other subjects, known and other addresses.

    An address the provider does not give cannot be compared, so it does not count. That two
    addresses are two people is a promise of the organisation; software cannot see it.
    """
    one, other = mailbox(proposer), mailbox(approver)
    if proposer is None or approver is None or one is None or other is None:
        return False
    return proposer.subject != approver.subject and one != other


def has_second(staff: Iterable[StaffMember], subject: str) -> bool:
    """Whether somebody else could approve what ``subject`` proposes."""
    active = [m for m in staff if m.status is StaffStatus.ACTIVE and Role.SUPERUSER in m.roles]
    me = next((m for m in active if m.subject == subject), None)
    return any(two_people(me, other) for other in active)


def next_try(tries: int, now: datetime) -> datetime:
    """Return when a message is sent again after its ``tries``-th failure."""
    return now + RETRY_AFTER[min(tries, len(RETRY_AFTER)) - 1]


def told_platform(told: Collection[int], platform: Collection[int]) -> bool:
    """Whether a recipient of the platform got the message."""
    return not set(told).isdisjoint(platform)
