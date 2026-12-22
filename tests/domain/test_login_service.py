"""The login service (ADR 0049): claims to grants at login and on every request."""

from dataclasses import asdict, replace

import pytest

from app.domain.admin import (
    AMBIGUOUS_CLAIMS_EVENT,
    ENTITLEMENT_MISMATCH_EVENT,
    ENTITLEMENT_REFUSED_EVENT,
    AdminService,
)
from app.domain.audit import Outcome
from app.domain.authorization import CustomRole, Grant, Permission, Role, Target, decide
from app.domain.entitlements import ClaimMode, LoginClaims
from app.domain.errors import ErrorCode
from app.domain.identity_providers import OrganisationProvider
from app.domain.login_service import ClaimSettings, LoginRefusedError, LoginService
from app.domain.staff import Membership, StaffStatus
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import audit_rows, two_organisations
from tests.support.domain import NOW
from tests.support.organisation_providers import draft, organisation_claims

PREFIX = "openplanner"


def service(uow: InMemoryUnitOfWork, mode: ClaimMode) -> LoginService:
    admin = AdminService(uow, FixedClock(NOW))
    return LoginService(uow, admin, lambda: ClaimSettings(mode, PREFIX))


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


async def test_a_login_resolves_records_and_narrows_the_session_claims(
    uow: InMemoryUnitOfWork,
) -> None:
    claims = LoginClaims(
        "sub-mira",
        "Mira Mixed",
        entitlements=frozenset(
            {
                "openplanner:org_admin:demo",
                "openplanner:auditor:andere",
                "openplanner:org_admin:org-x",
            }
        ),
    )

    outcome = await service(uow, ClaimMode.ENTITLEMENTS).complete_login(claims)

    assert outcome.principal.grants == {Grant("org_admin", "demo"), Grant("auditor", "andere")}
    assert outcome.session_claims.entitlements == {
        "openplanner:org_admin:demo",
        "openplanner:auditor:andere",
    }
    member = uow.state.staff["sub-mira"]
    assert member.memberships == {
        Membership("org_admin", "demo"),
        Membership("auditor", "andere"),
    }
    assert [(r.value, r.reason, r.organisation) for r in member.refused] == [
        ("openplanner:org_admin:org-x", "unknown_organisation", None)
    ]
    refused = [row for row in audit_rows(uow) if row[1] == ENTITLEMENT_REFUSED_EVENT]
    assert refused == [
        (
            "sub-mira",
            ENTITLEMENT_REFUSED_EVENT,
            Outcome.FAILURE,
            "unknown_organisation:openplanner:org_admin:org-x",
            None,
        )
    ]


async def test_every_request_resolves_the_session_claims_afresh(uow: InMemoryUnitOfWork) -> None:
    logins = service(uow, ClaimMode.ENTITLEMENTS)
    claims = LoginClaims("s", "S", entitlements=frozenset({"openplanner:group_admin:demo/demo"}))
    target = Target.for_group("demo", "demo")

    before = await logins.principal_for(claims)
    uow.state.groups[1] = uow.state.groups[1].__class__(
        **{**uow.state.groups[1].__dict__, "idp_key": "team-x"}
    )
    after = await logins.principal_for(claims)

    assert decide(before, Permission.GROUP_VIEW, target).allowed
    assert not decide(after, Permission.GROUP_VIEW, target).allowed  # A12
    assert after.grants == frozenset()


async def test_a3_an_ambiguous_legacy_login_is_refused_and_audited(
    uow: InMemoryUnitOfWork,
) -> None:
    claims = LoginClaims(
        "sub-b",
        "Bea",
        roles=frozenset({Role.ORG_ADMIN, Role.AUDITOR}),
        organisations=frozenset({"demo", "andere"}),
    )

    with pytest.raises(LoginRefusedError) as caught:
        await service(uow, ClaimMode.LEGACY).complete_login(claims)

    assert caught.value.reason == "ambiguous_claims"
    assert caught.value.code is ErrorCode.LOGIN_REFUSED
    assert "sub-b" not in uow.state.staff
    assert [(e.actor, e.action, e.outcome, e.reason) for e in uow.state.audit] == [
        ("sub-b", AMBIGUOUS_CLAIMS_EVENT, Outcome.DENIED, "ambiguous_claims")
    ]


