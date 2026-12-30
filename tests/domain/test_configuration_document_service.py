"""Export, plan and apply of a configuration document, on fakes (ADR 0099 points 6, 11, 12)."""

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.adapters.configuration_json import JsonCodec
from app.adapters.configuration_seal import PassphraseSealing
from app.domain.admin import AdminService
from app.domain.audit import Outcome
from app.domain.authorization import Permission, Role, Target
from app.domain.configuration_changes import ConfigurationSnapshot, RuleContext, Usage
from app.domain.configuration_document import Scope
from app.domain.configuration_document_service import Actor, ConfigurationDocumentService
from app.domain.configuration_tree import Entity
from app.domain.configuration_values import Secret
from app.domain.errors import DomainError, ErrorCode
from app.domain.guest_access import NO_GUEST_CHECK, GuestCheck
from app.domain.scheduling import Organisation
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import SUPER, principal
from tests.support.flow_documents import flow_json, installation, revision_json, skill
from tests.support.flow_documents import group as flow_group
from tests.support.flow_documents import organisation as flow_organisation

NOW = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
HOST = Actor.host()
PASSPHRASE = "a long enough passphrase"  # noqa: S105 - a test passphrase
DOCUMENT = {
    "format": "openplanner.config/v1",
    "organisations": [{"slug": "acme", "name": "Acme", "default_locale": "nl"}],
}


def organisation(name: str = "Acme") -> Entity:
    fields = {
        "name": name,
        "idp_key": None,
        "default_locale": "nl",
        "display_name": None,
        "accent_color": "#01689B",
        "header_style": "standard",
        "theme_tokens": {},
        "contacts": None,
        "origins": [],
        "holiday_calendars": [],
    }
    return Entity("organisation", ("acme",), fields=fields)


def uow(*organisations: Entity, usage: Usage | None = None) -> InMemoryUnitOfWork:
    unit = InMemoryUnitOfWork()
    root = Entity(
        "installation",
        children={"platform": (Entity("platform"),), "organisations": organisations},
    )
    unit.state.configuration = ConfigurationSnapshot(root, usage or Usage(), 0)
    return unit


def build(
    unit: InMemoryUnitOfWork,
    *,
    changes: int = 500,
    issuer_of: object = None,
    contact_center_available: object = None,
    guest_check: object = None,
    settings: dict[str, object] | None = None,
    plaintext: bool = False,
    approval: bool = False,
) -> ConfigurationDocumentService:
    clock = FixedClock(NOW)
    return ConfigurationDocumentService(
        unit,
        clock,
        AdminService(unit, clock),
        JsonCodec(),
        PassphraseSealing(),
        installation="test",
        app_version="1.0.0",
        context=lambda: RuleContext(settings=settings or {}),
        locked=lambda: frozenset(),
        max_bytes=lambda: 100_000,
        max_changes=lambda: changes,
        issuer_of=issuer_of,  # type: ignore[arg-type]
        contact_center_available=contact_center_available,  # type: ignore[arg-type]
        guest_check=guest_check,  # type: ignore[arg-type]
        plaintext_export=lambda: plaintext,
        approval=lambda: approval,
    )


def encoded(data: object) -> bytes:
    return json.dumps(data).encode()


async def test_a_plan_writes_nothing() -> None:
    unit = uow()

    plan = await build(unit).plan(HOST, encoded(DOCUMENT), None)

    assert plan.lines() == ["create organisation acme: name, default_locale"]
    assert unit.state.applied_configuration == []
    assert unit.state.audit == []


async def test_an_apply_writes_the_plan_once_and_audits_every_change_by_key() -> None:
    unit = uow()

    result = await build(unit).apply(HOST, encoded(DOCUMENT), None, None)

    assert result.applied
    assert len(unit.state.applied_configuration) == 1
    assert [c.kind for c in unit.state.applied_configuration[0]] == ["organisation"]
    (event,) = unit.state.audit
    assert event.outcome is Outcome.SUCCESS
    assert event.actor == "system:cli"
    assert event.organisation == "acme"
    assert event.detail.startswith("configuration.apply,plan:")
    assert "action:create,kind:organisation,object:acme" in event.detail
    assert "Acme" not in event.detail


