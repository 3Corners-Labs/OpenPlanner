"""What a store must hold for an installation, as a list a person can fill it from (ADR 0140).

A customer's own secret store is written by the customer's team, never by us (ADR 0134). To do
that they need to know which objects and attributes the installation reads. ``required_secrets``
is the one place a reference becomes a path, an attribute and a version: the reading of
``app.domain.secret_resolution`` groups its answer, so the list and the reading cannot disagree.
It also offers the default references a field has when nobody chose.
Pure Python: no framework, no HTTP.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.domain.errors import DomainError, ErrorCode
from app.domain.secret_references import (
    DEFAULT_ATTRIBUTE,
    DEFAULT_OBJECT,
    SecretField,
    SecretReference,
    StoreConnection,
)


@dataclass(frozen=True)
class RequiredSecret:
    """One secret an installation reads from a store: which field, and where it must be.

    Attributes:
        field: The secret field of an integration.
        path: The path of the object under the connection's mount, with the scope in it.
        attribute: The attribute of the object that holds the secret.
        version: The pinned version, or ``None`` for the latest.
    """

    field: SecretField
    path: str
    attribute: str
    version: int | None


def suggested_references(
    connection: str, fields: Iterable[SecretField]
) -> dict[SecretField, SecretReference]:
    """Return the reference each field has when nobody chose: its default object and attribute.

    Args:
        connection: The name of the store connection the references are for.
        fields: The secret fields of the scope.

    Returns:
        One reference per field, in the order given.
    """
    return {
        field: SecretReference(connection, DEFAULT_OBJECT[field], DEFAULT_ATTRIBUTE[field])
        for field in fields
    }


def required_secrets(
    connection: StoreConnection, scope: str, references: Mapping[SecretField, SecretReference]
) -> tuple[RequiredSecret, ...]:
    """List what the store must hold for the references of one scope.

    Args:
        connection: The connection every reference names, not the sealed source.
        scope: The organisation's slug, or ``PLATFORM_SCOPE``.
        references: The reference of each field, chosen or suggested.

    Returns:
        One entry per field, ordered by path, then attribute, then field, so the list is the same
        every time it is shown.

    Raises:
        DomainError: ``invalid_configuration`` for a scope or object name that is not allowed
            (the connection's own path rule), or for the field ``connection`` when a reference
            names another connection.
    """
    listed = []
    for field, reference in references.items():
        if reference.connection != connection.name:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "connection")
        path = connection.path_for(scope, reference.object_name)
        listed.append(RequiredSecret(field, path, reference.attribute, reference.version))
    return tuple(sorted(listed, key=lambda item: (item.path, item.attribute, item.field.value)))