@pytest.mark.parametrize("count", [60, 61], ids=["at-limit", "one-over-limit"])
async def test_the_session_claim_limit_fails_closed_only_above_sixty(
    uow: InMemoryUnitOfWork, count: int
) -> None:
    """ADR 0049's recorded deviation permits 60 recognised values and refuses more."""
    for n in range(count):
        uow.state.organisations[10 + n] = uow.state.organisations[1].__class__(
            10 + n, f"Org {n}", f"org-{n}"
        )
        uow.state.organisation_slugs[10 + n] = f"org-{n}"
    claims = LoginClaims(
        "s", "S", entitlements=frozenset(f"openplanner:auditor:org-{n}" for n in range(count))
    )

    if count == 60:
        outcome = await service(uow, ClaimMode.ENTITLEMENTS).complete_login(claims)
        assert len(outcome.session_claims.entitlements) == 60
        return

    with pytest.raises(LoginRefusedError) as caught:
        await service(uow, ClaimMode.ENTITLEMENTS).complete_login(claims)

    assert caught.value.reason == "too_many_entitlements"
    assert "s" not in uow.state.staff
    assert [(e.actor, e.outcome, e.reason) for e in uow.state.audit] == [
        ("s", Outcome.DENIED, "too_many_entitlements")
    ]


async def test_a13_shadow_mode_grants_legacy_and_audits_the_difference(
    uow: InMemoryUnitOfWork,
) -> None:
    claims = LoginClaims(
        "s",
        "S",
        roles=frozenset({Role.AUDITOR}),
        organisations=frozenset({"demo"}),
        entitlements=frozenset({"openplanner:org_admin:demo"}),
    )

    outcome = await service(uow, ClaimMode.SHADOW).complete_login(claims)

    assert outcome.principal.grants == {Grant("auditor", "demo")}
    mismatch = [row for row in audit_rows(uow) if row[1] == ENTITLEMENT_MISMATCH_EVENT]
    assert [row[3] for row in mismatch] == [
        "legacy_only:auditor:demo,entitlements_only:org_admin:demo"
    ]


async def test_a_dry_run_previews_under_another_prefix(uow: InMemoryUnitOfWork) -> None:
    logins = service(uow, ClaimMode.ENTITLEMENTS)
    claims = LoginClaims("s", "S", entitlements=frozenset({"openplanner-acc:superuser"}))

    assert (await logins.principal_for(claims)).grants == frozenset()  # A8
    assert (await logins.preview(claims, "openplanner-acc")).principal.grants == {
        Grant("superuser")
    }


@pytest.fixture
def organisation_provider(uow: InMemoryUnitOfWork) -> OrganisationProvider:
    """Store a live demo provider whose prefix and IdP keys differ from platform values."""
    provider = OrganisationProvider(
        **asdict(draft(entitlement_prefix="acme")),
        id=1,
        organisation="demo",
        issuer="https://login.voorbeeld.nl",
        enabled=True,
        secret_set=False,
        created_at=NOW,
        updated_at=NOW,
    )
    uow.state.identity_providers["org-a"] = provider
    uow.state.organisations[1] = replace(uow.state.organisations[1], idp_key="acme-org")
    uow.state.groups[1] = replace(uow.state.groups[1], idp_key="acme-team")
    uow.state.custom_roles[7] = CustomRole(
        7, Role.ORG_ADMIN, frozenset({Permission.GROUP_VIEW}), "acme-role", "Demo", "Demo"
    )
    return provider


