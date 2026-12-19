"""Channel settings: what an SMTP server and an SMS gateway must look like (ADR 0022, 0028)."""

from datetime import UTC, datetime

import pytest

from app.domain.channel_settings import (
    CONFIGURABLE_CHANNELS,
    SECRETS,
    ChannelSettings,
    SmsProvider,
    SmsSettings,
    SmtpSecurity,
    SmtpSettings,
    check_smtp_transport,
    e164,
    require_secret,
    validate_secret,
)
from app.domain.channels import ChannelKind
from app.domain.errors import DomainError, ErrorCode

AT = datetime(2026, 1, 1, tzinfo=UTC)


def smtp(**overrides: object) -> SmtpSettings:
    values: dict[str, object] = {
        "host": "smtp.demo.nl",
        "port": 587,
        "security": SmtpSecurity.STARTTLS,
        "username": "afspraak",
        "sender_address": "afspraak@demo.nl",
        "sender_name": "Acme Demo",
    }
    values.update(overrides)
    return SmtpSettings(**values)  # type: ignore[arg-type]


def sms(**overrides: object) -> SmsSettings:
    values: dict[str, object] = {
        "provider": SmsProvider.WEBEX_CONNECT,
        "api_base_url": "https://api.us.webexconnect.io",
        "sender_id": "GemDemo",
        "country_code": "31",
    }
    values.update(overrides)
    return SmsSettings(**values)  # type: ignore[arg-type]


def field_of(error: pytest.ExceptionInfo[DomainError]) -> str | None:
    assert error.value.code is ErrorCode.INVALID_CONFIGURATION
    return error.value.field


def test_valid_smtp_settings_build_the_from_header() -> None:
    settings = smtp()
    assert settings.channel is ChannelKind.EMAIL
    assert settings.sender == "Acme Demo <afspraak@demo.nl>"
    assert smtp(sender_name=None).sender == "afspraak@demo.nl"
    assert settings.needs_secret
    assert not smtp(username=None).needs_secret


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"host": "smtp demo.nl"}, "smtp_host"),
        ({"host": "-smtp.demo.nl"}, "smtp_host"),
        ({"host": ""}, "smtp_host"),
        ({"port": 0}, "smtp_port"),
        ({"port": 65536}, "smtp_port"),
        ({"username": " "}, "smtp_username"),
        ({"username": "a\nb"}, "smtp_username"),
        ({"security": SmtpSecurity.NONE}, "smtp_security"),  # no password in clear text
        ({"sender_address": "no-at-sign"}, "sender_address"),
        ({"sender_address": "a@b"}, "sender_address"),
        ({"sender_address": "x@demo.nl\r\nBcc: y@evil.nl"}, "sender_address"),
        ({"sender_address": "<x@demo.nl>"}, "sender_address"),
        ({"sender_name": "Demo\r\nBcc: y@evil.nl"}, "sender_name"),
        ({"sender_name": "  "}, "sender_name"),
        ({"sender_name": "x" * 101}, "sender_name"),
        ({"reply_to_address": "no-at-sign"}, "reply_to_address"),
        ({"reply_to_address": "x@demo.nl\r\nBcc: y@evil.nl"}, "reply_to_address"),
        ({"dkim_selector": "s 1"}, "dkim_selector"),
        ({"dkim_selector": "-s1"}, "dkim_selector"),
        ({"dkim_selector": ""}, "dkim_selector"),
        ({"dkim_selector": "s1\n"}, "dkim_selector"),
    ],
)
def test_invalid_smtp_settings_name_the_field(overrides: dict[str, object], field: str) -> None:
    with pytest.raises(DomainError) as error:
        smtp(**overrides)
    assert field_of(error) == field


def test_reply_address_and_dkim_selector_are_optional_adr_0073() -> None:
    assert smtp().reply_to_address is None
    assert smtp().dkim_selector is None
    settings = smtp(reply_to_address="info@demo.nl", dkim_selector="mail2026.s1")
    assert (settings.reply_to_address, settings.dkim_selector) == ("info@demo.nl", "mail2026.s1")


