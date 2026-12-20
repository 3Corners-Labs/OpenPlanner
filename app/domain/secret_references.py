"""References to secrets in an external secret store, and their attribute mapping (ADR 0134).

A secret field of an integration is either typed and sealed (ADR 0008) or a *reference* to an
object in a store the superuser connected. This module is the one home of what a reference is
and of the rules that keep an organisation inside its own part of the store:

    connection + scope + object name ─► ``StoreConnection.path_for`` ─► the path at the store
    store object (attribute ─► secret) ─► ``AttributeMapping`` ─► field ─► secret

The path is composed here, never typed in full: the connection's base path template holds the
one placeholder ``{scope}`` (an organisation's slug, or ``PLATFORM_SCOPE``), and the object name
an administrator types is checked against a strict grammar, so another organisation's objects
cannot be named. The adapters of a store (``SecretStore``, ``app.domain.ports``) fetch one object
and know nothing of our fields; choosing the attribute is done here, and
``app.domain.secret_resolution`` ties the two. Pure Python: no framework, no HTTP.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from app.domain.configuration_values import Secret
from app.domain.errors import DomainError, ErrorCode
from app.domain.networks import parse_https_origin
from app.domain.scheduling import is_slug

PLATFORM_SCOPE = "_platform"
"""The scope of a secret of the installation itself. An organisation's slug is lower-case words
joined by hyphens, so it can never contain ``_``: no organisation can be called this."""

SCOPE_PLACEHOLDER = "{scope}"
"""The one placeholder of a base path template (ADR 0134 point 4)."""

MAX_OBJECT_LENGTH = 128
MAX_OBJECT_LEVELS = 3
MAX_ATTRIBUTE_LENGTH = 64
MAX_VERSION = 100_000
"""Input rules of what an administrator types (ADR 0134, fixed on purpose): not settings."""

LOCAL_CONNECTION_NAME = "local"
"""The name of the one source that is no store: the secret typed in the portal and sealed in the
database (ADR 0008). It is reserved, so no connection to a store can take its place (ADR 0140)."""

VALUE_ATTRIBUTE = "value"
"""The attribute a store of one-value objects returns that value under (ADR 0134 point 5)."""

_WORDS = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
_SEGMENT = re.compile(_WORDS)
_ATTRIBUTE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


class SecretStoreKind(StrEnum):
    """The kinds of source of a secret; a kind of store joins when its adapter is built.

    ``LOCAL`` is the sealed storage of ADR 0008 seen as a source of its own (ADR 0140): it has
    no address and no path, and is read by the sealed readers, never through the ``SecretStore``
    port.
    """

    LOCAL = "local"
    VAULT_KV2 = "vault_kv2"


class SecretField(StrEnum):
    """The secret fields that may be read from a store: a closed list (ADR 0134 point 8).

    Only a secret that a person receives from a third party is here. What the application
    generates or obtains itself (webhook secrets, tokens, the keys of an identity provider) is
    not, and neither is a bootstrap secret.
    """

    EMAIL_CHANNEL = "channel.email.secret"
    SMS_CHANNEL = "channel.sms.secret"
    CONTACT_CENTER_CLIENT = "contact_center.client_secret"
    WEBEX_CLIENT = "webex.client_secret"
    IDP_CLIENT = "idp.client_secret"
    LOG_DESTINATION = "log_destination.secret"


DEFAULT_ATTRIBUTE: Mapping[SecretField, str] = {
    SecretField.EMAIL_CHANNEL: "password",
    SecretField.SMS_CHANNEL: "service_key",
    SecretField.CONTACT_CENTER_CLIENT: "client_secret",
    SecretField.WEBEX_CLIENT: "client_secret",
    SecretField.IDP_CLIENT: "client_secret",
    SecretField.LOG_DESTINATION: "token",
}
"""The attribute each field is offered under, so the common case is typing the object name only."""

DEFAULT_OBJECT: Mapping[SecretField, str] = {
    SecretField.EMAIL_CHANNEL: "smtp",
    SecretField.SMS_CHANNEL: "sms",
    SecretField.CONTACT_CENTER_CLIENT: "contact-center",
    SecretField.WEBEX_CLIENT: "webex",
    SecretField.IDP_CLIENT: "identity-provider",
    SecretField.LOG_DESTINATION: "log-destination",
}
"""The object each field is offered under, one object per field, so a store can be filled from the
list of what is needed (ADR 0140) without anybody choosing a name."""


class SecretStoreReason(StrEnum):
    """Why a store could not give a secret: a code, never the store's own text.

    An adapter raises the first four; ``ATTRIBUTE_MISSING`` is the domain's, when the object was
    read and lacks the attribute a field points at.
    """

    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    UNREACHABLE = "unreachable"
    MALFORMED = "malformed"
    ATTRIBUTE_MISSING = "attribute_missing"


class SecretStoreError(Exception):
    """A store could not give a secret.

    Args:
        reason: Why, as a code.
        field: The name of our field the reading was for, when there was one. Never a path,
            never a value, never the store's message (it can carry both).
    """

    def __init__(self, reason: SecretStoreReason, field: str | None = None) -> None:
        """Keep the code and the field; the message is those and nothing else."""
        super().__init__(reason.value if field is None else f"{reason.value}: {field}")
        self.reason = reason
        self.field = field


def _invalid(name: str) -> DomainError:
    """Return the validation error for the input called ``name``."""
    return DomainError(ErrorCode.INVALID_CONFIGURATION, name)


def _is_path_of(text: str, *, levels: int) -> bool:
    """Return whether ``text`` is 1 to ``levels`` segments of words, separated by ``/``."""
    parts = text.split("/")
    return len(parts) <= levels and all(_SEGMENT.fullmatch(part) for part in parts)


def check_object_name(name: str) -> str:
    """Return ``name`` when it may be typed as an object name; the grammar of ADR 0134 point 4.

    Lower-case words separated by ``-``, ``_`` or ``.``, at most three levels joined by ``/``,
    at most ``MAX_OBJECT_LENGTH`` characters. A leading or trailing ``/``, an empty level, ``..``,
    an escape or a space cannot occur, so the name stays below the connection's base path.

    Raises:
        DomainError: ``invalid_configuration`` for the field ``object``.
    """
    if len(name) > MAX_OBJECT_LENGTH or not _is_path_of(name, levels=MAX_OBJECT_LEVELS):
        raise _invalid("object")
    return name


def check_attribute(name: str) -> str:
    """Return ``name`` when it is an attribute of an object (letters, digits, ``_``, ``.``, ``-``).

    Raises:
        DomainError: ``invalid_configuration`` for the field ``attribute``.
    """
    if len(name) > MAX_ATTRIBUTE_LENGTH or not _ATTRIBUTE.fullmatch(name):
        raise _invalid("attribute")
    return name


def check_version(version: int | None) -> int | None:
    """Return ``version`` when it is empty (the latest) or a positive number.

    Raises:
        DomainError: ``invalid_configuration`` for the field ``version``.
    """
    if version is not None and not 1 <= version <= MAX_VERSION:
        raise _invalid("version")
    return version


def check_scope(scope: str) -> str:
    """Return ``scope`` when it is an organisation's slug or ``PLATFORM_SCOPE``.

    Raises:
        DomainError: ``invalid_configuration`` for the field ``scope``.
    """
    if scope != PLATFORM_SCOPE and not is_slug(scope):
        raise _invalid("scope")
    return scope


def check_base_path(template: str) -> str:
    """Return ``template`` when it is a base path with the scope in it once, as a whole level.

    The template is levels of words joined by ``/`` (at most four), one of them exactly
    ``{scope}``: that level is what keeps one organisation out of another's objects.

    Raises:
        DomainError: ``invalid_configuration`` for the field ``base_path``.
    """
    parts = template.split("/")
    words = [part for part in parts if part != SCOPE_PLACEHOLDER]
    ok = (
        len(parts) <= MAX_OBJECT_LEVELS + 1
        and parts.count(SCOPE_PLACEHOLDER) == 1
        and all(_SEGMENT.fullmatch(part) for part in words)
        and len(template) <= MAX_OBJECT_LENGTH
    )
    if not ok:
        raise _invalid("base_path")
    return template


@dataclass(frozen=True)
class StoreConnection:
    """A store the superuser connected (ADR 0134 point 4): where it is and under what path.

    It holds no credential: how the process logs in is workload identity, set up with the
    adapter (a role, a token file, a file with an AppRole secret).

    Attributes:
        name: What the connection is called in the portal and in a reference.
        kind: The kind of store.
        address: The store's ``https`` address, the origin alone (``parse_https_origin``).
        mount: The mount of the store's secret engine, one level of words (``secret``).
        base_path: The template under the mount, with ``{scope}`` once (``check_base_path``).
    """

    name: str
    kind: SecretStoreKind
    address: str
    mount: str
    base_path: str

    def __post_init__(self) -> None:
        """Refuse a connection whose parts could not be composed into a safe path."""
        if self.kind is SecretStoreKind.LOCAL:
            self._check_local()
            return
        if not is_slug(self.name) or self.name == LOCAL_CONNECTION_NAME:
            raise _invalid("name")
        try:
            parse_https_origin(self.address)
        except ValueError:
            raise _invalid("address") from None
        if not _SEGMENT.fullmatch(self.mount):
            raise _invalid("mount")
        check_base_path(self.base_path)

    @classmethod
    def local(cls) -> "StoreConnection":
        """Return the sealed source of ADR 0008 as a connection (ADR 0140): no store behind it."""
        return cls(LOCAL_CONNECTION_NAME, SecretStoreKind.LOCAL, "", "", "")

    def _check_local(self) -> None:
        """Refuse a sealed source that is named otherwise or points anywhere."""
        for field, value in (
            ("name", None if self.name == LOCAL_CONNECTION_NAME else self.name),
            ("address", self.address or None),
            ("mount", self.mount or None),
            ("base_path", self.base_path or None),
        ):
            if value is not None:
                raise _invalid(field)

    def path_for(self, scope: str, object_name: str) -> str:
        """Return the path of an object under the mount, composed from the base and the name.

        Args:
            scope: The organisation's slug, or ``PLATFORM_SCOPE``.
            object_name: What the administrator typed (``check_object_name``).

        Returns:
            For ``openplanner/{scope}`` the scope ``acme`` and the object ``smtp``:
            ``openplanner/acme/smtp``. The mount is not part of it; the adapter adds it.

        Raises:
            DomainError: ``invalid_configuration`` for a scope or an object name that is not
                allowed, or for the field ``kind`` when the connection is the sealed source,
                which has no path.
        """
        if self.kind is SecretStoreKind.LOCAL:
            raise _invalid("kind")
        check_scope(scope)
        check_object_name(object_name)
        return f"{self.base_path.replace(SCOPE_PLACEHOLDER, scope)}/{object_name}"

    def path_of(self, scope: str, reference: "SecretReference") -> str:
        """Return the path of a reference's object, refusing one that names another connection.

        The one place a reference becomes a path, for the resolver and for the list of what a
        store must hold (ADR 0140).

        Raises:
            DomainError: ``invalid_configuration`` for the field ``connection`` when the
                reference names another connection, or what ``path_for`` raises.
        """
        if reference.connection != self.name:
            raise _invalid("connection")
        return self.path_for(scope, reference.object_name)


@dataclass(frozen=True)
class SecretReference:
    """Where one field's secret is: an object, an attribute of it and a version.

    Attributes:
        connection: The name of the store connection.
        object_name: The object under the connection's base path (``check_object_name``).
        attribute: The attribute of the object that holds the secret (``check_attribute``).
        version: A pinned version, or ``None`` for the latest.
    """

    connection: str
    object_name: str
    attribute: str
    version: int | None = None

    def __post_init__(self) -> None:
        """Refuse a reference that could not name an object of the connection."""
        if not is_slug(self.connection):
            raise _invalid("connection")
        check_object_name(self.object_name)
        check_attribute(self.attribute)
        check_version(self.version)


def select_attributes(
    references: Mapping[SecretField, SecretReference], obtained: Mapping[str, Secret]
) -> dict[SecretField, Secret | SecretStoreReason]:
    """Pick the secret of each field from the attributes of the one object they share.

    A value loses one line break at its end (a line feed, with a carriage return before it):
    a secret stored from a file or a shell nearly always has one, and the files of ADR 0042
    section 9 are read the same way. Nothing else is trimmed.

    Returns:
        For each field its secret, or ``attribute_missing`` when the object has no such attribute
        or it is blank. Nothing of the object's content is in the answer but the secrets asked
        for.
    """
    chosen: dict[SecretField, Secret | SecretStoreReason] = {}
    for field, reference in references.items():
        value = obtained.get(reference.attribute)
        text = "" if value is None else value.reveal().removesuffix("\n").removesuffix("\r")
        chosen[field] = Secret(text) if text.strip() else SecretStoreReason.ATTRIBUTE_MISSING
    return chosen
