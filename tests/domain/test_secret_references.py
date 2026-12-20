"""References to an external secret store: the path an organisation cannot leave (ADR 0134).

The abuse cases of points 4 and 5: an object name that climbs out of the organisation's base,
another organisation's scope, a connection that is not an ``https`` address or has no scope in
its base, a double or missing attribute, and a store's answer that must not travel in an error.
"""

import pytest

from app.domain.configuration_values import Secret
from app.domain.errors import DomainError, ErrorCode
from app.domain.secret_references import (
    DEFAULT_ATTRIBUTE,
    LOCAL_CONNECTION_NAME,
    PLATFORM_SCOPE,
    SecretField,
    SecretReference,
    SecretStoreError,
    SecretStoreKind,
    SecretStoreReason,
    StoreConnection,
    select_attributes,
)
from app.domain.secret_resolution import read_references
from tests.fakes.secret_store import FakeSecretStore


def connection(
    base_path: str = "openplanner/{scope}",
    address: str = "https://vault.example.nl:8200",
    mount: str = "secret",
    name: str = "vault-main",
) -> StoreConnection:
    """Return a connection with the usual parts, one of which a test changes."""
    return StoreConnection(name, SecretStoreKind.VAULT_KV2, address, mount, base_path)


def refused(call: object, field: str) -> None:
    """Assert that ``call`` raises ``invalid_configuration`` for ``field``."""
    assert callable(call)
    with pytest.raises(DomainError) as caught:
        call()
    assert caught.value.code is ErrorCode.INVALID_CONFIGURATION
    assert caught.value.field == field


def test_the_path_is_the_base_with_the_scope_and_the_object() -> None:
    assert connection().path_for("acme", "smtp") == "openplanner/acme/smtp"
    assert connection().path_for("acme", "mail/prod-1.2") == "openplanner/acme/mail/prod-1.2"


def test_the_installation_has_a_scope_no_organisation_can_have() -> None:
    assert connection().path_for(PLATFORM_SCOPE, "smtp") == "openplanner/_platform/smtp"


@pytest.mark.parametrize(
    "name",
    [
        "../beta/smtp",
        "..",
        "a/../b",
        "/smtp",
        "smtp/",
        "a//b",
        "",
        "Smtp",
        "smtp prod",
        "smtp%2e%2e",
        "a\\b",
        "a/b/c/d",
        "smtp\n",
        "-smtp",
        "smtp.",
        "a..b",
        "x" * 129,
    ],
)
def test_an_object_name_cannot_leave_the_base(name: str) -> None:
    refused(lambda: connection().path_for("acme", name), "object")
    refused(lambda: SecretReference("vault-main", name, "password"), "object")


def test_another_organisations_objects_cannot_be_named() -> None:
    """``beta/smtp`` stays below ``acme``'s base: it is acme's own object, not beta's."""
    assert connection().path_for("acme", "beta/smtp") == "openplanner/acme/beta/smtp"


@pytest.mark.parametrize("scope", ["Acme", "a/b", "..", "_platform2", "", "acme corp", "a_b"])
def test_a_scope_must_be_a_slug_or_the_installation(scope: str) -> None:
    refused(lambda: connection().path_for(scope, "smtp"), "scope")


@pytest.mark.parametrize(
    "address",
    [
        "http://vault.example.nl",
        "ftp://vault.example.nl",
        "https://user:pw@vault.example.nl",
        "https://vault.example.nl?x=1",
        "https://vault.example.nl#frag",
        "https://vault.example.nl?",
        "https://api[evil.com]",
        "https://api[evil.com]:443",
        "https://vault.example.nl#",
        "https://vault.example.nl/v1/secret",
        "https://",
        "vault.example.nl",
        " https://vault.example.nl",
        "https://väult.example.nl",
        "https://[vault",
        "https://vault.example.nl:99999",
        "https://vault.example.nl:abc",
        "https://vau lt.example.nl",
        "https://vault.exa\nmple.nl",
        "https://vault.example.nl\\.evil.com",
    ],
)
def test_the_address_is_https_and_only_a_host(address: str) -> None:
    refused(lambda: connection(address=address), "address")


def test_a_private_address_is_the_superusers_to_choose() -> None:
    assert connection(address="https://10.1.2.3:8200/").address == "https://10.1.2.3:8200/"
    assert connection(address="https://vault.internal").mount == "secret"