async def test_an_alert_target_is_named_in_the_audit_by_a_digest_never_by_its_address() -> None:
    unit = uow(organisation())
    data = {
        "format": "openplanner.config/v1",
        "organisations": [
            {"slug": "acme", "alert_targets": {"email": {"ops@voorbeeld.nl": "warning"}}}
        ],
    }

    await build(unit).apply(HOST, encoded(data), None, None)

    (event,) = unit.state.audit
    assert "voorbeeld" not in event.detail
    assert "kind:organisation_alert_target" in event.detail


async def test_a_document_that_changes_nothing_writes_nothing() -> None:
    unit = uow(organisation())

    result = await build(unit).apply(HOST, encoded(DOCUMENT), None, None)

    assert result.plan.changes == ()
    assert result.applied
    assert unit.state.applied_configuration == []  # nothing is written, the version stays
    assert unit.state.settings_version == 0
    assert unit.state.audit == []


async def test_a_refused_plan_writes_nothing_and_is_audited_with_its_code() -> None:
    unit = uow()
    data = {"format": "openplanner.config/v1", "organisations": [{"slug": "acme"}]}

    result = await build(unit).apply(HOST, encoded(data), None, None)

    assert not result.applied
    assert result.plan.refusals
    assert unit.state.applied_configuration == []
    (event,) = unit.state.audit
    assert event.outcome is Outcome.DENIED
    assert event.reason == ErrorCode.INVALID_CONFIGURATION.value


async def test_a_plan_with_deletions_needs_the_reviewed_hash() -> None:
    unit = uow(organisation())
    data = {
        "format": "openplanner.config/v1",
        "organisations": [{"slug": "acme", "action": "delete"}],
    }
    service = build(unit)
    plan = await service.plan(HOST, encoded(data), None)

    with pytest.raises(DomainError) as missing:
        await service.apply(HOST, encoded(data), None, None)
    with pytest.raises(DomainError) as wrong:
        await service.apply(HOST, encoded(data), None, "0" * 64)
    result = await service.apply(HOST, encoded(data), None, plan.digest)

    assert missing.value.code is ErrorCode.CONFIGURATION_PLAN_STALE
    assert wrong.value.code is ErrorCode.CONFIGURATION_PLAN_STALE
    assert result.applied
    assert [e.reason for e in unit.state.audit if e.outcome is Outcome.DENIED] == [
        "configuration_plan_stale",
        "configuration_plan_stale",
    ]


async def test_the_hash_of_a_plan_made_before_the_configuration_moved_is_stale() -> None:
    unit = uow()
    service = build(unit)
    plan = await service.plan(HOST, encoded(DOCUMENT), None)
    unit.state.settings_version = 5

    with pytest.raises(DomainError) as error:
        await service.apply(HOST, encoded(DOCUMENT), None, plan.digest)

    assert error.value.code is ErrorCode.CONFIGURATION_PLAN_STALE


async def test_more_changes_than_the_limit_are_refused_unwritten() -> None:
    unit = uow()
    data = {
        "format": "openplanner.config/v1",
        "organisations": [{"slug": f"o{n}", "name": "O"} for n in range(3)],
    }

    with pytest.raises(DomainError) as error:
        await build(unit, changes=2).apply(HOST, encoded(data), None, None)

    assert error.value.code is ErrorCode.CONFIGURATION_TOO_MANY_CHANGES
    assert unit.state.applied_configuration == []


async def test_the_preview_of_more_changes_than_the_limit_refuses_and_offers_no_apply() -> None:
    data = {
        "format": "openplanner.config/v1",
        "organisations": [{"slug": f"o{n}", "name": "O"} for n in range(3)],
    }

    result = await build(uow(), changes=2).plan(HOST, encoded(data), None)

    assert not result.ok
    assert [r.code for r in result.refusals] == [ErrorCode.CONFIGURATION_TOO_MANY_CHANGES]


async def test_a_document_of_another_scope_than_the_route_allows_is_refused() -> None:
    unit = uow()

    with pytest.raises(DomainError) as error:
        await build(unit).plan(HOST, encoded(DOCUMENT), None, scope=Scope("acme"))

    assert error.value.code is ErrorCode.CONFIGURATION_OUT_OF_SCOPE


