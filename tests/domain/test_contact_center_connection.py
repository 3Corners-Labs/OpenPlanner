"""An organisation's own contact-center connection (ADR 0032 points 9–11)."""

from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.audit import SYSTEM_ACTOR
from app.domain.contact_center import ConnectionChange, ContactCenterKind, Registration
from app.domain.contact_center_connection import CONTRACTED_EVENT, ContactCenterConnectionService
from app.domain.errors import DomainError, ErrorCode
from app.domain.integration_overview import Installation
from app.domain.networks import NetworkList
from app.domain.webex_connection import ConnectionState, WebexConnection
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import (
    FakeContactCenterConnections,
    FakeOrganisationDispatchers,
    FakeWebexConnections,
)
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import GROUP_ADMIN, ORG_ADMIN, OUTSIDER, SUPER, two_organisations
from tests.support.domain import NOW

WXCC = ContactCenterKind.WEBEX_CC
HOST = "https://api.wxcc-eu1.cisco.com"
INSTALLATION = Installation(service_app=True, contact_center=True, mail=True)


def change(**overrides: object) -> ConnectionChange:
    values: dict[str, object] = {
        "kind": WXCC,
        "api_base_url": HOST,
        "client_id": None,  # the one of the organisation's Webex connection
    }
    values.update(overrides)
    return ConnectionChange(**values)  # type: ignore[arg-type]


@pytest.fixture
def connections() -> FakeContactCenterConnections:
    return FakeContactCenterConnections()


@pytest.fixture
def webex() -> FakeWebexConnections:
    """Both organisations have a complete Webex connection: a ``webex_cc`` one signs in with it."""
    held = FakeWebexConnections()
    for organisation_id in (1, 2):
        held.connections[organisation_id] = WebexConnection("webex-client", None, True, True)
    return held


@pytest.fixture
def registrar() -> FakeOrganisationDispatchers:
    return FakeOrganisationDispatchers()


@pytest.fixture
def registering(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    registrar: FakeOrganisationDispatchers,
    webex: FakeWebexConnections,
) -> ContactCenterConnectionService:
    """A service whose registrar answers ``registered`` and remembers every call."""
    return ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), connections, lambda: registrar, webex
    )


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


@pytest.fixture
def service(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> ContactCenterConnectionService:
    return ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), connections, lambda: None, webex
    )


async def test_a_connection_is_kept_and_its_audit_names_fields_not_values(
    service: ContactCenterConnectionService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "demo", change(api_base_url=f"{HOST}/"))

    shown = await service.view(SUPER, "demo")

    assert shown is not None
    assert (shown.kind, shown.api_base_url, shown.client_id) == (WXCC, HOST, "webex-client")
    [event] = [e for e in uow.state.audit if "contact_center_connection" in e.detail]
    assert event.detail == "contact_center_connection.save,kind:webex_cc"


