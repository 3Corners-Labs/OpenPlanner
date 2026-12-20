"""Changing an organisation's own Webex connection, and the move of point 3 (ADR 0131)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Source
from app.domain.booking import Booking, BookingStatus, MeetingRef
from app.domain.contact_center import Registration
from app.domain.errors import DomainError, ErrorCode
from app.domain.webex_connection import GroupLink, MeetingsVia, WebexConnectionChange
from app.domain.webex_connection_service import MOVED_EVENT, WebexConnectionService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeWebexConnections, FakeWebexRegistrar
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
def registrar() -> FakeWebexRegistrar:
    return FakeWebexRegistrar()


@pytest.fixture
def service(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeWebexConnections,
    registrar: FakeWebexRegistrar,
) -> WebexConnectionService:
    return WebexConnectionService(
        uow, clock, AdminService(uow, clock), connections, lambda: registrar
    )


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


async def test_the_address_exists_for_a_connection_with_its_secret_only(
    service: WebexConnectionService,
) -> None:
    """ADR 0131 point 7: a made-up slug is never handed on, and a missing secret is no address."""
    assert not (await service.webhook_target("demo")).found
    # The organisation exists, so its slug may be named (as for a contact-center address).
    assert (await service.webhook_target("demo")).organisation == "demo"
    await service.save(SUPER, "demo", CHANGE)

    target = await service.webhook_target("demo")

    assert target.found
    assert target.organisation == "demo"
    assert target.organisation_id == 1
    assert target.secrets is not None
    assert target.secrets.previous is None
    unknown = await service.webhook_target("nergens")
    assert not unknown.found
    assert unknown.organisation is None
    assert not (await service.webhook_target("Not A Slug!")).found
    assert not (await service.webhook_target("andere")).found


async def test_a_rotation_keeps_the_secret_before_it_updates_the_webhooks_and_is_audited(
    service: WebexConnectionService,
    uow: InMemoryUnitOfWork,
    registrar: FakeWebexRegistrar,
    clock: FixedClock,
) -> None:
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email="Host@Voorbeeld.nl")
    await service.save(SUPER, "demo", CHANGE)
    first = (await service.webhook_target("demo")).secrets
    clock.advance(timedelta(minutes=5))

    outcome = await service.rotate_webhook_secret(SUPER, "demo")

    now = await service.webhook_target("demo")
    assert outcome is Registration.REGISTERED
    assert first is not None
    assert now.secrets is not None
    assert now.secrets.previous == first.current
    assert now.secrets.current != first.current
    assert registrar.calls == [(1, "demo", ("host@voorbeeld.nl",))]
    details = [e.detail for e in uow.state.audit if "webex_connection" in e.detail]
    assert details[-2:] == [
        "webex_connection.rotate_webhook_secret",
        "webex_connection.register,outcome:registered",
    ]
    assert all(first.current not in d and now.secrets.current not in d for d in details)


async def test_registering_makes_the_missing_secret_and_gives_it_to_the_existing_webhooks(
    service: WebexConnectionService,
    uow: InMemoryUnitOfWork,
    connections: FakeWebexConnections,
    registrar: FakeWebexRegistrar,
) -> None:
    """A connection made before this step has no secret: the button makes it, then registers."""
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email="host@voorbeeld.nl")
    await service.save(SUPER, "demo", CHANGE)
    connections.secrets.clear()

    outcome = await service.register_webhooks(SUPER, "demo")

    assert outcome is Registration.REGISTERED
    assert (await service.webhook_target("demo")).found
    assert registrar.calls == [(1, "demo", ("host@voorbeeld.nl",))]


async def test_nothing_is_registered_without_a_host_account_or_a_registrar(
    service: WebexConnectionService, uow: InMemoryUnitOfWork, registrar: FakeWebexRegistrar
) -> None:
    await service.save(SUPER, "demo", CHANGE)

    without_host = await service.register_webhooks(SUPER, "demo")  # the group has no host account

    assert without_host is Registration.NOT_READY
    assert registrar.calls == []
    bare = WebexConnectionService(uow, service._clock, service._admin, service._connections)
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email="host@voorbeeld.nl")
    assert await bare.register_webhooks(SUPER, "demo") is Registration.NOT_READY


async def test_rotating_and_registering_need_the_right_and_a_connection(
    service: WebexConnectionService, registrar: FakeWebexRegistrar
) -> None:
    with pytest.raises(DomainError) as missing:
        await service.rotate_webhook_secret(SUPER, "demo")
    assert missing.value.field == "webex_connection.connection"
    with pytest.raises(DomainError) as nothing:
        await service.register_webhooks(SUPER, "demo")
    assert nothing.value.field == "webex_connection.connection"
    await service.save(SUPER, "demo", CHANGE)
    for refused in (service.rotate_webhook_secret, service.register_webhooks):
        with pytest.raises(DomainError) as denied:
            await refused(ORG_ADMIN, "demo")
        assert denied.value.code is ErrorCode.NOT_PERMITTED
    assert registrar.calls == []


async def test_the_move_gives_a_made_connection_its_secret(
    service: WebexConnectionService, connections: FakeWebexConnections
) -> None:
    connections.unmoved = {1}

    await service.move_contact_center_fields()

    assert (await service.webhook_target("demo")).found


async def test_the_move_makes_a_secret_that_a_stopped_start_did_not(
    service: WebexConnectionService, connections: FakeWebexConnections
) -> None:
    """The record was marked moved but the secret failed: the next start makes it."""
    connections.unmoved = {1}
    await service.move_contact_center_fields()
    connections.secrets.clear()

    await service.move_contact_center_fields()

    assert (await service.webhook_target("demo")).found


async def test_making_the_missing_secret_is_audited_before_it_is_made(
    service: WebexConnectionService, uow: InMemoryUnitOfWork, connections: FakeWebexConnections
) -> None:
    await service.save(SUPER, "demo", CHANGE)
    connections.secrets.clear()

    await service.register_webhooks(SUPER, "demo")

    details = [e.detail for e in uow.state.audit]
    assert any(d.endswith("webhook_secret,made") for d in details)