async def test_rights_come_from_the_matrix_for_a_person_and_not_for_the_host() -> None:
    unit = uow()
    nobody = Actor("sub-nobody", principal("sub-nobody", "Nobody"))
    superuser = Actor(SUPER.subject, SUPER)

    refused = await build(unit).plan(nobody, encoded(DOCUMENT), None)
    allowed = await build(unit).plan(superuser, encoded(DOCUMENT), None)

    assert [r.code for r in refused.refusals] == [ErrorCode.NOT_PERMITTED]
    assert allowed.ok


async def test_a_new_identity_provider_gets_its_issuer_before_the_lock() -> None:
    unit = uow(organisation())
    fetched: list[tuple[str, str]] = []

    async def issuer_of(url: str, auth: str) -> str:
        fetched.append((url, auth))
        return "https://idp.voorbeeld.nl"

    data = {
        "format": "openplanner.config/v1",
        "organisations": [
            {
                "slug": "acme",
                "identity_providers": [
                    {
                        "key": "acme-idp",
                        "name": "Acme",
                        "discovery_url": "https://idp.voorbeeld.nl/.well-known/openid-configuration",
                        "client_id": "openplanner",
                        "client_auth": "private_key_jwt",
                        "entitlement_claim": "groups",
                        "entitlement_prefix": "op",
                    }
                ],
            }
        ],
    }

    result = await build(unit, issuer_of=issuer_of).apply(HOST, encoded(data), None, None)

    assert result.applied, result.plan.refusals
    assert fetched == [
        ("https://idp.voorbeeld.nl/.well-known/openid-configuration", "private_key_jwt")
    ]
    written = {c.kind: c for c in unit.state.applied_configuration[0]}
    assert written["identity_provider"].values["issuer"] == "https://idp.voorbeeld.nl"


async def test_a_provider_without_a_way_to_fetch_discovery_is_a_refusal() -> None:
    unit = uow(organisation())
    data = {
        "format": "openplanner.config/v1",
        "organisations": [
            {
                "slug": "acme",
                "identity_providers": [
                    {
                        "key": "acme-idp",
                        "name": "Acme",
                        "discovery_url": "https://idp.voorbeeld.nl/.well-known/openid-configuration",
                        "client_id": "openplanner",
                        "client_auth": "private_key_jwt",
                        "entitlement_claim": "groups",
                        "entitlement_prefix": "op",
                    }
                ],
            }
        ],
    }

    result = await build(unit).apply(HOST, encoded(data), None, None)

    assert not result.applied
    assert [r.code for r in result.plan.refusals] == [ErrorCode.INTEGRATION_NOT_READY]


async def test_an_export_is_audited_and_holds_no_secret_when_none_are_wanted() -> None:
    unit = uow(organisation())

    data = await build(unit).export(HOST, Scope(), None, secrets=False)

    document = json.loads(data)
    assert document["format"] == "openplanner.config/v1"
    assert document["meta"]["installation"] == "test"
    assert "seal" not in document
    (event,) = unit.state.audit
    assert event.detail == "configuration.export"
    assert event.outcome is Outcome.SUCCESS


async def test_an_export_with_secrets_needs_a_long_passphrase() -> None:
    with pytest.raises(DomainError) as short:
        await build(uow()).export(HOST, Scope(), "too short", secrets=True)
    with pytest.raises(DomainError) as none:
        await build(uow()).export(HOST, Scope(), None, secrets=True)

    assert short.value.code is ErrorCode.CONFIGURATION_PASSPHRASE_SHORT
    assert none.value.code is ErrorCode.CONFIGURATION_PASSPHRASE_SHORT


async def test_an_organisation_export_keeps_only_that_organisation() -> None:
    other = Entity("organisation", ("other",), fields=organisation().fields)
    unit = uow(organisation(), other)

    data = await build(unit).export(HOST, Scope("acme"), PASSPHRASE, secrets=True)

    document = json.loads(data)
    assert [o["slug"] for o in document["organisations"]] == ["acme"]
    assert document["scope"] == {"organisation": "acme"}
    assert "platform" not in document
    (event,) = unit.state.audit
    assert event.organisation == "acme"


async def test_an_export_with_secrets_is_refused_when_the_installation_cannot_open_them() -> None:
    unit = uow()
    snapshot = unit.state.configuration
    assert snapshot is not None
    unit.state.configuration = replace(snapshot, secrets_available=False)

    with pytest.raises(DomainError) as error:
        await build(unit).export(HOST, Scope(), PASSPHRASE, secrets=True)

    assert error.value.code is ErrorCode.INTEGRATION_NOT_READY
    assert await build(unit).export(HOST, Scope(), None, secrets=False)