async def test_a_new_connection_needs_the_organisations_complete_webex_connection(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> None:
    """ADR 0131 point 3 (step 6): there is no OAuth field of its own to fall back on."""
    service = _with_webex(uow, clock, connections, webex)

    for held in ({}, {1: WebexConnection("webex-client", None, True, False)}):
        webex.connections = held
        with pytest.raises(DomainError) as refused:
            await service.save(SUPER, "demo", change())
        assert refused.value.field == "contact_center_connection.webex_connection"

    assert connections.connections == {}
    assert not [e for e in uow.state.audit if "contact_center_connection" in e.detail]


async def test_rotating_makes_a_new_webhook_secret(
    service: ContactCenterConnectionService,
    connections: FakeContactCenterConnections,
    clock: FixedClock,
) -> None:
    await service.save(SUPER, "demo", change())
    clock.advance(timedelta(days=1))

    await service.rotate_webhook_secret(SUPER, "demo")

    assert connections.rotations == 1
    shown = await service.view(SUPER, "demo")
    assert shown is not None
    assert shown.webhook_secret_at == NOW + timedelta(days=1)


async def test_rotating_without_a_connection_is_refused(
    service: ContactCenterConnectionService,
) -> None:
    with pytest.raises(DomainError) as refused:
        await service.rotate_webhook_secret(SUPER, "demo")

    assert refused.value.code is ErrorCode.INVALID_CONFIGURATION


async def test_removing_falls_back_to_the_installation(
    service: ContactCenterConnectionService, connections: FakeContactCenterConnections
) -> None:
    await service.save(SUPER, "demo", change())

    await service.remove(SUPER, "demo")

    assert await service.view(SUPER, "demo") is None
    assert connections.connections == {}


@pytest.mark.parametrize("who", [ORG_ADMIN, OUTSIDER, GROUP_ADMIN])
async def test_only_the_superuser_may_touch_it(
    service: ContactCenterConnectionService, who: object
) -> None:
    for call in (
        service.view(who, "demo"),  # type: ignore[arg-type]
        service.save(who, "demo", change()),  # type: ignore[arg-type]
        service.rotate_webhook_secret(who, "demo"),  # type: ignore[arg-type]
        service.remove(who, "demo"),  # type: ignore[arg-type]
        service.set_inbound(who, "demo", enabled=False),  # type: ignore[arg-type]
        service.card(who, "demo", INSTALLATION),  # type: ignore[arg-type]
    ):
        with pytest.raises(DomainError) as refused:
            await call
        assert refused.value.code is ErrorCode.NOT_PERMITTED


async def test_without_a_settings_key_nothing_can_be_kept(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    service = ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), None, lambda: None
    )

    assert not service.available
    assert await service.view(SUPER, "demo") is None
    with pytest.raises(DomainError) as refused:
        await service.save(SUPER, "demo", change())
    assert refused.value.code is ErrorCode.INTEGRATION_NOT_READY


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("api_base_url", "http://api.example.com"),
        ("api_base_url", "https://api.example.com/path?x=1"),
        ("api_base_url", "https://user@api.example.com"),
        ("api_base_url", "https://localhost"),
        ("api_base_url", "https://api.localhost:8443"),
        ("api_base_url", "https://127.0.0.1"),
        ("api_base_url", "https://10.0.0.5"),
        ("api_base_url", "https://192.168.1.1:443"),
        ("api_base_url", "https://169.254.169.254"),
        ("api_base_url", "https://127.1"),
        ("api_base_url", "https://2130706433"),
        ("api_base_url", "https://0x7f000001"),
        ("client_id", "has space"),
    ],
)
def test_the_fields_are_checked_and_the_refusal_names_only_the_field(
    field: str, value: str
) -> None:
    with pytest.raises(DomainError) as refused:
        change(**{field: value})

    assert refused.value.field == f"contact_center_connection.{field}"


async def test_saving_and_rotating_register_the_address_and_audit_the_outcome(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> None:
    """ADR 0032 CC-4d: the platform is told at once; its answer is audited, never undone."""
    registrar = FakeOrganisationDispatchers(outcome=Registration.REFUSED)
    service = ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), connections, lambda: registrar, webex
    )

    saved = await service.save(SUPER, "demo", change())
    rotated = await service.rotate_webhook_secret(SUPER, "demo")

    assert (saved, rotated) == (Registration.REFUSED, Registration.REFUSED)
    assert registrar.registered == [(1, "demo"), (1, "demo")]
    details = [e.detail for e in uow.state.audit if e.detail.endswith("outcome:refused")]
    assert details == ["contact_center_connection.register,outcome:refused"] * 2
    assert await service.view(SUPER, "demo") is not None  # the change itself stays


async def test_an_organisations_webhook_address_exists_with_its_connection(
    service: ContactCenterConnectionService,
) -> None:
    await service.save(SUPER, "demo", change())

    target = await service.webhook_target("demo", WXCC)

    assert target.found
    assert (target.organisation_id, target.secret, target.organisation) == (
        1,
        "secret-of-1",  # gitleaks:allow (test value)
        "demo",
    )


