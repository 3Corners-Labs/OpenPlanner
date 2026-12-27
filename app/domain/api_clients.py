"""API clients of the machine API and their credentials (ADR 0023).

An API client is a contact-center bot that the superuser registered. It authenticates with
OAuth 2.0 client credentials: a public ``client_id`` and a secret, exchanged for a short-lived
opaque access token. Secrets and tokens are 256-bit random values; the database keeps only
their SHA-256, so a database copy cannot call the API. Comparisons use
``hmac.compare_digest``. The prefixes make leaked values recognisable to secret scanners.

    ops_<secret> ──POST /oauth/token──► opa_<token> (10 min) ──Bearer──► API call
"""

import hashlib
import hmac
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.domain import networks as net
from app.domain.authorization import OPERATIONS_SCOPES, ApiScope, ClientGrant
from app.domain.errors import DomainError, ErrorCode

CLIENT_ID_PREFIX = "opc_"
OPERATIONS_CLIENT_ID = f"{CLIENT_ID_PREFIX}installation-operations"
"""The one client the host declares (ADR 0159); a public name, the same everywhere."""
SECRET_PREFIX = "ops_"  # noqa: S105  # nosec B105 - a public prefix
TOKEN_PREFIX = "opa_"  # noqa: S105  # nosec B105 - a public prefix
_RANDOM_BYTES = 32

ACCESS_TOKEN_LIFETIME = timedelta(minutes=10)
MAX_ACTIVE_TOKENS = 5
"""Live tokens per client; issuing one more revokes the oldest."""

SECRET_LIFETIME_DAYS = (90, 180, 365)
"""How long a client secret may live; the superuser picks one and rotates before it ends."""

SECRET_EXPIRY_WARNING = timedelta(days=30)
MAX_NAME_LENGTH = 80
MAX_NETWORKS = 20
"""Networks one client may list (ADR 0023); its own limit, not the display links' (ADR 0117)."""

_CLIENT_ID = re.compile(r"^opc_[A-Za-z0-9_-]{16,64}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def new_client_id() -> str:
    """Return a fresh public client identifier."""
    return CLIENT_ID_PREFIX + secrets.token_urlsafe(16)


def new_secret() -> str:
    """Return a fresh client secret (shown once to the superuser)."""
    return SECRET_PREFIX + secrets.token_urlsafe(_RANDOM_BYTES)


def new_access_token() -> str:
    """Return a fresh access token (given once to the client)."""
    return TOKEN_PREFIX + secrets.token_urlsafe(_RANDOM_BYTES)


def credential_hash(value: str) -> str:
    """Return the hex SHA-256 of a secret or token, the only form that is stored."""
    return hashlib.sha256(value.encode()).hexdigest()


def credential_matches(value: str, stored_hash: str) -> bool:
    """Return whether ``value`` hashes to ``stored_hash``, in constant time."""
    return hmac.compare_digest(credential_hash(value), stored_hash)


def is_client_id(value: str) -> bool:
    """Return whether ``value`` has the shape of a client id (safe to log and audit)."""
    return bool(_CLIENT_ID.fullmatch(value))


def address_allowed(networks: tuple[str, ...], address: str | None) -> bool:
    """Return whether ``address`` lies in one of ``networks``; no networks allows any.

    An IPv4 address written as IPv6 counts as the IPv4 address (ADR 0124 step 2a).
    """
    return not networks or net.in_any(address, networks)


@dataclass(frozen=True)
class ApiSettings:
    """The superuser's switches for the machine API; both off until switched on.

    Attributes:
        enabled: Whether tokens are issued and accepted (the emergency stop when off).
        docs_public: Whether the OpenAPI spec and documentation page are served.
        updated_at: When a switch last changed, if ever.
    """

    enabled: bool = False
    docs_public: bool = False
    updated_at: datetime | None = None


@dataclass(frozen=True)
class ClientDraft:
    """What the superuser enters for a client. Build it with ``ClientDraft.create``."""

    name: str
    organisation: str
    groups: frozenset[str]
    scopes: frozenset[ApiScope]
    networks: tuple[str, ...]

    @classmethod
    def create(
        cls,
        *,
        name: str,
        organisation: str,
        groups: Iterable[str],
        scopes: Iterable[str],
        networks: Iterable[str],
    ) -> "ClientDraft":
        """Validate raw form input (the organisation's groups are checked by the service).

        Raises:
            DomainError: ``invalid_configuration`` naming the offending field.
        """
        clean = " ".join(name.split())
        if not clean or len(clean) > MAX_NAME_LENGTH or _CONTROL_CHARS.search(name):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "name")
        try:
            granted = frozenset(ApiScope(scope) for scope in scopes)
        except ValueError as exc:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "scopes") from exc
        if not granted or granted & OPERATIONS_SCOPES:  # ADR 0159: the host's client only
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "scopes")
        return cls(
            clean,
            organisation,
            frozenset(g for g in groups if g),
            granted,
            net.parse_networks(networks, maximum=MAX_NETWORKS),
        )


