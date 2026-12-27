"""ApiAccessService: client management by the superuser, tokens and calls by bots (ADR 0023).

Includes the abuse cases of the machine API from docs/threat-model.md: guessed or stolen
credentials, a disabled or rotated client, the emergency stop, scope escalation, another
organisation's group, and token pile-up.
"""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.api_access import CALL_EVENT, MISUSE_EVENT, TOKEN_EVENT, ApiAccessService
from app.domain.api_clients import (
    ACCESS_TOKEN_LIFETIME,
    MAX_ACTIVE_TOKENS,
    ApiAuthError,
    ApiSettings,
    CallsExceeded,
    ClientDraft,
    IssuedSecret,
    credential_hash,
)
from app.domain.audit import Outcome, Source
from app.domain.authorization import ApiScope, Role
from app.domain.errors import DomainError, ErrorCode
from app.domain.scheduling import Organisation
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, make_group
from tests.support.principals import principal

READ = ApiScope.AVAILABILITY_READ
WXCC_EGRESS = "198.51.100.0/24"
INSIDE, OUTSIDE = "198.51.100.7", "203.0.113.9"
NOBODY: frozenset[str] = frozenset()
SUPER = principal("s-1", "S", frozenset({Role.SUPERUSER}), NOBODY, NOBODY)
ORG_ADMIN = principal("o-1", "O", frozenset({Role.ORG_ADMIN}), frozenset({"demo"}), NOBODY)
ORGANISATIONS = (Organisation(1, "Demo-acme", "demo"), Organisation(2, "Andere", "andere"))


def admitted() -> None:
    """Count a refusal of a caller within its budget."""


def over_budget() -> None:
    """Count a refusal of a caller that used up its budget."""
    raise CallsExceeded


def draft(**overrides: object) -> ClientDraft:
    fields: dict[str, object] = {
        "name": "WxCC AI Agent",
        "organisation": "demo",
        "groups": [],
        "scopes": ["availability:read"],
        "networks": [],
    }
    fields.update(overrides)
    return ClientDraft.create(**fields)  # type: ignore[arg-type]


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State()
    state.organisations = {o.id: o for o in ORGANISATIONS}
    state.organisation_slugs = {o.id: o.slug for o in ORGANISATIONS}
    state.groups[1] = make_group(id=1, organisation_id=1, slug="demo", name="Demo")
    state.groups[2] = make_group(id=2, organisation_id=1, slug="demo-twee", name="Twee")
    state.groups[3] = make_group(id=3, organisation_id=2, slug="andere-team", name="Andere")
    state.api_settings = ApiSettings(enabled=True)
    return InMemoryUnitOfWork(state)


def _service(
    uow: InMemoryUnitOfWork, clock: FixedClock, *, available: bool = True
) -> ApiAccessService:
    return ApiAccessService(
        uow,
        clock,
        AdminService(uow, clock),
        available=available,
        misuse_quiet=lambda: timedelta(hours=1),
    )


@pytest.fixture
def service(uow: InMemoryUnitOfWork, clock: FixedClock) -> ApiAccessService:
    return _service(uow, clock)


async def register(service: ApiAccessService, **overrides: object) -> IssuedSecret:
    return await service.create_client(SUPER, draft(**overrides), 180)


# --- superuser ---------------------------------------------------------------------------


async def test_superuser_registers_a_client_and_only_the_hash_is_stored(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)

    stored = uow.state.api_clients[issued.client.client_id]
    assert stored.secret_hash == credential_hash(issued.secret)
    assert issued.secret not in repr(uow.state)
    assert stored.secret_expires_at == NOW + timedelta(days=180)
    event = uow.state.audit[-1]
    assert (event.actor, event.action, event.outcome, event.organisation) == (
        "s-1",
        "api_clients.manage",
        Outcome.SUCCESS,
        "demo",
    )
    assert event.detail == f"client.create,{stored.client_id}"


async def test_only_the_superuser_manages_clients(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError) as caught:
        await service.create_client(ORG_ADMIN, draft(), 180)
    assert caught.value.code is ErrorCode.NOT_PERMITTED
    with pytest.raises(DomainError):
        await service.overview(ORG_ADMIN)
    with pytest.raises(DomainError):
        await service.save_settings(ORG_ADMIN, enabled=True, docs_public=True)
    assert not uow.state.api_clients
    assert [e.outcome for e in uow.state.audit] == [Outcome.DENIED] * 3


