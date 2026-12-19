"""Reading the objects behind a set of references: the one reading of a store (ADR 0134).

The store's adapter fetches one object; ``app.domain.secret_references`` knows which attribute is
which field. This is where they meet, so the resolver of step 2 and the test read of the portal
share one reading: it answers per field, and the caller decides what a refusal means (the
resolver raises on the first, the test read reports them all).
"""

from collections import defaultdict
from collections.abc import Mapping

from app.domain.configuration_values import Secret
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import SecretStore
from app.domain.secret_references import (
    SecretField,
    SecretReference,
    SecretStoreError,
    SecretStoreReason,
    StoreConnection,
    select_attributes,
)


async def read_references(
    store: SecretStore,
    connection: StoreConnection,
    scope: str,
    references: Mapping[SecretField, SecretReference],
) -> dict[SecretField, Secret | SecretStoreReason]:
    """Read each referenced object once and return the secret of every field, or why not.

    Fields that point at the same object and version share one reading; the adapter is asked
    for the attributes wanted only, so nothing else of the object stays in memory.

    Args:
        store: The adapter of the connection's kind.
        connection: The connection every reference names.
        scope: The organisation's slug, or ``PLATFORM_SCOPE``; the caller derives it from the
            owner of the fields, never from input.
        references: The reference of each field.

    Returns:
        For each field its secret, or the reason it could not be read.

    Raises:
        DomainError: For a scope or an object name that is not allowed, or a reference that
            names another connection. Nothing was read then.
    """
    groups: dict[tuple[str, int | None], list[SecretField]] = defaultdict(list)
    for field, reference in references.items():
        if reference.connection != connection.name:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "connection")
        connection.path_for(scope, reference.object_name)
        groups[(reference.object_name, reference.version)].append(field)
    answer: dict[SecretField, Secret | SecretStoreReason] = {}
    for (object_name, version), fields in groups.items():
        wanted = {references[field].attribute for field in fields}
        path = connection.path_for(scope, object_name)
        try:
            obtained = await store.read_object(connection, path, version, wanted)
        except SecretStoreError as refused:
            answer.update(dict.fromkeys(fields, refused.reason))
            continue
        answer.update(select_attributes({field: references[field] for field in fields}, obtained))
    return answer