async def test_a_limit_the_portal_changed_beats_the_process_default() -> None:
    unit = uow(organisation())
    snapshot = unit.state.configuration
    assert snapshot is not None
    unit.state.configuration = replace(snapshot, settings={"embedding_max_origins": 1})
    data = {
        "format": "openplanner.config/v1",
        "organisations": [
            {"slug": "acme", "origins": ["https://a.voorbeeld.nl", "https://b.voorbeeld.nl"]}
        ],
    }

    plan = await build(unit, settings={"embedding_max_origins": 20}).plan(HOST, encoded(data), None)

    assert not plan.ok


async def test_an_export_needs_the_manage_permission_of_its_scope_and_secrets_the_platform_s() -> (
    None
):
    nobody = Actor("sub-nobody", principal("sub-nobody", "Nobody"))
    org_admin = Actor("s-org", principal("s-org", "Org", [Role.ORG_ADMIN], ["acme"]))
    superuser = Actor(SUPER.subject, SUPER)
    unit = uow(organisation())

    for actor, scope, secrets in (
        (nobody, Scope("acme"), False),
        (nobody, Scope(), False),
        (org_admin, Scope(), False),
        (org_admin, Scope("acme"), True),
    ):
        with pytest.raises(DomainError) as refused:
            await build(unit).export(actor, scope, PASSPHRASE if secrets else None, secrets=secrets)
        assert refused.value.code is ErrorCode.NOT_PERMITTED
    assert await build(unit).export(org_admin, Scope("acme"), None, secrets=False)
    assert await build(unit).export(superuser, Scope(), PASSPHRASE, secrets=True)


async def test_a_wrong_hash_is_refused_before_any_discovery_is_fetched() -> None:
    unit = uow(organisation())
    fetched: list[str] = []

    async def issuer_of(url: str, auth: str) -> str:
        fetched.append(url)
        return "https://idp.voorbeeld.nl"

    data = {
        "format": "openplanner.config/v1",
        "organisations": [
            {
                "slug": "acme",
                "identity_providers": [
                    {
                        "key": "acme-idp",
                        "name": "Acme",
                        "discovery_url": "https://idp.voorbeeld.nl/.well-known/openid-configuration",
                        "client_id": "openplanner",
                        "client_auth": "private_key_jwt",
                        "entitlement_claim": "groups",
                        "entitlement_prefix": "op",
                    }
                ],
            }
        ],
    }

    with pytest.raises(DomainError) as error:
        await build(unit, issuer_of=issuer_of).apply(HOST, encoded(data), None, "0" * 64)

    assert error.value.code is ErrorCode.CONFIGURATION_PLAN_STALE
    assert fetched == []


async def test_a_writer_failing_inside_the_lock_is_audited_with_its_code() -> None:
    unit = uow()

    async def broken(changes: object) -> int:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "kind")

    original = type(unit).locked

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def locked(self: InMemoryUnitOfWork):  # type: ignore[no-untyped-def]
        async with original(self) as tx:
            tx.apply_configuration = broken  # type: ignore[method-assign,assignment]
            yield tx

    unit.locked = locked.__get__(unit)  # type: ignore[method-assign]

    with pytest.raises(DomainError):
        await build(unit).apply(HOST, encoded(DOCUMENT), None, None)

    (event,) = unit.state.audit
    assert event.outcome is Outcome.DENIED
    assert event.reason == ErrorCode.INVALID_CONFIGURATION.value


def test_an_actor_without_a_principal_is_the_host_and_only_by_asking() -> None:
    assert Actor.host().principal is None
    assert Actor.host().may_change(Permission.ROLES_MANAGE, Target.everything())
    with pytest.raises(TypeError):
        Actor("sub-x")  # type: ignore[call-arg]


def with_secret() -> InMemoryUnitOfWork:
    """A unit whose platform holds one secret, opened in memory as a snapshot has it."""
    unit = uow()
    snapshot = unit.state.configuration
    assert snapshot is not None
    secret = Entity("platform_secret", ("smtp",), fields={"secret": Secret("hunter2")})
    platform = Entity("platform", children={"secrets": (secret,)})
    root = replace(snapshot.root, children={**snapshot.root.children, "platform": (platform,)})
    unit.state.configuration = replace(snapshot, root=root)
    return unit