@pytest.mark.parametrize(
    ("overrides", "days", "code", "field"),
    [
        ({"organisation": "nope"}, 180, ErrorCode.ORGANISATION_NOT_FOUND, None),
        ({"groups": ["andere-team"]}, 180, ErrorCode.INVALID_CONFIGURATION, "groups"),
        ({"groups": ["nope"]}, 180, ErrorCode.INVALID_CONFIGURATION, "groups"),
        ({}, 3650, ErrorCode.INVALID_CONFIGURATION, "lifetime_days"),
    ],
)
async def test_a_client_cannot_reach_beyond_its_organisation(
    service: ApiAccessService,
    overrides: dict[str, object],
    days: int,
    code: ErrorCode,
    field: str | None,
) -> None:
    with pytest.raises(DomainError) as caught:
        await service.create_client(SUPER, draft(**overrides), days)
    assert (caught.value.code, caught.value.field) == (code, field)


async def test_settings_changes_are_audited_by_name(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    changed = await service.save_settings(SUPER, enabled=True, docs_public=True)

    assert changed == ["api.docs_public"]
    assert uow.state.api_settings == ApiSettings(True, True, NOW)
    assert uow.state.audit[-1].detail == "api.docs_public"
    assert await service.save_settings(SUPER, enabled=True, docs_public=True) == []


async def test_overview_lists_switches_and_clients(service: ApiAccessService) -> None:
    issued = await register(service)

    overview = await service.overview(SUPER)

    assert overview.available
    assert overview.settings.enabled
    assert [c.client_id for c in overview.clients] == [issued.client.client_id]
    assert {o.slug for o in overview.organisations} == {"demo", "andere"}
    assert (await service.client(SUPER, issued.client.client_id)).name == "WxCC AI Agent"
    with pytest.raises(DomainError) as caught:
        await service.client(SUPER, "opc_does-not-exist-0000")
    assert caught.value.code is ErrorCode.API_CLIENT_NOT_FOUND


# --- tokens ------------------------------------------------------------------------------


async def test_valid_credentials_get_a_short_lived_token(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)
    client_id = issued.client.client_id

    token = await service.issue_token(client_id, issued.secret, None, INSIDE)

    assert token.expires_in == ACCESS_TOKEN_LIFETIME.total_seconds()
    assert token.scopes == {READ}
    assert credential_hash(token.access_token) in uow.state.access_tokens
    assert token.access_token not in repr(uow.state)
    assert uow.state.api_clients[client_id].last_token_at == NOW
    event = uow.state.audit[-1]
    assert (event.actor, event.action, event.outcome, event.detail) == (
        client_id,
        TOKEN_EVENT,
        Outcome.SUCCESS,
        "availability:read",
    )
    caller = await service.authenticate(token.access_token, INSIDE, admitted)
    assert caller.client.client_id == client_id


async def refused(service: ApiAccessService, *args: object) -> ApiAuthError:
    with pytest.raises(ApiAuthError) as caught:
        await service.issue_token(*args)  # type: ignore[arg-type]
    return caught.value


async def test_every_credential_problem_looks_the_same_but_is_audited_apart(
    service: ApiAccessService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    issued = await register(service)
    client_id = issued.client.client_id
    fenced = await register(service, networks=[WXCC_EGRESS])

    cases = [
        (("opc_unknown-client-000000", issued.secret, None, INSIDE), "unknown_client"),
        (("not a client id\n", issued.secret, None, INSIDE), "unknown_client"),
        ((client_id, "ops_guess", None, INSIDE), "bad_secret"),
        ((fenced.client.client_id, fenced.secret, None, OUTSIDE), "network"),
    ]
    for args, reason in cases:
        error = await refused(service, *args)
        assert (error.code, error.reason) == ("invalid_client", reason)
        event = [e for e in uow.state.audit if e.action != MISUSE_EVENT][-1]
        assert (event.action, event.outcome, event.reason) == (TOKEN_EVENT, Outcome.DENIED, reason)
        assert issued.secret not in repr(event)
    assert uow.state.audit[-4].actor == "anonymous"  # a malformed id is never stored as actor
    assert not uow.state.access_tokens

    clock.advance(timedelta(days=181))
    error = await refused(service, client_id, issued.secret, None, INSIDE)
    assert error.reason == "secret_expired"


async def test_scope_escalation_is_refused(service: ApiAccessService) -> None:
    issued = await register(service)
    client_id = issued.client.client_id

    unknown = await refused(service, client_id, issued.secret, "bookings:everything", INSIDE)
    assert (unknown.code, unknown.reason) == ("invalid_scope", "unknown_scope")
    token = await service.issue_token(client_id, issued.secret, "availability:read", INSIDE)
    assert token.scopes == {READ}


async def test_a_scope_not_granted_is_refused(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)
    client = issued.client
    uow.state.api_clients[client.client_id] = replace(client, scopes=frozenset())

    error = await refused(service, client.client_id, issued.secret, "availability:read", INSIDE)

    assert (error.code, error.reason) == ("invalid_scope", "scope_not_granted")


@pytest.mark.parametrize(("available", "enabled"), [(False, True), (True, False)])
async def test_the_switches_stop_tokens_and_calls(
    uow: InMemoryUnitOfWork, clock: FixedClock, available: bool, enabled: bool
) -> None:
    on = _service(uow, clock)
    issued = await on.create_client(SUPER, draft(), 180)
    token = await on.issue_token(issued.client.client_id, issued.secret, None, INSIDE)
    uow.state.api_settings = ApiSettings(enabled=enabled)
    service = _service(uow, clock, available=available)

    error = await refused(service, issued.client.client_id, issued.secret, None, INSIDE)
    assert (error.code, error.reason) == ("temporarily_unavailable", "api_disabled")
    with pytest.raises(ApiAuthError) as caught:
        await service.authenticate(token.access_token, INSIDE, admitted)
    assert caught.value.code == "temporarily_unavailable"


async def test_tokens_expire(service: ApiAccessService, clock: FixedClock) -> None:
    issued = await register(service)
    token = await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)

    clock.advance(ACCESS_TOKEN_LIFETIME)

    with pytest.raises(ApiAuthError) as caught:
        await service.authenticate(token.access_token, INSIDE, admitted)
    assert (caught.value.code, caught.value.reason) == ("invalid_token", "expired")


async def test_unknown_tokens_are_refused_without_audit(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    before = len(uow.state.audit)

    with pytest.raises(ApiAuthError) as caught:
        await service.authenticate("opa_guessed", INSIDE, admitted)

    assert (caught.value.code, caught.value.reason) == ("invalid_token", "unknown_token")
    assert len(uow.state.audit) == before


async def test_a_stolen_token_from_another_network_is_refused_and_audited(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service, networks=[WXCC_EGRESS])
    token = await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)

    with pytest.raises(ApiAuthError) as caught:
        await service.authenticate(token.access_token, OUTSIDE, admitted)

    assert (caught.value.code, caught.value.reason) == ("invalid_token", "network")
    event = [e for e in uow.state.audit if e.action != MISUSE_EVENT][-1]
    assert (event.action, event.outcome, event.reason) == (CALL_EVENT, Outcome.DENIED, "network")


async def test_a_refusal_over_the_budget_is_rate_limited_and_not_audited(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service, networks=[WXCC_EGRESS])
    token = await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)
    before = len(uow.state.audit)

    for refused_token in ("opa_guessed", token.access_token):
        with pytest.raises(CallsExceeded):
            await service.authenticate(refused_token, OUTSIDE, over_budget)

    assert [e.action for e in uow.state.audit[before:]] == [MISUSE_EVENT]  # not the refusals


