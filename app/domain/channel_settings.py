"""How an organisation delivers messages: its SMTP server and its SMS gateway (ADR 0022).

Each organisation configures its own channels, so mail comes from its own sender (HANDOVER
§4) and SMS goes through its own SMS provider (HANDOVER B6). Which provider is data: the
domain knows the kinds (``SmsProvider``), not their APIs; each kind has one adapter (ADR
0028). Only the superuser may change them (``integrations.manage``, HANDOVER §6).

The settings here are the non-secret part. The secret (SMTP password, SMS API key) is passed
alongside on save, stored encrypted by the adapter (ADR 0008), never read back into the
domain and never shown again: the domain only learns *whether* one is set.

    SmtpSettings   host, port, security, username, sender,              secret: password (optional)
                   reply address and DKIM selector (ADR 0073)
    SmsSettings    provider, API base URL, sender ID, country code      secret: API key (required)
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from email.utils import formataddr
from enum import StrEnum
from typing import NamedTuple
from urllib.parse import urlsplit

from app.domain.channels import ChannelKind
from app.domain.errors import DomainError, ErrorCode
from app.domain.secret_shape import acceptable

MAX_HOST_LENGTH = 253
MAX_USERNAME_LENGTH = 254
MAX_SENDER_NAME_LENGTH = 100
MAX_EMAIL_LENGTH = 254
MAX_URL_LENGTH = 200

CONFIGURABLE_CHANNELS = (ChannelKind.EMAIL, ChannelKind.SMS)
"""Channels an organisation can configure; WhatsApp waits for the privacy officer (ADR 0009)."""

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOST = re.compile(rf"^(?=.{{1,{MAX_HOST_LENGTH}}}$){_LABEL}(?:\.{_LABEL})*$")
"""A host name or IPv4 address: dot-separated labels of letters, digits and inner hyphens."""
_ALPHANUMERIC_SENDER = re.compile(r"^(?=.*[A-Za-z])[A-Za-z0-9 ]{1,11}$")
_NUMERIC_SENDER = re.compile(r"^\+?[0-9]{3,15}$")
_COUNTRY_CODE = re.compile(r"^[1-9][0-9]{0,2}$")


def _invalid(field: str) -> DomainError:
    """Return the error for an invalid channel setting ``field`` (never with its value)."""
    return DomainError(ErrorCode.INVALID_CONFIGURATION, field)


def _check_text(value: str | None, field: str, max_length: int) -> None:
    """Refuse control characters and texts longer than ``max_length``."""
    if value is not None and (len(value) > max_length or _CONTROL_CHARS.search(value)):
        raise _invalid(field)


def _check_email(value: str, field: str) -> None:
    """Basic structural check of an address (the SMTP server has the last word)."""
    local, at, domain = value.partition("@")
    if (
        not at
        or not local
        or "@" in domain
        or "." not in domain.strip(".")
        or len(value) > MAX_EMAIL_LENGTH
        or any(ch.isspace() or ch in '<>",;' for ch in value)
        or _CONTROL_CHARS.search(value)
    ):
        raise _invalid(field)


class SmtpSecurity(StrEnum):
    """How the connection to the SMTP server is secured."""

    STARTTLS = "starttls"
    TLS = "tls"
    NONE = "none"


def check_smtp_transport(
    config: "SmtpSettings", *, production: bool, plaintext_allowed: bool
) -> None:
    """Refuse mail without TLS in production unless the host allows a plaintext relay.

    Mail carries names, addresses and join links (ADR 0091 point 4). Outside production, and on
    a host that sets ``SMTP_PLAINTEXT_RELAY_ALLOWED``, a relay on a trusted network may stay
    unencrypted.

    Raises:
        DomainError: ``invalid_configuration`` with field ``smtp_security``.
    """
    if production and config.plaintext and not plaintext_allowed:
        raise _invalid("smtp_security")


@dataclass(frozen=True)
class SmtpSettings:
    """The organisation's mail server and sender.

    Attributes:
        host: Host name or IPv4 address of the SMTP server.
        port: TCP port (587 for STARTTLS, 465 for implicit TLS, 25 without).
        security: STARTTLS, implicit TLS or none (only for a relay on a trusted network,
            and never with a login).
        username: Login name; ``None`` when the server accepts mail without login.
        sender_address: The ``From`` address participants see and can reply to.
        sender_name: Display name in ``From``; ``None`` shows the address only.
        reply_to_address: Where a reply goes (``Reply-To``); ``None`` sends no such header
            (ADR 0073).
        dkim_selector: The selector the relay signs with (``<selector>._domainkey``), for
            the sender domain check only; ``None`` leaves DKIM unchecked (ADR 0073).

    Raises:
        DomainError: ``invalid_configuration`` naming the offending field.
    """

    host: str
    port: int
    security: SmtpSecurity
    username: str | None
    sender_address: str
    sender_name: str | None = None
    reply_to_address: str | None = None
    dkim_selector: str | None = None

    def __post_init__(self) -> None:
        """Validate every field."""
        if not _HOST.fullmatch(self.host):
            raise _invalid("smtp_host")
        if not 1 <= self.port <= 65535:
            raise _invalid("smtp_port")
        _check_text(self.username, "smtp_username", MAX_USERNAME_LENGTH)
        if self.username is not None and not self.username.strip():
            raise _invalid("smtp_username")
        if self.username is not None and self.security is SmtpSecurity.NONE:
            raise _invalid("smtp_security")  # a login would send the password in clear text
        _check_email(self.sender_address, "sender_address")
        _check_text(self.sender_name, "sender_name", MAX_SENDER_NAME_LENGTH)
        if self.sender_name is not None and not self.sender_name.strip():
            raise _invalid("sender_name")
        if self.reply_to_address is not None:
            _check_email(self.reply_to_address, "reply_to_address")
        if self.dkim_selector is not None and not _HOST.fullmatch(self.dkim_selector):
            raise _invalid("dkim_selector")  # one or more DNS labels, like a host name

    @property
    def plaintext(self) -> bool:
        """Whether the connection to the server is not encrypted (ADR 0091)."""
        return self.security is SmtpSecurity.NONE

    @property
    def channel(self) -> ChannelKind:
        """The channel these settings serve."""
        return ChannelKind.EMAIL

    @property
    def sender(self) -> str:
        """The ``From`` header, e.g. ``Acme Demo <afspraak@demo.nl>``."""
        return formataddr((self.sender_name or "", self.sender_address))

    @property
    def needs_secret(self) -> bool:
        """Whether a password must be stored: only when logging in."""
        return self.username is not None

    @property
    def secret_binding(self) -> tuple[str, ...]:
        """What the stored password belongs to: the server it is sent to."""
        return (self.host.lower(),)


class SmsProvider(StrEnum):
    """The SMS gateways messages can go through; one adapter per value (ADR 0028)."""

    WEBEX_CONNECT = "webex_connect"


@dataclass(frozen=True)
class SmsSettings:
    """The organisation's SMS gateway (HANDOVER B6).

    Attributes:
        provider: Which gateway, and so which adapter, sends the messages.
        api_base_url: The provider's API host for this organisation, e.g.
            ``https://api.us.webexconnect.io``; https only, without credentials, query or
            fragment.
        sender_id: Alphanumeric sender (at most 11 letters, digits or spaces, at least one
            letter) or a phone number registered for the service.
        country_code: Calling code for numbers entered without one (``31`` for 06-numbers).

    Raises:
        DomainError: ``invalid_configuration`` naming the offending field.
    """

    provider: SmsProvider
    api_base_url: str
    sender_id: str
    country_code: str = "31"

    def __post_init__(self) -> None:
        """Validate every field."""
        if not isinstance(self.provider, SmsProvider):
            raise _invalid("sms_provider")
        parts = urlsplit(self.api_base_url)
        if (
            len(self.api_base_url) > MAX_URL_LENGTH
            or parts.scheme != "https"
            or not parts.hostname
            or not _HOST.fullmatch(parts.hostname)
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or _CONTROL_CHARS.search(self.api_base_url)
        ):
            raise _invalid("sms_api_base_url")
        if not (
            _ALPHANUMERIC_SENDER.fullmatch(self.sender_id)
            or _NUMERIC_SENDER.fullmatch(self.sender_id)
        ):
            raise _invalid("sms_sender_id")
        if not _COUNTRY_CODE.fullmatch(self.country_code):
            raise _invalid("sms_country_code")

    @property
    def channel(self) -> ChannelKind:
        """The channel these settings serve."""
        return ChannelKind.SMS

    @property
    def needs_secret(self) -> bool:
        """The API key is always required."""
        return True

    @property
    def secret_binding(self) -> tuple[str, ...]:
        """What the stored API key belongs to: the provider and the host it is sent to."""
        return (self.provider.value, (urlsplit(self.api_base_url).hostname or "").lower())


ChannelConfig = SmtpSettings | SmsSettings
"""The settings of one configurable channel."""


@dataclass(frozen=True)
class ChannelSettings:
    """A stored channel configuration as the domain and the admin portal see it.

    Attributes:
        config: The non-secret settings.
        secret_set: Whether a password or API key is stored (its value never is here).
        updated_at: When the settings or the secret last changed.
    """

    config: ChannelConfig
    secret_set: bool
    updated_at: datetime

    @property
    def channel(self) -> ChannelKind:
        """The channel these settings serve."""
        return self.config.channel

    @property
    def ready(self) -> bool:
        """Whether messages can be sent with these settings."""
        return self.secret_set or not self.config.needs_secret


class SecretInput(NamedTuple):
    """A configurable channel's secret: its form field and whether it is an HTTP header value."""

    field: str
    header_value: bool


