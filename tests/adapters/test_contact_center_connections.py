"""The organisations' contact-center connections sealed in one record each (ADR 0032 point 9)."""

from datetime import timedelta

import pytest

from app.adapters.contact_center_connections import SealedConnections
from app.domain.contact_center import ConnectionChange, ContactCenterKind
from app.domain.networks import NetworkList
from tests.fakes.integrations import FakeSecrets
from tests.support.domain import NOW

WXCC = ContactCenterKind.WEBEX_CC
CHANGE = ConnectionChange(WXCC, "https://api.wxcc-eu1.cisco.com", "client")
COPY = {"client_secret": "client-secret", "refresh_token": "refresh-token"}
"""What older versions kept in a ``webex_cc`` record besides its client id."""


async def test_one_record_holds_the_connection_and_a_generated_webhook_secret() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)

    await connections.save(1, CHANGE, NOW)

    record = secrets.values["contact-center:1"]
    assert "client_secret" not in record
    assert "refresh_token" not in record
    assert len(str(record["webhook_secret"])) >= 32  # WxCC wants 32–256 characters
    shown = await connections.get(1)
    assert shown is not None
    assert shown.webhook_secret_at == NOW


async def test_a_save_keeps_the_webhook_secret_of_the_same_tenant() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    webhook = secrets.values["contact-center:1"]["webhook_secret"]

    await connections.save(1, CHANGE, NOW)

    assert secrets.values["contact-center:1"]["webhook_secret"] == webhook


async def test_rotating_replaces_the_webhook_secret_and_does_nothing_without_a_connection() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.rotate_webhook_secret(1, NOW)
    assert secrets.values == {}
    await connections.save(1, CHANGE, NOW)
    before = secrets.values["contact-center:1"]["webhook_secret"]

    await connections.rotate_webhook_secret(1, NOW + timedelta(days=1))

    assert secrets.values["contact-center:1"]["webhook_secret"] != before
    shown = await connections.get(1)
    assert shown is not None
    assert shown.webhook_secret_at == NOW + timedelta(days=1)


async def test_the_webhook_secret_is_only_for_the_connected_kind_and_organisation() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    assert await connections.webhook_secret(1, WXCC) is None
    await connections.save(1, CHANGE, NOW)

    assert (
        await connections.webhook_secret(1, WXCC)
        == secrets.values["contact-center:1"]["webhook_secret"]
    )
    assert await connections.webhook_secret(2, WXCC) is None
    secrets.values["contact-center-tokens:1"] = {"access_token": "issued"}
    await connections.delete(1)
    assert await connections.webhook_secret(1, WXCC) is None
    assert secrets.values == {}  # its access tokens go with it


async def test_another_tenant_gets_a_new_webhook_secret() -> None:
    """A changed host or client: the previous tenant's subscription must stop verifying."""
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    before = await connections.webhook_secret(1, WXCC)

    await connections.save(
        1, ConnectionChange(WXCC, "https://api.wxcc-us1.cisco.com", "client"), NOW
    )

    assert await connections.webhook_secret(1, WXCC) != before


async def test_a_record_made_before_the_allowed_networks_reads_as_an_empty_list() -> None:
    """ADR 0124: no migration; an existing sealed record keeps working without the field."""
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    assert "allowed_networks" not in secrets.values["contact-center:1"]

    shown = await connections.get(1)

    assert shown is not None
    assert shown.allowed_networks == NetworkList()


async def test_the_allowed_networks_live_in_the_sealed_record_beside_the_other_fields() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    networks = ("8.8.8.0/24", "2001:4860:4860::/48")
    change = ConnectionChange(
        WXCC, CHANGE.api_base_url, "client", allowed_networks_text="\n".join(networks)
    )

    await connections.save(1, change, NOW)

    assert secrets.values["contact-center:1"]["allowed_networks"] == list(networks)
    shown = await connections.get(1)
    assert shown is not None
    assert shown.allowed_networks == NetworkList(networks)


async def test_saving_the_networks_alone_keeps_the_webhook_secret_and_every_other_field() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    before = dict(secrets.values["contact-center:1"])
    only = ConnectionChange(WXCC, CHANGE.api_base_url, "client", allowed_networks_text="8.8.8.0/24")

    await connections.save(1, only, NOW + timedelta(days=1))

    assert secrets.values["contact-center:1"] == before | {"allowed_networks": ["8.8.8.0/24"]}
    assert await connections.webhook_secret(1, WXCC) == before["webhook_secret"]


async def test_a_save_without_the_field_keeps_the_list_and_an_empty_one_clears_it() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    listed = ConnectionChange(
        WXCC, CHANGE.api_base_url, "client", allowed_networks_text="8.8.8.0/24"
    )
    await connections.save(1, CHANGE, NOW)
    await connections.save(1, listed, NOW)

    await connections.save(1, ConnectionChange(WXCC, CHANGE.api_base_url, "client"), NOW)
    kept = await connections.get(1)
    cleared = ConnectionChange(WXCC, CHANGE.api_base_url, "client", allowed_networks_text="")
    await connections.save(1, cleared, NOW)
    emptied = await connections.get(1)

    assert kept is not None
    assert kept.allowed_networks == NetworkList(("8.8.8.0/24",))
    assert emptied is not None
    assert emptied.allowed_networks == NetworkList()