async def test_a_webhook_address_without_a_connection_names_an_organisation_that_exists(
    service: ContactCenterConnectionService,
) -> None:
    target = await service.webhook_target("andere", WXCC)

    assert not target.found
    assert target.organisation == "andere"


async def test_a_slug_of_an_organisation_that_does_not_exist_is_never_returned(
    service: ContactCenterConnectionService,
) -> None:
    for slug in ("nobody", "Not-A-Slug", "", "x" * 200, "demo/../andere"):
        target = await service.webhook_target(slug, WXCC)
        assert not target.found, slug
        assert target.organisation is None, slug


async def test_without_a_settings_key_no_webhook_address_exists(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    service = ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), None, lambda: None
    )

    target = await service.webhook_target("demo", WXCC)

    assert (target.found, target.organisation) == (False, None)


async def test_without_a_registrar_nothing_is_registered(
    service: ContactCenterConnectionService,
) -> None:
    assert await service.save(SUPER, "demo", change()) is Registration.NOT_READY


SUPPLIER_NETWORKS = ("8.8.8.0/24", "2001:4860:4860::/48")
SUPPLIER_TEXT = "\n".join(SUPPLIER_NETWORKS)
SUPPLIED = NetworkList(SUPPLIER_NETWORKS)


async def test_the_allowed_networks_are_kept_canonical_and_audited_by_name_only(
    service: ContactCenterConnectionService, uow: InMemoryUnitOfWork
) -> None:
    """ADR 0124 point 3: the field name is audited, the networks are not."""
    await service.save(SUPER, "demo", change(allowed_networks_text="8.8.8.8/24, 8.8.8.0/24"))

    shown = await service.view(SUPER, "demo")

    assert shown is not None
    assert shown.allowed_networks == NetworkList(("8.8.8.0/24",))
    assert uow.state.audit[-1].detail == (
        "contact_center_connection.save,kind:webex_cc,allowed_networks"
    )
    assert "8.8.8" not in " ".join(e.detail for e in uow.state.audit)


async def test_a_save_without_the_field_keeps_the_list_and_an_empty_one_clears_it(
    service: ContactCenterConnectionService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "demo", change(allowed_networks_text=SUPPLIER_TEXT))

    await service.save(SUPER, "demo", change())
    kept = await service.view(SUPER, "demo")
    await service.save(SUPER, "demo", change(allowed_networks_text=""))
    cleared = await service.view(SUPER, "demo")

    assert kept is not None
    assert kept.allowed_networks == SUPPLIED
    assert cleared is not None
    assert cleared.allowed_networks == NetworkList()
    assert uow.state.audit[-1].detail == (
        "contact_center_connection.save,kind:webex_cc,allowed_networks"
    )


@pytest.mark.parametrize(
    "networks",
    [
        "nonsense",
        "8.8.8.0/33",
        ",".join(f"10.0.{n}.0/24" for n in range(33)),
        "8.8.8.0/24, 0.0.0.0/0",
        "::/0",
        "::/1",
        "::ffff:0:0/96",
    ],
)
def test_a_list_that_is_no_list_of_at_most_32_networks_or_lets_a_family_in_is_refused(
    networks: str,
) -> None:
    """The change parses the text once: a refused list never reaches the service."""
    with pytest.raises(DomainError) as refused:
        change(allowed_networks_text=networks)

    assert refused.value.field == "contact_center_connection.allowed_networks"


def test_the_change_parses_the_text_once_into_canonical_networks() -> None:
    typed = change(allowed_networks_text="8.8.8.9/24, 2001:4860:4860::1/48\n8.8.8.0/24")

    assert typed.allowed_networks == ("8.8.8.0/24", "2001:4860:4860::/48")
    assert change().allowed_networks is None  # keep what is stored
    assert change(allowed_networks_text="").allowed_networks == ()  # clear it
    # a tuple given directly goes through the same rule
    assert change(allowed_networks=("8.8.8.9/24",)).allowed_networks == ("8.8.8.0/24",)
    with pytest.raises(DomainError):
        change(allowed_networks=("0.0.0.0/0",))


