"""Every field that may come from a secret store is one that is sealed today (ADR 0134 point 8).

The list of eligible fields is a property of the code that reads them. ``secret_record_name``
ties each field to the record name its writer seals under, so a field cannot be added for a
secret nothing seals, and the secrets the application generates itself stay out of the list.
"""

from app.adapters.db import identity_providers, log_destinations
from app.adapters.db.record_names import (
    channel_secret_name,
    contact_center_credential_name,
    idp_secret_name,
    log_destination_secret_name,
    secret_record_name,
    webex_credential_name,
)
from app.domain.channels import ChannelKind
from app.domain.secret_references import SecretField

EXPECTED = {
    SecretField.EMAIL_CHANNEL: ("channel:7:email", 7),
    SecretField.SMS_CHANNEL: ("channel:7:sms", 7),
    SecretField.CONTACT_CENTER_CLIENT: ("contact-center:7", 7),
    SecretField.WEBEX_CLIENT: ("webex:7", 7),
    SecretField.IDP_CLIENT: ("idp:keycloak:secret", "keycloak"),
    SecretField.LOG_DESTINATION: ("logdest:7:secret", 7),
}


def test_every_field_names_the_record_its_writer_seals_under() -> None:
    assert set(EXPECTED) == set(SecretField)
    for field, (name, owner) in EXPECTED.items():
        assert secret_record_name(field, owner) == name


def test_the_names_are_those_of_the_builders_the_writers_use() -> None:
    assert secret_record_name(SecretField.EMAIL_CHANNEL, 7) == channel_secret_name(
        7, ChannelKind.EMAIL
    )
    assert secret_record_name(SecretField.SMS_CHANNEL, 7) == channel_secret_name(7, ChannelKind.SMS)
    assert secret_record_name(
        SecretField.CONTACT_CENTER_CLIENT, 7
    ) == contact_center_credential_name(7)
    assert secret_record_name(SecretField.WEBEX_CLIENT, 7) == webex_credential_name(7)
    assert secret_record_name(SecretField.IDP_CLIENT, "k") == idp_secret_name("k")
    assert secret_record_name(SecretField.LOG_DESTINATION, 7) == log_destination_secret_name(7)
    # The two writers that used to own their builder use the shared one.
    assert identity_providers.idp_secret_name is idp_secret_name
    assert log_destinations.log_destination_secret_name is log_destination_secret_name


def test_what_the_application_generates_or_obtains_is_not_eligible() -> None:
    """Webhook secrets, tokens and the identity providers' keys are not in the list (point 8)."""
    assert {field.value for field in SecretField} == {
        "channel.email.secret",
        "channel.sms.secret",
        "contact_center.client_secret",
        "webex.client_secret",
        "idp.client_secret",
        "log_destination.secret",
    }
