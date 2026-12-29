"""Changing an organisation's own Webex connection, and the move of point 3 (ADR 0131)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Source
from app.domain.booking import Booking, BookingStatus, MeetingRef
from app.domain.contact_center import Registration
from app.domain.errors import DomainError, ErrorCode
from app.domain.trial_account import TrialAccount
from app.domain.webex_connection import (
    GroupLink,
    MeetingsVia,
    WebexConnectionChange,
    WebhookRegistration,
)
from app.domain.webex_connection_service import MOVED_EVENT, WebexConnectionService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeOrganisationWebhooks, FakeWebexConnections
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import ORG_ADMIN, SUPER, two_organisations

CHANGE = WebexConnectionChange("client", client_secret="client-secret", refresh_token="refresh")


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


@pytest.fixture
def connections() -> FakeWebexConnections:
    return FakeWebexConnections()


@pytest.fixture
def service(
    uow: InMemoryUnitOfWork, clock: FixedClock, connections: FakeWebexConnections
) -> WebexConnectionService:
    return WebexConnectionService(uow, clock, AdminService(uow, clock), connections)


async def test_a_connection_is_kept_and_its_audit_names_fields_not_values(
    service: WebexConnectionService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "demo", CHANGE)

    shown = await service.view(SUPER, "demo")

    assert shown is not None
    assert shown.complete
    [event] = [e for e in uow.state.audit if "webex_connection" in e.detail]
    assert event.detail == "webex_connection.save,client_secret,refresh_token"
    assert event.organisation == "demo"
    assert "client-secret" not in event.detail


@pytest.mark.parametrize(
    ("change", "field"),
    [
        (WebexConnectionChange("client", refresh_token="r"), "missing_client_secret"),
        (WebexConnectionChange("client", client_secret="s"), "missing_refresh_token"),
    ],
)
async def test_a_new_connection_needs_both_secrets(
    service: WebexConnectionService, change: WebexConnectionChange, field: str
) -> None:
    with pytest.raises(DomainError) as refused:
        await service.save(SUPER, "demo", change)

    assert refused.value.field == f"webex_connection.{field}"


async def test_blank_secrets_keep_the_stored_ones_for_the_same_service_app(
    service: WebexConnectionService, connections: FakeWebexConnections
) -> None:
    await service.save(SUPER, "demo", CHANGE)
    await service.save(SUPER, "demo", WebexConnectionChange("client"))

    assert connections.connections[1].complete


@pytest.mark.parametrize(
    "moved",
    [
        WebexConnectionChange("other-client"),
        WebexConnectionChange("client", "https://webex.voorbeeld.nl"),
        WebexConnectionChange("client", "https://webex.voorbeeld.nl", client_secret="s"),
    ],
)
async def test_stored_secrets_never_go_to_another_service_app_or_host(
    service: WebexConnectionService, moved: WebexConnectionChange
) -> None:
    await service.save(SUPER, "demo", CHANGE)

    with pytest.raises(DomainError) as refused:
        await service.save(SUPER, "demo", moved)

    assert refused.value.field == "webex_connection.secrets_again"
    await service.save(
        SUPER, "demo", WebexConnectionChange(moved.client_id, moved.api_base_url, "s", "r")
    )


async def test_only_the_superuser_may_see_or_change_it(service: WebexConnectionService) -> None:
    for call in (
        service.view(ORG_ADMIN, "demo"),
        service.save(ORG_ADMIN, "demo", CHANGE),
        service.remove(ORG_ADMIN, "demo"),
    ):
        with pytest.raises(DomainError) as refused:
            await call
        assert refused.value.code is ErrorCode.NOT_PERMITTED


async def test_removing_deletes_the_connection_and_is_audited(
    service: WebexConnectionService, connections: FakeWebexConnections, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "demo", CHANGE)

    await service.remove(SUPER, "demo")

    assert await service.view(SUPER, "demo") is None
    assert connections.deleted == [1]
    assert any(e.detail == "webex_connection.remove" for e in uow.state.audit)


async def test_without_a_settings_key_nothing_can_be_kept(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    service = WebexConnectionService(uow, clock, AdminService(uow, clock), None)

    assert not service.available
    assert await service.view(SUPER, "demo") is None
    with pytest.raises(DomainError) as refused:
        await service.save(SUPER, "demo", CHANGE)
    assert refused.value.code is ErrorCode.INTEGRATION_NOT_READY
    assert await service.move_contact_center_fields() == 0


async def test_the_move_makes_a_connection_once_per_organisation_and_says_so(
    service: WebexConnectionService, connections: FakeWebexConnections, uow: InMemoryUnitOfWork
) -> None:
    connections.unmoved = {1}

    first = await service.move_contact_center_fields()
    again = await service.move_contact_center_fields()

    assert (first, again) == (1, 0)
    assert set(connections.connections) == {1}
    [event] = [e for e in uow.state.audit if e.action == MOVED_EVENT]
    assert (event.organisation, event.reason, event.source) == (
        "demo",
        "webex_connection",
        Source.SYSTEM,
    )


async def test_a_connection_made_in_the_portal_first_is_kept_and_no_move_is_audited(
    service: WebexConnectionService, connections: FakeWebexConnections, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "demo", CHANGE)
    connections.unmoved = {1}

    assert await service.move_contact_center_fields() == 0

    assert connections.connections[1].client_id == "client"
    assert connections.unmoved == set()  # marked, so a removal later sticks
    assert not [e for e in uow.state.audit if e.action == MOVED_EVENT]


async def test_the_card_names_the_groups_with_video_and_the_meetings_made_elsewhere(
    service: WebexConnectionService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    """ADR 0131 point 6: new meetings move, the ones made before stay and are counted."""
    state = uow.state
    state.groups[1] = replace(state.groups[1], video_host_email="host@voorbeeld.nl")
    state.groups[2] = replace(state.groups[2], video_host_email="host@voorbeeld.nl")
    start = clock.now() + timedelta(days=1)
    state.bookings[9] = Booking(
        id=9,
        group_id=1,
        slot_id=9,
        start=start,
        end=start + timedelta(minutes=30),
        status=BookingStatus.CONFIRMED,
        contact=None,
        locale="nl",
        token_hash="h",
        created_at=clock.now(),
        meeting=MeetingRef("m-1", "https://x/1"),  # made by the installation
    )

    before = await service.usage(SUPER, "demo", installation=True)
    await service.save(SUPER, "demo", CHANGE)
    after = await service.usage(SUPER, "demo", installation=True)

    assert before.via is MeetingsVia.INSTALLATION
    assert before.groups == (GroupLink("demo", "Demo"),)  # not demo-twee: it has no video host
    assert before.elsewhere == 0  # the installation is the connection in use
    assert after.via is MeetingsVia.OWN
    assert after.elsewhere == 1  # made by the installation, stays there
    unused = await service.usage(SUPER, "andere", installation=False)
    assert (unused.via, unused.names_meetings) == (MeetingsVia.NONE, False)
    with pytest.raises(DomainError):
        await service.usage(ORG_ADMIN, "andere", installation=True)


# ADR 0131 points 7 and 8: the organisation's own address and its registration.


def _with_webhooks(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeWebexConnections,
    registrar: FakeOrganisationWebhooks | None,
    contact_center: list[str] | None = None,
) -> WebexConnectionService:
    async def register_contact_center(principal: object, organisation: str) -> Registration:
        assert contact_center is not None
        contact_center.append(organisation)
        return Registration.REGISTERED

    return WebexConnectionService(
        uow,
        clock,
        AdminService(uow, clock),
        connections,
        lambda: registrar,
        register_contact_center if contact_center is not None else None,
    )


@pytest.mark.parametrize("slug", ["", "nope", "../demo", "DEMO"])
async def test_the_address_of_an_unknown_organisation_does_not_exist(
    service: WebexConnectionService, slug: str
) -> None:
    target = await service.webhook_target(slug)

    assert not target.found
    assert target.organisation is None


async def test_the_address_exists_only_once_the_secret_is_made(
    service: WebexConnectionService, connections: FakeWebexConnections, clock: FixedClock
) -> None:
    await service.save(SUPER, "demo", CHANGE)
    connections.secrets.pop(1, None)

    before = await service.webhook_target("demo")
    await connections.ensure_webhook_secret(1, clock.now())
    after = await service.webhook_target("demo")

    assert (before.found, before.organisation) == (False, "demo")
    assert (after.found, after.organisation_id, after.organisation) == (True, 1, "demo")
    assert after.secrets is not None
    assert after.inbound_enabled


async def test_the_address_pauses_with_the_connection(
    service: WebexConnectionService, connections: FakeWebexConnections, clock: FixedClock
) -> None:
    await service.save(SUPER, "demo", CHANGE)
    await connections.ensure_webhook_secret(1, clock.now())

    assert await service.set_inbound(SUPER, "demo", enabled=False)
    assert not await service.set_inbound(SUPER, "demo", enabled=False)
    paused = await service.webhook_target("demo")
    assert await service.set_inbound(SUPER, "demo", enabled=True)

    assert not paused.inbound_enabled
    assert (await service.webhook_target("demo")).inbound_enabled


async def test_pause_is_audited_by_name_only_when_it_changes(
    service: WebexConnectionService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "demo", CHANGE)

    await service.set_inbound(SUPER, "demo", enabled=False)
    await service.set_inbound(SUPER, "demo", enabled=False)
    await service.set_inbound(SUPER, "demo", enabled=True)

    details = [e.detail for e in uow.state.audit if e.detail.startswith("webex_connection.p")]
    details += [e.detail for e in uow.state.audit if e.detail == "webex_connection.resume"]
    assert details == ["webex_connection.pause", "webex_connection.resume"]


async def test_pausing_without_a_connection_is_refused(service: WebexConnectionService) -> None:
    with pytest.raises(DomainError) as refused:
        await service.set_inbound(SUPER, "demo", enabled=False)

    assert refused.value.field == "webex_connection.connection"


async def test_the_hosts_are_the_video_hosts_of_the_organisations_own_groups(
    service: WebexConnectionService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email="Host@Voorbeeld.nl")
    uow.state.groups[3] = replace(uow.state.groups[1], id=3, slug="demo-twee")
    uow.state.groups[4] = replace(uow.state.groups[1], id=4, slug="demo-uit", video_host_email=None)
    uow.state.groups[2] = replace(uow.state.groups[2], video_host_email="other@voorbeeld.nl")

    assert await service.meeting_hosts(SUPER, "demo") == ("host@voorbeeld.nl",)


async def test_the_organisations_trial_account_is_one_of_its_hosts(
    uow: InMemoryUnitOfWork, clock: FixedClock, connections: FakeWebexConnections
) -> None:
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email="host@voorbeeld.nl")
    service = WebexConnectionService(
        uow,
        clock,
        AdminService(uow, clock),
        connections,
        trial_account_of=lambda _: TrialAccount("proef@voorbeeld.nl"),
    )

    hosts = await service.meeting_hosts(SUPER, "demo")

    assert hosts == ("host@voorbeeld.nl", "proef@voorbeeld.nl")


async def test_registering_makes_the_secret_registers_both_and_audits_the_outcome(
    uow: InMemoryUnitOfWork, clock: FixedClock, connections: FakeWebexConnections
) -> None:
    registrar = FakeOrganisationWebhooks()
    contact_center: list[str] = []
    service = _with_webhooks(uow, clock, connections, registrar, contact_center)
    await service.save(SUPER, "demo", CHANGE)
    connections.secrets.pop(1, None)
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email="host@voorbeeld.nl")

    outcome = await service.register_webhooks(SUPER, "demo")

    assert outcome == WebhookRegistration(Registration.REGISTERED, Registration.REGISTERED)
    assert registrar.calls == [(1, "demo", ("host@voorbeeld.nl",))]
    assert 1 in connections.secrets
    assert contact_center == ["demo"]
    details = [e.detail for e in uow.state.audit if e.detail.startswith("webex_connection.reg")]
    assert details == [
        "webex_connection.register_webhooks",
        "webex_connection.register,outcome:registered",
    ]


async def test_rotating_updates_the_meetings_in_place_and_leaves_the_contact_center(
    uow: InMemoryUnitOfWork, clock: FixedClock, connections: FakeWebexConnections
) -> None:
    registrar = FakeOrganisationWebhooks()
    contact_center: list[str] = []
    service = _with_webhooks(uow, clock, connections, registrar, contact_center)
    await service.save(SUPER, "demo", CHANGE)
    await connections.ensure_webhook_secret(1, clock.now())
    first = connections.secrets[1].current

    outcome = await service.rotate_webhook_secret(SUPER, "demo")

    assert outcome == WebhookRegistration(Registration.REGISTERED)
    assert [call[:2] for call in registrar.calls] == [(1, "demo")]
    assert connections.secrets[1].previous == first
    assert contact_center == []


async def test_without_a_registrar_nothing_is_registered_but_the_secret_is_made(
    uow: InMemoryUnitOfWork, clock: FixedClock, connections: FakeWebexConnections
) -> None:
    service = _with_webhooks(uow, clock, connections, None)
    await service.save(SUPER, "demo", CHANGE)
    connections.secrets.pop(1, None)

    outcome = await service.register_webhooks(SUPER, "demo")

    assert outcome.outcome is Registration.NOT_READY
    assert 1 in connections.secrets


@pytest.mark.parametrize("action", ["register_webhooks", "rotate_webhook_secret"])
async def test_webhooks_need_a_connection_and_the_right(
    service: WebexConnectionService, action: str
) -> None:
    with pytest.raises(DomainError) as missing:
        await getattr(service, action)(SUPER, "demo")
    await service.save(SUPER, "demo", CHANGE)
    with pytest.raises(DomainError) as denied:
        await getattr(service, action)(ORG_ADMIN, "demo")

    assert missing.value.field == "webex_connection.connection"
    assert denied.value.code is ErrorCode.NOT_PERMITTED


@pytest.mark.parametrize(
    ("meetings", "contact_center", "worst"),
    [
        (Registration.REGISTERED, None, Registration.REGISTERED),
        (Registration.UNTOUCHED, Registration.REGISTERED, Registration.REGISTERED),
        (Registration.REGISTERED, Registration.REPLACED, Registration.REPLACED),
        (Registration.REFUSED, Registration.FAILED, Registration.FAILED),
        (Registration.REPLACED, Registration.NOT_READY, Registration.NOT_READY),
    ],
)
def test_the_outcome_of_a_registration_is_the_worst_of_both(
    meetings: Registration, contact_center: Registration | None, worst: Registration
) -> None:
    assert WebhookRegistration(meetings, contact_center).outcome is worst
