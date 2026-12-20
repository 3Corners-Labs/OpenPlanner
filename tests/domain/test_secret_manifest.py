"""What a store must hold for an installation: the list a customer's team fills (ADR 0140).

The abuse cases are the ones of ADR 0134 point 4 seen from the list: it is composed through
the connection's own path rule, so no scope or object name can climb out of the base, and a
sealed (``local``) source or another connection's reference has no place in it.
"""

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.secret_manifest import RequiredSecret, required_secrets, suggested_references
from app.domain.secret_references import (
    DEFAULT_ATTRIBUTE,
    DEFAULT_OBJECT,
    LOCAL_CONNECTION_NAME,
    PLATFORM_SCOPE,
    SecretField,
    SecretReference,
    SecretStoreKind,
    StoreConnection,
    check_attribute,
    check_object_name,
)


def vault(name: str = "vault-main") -> StoreConnection:
    """Return a connection to a store, with the usual parts."""
    return StoreConnection(
        name,
        SecretStoreKind.VAULT_KV2,
        "https://vault.example.nl:8200",
        "secret",
        "openplanner/{scope}",
    )


def test_every_field_has_a_default_object_and_attribute_that_pass_the_input_rules() -> None:
    for field in SecretField:
        assert check_object_name(DEFAULT_OBJECT[field]) == DEFAULT_OBJECT[field]
        assert check_attribute(DEFAULT_ATTRIBUTE[field]) == DEFAULT_ATTRIBUTE[field]


def test_the_defaults_give_each_field_an_object_of_its_own() -> None:
    assert len(set(DEFAULT_OBJECT.values())) == len(SecretField)


def test_suggested_references_name_the_connection_and_the_defaults() -> None:
    suggested = suggested_references(
        "vault-main", [SecretField.EMAIL_CHANNEL, SecretField.WEBEX_CLIENT]
    )

    assert suggested == {
        SecretField.EMAIL_CHANNEL: SecretReference("vault-main", "smtp", "password"),
        SecretField.WEBEX_CLIENT: SecretReference("vault-main", "webex", "client_secret"),
    }


def test_the_list_gives_the_path_and_attribute_of_each_field_in_a_stable_order() -> None:
    fields = [SecretField.WEBEX_CLIENT, SecretField.EMAIL_CHANNEL]

    listed = required_secrets(vault(), "acme", suggested_references("vault-main", fields))

    assert listed == (
        RequiredSecret(SecretField.EMAIL_CHANNEL, "openplanner/acme/smtp", "password", None),
        RequiredSecret(SecretField.WEBEX_CLIENT, "openplanner/acme/webex", "client_secret", None),
    )


def test_a_pinned_version_is_part_of_the_list() -> None:
    reference = SecretReference("vault-main", "smtp", "password", version=3)

    listed = required_secrets(vault(), "acme", {SecretField.EMAIL_CHANNEL: reference})

    assert listed[0].version == 3


def test_the_installation_is_listed_under_its_own_scope() -> None:
    reference = SecretReference("vault-main", "log-destination", "token")

    listed = required_secrets(vault(), PLATFORM_SCOPE, {SecretField.LOG_DESTINATION: reference})

    assert listed[0].path == "openplanner/_platform/log-destination"


def test_two_organisations_never_share_a_path() -> None:
    references = suggested_references("vault-main", list(SecretField))

    first = {item.path for item in required_secrets(vault(), "acme", references)}
    second = {item.path for item in required_secrets(vault(), "demo", references)}

    assert not first & second


def test_no_references_is_an_empty_list() -> None:
    assert required_secrets(vault(), "acme", {}) == ()


@pytest.mark.parametrize("scope", ["../demo", "Acme", "", "a/b", "_other"])
def test_a_scope_that_is_not_an_organisation_is_refused(scope: str) -> None:
    references = suggested_references("vault-main", [SecretField.EMAIL_CHANNEL])

    with pytest.raises(DomainError) as caught:
        required_secrets(vault(), scope, references)

    assert caught.value.code is ErrorCode.INVALID_CONFIGURATION
    assert caught.value.field == "scope"


def test_a_reference_to_another_connection_is_refused() -> None:
    references = suggested_references("vault-other", [SecretField.EMAIL_CHANNEL])

    with pytest.raises(DomainError) as caught:
        required_secrets(vault(), "acme", references)

    assert caught.value.field == "connection"


def test_a_sealed_source_has_no_list() -> None:
    references = suggested_references(LOCAL_CONNECTION_NAME, [SecretField.EMAIL_CHANNEL])

    with pytest.raises(DomainError) as caught:
        required_secrets(StoreConnection.local(), "acme", references)

    assert caught.value.field == "kind"