async def test_changing_the_networks_alone_neither_makes_a_new_secret_nor_registers_again(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    registrar: FakeOrganisationDispatchers,
    registering: ContactCenterConnectionService,
) -> None:
    """The subscription depends on the secret, the host and the client, not on who may call."""
    await registering.save(SUPER, "demo", change())
    before = await registering.view(SUPER, "demo")
    clock.advance(timedelta(days=1))

    outcome = await registering.save(
        SUPER,
        "demo",
        change(allowed_networks_text=SUPPLIER_TEXT),
    )

    after = await registering.view(SUPER, "demo")
    assert outcome is Registration.UNTOUCHED
    assert registrar.registered == [(1, "demo")]  # the first save only
    assert connections.rotations == 0
    assert before is not None
    assert after is not None
    assert after.webhook_secret_at == before.webhook_secret_at
    assert not [e for e in uow.state.audit if "register" in e.detail][1:]


async def test_a_record_without_a_webhook_secret_takes_the_normal_path_for_a_list_only_save(
    connections: FakeContactCenterConnections,
    registrar: FakeOrganisationDispatchers,
    registering: ContactCenterConnectionService,
) -> None:
    """``UNTOUCHED`` is only for a connection that has its secret: without one it is made."""
    await registering.save(SUPER, "demo", change())
    connections.secretless.add(1)

    outcome = await registering.save(
        SUPER,
        "demo",
        change(allowed_networks_text=SUPPLIER_TEXT),
    )

    assert outcome is Registration.REGISTERED
    assert registrar.registered == [(1, "demo")] * 2


async def test_an_unreadable_stored_list_is_replaced_by_saving_a_list_or_an_empty_one(
    connections: FakeContactCenterConnections, registering: ContactCenterConnectionService
) -> None:
    await registering.save(SUPER, "demo", change())
    connections.unreadable.add(1)
    shown = await registering.view(SUPER, "demo")
    assert shown is not None
    assert shown.allowed_networks == NetworkList(unreadable=True)

    outcome = await registering.save(SUPER, "demo", change(allowed_networks_text=""))

    after = await registering.view(SUPER, "demo")
    assert outcome is Registration.UNTOUCHED  # it differed from the unreadable list: a change
    assert after is not None
    assert after.allowed_networks == NetworkList()


async def test_the_networks_with_another_field_still_register_again(
    registrar: FakeOrganisationDispatchers,
    registering: ContactCenterConnectionService,
    webex: FakeWebexConnections,
) -> None:
    await registering.save(SUPER, "demo", change())

    webex.connections[1] = WebexConnection("other-client", None, True, True)
    new_client = await registering.save(SUPER, "demo", change(allowed_networks_text=SUPPLIER_TEXT))
    nothing_new = await registering.save(SUPER, "demo", change())

    assert (new_client, nothing_new) == (Registration.REGISTERED,) * 2
    assert len(registrar.registered) == 3


async def test_the_webhook_target_carries_the_connections_own_list(
    service: ContactCenterConnectionService,
) -> None:
    await service.save(SUPER, "demo", change(allowed_networks_text=SUPPLIER_TEXT))

    target = await service.webhook_target("demo", WXCC)

    assert target.allowed_networks == SUPPLIED
    assert (await service.webhook_target("andere", WXCC)).allowed_networks == NetworkList()


# --- The pause (ADR 0124 point 9, step 3a) ----------------------------------------------------