@pytest.mark.parametrize(
    "template",
    [
        "openplanner",
        "openplanner/{scope}/{scope}",
        "open{scope}",
        "{scope}x",
        "../{scope}",
        "/{scope}",
        "{scope}/",
        "a/b/c/d/{scope}",
        "Open/{scope}",
        "{organisation}",
    ],
)
def test_the_base_holds_the_scope_once_as_a_whole_level(template: str) -> None:
    refused(lambda: connection(base_path=template), "base_path")


def test_the_scope_may_stand_anywhere_in_the_base() -> None:
    assert connection(base_path="{scope}").path_for("acme", "smtp") == "acme/smtp"
    assert connection(base_path="a/{scope}/b").path_for("acme", "smtp") == "a/acme/b/smtp"


@pytest.mark.parametrize(("mount", "name"), [("a/b", "vault"), ("", "vault"), ("secret", "Vault")])
def test_the_mount_is_one_level_and_the_name_a_slug(mount: str, name: str) -> None:
    with pytest.raises(DomainError):
        connection(mount=mount, name=name)


@pytest.mark.parametrize("attribute", ["", "a b", "a/b", "x" * 65, "-x", "pa\nss", "a%b"])
def test_an_attribute_is_a_plain_name(attribute: str) -> None:
    refused(lambda: SecretReference("vault-main", "smtp", attribute), "attribute")


@pytest.mark.parametrize("version", [0, -1, 100_001])
def test_a_version_is_a_positive_number(version: int) -> None:
    refused(lambda: SecretReference("vault-main", "smtp", "password", version), "version")


def test_a_reference_may_pin_a_version_or_follow_the_latest() -> None:
    assert SecretReference("vault-main", "smtp", "password").version is None
    assert SecretReference("vault-main", "smtp", "password", 3).version == 3


def ref(attribute: str, object_name: str = "smtp", version: int | None = None) -> SecretReference:
    """Return a reference on the usual connection."""
    return SecretReference("vault-main", object_name, attribute, version)


def test_every_field_is_offered_an_attribute_named_after_it() -> None:
    assert set(DEFAULT_ATTRIBUTE) == set(SecretField)
    for attribute in DEFAULT_ATTRIBUTE.values():
        ref(attribute)


def test_a_field_without_its_attribute_is_answered_by_reason_only() -> None:
    answer = select_attributes(
        {SecretField.EMAIL_CHANNEL: ref("password")}, {"other": Secret("hunter2-the-value")}
    )
    assert answer == {SecretField.EMAIL_CHANNEL: SecretStoreReason.ATTRIBUTE_MISSING}
    assert "hunter2" not in repr(answer)


def test_a_blank_attribute_counts_as_missing() -> None:
    answer = select_attributes(
        {SecretField.EMAIL_CHANNEL: ref("password")}, {"password": Secret("  \n")}
    )
    assert answer == {SecretField.EMAIL_CHANNEL: SecretStoreReason.ATTRIBUTE_MISSING}


@pytest.mark.parametrize(
    ("stored", "kept"),
    [
        ("s3cret\n", "s3cret"),
        ("s3cret\r\n", "s3cret"),
        (" s3cret ", " s3cret "),
        ("s3cret\n\n", "s3cret\n"),
    ],
)
def test_one_line_break_at_the_end_of_a_value_goes_and_nothing_else(stored: str, kept: str) -> None:
    answer = select_attributes(
        {SecretField.EMAIL_CHANNEL: ref("password")}, {"password": Secret(stored)}
    )
    secret = answer[SecretField.EMAIL_CHANNEL]
    assert isinstance(secret, Secret)
    assert secret.reveal() == kept


async def test_one_object_is_read_once_for_every_field_it_serves() -> None:
    store = FakeSecretStore()
    store.put("openplanner/acme/contact-center", {"cc": "one", "wx": "two", "unused": "three"})
    references = {
        SecretField.CONTACT_CENTER_CLIENT: ref("cc", "contact-center"),
        SecretField.WEBEX_CLIENT: ref("wx", "contact-center"),
    }
    got = await read_references(store, connection(), "acme", references)
    assert {f: s.reveal() for f, s in got.items() if isinstance(s, Secret)} == {
        SecretField.CONTACT_CENTER_CLIENT: "one",
        SecretField.WEBEX_CLIENT: "two",
    }
    assert store.reads == [("openplanner/acme/contact-center", None)]
    assert store.wanted == [{"cc", "wx"}]