SECRETS: Mapping[ChannelKind, SecretInput] = {
    ChannelKind.EMAIL: SecretInput("smtp_credential", header_value=False),
    ChannelKind.SMS: SecretInput("sms_api_key", header_value=True),
}
"""The secret of every channel in ``CONFIGURABLE_CHANNELS``: an SMTP password keeps outer
spaces; a gateway's API key goes in a header (``secret_shape``). Another channel has none."""


def secret_field(channel: ChannelKind) -> str:
    """Return the name of the channel's secret: ``smtp_credential`` or ``sms_api_key``."""
    return SECRETS[channel].field


def require_secret(config: ChannelConfig, *, given: bool, kept: bool) -> None:
    """Refuse a channel that needs a secret when none is given and none is kept for it.

    The one home of the rule for the admin screen and the configuration import: SMTP with a
    username and every SMS gateway need a secret, and a stored one is ``kept`` only while it
    belongs to the same ``secret_binding`` (ADR 0028). The refusal has its own field code,
    apart from ``secret_field`` (an invalid secret), so the form can say *missing*.

    Raises:
        DomainError: ``invalid_configuration`` with ``smtp_credential_missing`` or
            ``sms_api_key_missing``.
    """
    if not config.needs_secret or given or kept:
        return
    field = (
        "smtp_credential_missing" if config.channel is ChannelKind.EMAIL else "sms_api_key_missing"
    )
    raise _invalid(field)


def validate_test_recipient(address: str) -> None:
    """Check the address a test email goes to.

    Raises:
        DomainError: ``invalid_configuration`` for field ``test_recipient``.
    """
    _check_email(address, "test_recipient")


def validate_secret(secret: str, channel: ChannelKind) -> None:
    """Check a password or API key before it is stored, as typed (``secret_shape``).

    Raises:
        DomainError: ``invalid_configuration`` with ``secret_field(channel)``.
    """
    expected = SECRETS[channel]
    if not acceptable(secret, header_value=expected.header_value):
        raise _invalid(expected.field)


def e164(phone: str, country_code: str) -> str:
    """Return ``phone`` in E.164 (``+31612345678``), as SMS gateways require.

    Booking phone numbers are stored as digits with an optional ``+`` (``00`` already became
    ``+``). A number without ``+`` is national: its leading trunk ``0`` is replaced by the
    organisation's ``country_code``.
    """
    if phone.startswith("+"):
        return phone
    return f"+{country_code}{phone.removeprefix('0')}"