@pytest.mark.parametrize(
    "stored",
    [
        ["not-a-network"],
        [""],
        ["8.8.8.9/24"],
        ["8.8.8.8"],  # not canonical: nothing here wrote it
        ["0.0.0.0/0"],
        ["::/1"],
        ["8.8.8.0/24", 7],
        "8.8.8.0/24",
        {"a": 1},
        None,
        7,
    ],
)
async def test_a_stored_list_that_cannot_be_read_is_unreadable_never_empty(stored: object) -> None:
    """A hand-edited or damaged record must not read as "any source": the gate refuses it."""
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    secrets.values["contact-center:1"]["allowed_networks"] = stored

    shown = await connections.get(1)

    assert shown is not None
    assert shown.allowed_networks == NetworkList(unreadable=True)
    assert shown.allowed_networks != NetworkList()


async def test_saving_a_list_replaces_an_unreadable_one() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    secrets.values["contact-center:1"]["allowed_networks"] = "damaged"

    await connections.save(
        1,
        ConnectionChange(WXCC, CHANGE.api_base_url, "client", allowed_networks_text="8.8.8.0/24"),
        NOW,
    )

    shown = await connections.get(1)
    assert shown is not None
    assert shown.allowed_networks == NetworkList(("8.8.8.0/24",))


async def test_a_record_made_before_the_pause_reads_as_on() -> None:
    """ADR 0124 point 9: no migration; a record without the field handles its events."""
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    assert "inbound_enabled" not in secrets.values["contact-center:1"]

    shown = await connections.get(1)

    assert shown is not None
    assert shown.inbound_enabled


async def test_the_pause_changes_that_one_field_of_the_record_and_nothing_else() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    before = dict(secrets.values["contact-center:1"])

    await connections.set_inbound_enabled(1, False, NOW + timedelta(days=1))

    assert secrets.values["contact-center:1"] == before | {"inbound_enabled": False}
    paused = await connections.get(1)
    assert paused is not None
    assert not paused.inbound_enabled
    # a save of the connection's other fields keeps the pause
    await connections.save(1, ConnectionChange(WXCC, CHANGE.api_base_url, "client"), NOW)
    kept = await connections.get(1)
    await connections.set_inbound_enabled(1, True, NOW)
    resumed = await connections.get(1)
    assert kept is not None
    assert resumed is not None
    assert (kept.inbound_enabled, resumed.inbound_enabled) == (False, True)


async def test_pausing_without_a_connection_stores_nothing() -> None:
    secrets = FakeSecrets()

    await SealedConnections(secrets).set_inbound_enabled(1, False, NOW)

    assert secrets.values == {}


@pytest.mark.parametrize("stored", ["no", 0, None, "false"])
async def test_only_a_stored_false_pauses(stored: object) -> None:
    """A damaged value never silently pauses an address."""
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    secrets.values["contact-center:1"]["inbound_enabled"] = stored

    shown = await connections.get(1)

    assert shown is not None
    assert shown.inbound_enabled


async def test_credentials_name_the_tenant_and_the_client_never_a_secret() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    secrets.values["contact-center:1"] |= COPY

    found = await connections.credentials(1)

    assert found is not None
    assert (found.kind, found.api_base_url, found.client_id) == (
        WXCC,
        CHANGE.api_base_url,
        "client",
    )
    assert "client-secret" not in repr(found)
    assert not hasattr(found, "client_secret")


async def test_the_oauth_copy_is_found_and_deleted_with_its_tokens_and_nothing_else() -> None:
    """ADR 0131 point 3 (step 6): only the copy goes; the rest of the record stays."""
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    secrets.values["contact-center:1"] |= COPY
    secrets.values["contact-center-tokens:1"] = {"access_token": "old"}
    before = dict(secrets.values["contact-center:1"])

    assert await connections.has_oauth_copy(1)
    await connections.drop_oauth_copy(1, NOW)

    after = secrets.values["contact-center:1"]
    assert after == {k: v for k, v in before.items() if k not in COPY}
    assert "contact-center-tokens:1" not in secrets.values
    assert not await connections.has_oauth_copy(1)


async def test_dropping_the_copy_twice_or_without_a_record_changes_nothing() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    assert not await connections.has_oauth_copy(1)
    await connections.drop_oauth_copy(1, NOW)
    assert secrets.values == {}

    await connections.save(1, CHANGE, NOW)
    clean = dict(secrets.values["contact-center:1"])
    await connections.drop_oauth_copy(1, NOW)

    assert secrets.values["contact-center:1"] == clean


async def test_a_record_of_another_kind_keeps_its_fields() -> None:
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    await connections.save(1, CHANGE, NOW)
    secrets.values["contact-center:1"] |= COPY | {"kind": "genesys_cloud"}

    assert not await connections.has_oauth_copy(1)
    await connections.drop_oauth_copy(1, NOW)

    assert secrets.values["contact-center:1"]["client_secret"] == "client-secret"