async def test_pausing_makes_no_secret_registers_nothing_and_is_audited_by_name_when_it_changes(
    uow: InMemoryUnitOfWork,
    connections: FakeContactCenterConnections,
    registrar: FakeOrganisationDispatchers,
    registering: ContactCenterConnectionService,
) -> None:
    """A pause must not cost the subscription: the platform keeps it and its secret."""
    await registering.save(SUPER, "demo", change())
    before = await registering.view(SUPER, "demo")
    assert before is not None
    assert before.inbound_enabled  # a new connection handles its events

    paused = await registering.set_inbound(SUPER, "demo", enabled=False)
    again = await registering.set_inbound(SUPER, "demo", enabled=False)  # a stale tab
    shown = await registering.view(SUPER, "demo")
    resumed = await registering.set_inbound(SUPER, "demo", enabled=True)

    assert (paused, again, resumed) == (True, False, True)
    assert shown is not None
    assert not shown.inbound_enabled
    after = await registering.view(SUPER, "demo")
    assert after is not None
    assert after.inbound_enabled
    assert registrar.registered == [(1, "demo")]  # the first save only
    assert connections.rotations == 0
    assert after.webhook_secret_at == before.webhook_secret_at
    details = [
        e.detail for e in uow.state.audit if e.detail.startswith("contact_center_connection.")
    ]
    assert details[-2:] == ["contact_center_connection.pause", "contact_center_connection.resume"]
    assert details.count("contact_center_connection.pause") == 1  # only when the state changes


async def test_a_save_leaves_the_pause_as_it_is(
    registering: ContactCenterConnectionService,
) -> None:
    await registering.save(SUPER, "demo", change())
    await registering.set_inbound(SUPER, "demo", enabled=False)

    await registering.save(SUPER, "demo", change(allowed_networks_text="8.8.8.0/24"))

    shown = await registering.view(SUPER, "demo")
    assert shown is not None
    assert not shown.inbound_enabled


async def test_without_a_connection_there_is_nothing_to_pause(
    uow: InMemoryUnitOfWork, registering: ContactCenterConnectionService
) -> None:
    with pytest.raises(DomainError) as refused:
        await registering.set_inbound(SUPER, "demo", enabled=False)

    assert refused.value.code is ErrorCode.INVALID_CONFIGURATION
    assert not [e for e in uow.state.audit if e.detail.endswith(".pause")]


async def test_without_a_settings_key_nothing_can_be_paused(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    keyless = ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), None, lambda: None
    )

    with pytest.raises(DomainError) as refused:
        await keyless.set_inbound(SUPER, "demo", enabled=False)

    assert refused.value.code is ErrorCode.INTEGRATION_NOT_READY


@pytest.mark.parametrize("who", [ORG_ADMIN, OUTSIDER, GROUP_ADMIN])
async def test_a_pause_by_someone_without_the_right_or_from_another_organisation_is_refused(
    service: ContactCenterConnectionService,
    connections: FakeContactCenterConnections,
    uow: InMemoryUnitOfWork,
    who: object,
) -> None:
    await service.save(SUPER, "demo", change())

    with pytest.raises(DomainError) as refused:
        await service.set_inbound(who, "demo", enabled=False)  # type: ignore[arg-type]

    assert refused.value.code is ErrorCode.NOT_PERMITTED
    assert connections.connections[1].inbound_enabled  # nothing changed
    assert not [e for e in uow.state.audit if e.detail.endswith(".pause")]


async def test_the_webhook_target_carries_the_pause(
    service: ContactCenterConnectionService,
) -> None:
    await service.save(SUPER, "demo", change())
    on = await service.webhook_target("demo", WXCC)
    await service.set_inbound(SUPER, "demo", enabled=False)
    off = await service.webhook_target("demo", WXCC)

    assert (on.inbound_enabled, off.inbound_enabled) == (True, False)
    assert off.found  # a paused address still exists: it verifies, then drops
    assert (await service.webhook_target("andere", WXCC)).inbound_enabled