async def test_a_plain_export_holds_the_secret_in_clear_text_without_a_passphrase() -> None:
    unit = with_secret()

    data = await build(unit, plaintext=True).export(HOST, Scope(), None, secrets=True, plain=True)

    document = json.loads(data)
    assert document["platform"]["secrets"] == {"smtp": {"plain": "hunter2"}}
    assert "seal" not in document
    (event,) = unit.state.audit
    assert event.detail == "configuration.export,secrets,plain"
    assert "hunter2" not in repr(event)


async def test_a_plain_export_is_refused_while_the_host_has_not_allowed_it() -> None:
    unit = with_secret()

    with pytest.raises(DomainError) as error:
        await build(unit).export(HOST, Scope(), None, secrets=True, plain=True)

    assert error.value.code is ErrorCode.CONFIGURATION_PLAINTEXT_DISABLED
    (event,) = unit.state.audit
    assert event.outcome is Outcome.DENIED
    assert event.detail == "configuration.export,secrets,plain"
    assert "hunter2" not in repr(event)


async def test_a_plain_export_together_with_a_passphrase_is_refused_not_resolved() -> None:
    with pytest.raises(DomainError) as error:
        await build(with_secret(), plaintext=True).export(
            HOST, Scope(), PASSPHRASE, secrets=True, plain=True
        )

    assert error.value.code is ErrorCode.INVALID_CONFIGURATION


async def test_a_plain_export_needs_the_platform_manage_permission_like_a_sealed_one() -> None:
    org_admin = Actor("s-org", principal("s-org", "Org", [Role.ORG_ADMIN], ["acme"]))

    with pytest.raises(DomainError) as error:
        await build(uow(organisation()), plaintext=True).export(
            org_admin, Scope("acme"), None, secrets=True, plain=True
        )

    assert error.value.code is ErrorCode.NOT_PERMITTED


async def test_a_plain_export_applies_again_and_changes_nothing_the_second_time() -> None:
    unit = with_secret()
    service = build(unit, plaintext=True)
    data = await service.export(HOST, Scope(), None, secrets=True, plain=True)

    plan = await service.plan(HOST, data, None)

    assert plan.ok
    assert not plan.sealed
    assert plan.changes == ()


async def test_a_plan_that_archives_needs_the_reviewed_hash_as_one_that_deletes_does() -> None:
    root = installation(
        flow_organisation("acme", skills=(skill("passport"),)), flow_organisation("beta")
    )
    unit = InMemoryUnitOfWork()
    unit.state.configuration = ConfigurationSnapshot(
        root, Usage(kept={"skill": frozenset({("acme", "passport")})}), 0
    )
    data = {
        "format": "openplanner.config/v1",
        "mode": "replace",
        "scope": {"organisation": "acme"},
        "organisations": [{"slug": "acme", "skills": []}],
    }
    service = build(unit)
    plan = await service.plan(HOST, encoded(data), None)

    with pytest.raises(DomainError) as missing:
        await service.apply(HOST, encoded(data), None, None)
    with pytest.raises(DomainError) as wrong:
        await service.apply(HOST, encoded(data), None, "0" * 64)
    result = await service.apply(HOST, encoded(data), None, plan.digest)

    assert [line.split(":")[0] for line in plan.lines()] == ["archive skill acme/passport"]
    assert missing.value.code is ErrorCode.CONFIGURATION_PLAN_STALE
    assert wrong.value.code is ErrorCode.CONFIGURATION_PLAN_STALE
    assert result.applied
    assert [c.action.value for c in unit.state.applied_configuration[0]] == ["archive"]


async def test_an_export_names_a_counted_pool_that_has_no_code_and_writes_nothing() -> None:
    unit = uow(organisation(), usage=Usage(unaddressable=frozenset({"acme/17"})))

    with pytest.raises(DomainError) as refused:
        await build(unit).export(HOST, Scope(), None, secrets=False)

    assert (refused.value.code, refused.value.field) == (
        ErrorCode.CONFIGURATION_POOL_WITHOUT_CODE,
        "acme/17",
    )
    assert unit.state.audit == []


