"""The grants of a person, as the access review export lists them (ADR 0046 point 6)."""

from app.domain.authorization import Role, Scope
from app.domain.staff import Membership, StaffMember
from tests.support.domain import NOW


def _member(roles: set[Role], memberships: set[Membership]) -> StaffMember:
    return StaffMember("p-1", "Paula", frozenset(roles), frozenset(memberships), NOW, NOW, NOW)


def test_grants_are_sorted_so_two_exports_compare_line_by_line() -> None:
    member = _member(
        {Role.ORG_ADMIN, Role.AUDITOR},
        {Membership("org_admin", "demo"), Membership("auditor", "acme", "team")},
    )

    assert member.grants() == [("auditor", "acme", "team"), ("org_admin", "demo", "")]


def test_a_role_held_elsewhere_does_not_show_in_a_narrowed_view() -> None:
    # org_admin on demo and group_admin on acme; the viewer's scope covers demo only.
    member = _member(
        {Role.ORG_ADMIN, Role.GROUP_ADMIN},
        {Membership("org_admin", "demo"), Membership("group_admin", "acme", "team")},
    )

    seen = member.within(Scope(organisations=frozenset({"demo"})))

    assert seen.grants() == [("org_admin", "demo", "")]


def test_the_superuser_role_has_no_place_and_still_shows() -> None:
    member = _member({Role.SUPERUSER, Role.ORG_ADMIN}, {Membership("org_admin", "demo")})

    assert member.grants() == [("org_admin", "demo", ""), ("superuser", "", "")]


def test_a_record_without_memberships_lists_its_roles_without_a_place() -> None:
    assert _member({Role.AGENT}, set()).grants() == [("agent", "", "")]
    assert _member(set(), set()).grants() == [("", "", "")]