async def test_the_paused_connections_are_listed_for_the_status_screens_within_reach(
    registering: ContactCenterConnectionService,
) -> None:
    """ADR 0124 point 9: a pause must show on the status screens, but only to who may see it."""
    await registering.save(SUPER, "demo", change())
    await registering.save(SUPER, "andere", change())
    assert await registering.paused_connections(SUPER) == {}

    await registering.set_inbound(SUPER, "andere", enabled=False)

    assert await registering.paused_connections(SUPER) == {"andere": WXCC}
    assert await registering.paused_connections(ORG_ADMIN) == {}  # not its own organisation
    await registering.set_inbound(SUPER, "andere", enabled=True)
    assert await registering.paused_connections(SUPER) == {}


async def test_without_a_settings_key_no_organisation_is_paused(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    service = ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), None, lambda: None
    )

    assert await service.paused_connections(SUPER) == {}


def _with_webex(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> ContactCenterConnectionService:
    return ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), connections, lambda: None, webex
    )


async def test_an_incomplete_webex_connection_does_not_take_over_the_sign_in(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> None:
    """ADR 0131 point 2: the card then asks for the Webex connection to be completed first."""
    webex.connections[1] = WebexConnection("webex-client", None, True, False)
    service = _with_webex(uow, clock, connections, webex)

    card = await service.card(SUPER, "demo", INSTALLATION)

    assert not card.signed_in_by_webex


async def test_a_new_service_app_at_the_webex_connection_is_a_changed_client_here_too(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> None:
    service = _with_webex(uow, clock, connections, webex)
    await service.save(SUPER, "demo", change())
    webex.connections[1] = WebexConnection("other-client", None, True, True)

    await service.save(SUPER, "demo", change())

    assert connections.connections[1].client_id == "other-client"
    assert (await service.card(SUPER, "demo", INSTALLATION)).signed_in_by_webex


async def test_a_stored_connection_without_a_complete_webex_connection_is_incomplete(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    connections: FakeContactCenterConnections,
    webex: FakeWebexConnections,
) -> None:
    service = _with_webex(uow, clock, connections, webex)
    await service.save(SUPER, "demo", change())
    webex.connections.pop(1)

    card = await service.card(SUPER, "demo", INSTALLATION)

    assert card.state is ConnectionState.INCOMPLETE
    assert not card.signed_in_by_webex


async def test_the_state_follows_the_stored_connection_and_names_no_unknown_organisation(
    service: ContactCenterConnectionService,
) -> None:
    """ADR 0131 point 10: the card's state, as the platform's overview says it (point 12)."""
    assert (await service.card(SUPER, "demo", INSTALLATION)).state is ConnectionState.INSTALLATION
    await service.save(SUPER, "demo", change())
    card = await service.card(SUPER, "demo", INSTALLATION)
    assert card.state is ConnectionState.OWN
    assert card.stored is not None
    assert card.signed_in_by_webex

    with pytest.raises(DomainError) as refused:
        await service.card(SUPER, "nowhere", INSTALLATION)
    assert refused.value.code is ErrorCode.ORGANISATION_NOT_FOUND


async def test_the_contraction_deletes_the_oauth_copy_once_and_audits_it(
    service: ContactCenterConnectionService,
    connections: FakeContactCenterConnections,
    uow: InMemoryUnitOfWork,
) -> None:
    """ADR 0131 point 3 (step 6): the record stops carrying the copy of older versions."""
    await service.save(SUPER, "demo", change())
    await service.save(SUPER, "andere", change())
    connections.copies.add(1)

    first = await service.contract_oauth_copies()
    again = await service.contract_oauth_copies()

    assert (first, again) == (1, 0)
    assert connections.dropped == [1]
    [event] = [e for e in uow.state.audit if e.action == CONTRACTED_EVENT]
    assert (event.actor, event.organisation) == (SYSTEM_ACTOR, "demo")
    assert 1 in connections.connections  # the connection itself stays


async def test_the_contraction_without_a_settings_key_does_nothing(
    uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    service = ContactCenterConnectionService(
        uow, clock, AdminService(uow, clock), None, lambda: None
    )

    assert await service.contract_oauth_copies() == 0