@dataclass(frozen=True)
class ApiClient:
    """A registered bot.

    Attributes:
        id: Database id; ``None`` before it is stored.
        client_id: Public identifier, also the actor in audit events.
        name: Label for the superuser, e.g. "WxCC AI Agent Klantenservice".
        organisation: Slug of the organisation it belongs to; ``None`` for the operations
            client (ADR 0159).
        groups: Group slugs it is narrowed to; empty means every group of the organisation.
        scopes: OAuth scopes it holds.
        networks: Allowed source networks (CIDR); empty allows any.
        enabled: Whether it may get and use tokens.
        secret_hash: SHA-256 of the current secret.
        secret_expires_at: After this, no new tokens are issued until the secret is rotated.
        created_at: When it was registered.
        last_token_at: When it last received a token, if ever.
    """

    id: int | None
    client_id: str
    name: str
    organisation: str | None
    groups: frozenset[str]
    scopes: frozenset[ApiScope]
    networks: tuple[str, ...]
    enabled: bool
    secret_hash: str = field(repr=False)
    secret_expires_at: datetime
    created_at: datetime
    last_token_at: datetime | None = None

    @property
    def host_managed(self) -> bool:
        """Whether the host declares it, so the portal only switches it on and off (ADR 0159)."""
        return self.organisation is None

    @property
    def grant(self) -> ClientGrant:
        """What the client may reach, for ``decide_client``."""
        return ClientGrant(self.client_id, self.organisation, self.groups, self.scopes)

    def secret_expiring(self, now: datetime) -> bool:
        """Whether the secret ends within ``SECRET_EXPIRY_WARNING`` (or has ended)."""
        return self.secret_expires_at - now <= SECRET_EXPIRY_WARNING


@dataclass(frozen=True)
class AccessToken:
    """An issued access token as stored: its hash, owner, scopes and lifetime."""

    token_hash: str = field(repr=False)
    client_id: str
    scopes: frozenset[ApiScope]
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class IssuedSecret:
    """A client with its new secret, which exists only here and on the superuser's screen."""

    client: ApiClient
    secret: str = field(repr=False)


@dataclass(frozen=True)
class IssuedToken:
    """A token response: the token itself exists only here and in the HTTP response."""

    access_token: str = field(repr=False)
    expires_in: int
    scopes: frozenset[ApiScope]


@dataclass(frozen=True)
class ApiCaller:
    """An authenticated API request: the client and the scopes of its token."""

    client: ApiClient
    scopes: frozenset[ApiScope]
    expires_at: datetime

    @property
    def grant(self) -> ClientGrant:
        """The client's grant narrowed to the token's scopes."""
        return ClientGrant(
            self.client.client_id,
            self.client.organisation,
            self.client.groups,
            self.scopes & self.client.scopes,
        )


class CallsExceeded(Exception):  # noqa: N818 - an outcome, answered as a 429
    """The caller is over the machine API's limit, so the call is neither decided nor audited."""


class ApiAuthError(Exception):
    """Authentication of a machine request failed.

    ``code`` is the OAuth error answered to the client (``invalid_client``, ``invalid_scope``,
    ``invalid_token``, ``insufficient_scope``, ``temporarily_unavailable``); ``reason`` is the
    finer cause for logs and the audit log (``unknown_client``, ``bad_secret``,
    ``secret_expired``, ``disabled``, ``network``, ``api_disabled``, ``expired``). Neither
    ever contains a secret or token.
    """

    def __init__(self, code: str, reason: str) -> None:
        """Store the code and the reason; the message is the code."""
        super().__init__(code)
        self.code = code
        self.reason = reason