async def test_a_valid_token_does_not_ask_the_budget_of_refusals(
    service: ApiAccessService,
) -> None:
    issued = await register(service)
    token = await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)

    caller = await service.authenticate(token.access_token, INSIDE, over_budget)

    assert caller.client.client_id == issued.client.client_id


async def test_disabling_rotating_and_revoking_end_every_token(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)
    client_id = issued.client.client_id

    async def fresh_token(secret: str) -> str:
        return (await service.issue_token(client_id, secret, None, INSIDE)).access_token

    token = await fresh_token(issued.secret)
    await service.set_enabled(SUPER, client_id, False)
    assert not uow.state.access_tokens
    error = await refused(service, client_id, issued.secret, None, INSIDE)
    assert error.reason == "disabled"
    with pytest.raises(ApiAuthError):
        await service.authenticate(token, INSIDE, admitted)
    await service.set_enabled(SUPER, client_id, True)
    await service.set_enabled(SUPER, client_id, True)  # no change, no audit

    token = await fresh_token(issued.secret)
    rotated = await service.rotate_secret(SUPER, client_id, 90)
    assert not uow.state.access_tokens
    assert (await refused(service, client_id, issued.secret, None, INSIDE)).reason == "bad_secret"
    token = await fresh_token(rotated.secret)

    assert await service.revoke_tokens(SUPER, client_id) == 1
    with pytest.raises(ApiAuthError):
        await service.authenticate(token, INSIDE, admitted)
    details = [e.detail.split(",")[0] for e in uow.state.audit if e.actor == "s-1"]
    assert details == [
        "client.create",
        "client.disable",
        "client.enable",
        "client.rotate",
        "client.revoke_tokens",
    ]