async def test_an_organisations_export_is_not_stopped_by_another_organisations_pool() -> None:
    unit = uow(organisation(), usage=Usage(unaddressable=frozenset({"beta/17"})))

    document = await build(unit).export(HOST, Scope("acme"), None, secrets=False)

    assert b"acme" in document


async def test_an_organisations_export_names_only_its_own_pool_without_a_code() -> None:
    unit = uow(organisation(), usage=Usage(unaddressable=frozenset({"beta/17", "acme/9"})))

    with pytest.raises(DomainError) as refused:
        await build(unit).export(HOST, Scope("acme"), None, secrets=False)

    assert (refused.value.code, refused.value.field) == (
        ErrorCode.CONFIGURATION_POOL_WITHOUT_CODE,
        "acme/9",
    )


async def test_the_plan_of_an_organisation_counts_only_its_own_pools_left_out() -> None:
    unit = uow(organisation(), usage=Usage(unaddressable=frozenset({"beta/17", "acme/9"})))
    data = {"format": "openplanner.config/v1", "scope": {"organisation": "acme"}}

    scoped = await build(unit).plan(HOST, encoded(data), None)
    platform = await build(unit).plan(HOST, encoded({"format": "openplanner.config/v1"}), None)

    assert (scoped.left_out, platform.left_out) == (1, 2)


def _queue_team_unit() -> InMemoryUnitOfWork:
    """Return a unit whose organisation holds a group on its own queue."""
    team = flow_group("team")
    team.fields["dispatch_kind"] = "openplanner_queue"
    unit = InMemoryUnitOfWork()
    unit.state.organisations[1] = Organisation(1, "Acme", "acme")
    unit.state.configuration = ConfigurationSnapshot(
        installation(flow_organisation("acme", team)), Usage(), 0
    )
    return unit


SWITCH_BACK = {
    "format": "openplanner.config/v1",
    "organisations": [
        {"slug": "acme", "groups": [{"slug": "team", "dispatch_kind": "contact_center"}]}
    ],
}


async def test_a_document_cannot_switch_a_group_to_the_contact_center_without_a_connection() -> (
    None
):
    # ADR 0043 point 1: the portal's own check, applied to a document as well.
    unit = _queue_team_unit()

    async def nobody(organisation_id: int) -> bool:
        return False

    service = build(unit, contact_center_available=nobody)

    planned = await service.plan(HOST, encoded(SWITCH_BACK), None)
    result = await service.apply(HOST, encoded(SWITCH_BACK), None, None)

    assert [(r.code, r.field) for r in planned.refusals] == [
        (ErrorCode.CONTACT_CENTER_UNAVAILABLE, "dispatch_kind")
    ]
    assert not result.applied
    assert unit.state.applied_configuration == []


async def test_a_document_may_switch_a_group_to_the_contact_center_where_one_is_reachable() -> None:
    unit = _queue_team_unit()

    async def reachable(organisation_id: int) -> bool:
        return True

    result = await build(unit, contact_center_available=reachable).apply(
        HOST, encoded(SWITCH_BACK), None, None
    )

    assert result.applied, result.plan.refusals


async def test_a_group_that_stays_on_the_contact_center_needs_no_connection() -> None:
    unit = _queue_team_unit()
    unit.state.configuration.root.children["organisations"][0].children["groups"][0].fields[
        "dispatch_kind"
    ] = "contact_center"

    async def nobody(organisation_id: int) -> bool:
        raise AssertionError("asked although nothing switched")

    renamed = {
        "format": "openplanner.config/v1",
        "organisations": [{"slug": "acme", "groups": [{"slug": "team", "name": "Other"}]}],
    }

    plan = await build(unit, contact_center_available=nobody).plan(HOST, encoded(renamed), None)

    assert plan.ok, plan.refusals


# --- the guest check that counts for a group's organisation (ADR 0123 point 17, ADR 0131 4) -----

TO_EMBEDDED = {
    "format": "openplanner.config/v1",
    "organisations": [{"slug": "acme", "groups": [{"slug": "team", "join_client": "embedded"}]}],
}
SWITCH_ON = {"embedded_call_enabled": True}


