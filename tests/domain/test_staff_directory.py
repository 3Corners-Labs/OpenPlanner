"""The rules of managing staff in the bundled identity provider (ADR 0095)."""

from app.domain.authorization import REACH, Grant, Principal, Scope
from app.domain.entitlements import Directory, GroupRef, OrganisationRef
from app.domain.staff_directory import (
    DirectoryRefusal,
    DirectoryUser,
    ManagedPerson,
    ProviderKind,
    exceeds_own_rights,
    may_set_address,
    plan_entitlements,
    provider_kind,
    refusal_of,
)
from app.domain.web_transport import BUNDLED_IDP_DISCOVERY_URL

DIRECTORY = Directory(
    {role.value: reach for role, reach in REACH.items()},
    (OrganisationRef("demo", "demo-idp"), OrganisationRef("andere", "andere-idp")),
    (GroupRef("team", "team-idp", "demo"), GroupRef("elders", "elders-idp", "andere")),
)
PREFIX = "openplanner"

SUPERUSER = Principal("s", "S", frozenset({Grant("superuser")}))
ORG_ADMIN = Principal("o", "O", frozenset({Grant("org_admin", "demo")}))
ORG_SCOPE = Scope(organisations=frozenset({"demo"}))
EVERYTHING = Scope(everything=True)


def test_an_organisation_admin_may_grant_a_role_in_the_own_organisation() -> None:
    assert refusal_of(ORG_SCOPE, Grant("org_admin", "demo"), superuser=False) is None
    assert refusal_of(ORG_SCOPE, Grant("agent", "demo", "team"), superuser=False) is None


def test_an_organisation_admin_may_not_grant_in_another_organisation() -> None:
    assert (
        refusal_of(ORG_SCOPE, Grant("org_admin", "andere"), superuser=False)
        is DirectoryRefusal.OUT_OF_SCOPE
    )
    assert (
        refusal_of(ORG_SCOPE, Grant("agent", "andere", "elders"), superuser=False)
        is DirectoryRefusal.OUT_OF_SCOPE
    )


def test_an_evaluation_admin_never_grants_an_organisation_admin() -> None:
    """ADR 0137 point 12: invitations stay inside the evaluation admin's own rights."""
    evaluator = Principal("e", "E", frozenset({Grant("evaluation_admin", "demo")}))

    assert exceeds_own_rights(evaluator, Grant("org_admin", "demo"))
    assert not exceeds_own_rights(evaluator, Grant("evaluation_admin", "demo"))
    assert not exceeds_own_rights(evaluator, Grant("agent", "demo", "team"))
    assert not exceeds_own_rights(ORG_ADMIN, Grant("evaluation_admin", "demo"))


def test_a_permission_for_administrators_only_is_not_handed_out_through_another_role() -> None:
    """ADR 0137 point 12: a group admin holds the installed software, the evaluation admin not."""
    evaluator = Principal("e", "E", frozenset({Grant("evaluation_admin", "demo")}))

    assert exceeds_own_rights(evaluator, Grant("group_admin", "demo", "team"))
    assert not exceeds_own_rights(ORG_ADMIN, Grant("group_admin", "demo", "team"))
    assert not exceeds_own_rights(ORG_ADMIN, Grant("auditor", "demo"))


def test_only_the_superuser_may_grant_the_superuser_role() -> None:
    assert (
        refusal_of(ORG_SCOPE, Grant("superuser"), superuser=False)
        is DirectoryRefusal.ABOVE_OWN_RIGHTS
    )
    assert refusal_of(EVERYTHING, Grant("superuser"), superuser=True) is None


def test_a_custom_role_is_never_written_here() -> None:
    assert (
        refusal_of(EVERYTHING, Grant("custom.3", "demo"), superuser=True)
        is DirectoryRefusal.UNSUPPORTED_ROLE
    )