async def test_objects_and_versions_are_read_separately() -> None:
    store = FakeSecretStore()
    store.put("openplanner/acme/smtp", {"password": "old"}, version=4)
    store.put("openplanner/acme/smtp", {"password": "new"})
    store.put("openplanner/acme/idp", {"client_secret": "idp"})
    references = {
        SecretField.EMAIL_CHANNEL: ref("password", "smtp", 4),
        SecretField.SMS_CHANNEL: ref("password", "smtp"),
        SecretField.IDP_CLIENT: ref("client_secret", "idp"),
    }
    got = await read_references(store, connection(), "acme", references)
    assert {f: s.reveal() for f, s in got.items() if isinstance(s, Secret)} == {
        SecretField.EMAIL_CHANNEL: "old",
        SecretField.SMS_CHANNEL: "new",
        SecretField.IDP_CLIENT: "idp",
    }
    assert len(store.reads) == 3


async def test_the_organisation_is_in_the_path_so_another_organisations_object_is_not_read() -> (
    None
):
    store = FakeSecretStore()
    store.put("openplanner/beta/smtp", {"password": "beta's"})
    got = await read_references(
        store, connection(), "acme", {SecretField.EMAIL_CHANNEL: ref("password")}
    )
    assert got == {SecretField.EMAIL_CHANNEL: SecretStoreReason.NOT_FOUND}


@pytest.mark.parametrize(
    "reason",
    [
        SecretStoreReason.NOT_FOUND,
        SecretStoreReason.FORBIDDEN,
        SecretStoreReason.UNREACHABLE,
        SecretStoreReason.MALFORMED,
    ],
)
async def test_a_stores_refusal_is_answered_per_field_as_its_code(
    reason: SecretStoreReason,
) -> None:
    store = FakeSecretStore()
    store.failing = reason
    got = await read_references(
        store, connection(), "acme", {SecretField.EMAIL_CHANNEL: ref("password")}
    )
    assert got == {SecretField.EMAIL_CHANNEL: reason}


def test_the_error_of_a_store_carries_a_code_and_our_field_only() -> None:
    error = SecretStoreError(SecretStoreReason.FORBIDDEN, "channel.email.secret")
    assert str(error) == "forbidden: channel.email.secret"


async def test_a_reference_to_another_connection_is_not_read() -> None:
    store = FakeSecretStore()
    other = SecretReference("vault-other", "smtp", "password")
    with pytest.raises(DomainError) as caught:
        await read_references(store, connection(), "acme", {SecretField.EMAIL_CHANNEL: other})
    assert caught.value.field == "connection"
    assert store.reads == []


async def test_a_scope_or_object_that_is_not_allowed_is_refused_before_any_read() -> None:
    store = FakeSecretStore()
    with pytest.raises(DomainError):
        await read_references(
            store, connection(), "Acme", {SecretField.EMAIL_CHANNEL: ref("password")}
        )
    assert store.reads == []


def test_the_sealed_source_is_a_connection_of_its_own_kind_with_no_address() -> None:
    local = StoreConnection.local()

    assert local.name == LOCAL_CONNECTION_NAME
    assert local.kind is SecretStoreKind.LOCAL
    assert (local.address, local.mount, local.base_path) == ("", "", "")


@pytest.mark.parametrize(
    ("name", "address", "mount", "base_path", "field"),
    [
        ("vault-main", "https://vault.example.nl", "", "", "name"),
        ("local", "https://vault.example.nl", "", "", "address"),
        ("local", "", "secret", "", "mount"),
        ("local", "", "", "openplanner/{scope}", "base_path"),
        ("sealed", "", "", "", "name"),
    ],
)
def test_a_sealed_source_carries_no_address_mount_or_path(
    name: str, address: str, mount: str, base_path: str, field: str
) -> None:
    refused(lambda: StoreConnection(name, SecretStoreKind.LOCAL, address, mount, base_path), field)


def test_the_name_of_the_sealed_source_is_reserved() -> None:
    refused(lambda: connection(name=LOCAL_CONNECTION_NAME), "name")


def test_a_sealed_source_has_no_path() -> None:
    refused(lambda: StoreConnection.local().path_for("acme", "smtp"), "kind")


async def test_a_sealed_source_is_not_read_through_the_store_port() -> None:
    store = FakeSecretStore()
    references = {SecretField.EMAIL_CHANNEL: SecretReference("local", "smtp", "password")}

    with pytest.raises(DomainError) as caught:
        await read_references(store, StoreConnection.local(), "acme", references)

    assert caught.value.field == "kind"
    assert store.reads == []