def _checks(acme: GuestCheck = NO_GUEST_CHECK) -> tuple[list[int | None], object]:
    """Return the organisations asked and a reader of the check that counts for ``acme`` (1)."""
    asked: list[int | None] = []

    async def of(organisation_id: int | None) -> GuestCheck:
        asked.append(organisation_id)
        return acme if organisation_id == 1 else NO_GUEST_CHECK

    return asked, of


@pytest.mark.parametrize(
    ("check", "applied"),
    [
        # Seen on the test host: the organisation's own check minted a guest, the platform's did
        # not; its guests are minted with its own tokens, so its own check is the one that counts.
        pytest.param(GuestCheck(own=True, passed=True), True, id="own check minted"),
        # The platform's check minted one, the organisation's own did not: refused all the same.
        pytest.param(GuestCheck(own=True, passed=False), False, id="own check did not mint"),
        pytest.param(GuestCheck(own=False, passed=True), True, id="installation's minted"),
        pytest.param(GuestCheck(own=False, passed=False), False, id="nothing minted"),
    ],
)
async def test_a_document_sets_embedded_only_where_the_counted_check_minted_a_guest(
    check: GuestCheck, applied: bool
) -> None:
    unit = _queue_team_unit()
    asked, of = _checks(acme=check)

    result = await build(unit, guest_check=of, settings=SWITCH_ON).apply(
        HOST, encoded(TO_EMBEDDED), None, None
    )

    # read for the group's own organisation, once per plan: an apply asks again inside the lock
    assert asked == ([1, 1] if applied else [1])
    assert result.applied is applied
    if not applied:
        assert [(r.code, r.field) for r in result.plan.refusals] == [
            (ErrorCode.INVALID_CONFIGURATION, "join_client")
        ]


async def test_without_a_reader_no_document_sets_embedded() -> None:
    plan = await build(_queue_team_unit(), settings=SWITCH_ON).plan(
        HOST, encoded(TO_EMBEDDED), None
    )

    assert [(r.code, r.field) for r in plan.refusals] == [
        (ErrorCode.INVALID_CONFIGURATION, "join_client")
    ]


async def test_a_group_that_holds_embedded_is_not_checked_again() -> None:
    unit = _queue_team_unit()
    group = unit.state.configuration.root.children["organisations"][0].children["groups"][0]
    group.fields["join_client"] = "embedded"
    asked, of = _checks()
    renamed = {
        "format": "openplanner.config/v1",
        "organisations": [{"slug": "acme", "groups": [{"slug": "team", "name": "Other"}]}],
    }

    plan = await build(unit, guest_check=of).plan(HOST, encoded(renamed), None)

    assert plan.ok, plan.refusals
    assert asked == []


async def test_a_new_organisation_counts_the_installation_check_for_its_embedded_group() -> None:
    """An organisation the document creates has no id and no connection: its group is asked by
    ``None``, so the installation's check counts, and a failed one refuses the group."""
    asked, of = _checks()
    created = {
        "format": "openplanner.config/v1",
        "organisations": [
            {
                "slug": "beta",
                "name": "Beta",
                "groups": [
                    {
                        "slug": "desk",
                        "name": "Desk",
                        "timezone": "Europe/Amsterdam",
                        "slot_minutes": 30,
                        "join_client": "embedded",
                    }
                ],
            }
        ],
    }

    plan = await build(InMemoryUnitOfWork(), guest_check=of, settings=SWITCH_ON).plan(
        HOST, encoded(created), None
    )

    assert asked == [None], plan.refusals
    assert (ErrorCode.INVALID_CONFIGURATION, "join_client") in [
        (r.code, r.field) for r in plan.refusals
    ]


async def test_one_document_gets_both_outside_refusals() -> None:
    """A group switched to an unreachable contact center and newly set to ``embedded`` without a
    minted guest is refused on both fields in one plan."""
    asked, of = _checks()
    both = {
        "format": "openplanner.config/v1",
        "organisations": [
            {
                "slug": "acme",
                "groups": [
                    {"slug": "team", "dispatch_kind": "contact_center", "join_client": "embedded"}
                ],
            }
        ],
    }

    async def unreachable(organisation_id: int) -> bool:
        return False

    plan = await build(
        _queue_team_unit(),
        guest_check=of,
        contact_center_available=unreachable,
        settings=SWITCH_ON,
    ).plan(HOST, encoded(both), None)

    assert sorted((r.code, r.field) for r in plan.refusals) == sorted(
        [
            (ErrorCode.CONTACT_CENTER_UNAVAILABLE, "dispatch_kind"),
            (ErrorCode.INVALID_CONFIGURATION, "join_client"),
        ]
    )
    assert asked == [1]