def test_the_reach_of_the_role_decides_the_shape_of_the_grant() -> None:
    for grant in (
        Grant("org_admin", "demo", "team"),
        Grant("agent", "demo"),
        Grant("superuser", "demo"),
    ):
        assert refusal_of(EVERYTHING, grant, superuser=True) is DirectoryRefusal.SHAPE


def test_the_plan_replaces_only_values_inside_the_actors_scope() -> None:
    existing = [
        f"{PREFIX}:org_admin:demo-idp",
        f"{PREFIX}:org_admin:andere-idp",
        "unrelated:value",
    ]

    plan = plan_entitlements(existing, {Grant("auditor", "demo")}, ORG_SCOPE, PREFIX, DIRECTORY)

    assert sorted(plan) == sorted(
        ["unrelated:value", f"{PREFIX}:org_admin:andere-idp", f"{PREFIX}:auditor:demo-idp"]
    )


def test_the_plan_keeps_values_it_cannot_read() -> None:
    existing = [f"{PREFIX}:nonsense", f"{PREFIX}:org_admin:ghost"]

    plan = plan_entitlements(existing, set(), ORG_SCOPE, PREFIX, DIRECTORY)

    assert sorted(plan) == sorted(existing)


def test_an_empty_wish_removes_what_the_actor_may_change_and_keeps_the_rest() -> None:
    existing = [f"{PREFIX}:agent:demo-idp/team-idp", f"{PREFIX}:superuser"]

    plan = plan_entitlements(existing, set(), ORG_SCOPE, PREFIX, DIRECTORY)

    assert plan == [f"{PREFIX}:superuser"]


def test_the_superuser_scope_replaces_every_value_it_can_read() -> None:
    existing = [f"{PREFIX}:org_admin:andere-idp", f"{PREFIX}:superuser"]

    plan = plan_entitlements(existing, {Grant("org_admin", "demo")}, EVERYTHING, PREFIX, DIRECTORY)

    assert plan == [f"{PREFIX}:org_admin:demo-idp"]


def test_the_bundled_provider_is_recognised_by_its_realm() -> None:
    """ADR 0095 point 6: System status says whose provider is the platform's."""
    assert provider_kind(BUNDLED_IDP_DISCOVERY_URL) is ProviderKind.BUNDLED


def test_a_directory_setting_marks_a_provider_as_the_bundled_one() -> None:
    url = "https://idp.example.test/realms/other/.well-known/openid-configuration"

    assert provider_kind(url, directory_configured=True) is ProviderKind.BUNDLED


def test_any_other_discovery_address_is_an_own_provider() -> None:
    url = "https://idp.example.test/realms/other/.well-known/openid-configuration"

    assert provider_kind(url) is ProviderKind.OWN


def test_without_a_discovery_address_there_is_no_provider() -> None:
    assert provider_kind(None) is ProviderKind.NONE
    assert provider_kind("") is ProviderKind.NONE


def _managed(user_id: str, *grants: Grant) -> ManagedPerson:
    user = DirectoryUser(user_id, user_id, f"{user_id}@x.test", "A", "B", True, frozenset(), True)
    return ManagedPerson(user, grants, False)


def test_an_address_is_changed_only_with_staff_manage_and_for_a_person_in_scope() -> None:
    """The rule holds on its own, also when a caller forgot the permission or the scope."""
    auditor = Principal("a", "A", frozenset({Grant("auditor", "demo")}))
    colleague = Grant("agent", "demo", "team")

    assert may_set_address(ORG_ADMIN, _managed("p", colleague))
    assert may_set_address(ORG_ADMIN, _managed("o", Grant("org_admin", "demo")))
    assert may_set_address(SUPERUSER, _managed("p"))
    assert not may_set_address(ORG_ADMIN, _managed("p"))
    assert not may_set_address(auditor, _managed("p", colleague))
    assert not may_set_address(auditor, _managed("p"))
    assert not may_set_address(auditor, _managed("a", Grant("auditor", "demo")))
