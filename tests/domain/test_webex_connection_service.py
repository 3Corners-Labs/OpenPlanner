"""Changing an organisation's own Webex connection, and the move of point 3 (ADR 0131)."""

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Source
from app.domain.errors import DomainError, ErrorCode
from app.domain.webex_connection import WebexConnectionChange
from app.domain.webex_connection_service import MOVED_EVENT, WebexConnectionService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeWebexConnections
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
