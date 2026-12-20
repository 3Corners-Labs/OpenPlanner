"""A secret store fake: objects in a dictionary, a reason to fail on demand (ADR 0134)."""

from collections.abc import Collection, Mapping

from app.domain.configuration_values import Secret
from app.domain.secret_references import SecretStoreError, SecretStoreReason, StoreConnection


class FakeSecretStore:
    """Implements ``SecretStore``: objects by path, optionally by version, and what was read."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, int | None], Mapping[str, str]] = {}
        self.failing: SecretStoreReason | None = None
        self.reads: list[tuple[str, int | None]] = []
        self.wanted: list[set[str]] = []

    def put(self, path: str, attributes: Mapping[str, str], version: int | None = None) -> None:
        """Store an object; a pinned ``version`` is kept apart from the latest."""
        self.objects[(path, version)] = attributes

    async def read_object(
        self,
        connection: StoreConnection,
        path: str,
        version: int | None,
        attributes: Collection[str],
    ) -> Mapping[str, Secret]:
        """Return the wanted attributes as secrets, or raise what ``failing`` says."""
        self.reads.append((path, version))
        self.wanted.append(set(attributes))
        if self.failing is not None:
            raise SecretStoreError(self.failing)
        found = self.objects.get((path, version))
        if found is None:
            raise SecretStoreError(SecretStoreReason.NOT_FOUND)
        return {name: Secret(value) for name, value in found.items() if name in attributes}