async def test_changing_the_grant_revokes_tokens_but_renaming_does_not(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)
    client_id = issued.client.client_id
    await service.issue_token(client_id, issued.secret, None, INSIDE)

    assert await service.update_client(SUPER, client_id, draft(name="Bot")) == ["name"]
    assert uow.state.access_tokens
    changed = await service.update_client(
        SUPER, client_id, draft(name="Bot", groups=["demo"], organisation="andere")
    )
    assert changed == ["groups"]
    assert not uow.state.access_tokens
    assert uow.state.api_clients[client_id].organisation == "demo"  # never moves
    assert await service.update_client(SUPER, client_id, draft(name="Bot", groups=["demo"])) == []


async def test_tokens_do_not_pile_up(service: ApiAccessService, uow: InMemoryUnitOfWork) -> None:
    issued = await register(service)

    for _ in range(MAX_ACTIVE_TOKENS + 3):
        await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)

    assert len(uow.state.access_tokens) == MAX_ACTIVE_TOKENS


# --- calls -------------------------------------------------------------------------------


async def caller_for(service: ApiAccessService, **overrides: object):  # type: ignore[no-untyped-def]
    issued = await register(service, **overrides)
    token = await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)
    return await service.authenticate(token.access_token, INSIDE, admitted)


async def test_calls_stay_inside_the_grant(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    whole = await caller_for(service)
    narrow = await caller_for(service, groups=["demo"])

    assert (await service.authorize(whole, READ, "demo-twee")).group.slug == "demo-twee"
    assert [g.group.slug for g in await service.groups(whole, READ)] == ["demo", "demo-twee"]
    assert [g.group.slug for g in await service.groups(narrow, READ)] == ["demo"]
    for caller, slug, code in (
        (whole, "andere-team", ErrorCode.GROUP_NOT_FOUND),  # ADR 0148: as if it did not exist
        (narrow, "demo-twee", ErrorCode.NOT_PERMITTED),
    ):
        with pytest.raises(DomainError) as caught:
            await service.authorize(caller, READ, slug)
        assert caught.value.code is code
        event = uow.state.audit[-1]
        assert (event.actor, event.action, event.outcome, event.group) == (
            caller.client.client_id,
            "availability:read",
            Outcome.DENIED,
            slug,
        )
    with pytest.raises(DomainError) as missing:
        await service.authorize(whole, READ, "nope")
    assert missing.value.code is ErrorCode.GROUP_NOT_FOUND


async def test_a_global_scope_is_decided_on_the_whole_installation(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    # ADR 0089 point 7: `configuration:transfer` has no group; the matrix decides it on
    # everything, and a client without it is refused and audited under its own organisation.
    transfer = ApiScope.CONFIGURATION_TRANSFER
    allowed = await caller_for(service, scopes=["configuration:transfer"], groups=["demo"])
    reader = await caller_for(service)

    await service.require_scope(allowed, transfer)

    with pytest.raises(DomainError) as caught:
        await service.require_scope(reader, transfer)
    assert caught.value.code is ErrorCode.NOT_PERMITTED
    event = uow.state.audit[-1]
    assert (event.actor, event.action, event.outcome, event.reason, event.organisation) == (
        reader.client.client_id,
        "configuration:transfer",
        Outcome.DENIED,
        "not_permitted",
        "demo",
    )


async def test_a_token_without_the_scope_reaches_nothing(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    caller = await caller_for(service)
    await service.require_scope(caller, READ)
    caller = replace(caller, scopes=frozenset())

    assert await service.groups(caller, READ) == []
    with pytest.raises(DomainError):
        await service.authorize(caller, READ, "demo")
    with pytest.raises(DomainError) as caught:
        await service.require_scope(caller, READ)
    assert caught.value.code is ErrorCode.NOT_PERMITTED
    event = uow.state.audit[-1]
    assert (event.action, event.outcome, event.reason, event.organisation, event.group) == (
        "availability:read",
        Outcome.DENIED,
        "not_permitted",
        "demo",
        None,
    )


# --- deleting (ADR 0084 point 7) -------------------------------------------------------------


async def test_a_client_is_deleted_only_after_it_was_switched_off(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)
    client_id = issued.client.client_id
    await service.issue_token(client_id, issued.secret, None, INSIDE)

    with pytest.raises(DomainError) as enabled:
        await service.delete_client(SUPER, client_id)
    assert enabled.value.code is ErrorCode.API_CLIENT_ENABLED
    assert client_id in uow.state.api_clients

    await service.set_enabled(SUPER, client_id, False)
    await service.delete_client(SUPER, client_id)

    assert client_id not in uow.state.api_clients
    assert not uow.state.access_tokens
    assert uow.state.audit[-1].detail == f"client.delete,{client_id}"
    with pytest.raises(DomainError) as gone:
        await service.delete_client(SUPER, client_id)
    assert gone.value.code is ErrorCode.API_CLIENT_NOT_FOUND


async def test_only_the_superuser_deletes_a_client(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service)
    await service.set_enabled(SUPER, issued.client.client_id, False)

    with pytest.raises(DomainError) as caught:
        await service.delete_client(ORG_ADMIN, issued.client.client_id)

    assert caught.value.code is ErrorCode.NOT_PERMITTED
    assert issued.client.client_id in uow.state.api_clients


# --- the platform acts by itself on a leaked credential (ADR 0158) ---------------------------


def misuses(uow: InMemoryUnitOfWork) -> list[str]:
    """Return the client of every misuse signal, oldest first."""
    found = [e for e in uow.state.audit if e.action == MISUSE_EVENT]
    assert all(e.source is Source.SYSTEM and e.outcome is Outcome.FAILURE for e in found)
    return [e.actor for e in found]


async def test_a_secret_from_a_wrong_network_revokes_the_tokens_and_raises_one_signal(
    service: ApiAccessService, uow: InMemoryUnitOfWork, clock: FixedClock
) -> None:
    issued = await register(service, networks=[WXCC_EGRESS])
    client_id = issued.client.client_id
    await service.issue_token(client_id, issued.secret, None, INSIDE)

    await refused(service, client_id, issued.secret, None, OUTSIDE)
    await refused(service, client_id, issued.secret, None, OUTSIDE)

    assert not uow.state.access_tokens
    assert misuses(uow) == [client_id]
    assert uow.state.api_clients[client_id].enabled  # the bot itself goes on
    await service.issue_token(client_id, issued.secret, None, INSIDE)
    await refused(service, client_id, issued.secret, None, OUTSIDE)
    assert len(uow.state.access_tokens) == 1  # a leaked secret cannot keep the bot offline

    clock.advance(timedelta(hours=1, seconds=1))
    await refused(service, client_id, issued.secret, None, OUTSIDE)
    assert misuses(uow) == [client_id] * 2


async def test_a_token_from_a_wrong_network_revokes_the_tokens_and_raises_the_signal(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service, networks=[WXCC_EGRESS])
    token = await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)

    with pytest.raises(ApiAuthError):
        await service.authenticate(token.access_token, OUTSIDE, admitted)

    assert not uow.state.access_tokens
    assert misuses(uow) == [issued.client.client_id]


async def test_a_used_up_budget_does_not_hide_a_leaked_token(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    """Whoever makes many wrong calls first still sets off the counter action, once."""
    issued = await register(service, networks=[WXCC_EGRESS])
    client_id = issued.client.client_id
    leaked = await service.issue_token(client_id, issued.secret, None, INSIDE)

    with pytest.raises(CallsExceeded):
        await service.authenticate(leaked.access_token, OUTSIDE, over_budget)

    assert not uow.state.access_tokens
    assert misuses(uow) == [client_id]

    fresh = await service.issue_token(client_id, issued.secret, None, INSIDE)
    with pytest.raises(CallsExceeded):
        await service.authenticate(fresh.access_token, OUTSIDE, over_budget)
    assert len(uow.state.access_tokens) == 1
    assert misuses(uow) == [client_id]


async def test_a_stranger_who_knows_only_the_client_id_sets_nothing_off(
    service: ApiAccessService, uow: InMemoryUnitOfWork
) -> None:
    issued = await register(service, networks=[WXCC_EGRESS])
    await service.issue_token(issued.client.client_id, issued.secret, None, INSIDE)

    await refused(service, issued.client.client_id, "ops_guess", None, OUTSIDE)

    assert len(uow.state.access_tokens) == 1
    assert misuses(uow) == []