@pytest.fixture(params=[ClaimMode.LEGACY, ClaimMode.SHADOW, ClaimMode.ENTITLEMENTS])
def organisation_logins(uow: InMemoryUnitOfWork, request: pytest.FixtureRequest) -> LoginService:
    """Exercise organisation logins under every platform claim mode (ADR 0083 point 2)."""
    return LoginService(
        uow,
        AdminService(uow, FixedClock(NOW)),
        lambda: ClaimSettings(request.param, PREFIX),
        organisation_idps=lambda: True,
    )


@pytest.fixture
def mixed_provider_claims() -> LoginClaims:
    """Return own, foreign and global rights, including misleading legacy claims."""
    return replace(
        organisation_claims(
            frozenset(
                {
                    "acme:org_admin:acme-org",
                    "acme:group_admin:acme-org/acme-team",
                    "acme:org_admin:andere",
                    "acme:group_admin:andere/andere-team",
                    "acme:custom.7:andere",
                    "acme:superuser",
                    "openplanner:superuser",
                }
            )
        ),
        roles=frozenset({Role.SUPERUSER}),
        organisations=frozenset({"andere"}),
        groups=frozenset({"andere-team"}),
        role_claims=frozenset({"acme-role"}),
        email="ada@voorbeeld.nl",
    )


async def test_organisation_login_resolves_only_own_rights(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    mixed_provider_claims: LoginClaims,
) -> None:
    """Login resolution must enforce confinement before any request check can help."""
    outcome = await organisation_logins.complete_login(mixed_provider_claims, organisation_provider)

    assert outcome.principal.grants == {
        Grant("org_admin", "demo"),
        Grant("group_admin", "demo", "demo"),
    }


async def test_organisation_login_records_only_own_memberships(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    mixed_provider_claims: LoginClaims,
    uow: InMemoryUnitOfWork,
) -> None:
    """ADR 0046: the staff record must not present foreign or global rights as granted."""
    await organisation_logins.complete_login(mixed_provider_claims, organisation_provider)

    assert uow.state.staff["idp:org-a:ada"].memberships == {
        Membership("org_admin", "demo"),
        Membership("group_admin", "demo", "demo"),
    }


async def test_organisation_login_audits_success_only_in_own_contexts(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    mixed_provider_claims: LoginClaims,
    uow: InMemoryUnitOfWork,
) -> None:
    """A refused right must never appear as a successful login to its organisation."""
    await organisation_logins.complete_login(mixed_provider_claims, organisation_provider)

    assert {
        (e.actor, e.outcome, e.organisation, e.group)
        for e in uow.state.audit
        if e.action == "admin.login"
    } == {
        ("idp:org-a:ada", Outcome.SUCCESS, "demo", None),
        ("idp:org-a:ada", Outcome.SUCCESS, "demo", "demo"),
    }


async def test_organisation_session_keeps_only_recognised_own_entitlements(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    mixed_provider_claims: LoginClaims,
) -> None:
    """Keep IdP values for re-resolution, legacy claims for mode changes, and no address."""
    outcome = await organisation_logins.complete_login(mixed_provider_claims, organisation_provider)

    assert outcome.session_claims == LoginClaims(
        subject="idp:org-a:ada",
        display_name="Ada",
        roles=frozenset({Role.SUPERUSER}),
        organisations=frozenset({"andere"}),
        groups=frozenset({"andere-team"}),
        role_claims=frozenset({"acme-role"}),
        entitlements=frozenset({"acme:org_admin:acme-org", "acme:group_admin:acme-org/acme-team"}),
    )