def test_valid_sms_settings() -> None:
    settings = sms()
    assert settings.channel is ChannelKind.SMS
    assert settings.needs_secret
    assert sms(sender_id="+31612345678").sender_id == "+31612345678"
    assert sms(api_base_url="https://api.eu.webexconnect.io/").api_base_url.startswith("https")


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"provider": "twilio"}, "sms_provider"),
        ({"api_base_url": "http://api.us.webexconnect.io"}, "sms_api_base_url"),
        ({"api_base_url": "https://user:pw@api.us.webexconnect.io"}, "sms_api_base_url"),
        ({"api_base_url": "https://api.us.webexconnect.io/?x=1"}, "sms_api_base_url"),
        ({"api_base_url": "https://api.us.webexconnect.io/#x"}, "sms_api_base_url"),
        ({"api_base_url": "https:///path"}, "sms_api_base_url"),
        ({"api_base_url": "https://" + "a" * 200 + ".nl"}, "sms_api_base_url"),
        ({"sender_id": "TooLongSender"}, "sms_sender_id"),
        ({"sender_id": "12"}, "sms_sender_id"),
        ({"sender_id": "Gem-Demo"}, "sms_sender_id"),
        ({"sender_id": ""}, "sms_sender_id"),
        ({"country_code": "031"}, "sms_country_code"),
        ({"country_code": "1234"}, "sms_country_code"),
    ],
)
def test_invalid_sms_settings_name_the_field(overrides: dict[str, object], field: str) -> None:
    with pytest.raises(DomainError) as error:
        sms(**overrides)
    assert field_of(error) == field


def test_ready_needs_the_secret_only_where_it_is_required() -> None:
    assert not ChannelSettings(sms(), secret_set=False, updated_at=AT).ready
    assert ChannelSettings(sms(), secret_set=True, updated_at=AT).ready
    assert ChannelSettings(smtp(username=None), secret_set=False, updated_at=AT).ready
    assert ChannelSettings(sms(), True, AT).channel is ChannelKind.SMS


@pytest.mark.parametrize(
    ("secret", "channel", "field"),
    [
        ("   ", ChannelKind.EMAIL, "smtp_credential"),
        ("x" * 513, ChannelKind.SMS, "sms_api_key"),
        ("key\n", ChannelKind.SMS, "sms_api_key"),
        ("key ", ChannelKind.SMS, "sms_api_key"),  # travels in a header, which cannot carry it
        (" key", ChannelKind.SMS, "sms_api_key"),
    ],
)
def test_invalid_secrets(secret: str, channel: ChannelKind, field: str) -> None:
    with pytest.raises(DomainError) as error:
        validate_secret(secret, channel)
    assert field_of(error) == field


def test_every_configurable_channel_has_its_secret_declared() -> None:
    assert set(SECRETS) == set(CONFIGURABLE_CHANNELS)


def test_valid_secret() -> None:
    validate_secret("s3cr3t key", ChannelKind.EMAIL)
    validate_secret(" s3cr3t key ", ChannelKind.EMAIL)  # a password keeps its spaces


@pytest.mark.parametrize(
    ("config", "given", "kept", "refused"),
    [
        (smtp(username=None), False, False, None),  # a relay without login needs none
        (smtp(), False, False, "smtp_credential_missing"),
        (smtp(), True, False, None),
        (smtp(), False, True, None),
        (sms(), False, False, "sms_api_key_missing"),  # an SMS gateway always needs one
        (sms(), True, False, None),
        (sms(), False, True, None),
    ],
)
def test_a_needed_secret_is_given_or_kept(
    config: SmtpSettings | SmsSettings, given: bool, kept: bool, refused: str | None
) -> None:
    if refused is None:
        require_secret(config, given=given, kept=kept)
        return
    with pytest.raises(DomainError) as error:
        require_secret(config, given=given, kept=kept)
    assert error.value.code is ErrorCode.INVALID_CONFIGURATION
    assert field_of(error) == refused


@pytest.mark.parametrize(
    ("phone", "expected"),
    [
        ("+31612345678", "+31612345678"),
        ("0612345678", "+31612345678"),
        ("612345678", "+31612345678"),
        ("+3225551234", "+3225551234"),
    ],
)
def test_e164(phone: str, expected: str) -> None:
    assert e164(phone, "31") == expected


@pytest.mark.parametrize(
    ("security", "production", "allowed", "refused"),
    [
        (SmtpSecurity.NONE, True, False, True),
        (SmtpSecurity.NONE, True, True, False),
        (SmtpSecurity.NONE, False, False, False),
        (SmtpSecurity.STARTTLS, True, False, False),
        (SmtpSecurity.TLS, True, False, False),
    ],
)
def test_plaintext_smtp_is_refused_in_production_unless_the_host_allows_it(
    security: SmtpSecurity, production: bool, allowed: bool, refused: bool
) -> None:
    config = smtp(security=security, username=None)
    if refused:
        with pytest.raises(DomainError) as error:
            check_smtp_transport(config, production=production, plaintext_allowed=allowed)
        assert field_of(error) == "smtp_security"
    else:
        check_smtp_transport(config, production=production, plaintext_allowed=allowed)


def test_plaintext_relay_is_recognised_by_its_security() -> None:
    assert smtp(security=SmtpSecurity.NONE, username=None).plaintext
    assert not smtp().plaintext
