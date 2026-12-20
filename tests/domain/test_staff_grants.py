"""The grants of a person, as the access review export lists them (ADR 0046 point 6)."""

from dataclasses import replace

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


def test_a_person_seen_through_a_refused_value_shows_no_role_held_elsewhere() -> None:
    # None of the memberships is in the viewer's scope: the roles are not theirs to learn.
    member = _member({Role.ORG_ADMIN}, {Membership("org_admin", "acme")})

    seen = member.within(Scope(organisations=frozenset({"demo"})))

    assert seen.memberships == frozenset()
    assert seen.grants() == [("", "", "")]


def test_a_record_from_before_the_directory_lists_its_roles_without_a_place() -> None:
    old = replace(_member({Role.AGENT}, set()), recorded=False)

    assert old.grants() == [("agent", "", "")]
    assert _member(set(), set()).grants() == [("", "", "")]