@pytest.mark.parametrize(
    ("value", "reason", "organisation"),
    [
        ("acme:superuser", "outside_provider_scope", None),
        ("acme:org_admin:andere", "outside_provider_scope", "andere"),
        ("acme:group_admin:andere/andere-team", "outside_provider_scope", "andere"),
        ("acme:custom.7:andere", "outside_provider_scope", "andere"),
        ("acme:org_admin:missing", "unknown_organisation", None),
        ("acme:group_admin:acme-org/missing", "unknown_group", "demo"),
    ],
)
async def test_organisation_login_records_refusal_subject_reason_and_scope(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    uow: InMemoryUnitOfWork,
    value: str,
    reason: str,
    organisation: str | None,
) -> None:
    """ADR 0049 points 7–8: refusals remain attributable and visible in the right scope."""
    claims = organisation_claims(frozenset({"acme:org_admin:acme-org", value}))

    await organisation_logins.complete_login(claims, organisation_provider)

    assert [
        (e.actor, e.outcome, e.organisation, e.detail)
        for e in uow.state.audit
        if e.action == ENTITLEMENT_REFUSED_EVENT
    ] == [("idp:org-a:ada", Outcome.FAILURE, organisation, f"{reason}:{value}")]
    assert [
        (r.value, r.reason, r.organisation) for r in uow.state.staff["idp:org-a:ada"].refused
    ] == [(value, reason, organisation)]


async def test_each_request_confines_unsanitised_organisation_claims_independently_of_login(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    mixed_provider_claims: LoginClaims,
) -> None:
    """Call the request path directly: login sanitisation must not mask a missing guard."""
    principal = await organisation_logins.principal_for(mixed_provider_claims)

    assert principal is not None
    assert principal.grants == {
        Grant("org_admin", "demo"),
        Grant("group_admin", "demo", "demo"),
    }


@pytest.mark.parametrize("ending", ["disabled", "deleted", "host_off"])
async def test_organisation_session_ends_when_its_provider_stops_being_live(
    uow: InMemoryUnitOfWork, organisation_provider: OrganisationProvider, ending: str
) -> None:
    """ADR 0083 point 17: check liveness afresh even on an already-used service."""
    host_enabled = True
    logins = LoginService(
        uow,
        AdminService(uow, FixedClock(NOW)),
        lambda: ClaimSettings(ClaimMode.ENTITLEMENTS, PREFIX),
        organisation_idps=lambda: host_enabled,
    )
    claims = organisation_claims(frozenset({"acme:org_admin:acme-org"}))
    assert await logins.principal_for(claims) is not None
    if ending == "disabled":
        uow.state.identity_providers["org-a"] = replace(organisation_provider, enabled=False)
    elif ending == "deleted":
        del uow.state.identity_providers["org-a"]
    else:
        host_enabled = False

    assert await logins.principal_for(claims) is None


async def test_the_host_switch_does_not_end_a_platform_session(uow: InMemoryUnitOfWork) -> None:
    """The platform provider remains available when organisation providers are off."""
    claims = LoginClaims("ada", "Ada", entitlements=frozenset({"openplanner:superuser"}))

    principal = await service(uow, ClaimMode.ENTITLEMENTS).principal_for(claims)

    assert principal is not None
    assert principal.grants == {Grant("superuser")}


async def test_an_existing_session_uses_the_providers_current_prefix(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    uow: InMemoryUnitOfWork,
) -> None:
    """An old prefix must stop granting rights on the next request."""
    claims = organisation_claims(frozenset({"acme:org_admin:acme-org"}))
    assert (await organisation_logins.principal_for(claims)).grants == {Grant("org_admin", "demo")}
    uow.state.identity_providers["org-a"] = replace(
        organisation_provider, entitlement_prefix="demo"
    )

    principal = await organisation_logins.principal_for(claims)

    assert principal is not None
    assert principal.grants == frozenset()


async def test_suspension_uses_the_qualified_subject_of_an_organisation_login(
    organisation_logins: LoginService,
    organisation_provider: OrganisationProvider,
    uow: InMemoryUnitOfWork,
) -> None:
    """ADR 0046 and 0083: checking the bare subject would miss this suspension."""
    claims = organisation_claims(frozenset({"acme:org_admin:acme-org"}))
    await organisation_logins.complete_login(claims, organisation_provider)
    async with uow.locked() as tx:
        await tx.set_staff_status("idp:org-a:ada", StaffStatus.SUSPENDED, NOW)

    with pytest.raises(LoginRefusedError) as caught:
        await organisation_logins.complete_login(claims, organisation_provider)

    assert caught.value.reason == "suspended"
    assert caught.value.code is ErrorCode.LOGIN_REFUSED
