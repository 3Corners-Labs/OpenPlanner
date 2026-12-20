"""The overview of platform *Koppelingen*: one row per organisation (ADR 0131 point 12)."""

import pytest

from app.domain.channel_settings import (
    ChannelSettings,
    SmsProvider,
    SmsSettings,
    SmtpSecurity,
    SmtpSettings,
)
from app.domain.channels import ChannelKind
from app.domain.contact_center import ContactCenterKind, OrganisationConnection
from app.domain.integration_overview import (
    Installation,
    IntegrationOverviewService,
    Service,
    bot_state,
    channel_state,
    contact_center_state,
)
from app.domain.scheduling import Organisation
from app.domain.webex_connection import ConnectionState, WebexConnection, state_of
from tests.fakes.integrations import (
    FakeBotTokens,
    FakeContactCenterConnections,
    FakeWebexConnections,
)
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import DEMO_ORG_ADMIN, DEMO_SUPERUSER, NOW

NOTHING = Installation(service_app=False, contact_center=False, mail=False)
EVERYTHING = Installation(service_app=True, contact_center=True, mail=True)
COMPLETE = WebexConnection("client", None, True, True)
HALF = WebexConnection("client", None, True, False)
SMTP = SmtpSettings("smtp.demo.nl", 587, SmtpSecurity.STARTTLS, "afspraak", "afspraak@demo.nl")
SMS = SmsSettings(SmsProvider.WEBEX_CONNECT, "https://api.us.webexconnect.io", "GemDemo")


def _contact_center(*, secrets: bool) -> OrganisationConnection:
    return OrganisationConnection(
        ContactCenterKind.WEBEX_CC, "https://api.wxcc-eu1.cisco.com", "id", secrets, secrets, None
    )


@pytest.mark.parametrize(
    ("connection", "installation", "state"),
    [
        (COMPLETE, NOTHING, ConnectionState.OWN),
        (HALF, EVERYTHING, ConnectionState.INCOMPLETE),
        (None, EVERYTHING, ConnectionState.INSTALLATION),
        (None, NOTHING, ConnectionState.UNUSED),
    ],
)
def test_webex_reads_as_its_card_says(
    connection: WebexConnection | None, installation: Installation, state: ConnectionState
) -> None:
    assert state_of(connection, installation.service_app) is state


def test_a_contact_center_without_a_connection_falls_back_to_the_installations() -> None:
    assert contact_center_state(None, None, EVERYTHING) is ConnectionState.INSTALLATION
    assert contact_center_state(None, COMPLETE, NOTHING) is ConnectionState.UNUSED


def test_a_contact_center_is_its_own_with_the_webex_connection_or_both_secrets() -> None:
    """ADR 0131 point 2: a ``webex_cc`` one signs in with the complete Webex connection."""
    assert contact_center_state(_contact_center(secrets=False), COMPLETE, NOTHING) is (
        ConnectionState.OWN
    )
    assert contact_center_state(_contact_center(secrets=True), None, NOTHING) is ConnectionState.OWN


def test_a_contact_center_that_cannot_sign_in_is_incomplete_not_the_installations() -> None:
    """Its tasks wait for it; they never go to the installation's tenant."""
    assert contact_center_state(_contact_center(secrets=False), HALF, EVERYTHING) is (
        ConnectionState.INCOMPLETE
    )


def test_mail_falls_back_to_the_installations_server_and_sms_never_does() -> None:
    assert channel_state(None, ChannelKind.EMAIL, EVERYTHING) is ConnectionState.FALLBACK
    assert channel_state(None, ChannelKind.EMAIL, NOTHING) is ConnectionState.UNUSED
    assert channel_state(None, ChannelKind.SMS, EVERYTHING) is ConnectionState.UNUSED
    assert (
        channel_state(ChannelSettings(SMTP, True, NOW), ChannelKind.EMAIL, EVERYTHING)
        is ConnectionState.OWN
    )
    assert channel_state(ChannelSettings(SMS, False, NOW), ChannelKind.SMS, EVERYTHING) is (
        ConnectionState.INCOMPLETE
    )


def test_the_alert_bot_is_the_organisations_own_or_unused() -> None:
    assert bot_state(True) is ConnectionState.OWN
    assert bot_state(False) is ConnectionState.UNUSED


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State()
    state.organisation_slugs = {1: "demo", 2: "andere"}
    state.organisations = {
        1: Organisation(1, "Demo-acme", "demo"),
        2: Organisation(2, "Andere", "andere"),
    }
    state.channel_settings[(1, ChannelKind.EMAIL)] = ChannelSettings(SMTP, True, NOW)
    return InMemoryUnitOfWork(state)


async def test_one_row_per_organisation_with_every_service(uow: InMemoryUnitOfWork) -> None:
    contact_centers, webex, bots = (
        FakeContactCenterConnections(),
        FakeWebexConnections(),
        FakeBotTokens(),
    )
    webex.connections[1] = COMPLETE
    contact_centers.connections[1] = _contact_center(secrets=False)
    bots.tokens[1] = "bot"
    service = IntegrationOverviewService(uow, contact_centers, webex, bots)

    rows = await service.rows(DEMO_SUPERUSER, EVERYTHING)

    assert {row.organisation.slug: row.states for row in rows} == {
        "demo": dict.fromkeys(Service, ConnectionState.OWN) | {Service.SMS: ConnectionState.UNUSED},
        "andere": {
            Service.WEBEX: ConnectionState.INSTALLATION,
            Service.CONTACT_CENTER: ConnectionState.INSTALLATION,
            Service.EMAIL: ConnectionState.FALLBACK,
            Service.SMS: ConnectionState.UNUSED,
            Service.ALERT_BOT: ConnectionState.UNUSED,
        },
    }


async def test_without_a_settings_key_only_the_installation_is_left(
    uow: InMemoryUnitOfWork,
) -> None:
    rows = await IntegrationOverviewService(uow, None, None, None).rows(DEMO_SUPERUSER, NOTHING)

    assert {row.organisation.slug: row.states for row in rows}["andere"] == {
        Service.WEBEX: ConnectionState.UNUSED,
        Service.CONTACT_CENTER: ConnectionState.UNUSED,
        Service.EMAIL: ConnectionState.UNUSED,
        Service.SMS: ConnectionState.UNUSED,
        Service.ALERT_BOT: ConnectionState.UNUSED,
    }


async def test_an_organisation_admin_sees_no_row(uow: InMemoryUnitOfWork) -> None:
    """``integrations.manage`` is the superuser's (ADR 0039); open point O2 does not change it."""
    service = IntegrationOverviewService(uow, None, None, None)

    assert await service.rows(DEMO_ORG_ADMIN, EVERYTHING) == []
