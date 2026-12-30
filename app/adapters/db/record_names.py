"""The record names integration secrets are sealed under (ADR 0008).

A record name is the associated data of the AES-GCM seal, so a value opens only under the name it
was sealed under. The statements that write a secret and the ones that read it back (the portal,
the worker, a configuration document) must build the name the same way; this module is their one
home, free of imports from the unit of work so every adapter can use it.
"""

from app.domain.channels import ChannelKind
from app.domain.integration_check import organisation_service_app_report
from app.domain.secret_references import SecretField


def bot_credential_name(organisation_id: int | None) -> str:
    """Return the credential name of a Webex bot token: an organisation's or the platform's."""
    return f"webex-bot:{organisation_id if organisation_id is not None else 'platform'}"


def contact_center_credential_name(organisation_id: int) -> str:
    """Return the credential name of an organisation's contact-center connection (ADR 0032)."""
    return f"contact-center:{organisation_id}"


def organisation_tokens_name(organisation_id: int) -> str:
    """Return the credential name of the access tokens of an organisation's own connection."""
    return f"contact-center-tokens:{organisation_id}"


def webex_credential_name(organisation_id: int) -> str:
    """Return the credential name of an organisation's own Webex connection (ADR 0131 point 1)."""
    return f"webex:{organisation_id}"


def webex_tokens_name(organisation_id: int) -> str:
    """Return the credential name of the access tokens of an organisation's Webex connection."""
    return f"webex-tokens:{organisation_id}"


def organisation_records(organisation_id: int) -> tuple[str, ...]:
    """Return every sealed record of an organisation that has no foreign key to it.

    Deleting the organisation (portal or configuration package) deletes these in the same
    transaction, so a later organisation with a reused id never inherits a secret.
    """
    return (
        bot_credential_name(organisation_id),
        contact_center_credential_name(organisation_id),
        organisation_tokens_name(organisation_id),
        webex_credential_name(organisation_id),
        webex_tokens_name(organisation_id),
    )


REGISTRATIONS_REPORT = "webhook_registrations"
"""The installation's registration check (``app.adapters.db.reports``)."""
HEALTH_REPORT = "webhook_health"
"""The installation's delivery test."""


def organisation_report(name: str, organisation_id: int) -> str:
    """Return the name of an organisation's own report of kind ``name`` (ADR 0131 point 11).

    ``REGISTRATIONS_REPORT`` and ``HEALTH_REPORT`` are the installation's; an organisation's
    registration check and delivery test keep theirs under ``{name}:{organisation id}``.
    """
    return f"{name}:{organisation_id}"


def organisation_reports(organisation_id: int) -> tuple[str, ...]:
    """Return the names of the stored reports that belong to an organisation.

    Its own Service App check, registration check and delivery test (ADR 0131). Both ways an
    organisation is erased (the portal's delete and a configuration package) delete them, so a
    reused id never shows another's.
    """
    return (
        organisation_service_app_report(organisation_id),
        organisation_report(REGISTRATIONS_REPORT, organisation_id),
        organisation_report(HEALTH_REPORT, organisation_id),
    )


def channel_secret_name(organisation_id: int, channel: ChannelKind) -> str:
    """Return the record name a channel secret is sealed under."""
    return f"channel:{organisation_id}:{channel.value}"


def idp_secret_name(key: str) -> str:
    """Return the record name an identity provider's client secret is sealed under."""
    return f"idp:{key}:secret"


def log_destination_secret_name(destination_id: int) -> str:
    """Return the record name a log destination's credential is sealed under."""
    return f"logdest:{destination_id}:secret"


def held_request_name(change_id: int) -> str:
    """Return the record name the request of a held change is sealed under (ADR 0162)."""
    return f"held:{change_id}:request"


def secret_record_name(field: SecretField, owner: int | str) -> str:
    """Return the record name a secret field is sealed under, for the owner it belongs to.

    The one tie between a field that may come from a secret store (ADR 0134 point 8) and the
    record it replaces: the resolver of the store asks here, and a test checks every field.

    Args:
        field: The secret field.
        owner: An organisation's id for a channel, the contact-center or the Webex connection;
            the provider's key for an identity provider; the destination's id for a log
            destination.
    """
    match field:
        case SecretField.EMAIL_CHANNEL:
            return channel_secret_name(int(owner), ChannelKind.EMAIL)
        case SecretField.SMS_CHANNEL:
            return channel_secret_name(int(owner), ChannelKind.SMS)
        case SecretField.CONTACT_CENTER_CLIENT:
            return contact_center_credential_name(int(owner))
        case SecretField.WEBEX_CLIENT:
            return webex_credential_name(int(owner))
        case SecretField.IDP_CLIENT:
            return idp_secret_name(str(owner))
        case SecretField.LOG_DESTINATION:
            return log_destination_secret_name(int(owner))