async def test_a_connection_that_goes_away_before_the_write_stops_the_switch() -> None:
    """The apply asks again inside the write lock: the first plan saw a connection, the write
    does not."""
    unit = _queue_team_unit()
    answers = iter([True, False])

    async def goes_away(organisation_id: int) -> bool:
        return next(answers)

    result = await build(unit, contact_center_available=goes_away).apply(
        HOST, encoded(SWITCH_BACK), None, None
    )

    assert not result.applied
    assert [r.code for r in result.plan.refusals] == [ErrorCode.CONTACT_CENTER_UNAVAILABLE]
    assert unit.state.applied_configuration == []
    assert [e.reason for e in unit.state.audit] == [ErrorCode.CONTACT_CENTER_UNAVAILABLE.value]


FLOW_TO_EMBEDDED = {
    "format": "openplanner.config/v1",
    "organisations": [
        {
            "slug": "acme",
            "groups": [
                {
                    "slug": "team",
                    "flows": [
                        flow_json(
                            "advies",
                            revision_json(
                                interaction_kind="video",
                                handling_action="open_video",
                                join_client="embedded",
                            ),
                        )
                    ],
                }
            ],
        }
    ],
}


@pytest.mark.parametrize(
    ("check", "applied"),
    [
        pytest.param(GuestCheck(own=False, passed=True), True, id="minted"),
        pytest.param(GuestCheck(own=False, passed=False), False, id="nothing minted"),
    ],
)
async def test_a_flow_of_its_own_gets_the_call_page_only_where_its_service_could(
    check: GuestCheck, applied: bool
) -> None:
    """Abuse case (ADR 0123 step 12): a flow revision past the guest check of its service."""
    unit = _queue_team_unit()
    asked, of = _checks(acme=check)

    result = await build(unit, guest_check=of, settings=SWITCH_ON).apply(
        HOST, encoded(FLOW_TO_EMBEDDED), None, None
    )

    assert asked[:1] == [1]
    assert result.applied is applied, result.plan.refusals
    if not applied:
        assert [(r.code, r.field) for r in result.plan.refusals] == [
            (ErrorCode.INVALID_CONFIGURATION, "join_client")
        ]


async def test_a_heavy_change_needs_the_approval_except_on_the_host() -> None:
    unit = uow(organisation())
    data = encoded(
        {
            "format": "openplanner.config/v1",
            "organisations": [{"slug": "acme", "action": "delete"}],
        }
    )
    service = build(unit, approval=True)
    digest = (await service.plan(HOST, data, None)).digest
    bot = Actor.api_client("opc_1")

    with pytest.raises(DomainError) as refused:
        await service.apply(bot, data, None, digest)
    assert refused.value.code is ErrorCode.APPROVAL_REQUIRED
    assert unit.state.applied_configuration == []
    assert unit.state.audit[-1].reason == "approval_required"
    assert (await service.apply(bot, data, None, digest, approved=True)).applied
    on_host = build(uow(organisation()), approval=True)
    assert (await on_host.apply(HOST, data, None, digest)).applied


async def test_an_approval_chosen_meanwhile_counts_inside_the_write_lock() -> None:
    unit = uow(organisation())
    data = encoded(
        {
            "format": "openplanner.config/v1",
            "organisations": [{"slug": "acme", "action": "delete"}],
        }
    )
    service = build(unit)  # this process has not heard of the choice yet
    digest = (await service.plan(HOST, data, None)).digest
    unit.state.platform_settings["heavy_change_approval"] = "two_people"

    with pytest.raises(DomainError) as refused:
        await service.apply(Actor.api_client("opc_1"), data, None, digest)

    assert refused.value.code is ErrorCode.APPROVAL_REQUIRED
    assert unit.state.applied_configuration == []
    assert unit.state.audit[-1].reason == "approval_required"
    assert (await service.apply(HOST, data, None, digest)).applied


async def test_an_ordinary_document_of_a_program_needs_no_approval() -> None:
    applied = await build(uow(), approval=True).apply(
        Actor.api_client("opc_1"), encoded(DOCUMENT), None, None
    )

    assert applied.applied
