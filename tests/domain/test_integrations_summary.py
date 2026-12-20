"""What an organisation admin reads of *Koppelingen*: states and use, nothing else (ADR 0131 O2)."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.domain.admin import AdminService
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.authorization import Principal
from app.domain.channel_settings import (
    ChannelSettings,
    SmsProvider,
    SmsSettings,
    SmtpSecurity,
    SmtpSettings,
)
from app.domain.channels import ChannelKind
from app.domain.contact_center import ContactCenterKind, OrganisationConnection
from app.domain.errors import DomainError, ErrorCode
from app.domain.integrations_summary import (
    IntegrationKind,
    IntegrationRow,
    IntegrationsSummaryService,
    IntegrationState,
)
from app.domain.webex_connection import GroupLink, WebexConnection
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import (
    FakeBotTokens,
    FakeContactCenterConnections,
    FakeWebexConnections,
)
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import AUDITOR, GROUP_ADMIN, ORG_ADMIN, OUTSIDER, SUPER, two_organisations
from tests.support.domain import webex_routing

SMTP = SmtpSettings("smtp.demo.nl", 587, SmtpSecurity.STARTTLS, "afspraak", "afspraak@demo.nl")
SMS = SmsSettings(SmsProvider.WEBEX_CONNECT, "https://api.us.webexconnect.io", "GemDemo")
WHEN = datetime(2026, 12, 20, tzinfo=UTC)
COMPLETE = WebexConnection("client", None, True, True)


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = two_organisations()
    state.groups[1] = replace(state.groups[1], video_host_email="host@voorbeeld.nl")
    return InMemoryUnitOfWork(state)


@pytest.fixture
def webex() -> FakeWebexConnections:
    return FakeWebexConnections()


@pytest.fixture
def centers() -> FakeContactCenterConnections:
    return FakeContactCenterConnections()


@pytest.fixture
def bots() -> FakeBotTokens:
    return FakeBotTokens()


@pytest.fixture
def service(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    webex: FakeWebexConnections,
    centers: FakeContactCenterConnections,
    bots: FakeBotTokens,
) -> IntegrationsSummaryService:
    return IntegrationsSummaryService(uow, AdminService(uow, clock), webex, centers, bots)


async def rows(
    service: IntegrationsSummaryService,
    organisation: str = "demo",
    *,
    installation_webex: bool = False,
    installation_mail: bool = False,
) -> dict[IntegrationKind, IntegrationRow]:
    summary = await service.summary(
        ORG_ADMIN,
        organisation,
        installation_webex=installation_webex,
        installation_mail=installation_mail,
    )
    return {row.service: row for row in summary.rows}


async def test_an_organisation_with_nothing_set_up_reads_not_used_everywhere(
    service: IntegrationsSummaryService,
) -> None:
    states = {s: r.state for s, r in (await rows(service)).items()}

    assert set(states.values()) == {IntegrationState.UNUSED}
    assert set(states) == set(IntegrationKind)


async def test_the_installations_default_reads_as_one_neutral_state_and_names_no_detail(
    service: IntegrationsSummaryService,
) -> None:
    shown = await rows(service, installation_webex=True, installation_mail=True)

    assert shown[IntegrationKind.WEBEX].state is IntegrationState.DEFAULT
    assert shown[IntegrationKind.EMAIL].state is IntegrationState.DEFAULT
    assert shown[IntegrationKind.SMS].state is IntegrationState.UNUSED  # no default for SMS
    # The default's groups are named (they use it), but never what the default is.
    assert shown[IntegrationKind.WEBEX].groups == (GroupLink("demo", "Demo"),)


async def test_a_connection_the_organisation_set_up_reads_as_its_own_with_the_groups_using_it(
    service: IntegrationsSummaryService,
    webex: FakeWebexConnections,
    centers: FakeContactCenterConnections,
    bots: FakeBotTokens,
    uow: InMemoryUnitOfWork,
) -> None:
    webex.connections[1] = COMPLETE
    centers.connections[1] = OrganisationConnection(
        ContactCenterKind.WEBEX_CC, "https://api.wxcc-eu1.cisco.com", "client", True, True, WHEN
    )
    uow.state.groups[1] = replace(uow.state.groups[1], contact_center=webex_routing())
    uow.state.channel_settings[(1, ChannelKind.EMAIL)] = ChannelSettings(SMTP, True, WHEN)
    uow.state.channel_settings[(1, ChannelKind.SMS)] = ChannelSettings(SMS, True, WHEN)
    await bots.save(1, "token", WHEN)

    shown = await rows(service)

    assert {s: r.state for s, r in shown.items()} == {
        IntegrationKind.WEBEX: IntegrationState.OWN,
        IntegrationKind.CONTACT_CENTER: IntegrationState.OWN,
        IntegrationKind.EMAIL: IntegrationState.OWN,
        IntegrationKind.SMS: IntegrationState.OWN,
        IntegrationKind.ALERTS: IntegrationState.OWN,
    }
    assert shown[IntegrationKind.WEBEX].groups == (GroupLink("demo", "Demo"),)
    assert shown[IntegrationKind.CONTACT_CENTER].groups == (GroupLink("demo", "Demo"),)


async def test_a_stored_connection_that_lacks_a_secret_reads_incomplete(
    service: IntegrationsSummaryService,
    webex: FakeWebexConnections,
    centers: FakeContactCenterConnections,
    uow: InMemoryUnitOfWork,
) -> None:
    webex.connections[1] = WebexConnection("client", None, True, False)
    centers.connections[1] = OrganisationConnection(
        ContactCenterKind.WEBEX_CC, "https://api.wxcc-eu1.cisco.com", "client", False, False, WHEN
    )
    uow.state.channel_settings[(1, ChannelKind.SMS)] = ChannelSettings(SMS, False, WHEN)

    states = {s: r.state for s, r in (await rows(service)).items()}

    assert states[IntegrationKind.WEBEX] is IntegrationState.INCOMPLETE
    assert states[IntegrationKind.CONTACT_CENTER] is IntegrationState.INCOMPLETE
    assert states[IntegrationKind.SMS] is IntegrationState.INCOMPLETE


async def test_a_webex_contact_center_signed_in_with_the_organisations_webex_is_complete(
    service: IntegrationsSummaryService,
    webex: FakeWebexConnections,
    centers: FakeContactCenterConnections,
) -> None:
    webex.connections[1] = COMPLETE
    centers.connections[1] = OrganisationConnection(
        ContactCenterKind.WEBEX_CC, "https://api.wxcc-eu1.cisco.com", "", False, False, WHEN
    )

    assert (await rows(service))[IntegrationKind.CONTACT_CENTER].state is IntegrationState.OWN


async def test_only_the_asked_organisation_is_read_never_another(
    service: IntegrationsSummaryService,
    webex: FakeWebexConnections,
    uow: InMemoryUnitOfWork,
    bots: FakeBotTokens,
) -> None:
    webex.connections[2] = COMPLETE
    uow.state.channel_settings[(2, ChannelKind.EMAIL)] = ChannelSettings(SMTP, False, WHEN)
    uow.state.alert_targets[1] = AlertTarget(
        1, 2, AlertChannelKind.EMAIL, "ops@voorbeeld.nl", "warning"
    )
    await bots.save(None, "platform-token", WHEN)

    shown = await rows(service)

    assert {r.state for r in shown.values()} == {IntegrationState.UNUSED}
    assert all(g.slug != "andere-team" for r in shown.values() for g in r.groups)


async def test_the_summary_holds_no_value_an_address_or_a_secret(
    service: IntegrationsSummaryService,
    webex: FakeWebexConnections,
    centers: FakeContactCenterConnections,
    uow: InMemoryUnitOfWork,
) -> None:
    webex.connections[1] = WebexConnection("client-id-visible-only-to-managers", None, True, True)
    centers.connections[1] = OrganisationConnection(
        ContactCenterKind.WEBEX_CC, "https://api.wxcc-eu1.cisco.com", "cc-client", True, True, WHEN
    )
    uow.state.channel_settings[(1, ChannelKind.EMAIL)] = ChannelSettings(SMTP, True, WHEN)

    summary = await service.summary(
        ORG_ADMIN, "demo", installation_webex=False, installation_mail=False
    )
    text = repr(summary)

    for hidden in (
        "client-id-visible-only-to-managers",
        "cc-client",
        "wxcc-eu1",
        "smtp.demo.nl",
        "afspraak@demo.nl",
    ):
        assert hidden not in text


@pytest.mark.parametrize(
    ("who", "organisation", "code"),
    [
        (OUTSIDER, "demo", ErrorCode.NOT_PERMITTED),
        (GROUP_ADMIN, "demo", ErrorCode.NOT_PERMITTED),
        (AUDITOR, "demo", ErrorCode.NOT_PERMITTED),
        (ORG_ADMIN, "andere", ErrorCode.NOT_PERMITTED),
        (SUPER, "nope", ErrorCode.ORGANISATION_NOT_FOUND),
    ],
)
async def test_only_an_organisation_admin_of_that_organisation_may_read_it(
    service: IntegrationsSummaryService, who: Principal, organisation: str, code: ErrorCode
) -> None:
    with pytest.raises(DomainError) as refused:
        await service.summary(
            who,
            organisation,
            installation_webex=False,
            installation_mail=False,
        )

    assert refused.value.code is code


async def test_the_superuser_reads_every_organisation(
    service: IntegrationsSummaryService,
) -> None:
    summary = await service.summary(
        SUPER, "andere", installation_webex=False, installation_mail=False
    )

    assert summary.organisation.slug == "andere"
