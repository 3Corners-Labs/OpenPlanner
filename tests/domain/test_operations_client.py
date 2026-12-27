"""The operations client: declared by the host, limited to its two scopes (ADR 0159)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.api_access import ApiAccessService
from app.domain.api_clients import (
    OPERATIONS_CLIENT_ID,
    SECRET_PREFIX,
    ApiAuthError,
    ApiCaller,
    ApiClient,
    ApiSettings,
    ClientDraft,
    is_client_id,
)
from app.domain.authorization import (
    GRANTABLE_API_SCOPES,
    OPERATIONS_SCOPES,
    ApiScope,
    Target,
    decide_client,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.operations_client import (
    SECRET_LIFETIME,
    Declaration,
    OperationsClient,
    declaration_of,
)
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import SUPER, two_organisations
from tests.support.domain import NOW

SECRET, OTHER = f"{SECRET_PREFIX}{'a' * 43}", f"{SECRET_PREFIX}{'b' * 43}"
NETWORKS = ("198.51.100.0/24",)
DECLARED = Declaration(SECRET, NETWORKS)
INSIDE, OUTSIDE = "198.51.100.7", "203.0.113.9"


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(NOW)


@pytest.fixture
def operations(uow: InMemoryUnitOfWork, clock: FixedClock) -> OperationsClient:
    return OperationsClient(uow, clock)


@pytest.fixture
def access(uow: InMemoryUnitOfWork, clock: FixedClock) -> ApiAccessService:
    return ApiAccessService(
        uow,
        clock,
        AdminService(uow, clock),
        available=True,
        misuse_quiet=lambda: timedelta(hours=1),
    )


def stored(uow: InMemoryUnitOfWork) -> ApiClient:
    return uow.state.api_clients[OPERATIONS_CLIENT_ID]


def details(uow: InMemoryUnitOfWork) -> list[tuple[str, str]]:
    return [(e.actor, e.detail) for e in uow.state.audit]


async def test_the_first_start_registers_it_and_a_token_works_without_anyone_logging_in(
    uow: InMemoryUnitOfWork, operations: OperationsClient, access: ApiAccessService
) -> None:
    assert await operations.declare(DECLARED) == "client.create"

    client = stored(uow)
    assert is_client_id(OPERATIONS_CLIENT_ID)
    assert (client.organisation, client.scopes, client.networks) == (
        None,
        OPERATIONS_SCOPES,
        NETWORKS,
    )
    assert client.secret_expires_at == NOW + SECRET_LIFETIME
    assert SECRET not in repr(uow.state.api_clients)
    issued = await access.issue_token(OPERATIONS_CLIENT_ID, SECRET, None, INSIDE)
    assert issued.scopes == OPERATIONS_SCOPES
    assert details(uow)[:2] == [
        ("host", "api.enabled"),
        ("host", f"client.create,{OPERATIONS_CLIENT_ID}"),
    ]


async def test_a_restart_with_the_same_values_changes_nothing(
    uow: InMemoryUnitOfWork, operations: OperationsClient, clock: FixedClock
) -> None:
    await operations.declare(DECLARED)
    before, events = stored(uow), len(uow.state.audit)
    clock.advance(timedelta(days=30))

    assert await operations.declare(DECLARED) is None

    assert stored(uow) == before
    assert len(uow.state.audit) == events


@pytest.mark.parametrize(
    ("secret", "networks", "changed"),
    [(OTHER, NETWORKS, "client.rotate"), (SECRET, ("203.0.113.0/24",), "networks")],
)
async def test_a_changed_declaration_revokes_the_tokens(
    uow: InMemoryUnitOfWork,
    operations: OperationsClient,
    access: ApiAccessService,
    secret: str,
    networks: tuple[str, ...],
    changed: str,
) -> None:
    await operations.declare(DECLARED)
    await access.issue_token(OPERATIONS_CLIENT_ID, SECRET, None, INSIDE)

    assert await operations.declare(Declaration(secret, networks)) == changed

    assert uow.state.access_tokens == {}
    assert stored(uow).networks == networks
    with pytest.raises(ApiAuthError):
        await access.issue_token(OPERATIONS_CLIENT_ID, SECRET, None, INSIDE)


async def test_without_a_secret_the_client_is_gone(
    uow: InMemoryUnitOfWork, operations: OperationsClient
) -> None:
    assert await operations.declare(None) is None
    await operations.declare(DECLARED)

    assert await operations.declare(None) == "client.delete"

    assert OPERATIONS_CLIENT_ID not in uow.state.api_clients


async def test_a_restart_never_undoes_what_the_superuser_switched_off(
    uow: InMemoryUnitOfWork, operations: OperationsClient, access: ApiAccessService
) -> None:
    await operations.declare(DECLARED)
    await access.set_enabled(SUPER, OPERATIONS_CLIENT_ID, False)
    await access.save_settings(SUPER, enabled=False, docs_public=False)

    await operations.declare(replace(DECLARED, secret=OTHER))

    assert not stored(uow).enabled
    assert not uow.state.api_settings.enabled


async def test_registering_leaves_an_api_that_was_switched_off_alone(
    uow: InMemoryUnitOfWork, operations: OperationsClient
) -> None:
    uow.state.api_settings = ApiSettings(enabled=False, updated_at=NOW)

    await operations.declare(DECLARED)

    assert not uow.state.api_settings.enabled


async def test_the_portal_cannot_change_rotate_or_delete_it(
    uow: InMemoryUnitOfWork, operations: OperationsClient, access: ApiAccessService
) -> None:
    await operations.declare(DECLARED)
    await access.set_enabled(SUPER, OPERATIONS_CLIENT_ID, False)
    draft = ClientDraft.create(
        name="X", organisation="demo", groups=[], scopes=["availability:read"], networks=[]
    )
    before = stored(uow)

    for call in (
        access.update_client(SUPER, OPERATIONS_CLIENT_ID, draft),
        access.rotate_secret(SUPER, OPERATIONS_CLIENT_ID, 365),
        access.delete_client(SUPER, OPERATIONS_CLIENT_ID),
    ):
        with pytest.raises(DomainError) as caught:
            await call
        assert caught.value.code is ErrorCode.API_CLIENT_HOST_MANAGED

    assert stored(uow) == before


@pytest.mark.parametrize("scope", sorted(OPERATIONS_SCOPES))
def test_no_other_client_can_hold_an_operations_scope(scope: ApiScope) -> None:
    assert scope not in GRANTABLE_API_SCOPES
    with pytest.raises(DomainError) as caught:
        ClientDraft.create(
            name="Bot",
            organisation="demo",
            groups=[],
            scopes=["availability:read", scope.value],
            networks=[],
        )
    assert caught.value.field == "scopes"


async def test_it_reaches_no_team_of_any_organisation(
    uow: InMemoryUnitOfWork, operations: OperationsClient, access: ApiAccessService
) -> None:
    await operations.declare(DECLARED)
    # Even with a scope it can never hold, no team is within its reach.
    client = replace(stored(uow), scopes=frozenset(ApiScope))
    caller = ApiCaller(client, client.scopes, NOW)

    assert await access.groups(caller, ApiScope.AVAILABILITY_READ) == []
    target = Target.for_group("demo", "demo")
    assert not decide_client(client.grant, ApiScope.AVAILABILITY_READ, target).allowed


async def test_from_another_network_the_secret_is_refused(
    operations: OperationsClient, access: ApiAccessService
) -> None:
    await operations.declare(DECLARED)

    with pytest.raises(ApiAuthError) as caught:
        await access.issue_token(OPERATIONS_CLIENT_ID, SECRET, None, OUTSIDE)

    assert caught.value.reason == "network"


@pytest.mark.parametrize(
    ("text", "networks"),
    [
        ("198.51.100.7, 2001:db8::/32", ("198.51.100.7/32", "2001:db8::/32")),
        ("", None),
        ("0.0.0.0/0", None),
        ("0.0.0.0/1,128.0.0.0/1", None),
        ("::/1", None),
        ("::ffff:0:0/96", None),
        ("198.51.100.0/24,::/0", None),
        ("office", None),
        (",".join(f"198.51.100.{n}" for n in range(21)), None),
    ],
)
def test_the_networks_must_limit(text: str, networks: tuple[str, ...] | None) -> None:
    if networks is not None:
        assert declaration_of(SECRET, text).networks == networks
        return
    with pytest.raises(ValueError, match="OPERATIONS_CLIENT_NETWORKS") as caught:
        declaration_of(SECRET, text)
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize(
    "value",
    ["ops_" + "a" * 42, "x" * 60, SECRET + "\n", "ops_" + "a" * 201, ""],
)
def test_the_secret_has_the_shape_of_a_client_secret(value: str) -> None:
    with pytest.raises(ValueError, match="OPERATIONS_CLIENT_SECRET"):
        declaration_of(value, NETWORKS[0])


def test_a_declaration_never_shows_its_secret() -> None:
    assert SECRET not in repr(DECLARED)
