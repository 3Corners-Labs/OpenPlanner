"""A store connection for tests, with the usual parts, one of which a test changes (ADR 0134)."""

from app.domain.secret_references import SecretStoreKind, StoreConnection


def connection(
    base_path: str = "openplanner/{scope}",
    address: str = "https://vault.example.nl:8200",
    mount: str = "secret",
    name: str = "vault-main",
    installed: bool = False,
) -> StoreConnection:
    """Return a connection to a store with the usual parts."""
    return StoreConnection(name, SecretStoreKind.VAULT_KV2, address, mount, base_path, installed)
