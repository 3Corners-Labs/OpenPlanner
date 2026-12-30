"""Managing staff in the bundled identity provider through the portal (ADR 0095)."""

import asyncio
from dataclasses import replace

import pytest

from app.domain.admin import AdminService
from app.domain.audit import AuditEvent, Outcome
from app.domain.authorization import (
    LEVELS,
    MATRIX,
    CustomRole,
    Grant,
    Level,
    Permission,
    Principal,
    Role,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.scheduling import Organisation
from app.domain.staff import Membership, StaffMember
from app.domain.staff_directory import (
    AddressChange,
    AdministratorState,
    DirectoryState,
    DirectoryUser,
    NewStaffMember,
    StaffAction,
)
from app.domain.staff_directory_service import DirectorySettings, StaffDirectoryService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryTransaction, InMemoryUnitOfWork
from tests.fakes.staff_directory import FakeStaffDirectory, directory_user
from tests.support.admin import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SUPER,
    audit_rows,
    two_organisations,
)
from tests.support.domain import NOW

P = "openplanner"
SETTINGS = DirectorySettings(enabled=True, prefix=P, invite_expiry_days=7)
CONFIRM = {StaffAction.VERIFY_EMAIL, StaffAction.UPDATE_PASSWORD}
"""What the link to a changed address asks: neither goes without the other (ADR 0162)."""
NEW = NewStaffMember("nina@example.test", "Nina", "Nieuw")


def person(user_id: str, *values: str, enabled: bool = True) -> DirectoryUser:
    """A person who confirmed their address, as after a first login."""
    return directory_user(user_id, *values, enabled=enabled, confirmed=True)


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


@pytest.fixture
def directory() -> FakeStaffDirectory:
    return FakeStaffDirectory(
        [
            person("kc-mine", f"{P}:agent:demo/demo"),
            person("kc-both", f"{P}:org_admin:demo", f"{P}:org_admin:andere"),
            person("kc-other", f"{P}:org_admin:andere"),
        ]
    )


def service(
    uow: InMemoryUnitOfWork,
    directory: FakeStaffDirectory | None,
    settings: DirectorySettings = SETTINGS,
) -> StaffDirectoryService:
    clock = FixedClock(NOW)
    return StaffDirectoryService(uow, clock, AdminService(uow, clock), directory, lambda: settings)


def logged_in(uow: InMemoryUnitOfWork, subject: str) -> None:
    """Give ``subject`` a staff record, as their first login to the portal does."""
    uow.state.staff[subject] = StaffMember(subject, "A", frozenset(), frozenset(), NOW, NOW, NOW)


async def code_of(call: object) -> ErrorCode:
    with pytest.raises(DomainError) as caught:
        await call  # type: ignore[misc]
    return caught.value.code


async def test_an_organisation_admin_invites_into_the_own_organisation(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("agent", "demo", "demo")])

    created = next(u for u in directory.users.values() if u.email == NEW.email)
    assert created.entitlements == {f"{P}:agent:demo/demo"}
    assert directory.mails == [("kc-1", {StaffAction.UPDATE_PASSWORD}, 7 * 86400)]
    [(actor, action, _, detail, _)] = audit_rows(uow)
    assert (actor, action, detail) == ("o-1", "staff.manage", "directory.created:agent:demo/demo")


async def test_the_audit_event_holds_no_personal_data(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("agent", "demo", "demo")])

    assert "nina" not in repr(uow.state.audit).lower()
    assert "Nieuw" not in repr(uow.state.audit)


async def test_an_invitation_names_a_place_in_scope(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    code = await code_of(
        service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("org_admin", "andere")])
    )

    assert code is ErrorCode.STAFF_GRANT_REFUSED
    assert not any(u.email == NEW.email for u in directory.users.values())


async def test_an_organisation_admin_cannot_invite_a_superuser(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    code = await code_of(service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("superuser")]))

    assert code is ErrorCode.STAFF_GRANT_REFUSED


async def test_the_superuser_invites_a_superuser(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).invite(SUPER, NEW, [Grant("superuser")])

    assert any(f"{P}:superuser" in u.entitlements for u in directory.users.values())


@pytest.mark.parametrize("who", [GROUP_ADMIN, AUDITOR])
async def test_roles_without_staff_manage_cannot_invite(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, who: object
) -> None:
    code = await code_of(service(uow, directory).invite(who, NEW, [Grant("agent", "demo", "demo")]))  # type: ignore[arg-type]

    assert code is ErrorCode.NOT_PERMITTED


async def test_an_invitation_without_a_role_is_refused(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    assert await code_of(service(uow, directory).invite(ORG_ADMIN, NEW, [])) is (
        ErrorCode.INVALID_CONFIGURATION
    )


async def test_an_address_in_use_is_reported(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("agent", "demo", "demo")])

    code = await code_of(
        service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("agent", "demo", "demo")])
    )

    assert code is ErrorCode.STAFF_ADDRESS_IN_USE


async def test_without_a_directory_nothing_is_possible(uow: InMemoryUnitOfWork) -> None:
    unavailable = service(uow, None)
    switched_off = service(uow, FakeStaffDirectory(), DirectorySettings(False, P, 7))

    for candidate in (unavailable, switched_off):
        assert not candidate.available
        assert await code_of(candidate.invite(SUPER, NEW, [Grant("superuser")])) is (
            ErrorCode.STAFF_DIRECTORY_UNAVAILABLE
        )


async def test_changing_roles_replaces_only_values_in_scope(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).set_grants(ORG_ADMIN, "kc-both", [Grant("auditor", "demo")])

    assert directory.users["kc-both"].entitlements == {
        f"{P}:auditor:demo",
        f"{P}:org_admin:andere",
    }


async def test_an_organisation_admin_cannot_touch_someone_outside_the_scope(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    for call in (
        service(uow, directory).set_grants(ORG_ADMIN, "kc-other", [Grant("auditor", "demo")]),
        service(uow, directory).set_enabled(ORG_ADMIN, "kc-other", False),
        service(uow, directory).send_reset(ORG_ADMIN, "kc-other"),
    ):
        assert await code_of(call) is ErrorCode.STAFF_NOT_FOUND
    assert directory.users["kc-other"].enabled


async def test_a_person_who_also_works_elsewhere_is_not_disabled_by_one_organisation(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    assert (
        await code_of(service(uow, directory).set_enabled(ORG_ADMIN, "kc-both", False))
        is ErrorCode.NOT_PERMITTED
    )
    await service(uow, directory).set_enabled(SUPER, "kc-both", False)

    assert not directory.users["kc-both"].enabled


async def test_an_entitlement_of_another_installation_counts_as_working_elsewhere(
    uow: InMemoryUnitOfWork,
) -> None:
    directory = FakeStaffDirectory(
        [person("kc-foreign", f"{P}:agent:demo/demo", "other:agent:demo/demo")]
    )

    assert (
        await code_of(service(uow, directory).set_enabled(ORG_ADMIN, "kc-foreign", False))
        is ErrorCode.NOT_PERMITTED
    )
    assert directory.users["kc-foreign"].enabled


async def test_disabling_and_enabling_a_person_in_scope(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).set_enabled(ORG_ADMIN, "kc-mine", False)
    assert not directory.users["kc-mine"].enabled

    await service(uow, directory).set_enabled(ORG_ADMIN, "kc-mine", True)
    assert directory.users["kc-mine"].enabled
    assert [row[3] for row in audit_rows(uow)] == ["directory.disabled", "directory.enabled"]


async def test_a_password_reset_mails_the_link(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await service(uow, directory).send_reset(ORG_ADMIN, "kc-mine")

    assert directory.mails == [("kc-mine", {StaffAction.UPDATE_PASSWORD}, 7 * 86400)]
    assert audit_rows(uow)[0][1] == "staff.reset_password"


async def test_pending_lists_invited_people_in_scope_who_never_logged_in(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    mine = await service(uow, directory).pending(ORG_ADMIN)
    everyone = await service(uow, directory).pending(SUPER)
    outsider = await service(uow, directory).pending(OUTSIDER)

    assert sorted(p.user.id for p in mine) == ["kc-both", "kc-mine"]
    assert sorted(p.user.id for p in everyone) == ["kc-both", "kc-mine", "kc-other"]
    assert sorted(p.user.id for p in outsider) == ["kc-both", "kc-other"]
    assert [g.key for g in next(p for p in mine if p.user.id == "kc-both").grants] == [
        "org_admin:demo"
    ]


async def test_a_provider_that_does_not_answer_is_one_error(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    directory.fail = "unreachable"

    assert await code_of(service(uow, directory).set_enabled(SUPER, "kc-mine", False)) is (
        ErrorCode.STAFF_DIRECTORY_UNAVAILABLE
    )


async def test_a_mail_the_provider_cannot_send_is_reported(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    directory.fail = "mail"

    assert await code_of(service(uow, directory).send_reset(SUPER, "kc-mine")) is (
        ErrorCode.STAFF_MAIL_FAILED
    )


async def test_a_superuser_who_also_works_here_is_the_superusers_alone(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    directory.users["kc-root"] = person("kc-root", f"{P}:superuser", f"{P}:org_admin:demo")

    assert "kc-root" not in [p.user.id for p in await service(uow, directory).pending(ORG_ADMIN)]
    for call in (
        service(uow, directory).set_grants(ORG_ADMIN, "kc-root", []),
        service(uow, directory).send_reset(ORG_ADMIN, "kc-root"),
        service(uow, directory).set_enabled(ORG_ADMIN, "kc-root", False),
    ):
        assert await code_of(call) is ErrorCode.STAFF_NOT_FOUND
    assert "kc-root" in [p.user.id for p in await service(uow, directory).pending(SUPER)]


async def test_nobody_changes_themselves(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    directory.users["o-1"] = person("o-1", f"{P}:org_admin:demo")

    assert await code_of(service(uow, directory).set_enabled(ORG_ADMIN, "o-1", False)) is (
        ErrorCode.NOT_PERMITTED
    )
    assert await code_of(service(uow, directory).set_grants(ORG_ADMIN, "o-1", [])) is (
        ErrorCode.NOT_PERMITTED
    )


async def test_the_state_says_why_staff_cannot_be_managed(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """ADR 0106 point 3: one state for the Staff screen and System status."""
    off = DirectorySettings(enabled=False, prefix=P, invite_expiry_days=7)
    incomplete = StaffDirectoryService(
        uow,
        FixedClock(NOW),
        AdminService(uow, FixedClock(NOW)),
        None,
        lambda: SETTINGS,
        ("KEYCLOAK_DIRECTORY_CLIENT_SECRET",),
    )

    assert await service(uow, None).state() is DirectoryState.ABSENT
    assert await incomplete.state() is DirectoryState.INCOMPLETE
    assert incomplete.missing == ("KEYCLOAK_DIRECTORY_CLIENT_SECRET",)
    assert await service(uow, directory, off).state() is DirectoryState.SWITCHED_OFF
    assert await service(uow, directory).state() is DirectoryState.CONNECTED
    directory.fail = "failed"
    assert await service(uow, directory).state() is DirectoryState.UNREACHABLE


def test_a_working_directory_lacks_nothing(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    clock = FixedClock(NOW)
    present = StaffDirectoryService(
        uow, clock, AdminService(uow, clock), directory, lambda: SETTINGS, ("KEYCLOAK_ADMIN_URL",)
    )

    assert present.missing == ()


def _created(directory: FakeStaffDirectory) -> DirectoryUser:
    return next(u for u in directory.users.values() if u.email == NEW.email)


async def test_the_user_name_is_first_last_under_the_organisation(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """ADR 0106 points 5 and 8: an organisation admin's invitation gets the own label."""
    await service(uow, directory).invite(ORG_ADMIN, NEW, [Grant("agent", "demo", "demo")])

    assert _created(directory).username == "nina.nieuw@demo.openplanner.internal"


async def test_a_superuser_gets_a_name_directly_under_the_suffix(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    suffix = DirectorySettings(True, P, 7, "staff.example.nl")

    await service(uow, directory, suffix).invite(SUPER, NEW, [Grant("superuser")])

    assert _created(directory).username == "nina.nieuw@staff.example.nl"


async def test_a_typed_local_part_is_used_and_checked(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    grants = [Grant("agent", "demo", "demo")]

    invalid = await code_of(service(uow, directory).invite(ORG_ADMIN, NEW, grants, "Nina N"))
    await service(uow, directory).invite(ORG_ADMIN, NEW, grants, "nnieuw")

    assert invalid is ErrorCode.STAFF_USER_NAME_INVALID
    assert _created(directory).username == "nnieuw@demo.openplanner.internal"


async def test_a_taken_proposal_is_numbered_a_taken_typed_name_refused(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    grants = [Grant("agent", "demo", "demo")]
    directory.users["kc-x"] = DirectoryUser(
        "kc-x", "nina.nieuw@demo.openplanner.internal", "x@example.test", "N", "N"
    )

    taken = await code_of(service(uow, directory).invite(ORG_ADMIN, NEW, grants, "nina.nieuw"))
    await service(uow, directory).invite(ORG_ADMIN, NEW, grants)

    assert taken is ErrorCode.STAFF_USER_NAME_IN_USE
    assert _created(directory).username == "nina.nieuw-2@demo.openplanner.internal"


def _staff_manager_without_bookings() -> Principal:
    """An admin of ``demo`` whose custom role holds staff.manage and staff.view, no bookings."""
    role = CustomRole(
        7,
        Role.ORG_ADMIN,
        frozenset({Permission.STAFF_MANAGE, Permission.STAFF_VIEW}),
        "staff-manager",
        "Personeelsbeheer",
        "Staff manager",
    )
    return Principal("c-1", "C", frozenset({Grant(role.key, "demo")}), frozenset({role}))


async def test_a_role_cannot_hand_out_more_than_it_holds(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    # Release audit v0.4.0 P1: staff.manage alone must not mint an organisation admin, who
    # can see the participants' data the caller may not.
    caller = _staff_manager_without_bookings()

    code = await code_of(service(uow, directory).invite(caller, NEW, [Grant("org_admin", "demo")]))

    assert code is ErrorCode.STAFF_GRANT_REFUSED
    assert not any(u.email == NEW.email for u in directory.users.values())


async def test_an_organisation_admin_still_grants_the_roles_below_their_own(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    for role, group in (("org_admin", None), ("group_admin", "demo"), ("auditor", None)):
        grant = Grant(role, "demo", group)
        await service(uow, directory).invite(
            ORG_ADMIN, NewStaffMember(f"{role}@example.test", "A", "B"), [grant]
        )

    assert {u.email for u in directory.users.values()} >= {
        "org_admin@example.test",
        "group_admin@example.test",
        "auditor@example.test",
    }


async def test_organisation_wide_grants_need_the_group_rights_they_carry(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    # Release audit v0.4.0, third run, P1: a role with every organisation-level permission but
    # none of the group-level ones must not mint an organisation admin, who holds those in
    # every group of the organisation.
    organisation_only = frozenset(
        p for p in MATRIX[Role.ORG_ADMIN] if LEVELS[p] is not Level.GROUP
    ) | {Permission.STAFF_MANAGE}
    role = CustomRole(8, Role.ORG_ADMIN, organisation_only, "org-without-groups", "Org", "Org")
    caller = Principal("c-2", "C", frozenset({Grant(role.key, "demo")}), frozenset({role}))

    refused = await code_of(
        service(uow, directory).invite(caller, NEW, [Grant("org_admin", "demo")])
    )

    assert refused is ErrorCode.STAFF_GRANT_REFUSED


# The suffix that was replaced (ADR 0106 point 10).

OLD_SUFFIX = "oud.internal"


async def _retire(uow: InMemoryUnitOfWork, *suffixes: str) -> None:
    async with uow.locked() as tx:
        for suffix in suffixes:
            await tx.retire_login_suffix(suffix, NOW)


async def test_the_accounts_that_still_carry_a_retired_suffix_are_counted(
    uow: InMemoryUnitOfWork,
) -> None:
    directory = FakeStaffDirectory(
        [
            directory_user("kc-1", username="jan@demo.oud.internal"),
            directory_user("kc-2", username="els@oud.internal"),
            directory_user("kc-3", username="kim@demo.openplanner.internal"),
            directory_user(
                "kc-4", username="nina@example.test"
            ),  # a legacy name: the e-mail address
        ]
    )
    await _retire(uow, OLD_SUFFIX)

    found = await service(uow, directory).retired_suffixes()

    assert [(r.suffix, r.since, r.accounts) for r in found] == [(OLD_SUFFIX, NOW, 2)]


async def test_without_a_working_directory_the_count_is_unknown_not_zero(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    await _retire(uow, OLD_SUFFIX)

    assert [r.accounts for r in await service(uow, None).retired_suffixes()] == [None]
    directory.fail = "unavailable"
    assert [r.accounts for r in await service(uow, directory).retired_suffixes()] == [None]
    assert await service(uow, directory).release_unused_suffixes() == 0
    assert list(uow.state.retired_suffixes) == [OLD_SUFFIX]


async def test_an_unexpected_listing_error_is_an_unknown_count_and_releases_nothing(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    async def broken() -> list[DirectoryUser]:
        raise ValueError("a response nobody expected")

    directory.list_users = broken  # type: ignore[method-assign]
    await _retire(uow, OLD_SUFFIX)

    assert [r.accounts for r in await service(uow, directory).retired_suffixes()] == [None]
    assert await service(uow, directory).release_unused_suffixes() == 0
    assert list(uow.state.retired_suffixes) == [OLD_SUFFIX]


async def test_a_suffix_nobody_carries_any_more_is_released(uow: InMemoryUnitOfWork) -> None:
    directory = FakeStaffDirectory([directory_user("kc-1", username="jan@demo.oud.internal")])
    await _retire(uow, OLD_SUFFIX, "ouder.internal")

    released = await service(uow, directory).release_unused_suffixes()

    assert released == 1
    assert list(uow.state.retired_suffixes) == [OLD_SUFFIX]


async def test_the_settings_of_the_directory_name_the_current_suffix(
    uow: InMemoryUnitOfWork,
) -> None:
    # A name under the current suffix is never counted against a retired parent of it.
    settings = DirectorySettings(
        enabled=True, prefix=P, invite_expiry_days=7, login_suffix="staff.oud.internal"
    )
    directory = FakeStaffDirectory([directory_user("kc-1", username="jan@demo.staff.oud.internal")])
    await _retire(uow, OLD_SUFFIX)

    found = await service(uow, directory, settings).retired_suffixes()

    assert [r.accounts for r in found] == [0]


async def test_a_changed_address_is_unconfirmed_and_the_person_is_mailed_to_confirm_it(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    logged_in(uow, "kc-mine")

    done = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", " new@x.test ")

    assert done is AddressChange.CHANGED

    changed = directory.users["kc-mine"]
    assert (changed.email, changed.email_verified) == ("new@x.test", False)
    assert changed.username == "kc-mine@x.test"
    assert directory.mails == [("kc-mine", CONFIRM, 7 * 86400)]
    [(actor, action, _, detail, _)] = audit_rows(uow)
    assert (actor, action, detail) == ("o-1", "staff.manage", "directory.email_changed:kc-mine")
    assert "x.test" not in repr(uow.state.audit)


async def test_an_invited_person_gets_the_invitation_again_on_the_new_address(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """Someone who never logged in has no password yet: a confirmation alone would not help."""
    await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")

    assert directory.mails == [("kc-mine", CONFIRM, 7 * 86400)]


async def test_the_address_a_person_already_has_changes_nothing(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    done = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "KC-mine@x.test ")

    assert done is AddressChange.UNCHANGED
    assert directory.users["kc-mine"].email_verified
    assert (directory.mails, audit_rows(uow)) == ([], [])


@pytest.mark.parametrize("address", ["", "new", "new@", "new@x", "a b@x.test", "a@b@x.test"])
async def test_an_address_that_is_none_is_refused_at_its_field(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, address: str
) -> None:
    with pytest.raises(DomainError) as caught:
        await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", address)

    assert (caught.value.code, caught.value.field) == (ErrorCode.INVALID_CONFIGURATION, "email")
    assert directory.users["kc-mine"].email == "kc-mine@x.test"


async def test_an_address_someone_else_has_is_in_use(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    code = await code_of(service(uow, directory).set_email(SUPER, "kc-mine", "kc-other@x.test"))

    assert code is ErrorCode.STAFF_ADDRESS_IN_USE
    assert (directory.mails, audit_rows(uow)) == ([], [])


async def test_the_address_of_someone_outside_the_scope_is_not_changed(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """Abuse case: an address is where the password reset goes, so it is the account."""
    directory.users["kc-root"] = person("kc-root", f"{P}:superuser", f"{P}:org_admin:demo")

    for subject, code in (
        ("kc-other", ErrorCode.STAFF_NOT_FOUND),
        ("kc-root", ErrorCode.STAFF_NOT_FOUND),
        ("kc-both", ErrorCode.NOT_PERMITTED),
    ):
        call = service(uow, directory).set_email(ORG_ADMIN, subject, "taken@x.test")
        assert await code_of(call) is code, subject
        assert directory.users[subject].email == f"{subject}@x.test"
    for who in (GROUP_ADMIN, AUDITOR):
        call = service(uow, directory).set_email(who, "kc-mine", "taken@x.test")
        assert await code_of(call) is ErrorCode.NOT_PERMITTED
    assert directory.mails == []


async def test_the_superuser_changes_the_address_of_someone_who_works_in_two_organisations(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    done = await service(uow, directory).set_email(SUPER, "kc-both", "new@x.test")

    assert done is AddressChange.CHANGED
    assert directory.users["kc-both"].email == "new@x.test"


async def test_an_admin_changes_the_own_address_also_when_working_elsewhere(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """An address gives no rights and the user name keeps working: nobody is locked out."""
    directory.users["o-1"] = person("o-1", f"{P}:org_admin:demo", f"{P}:agent:andere/andere-team")

    done = await service(uow, directory).set_email(ORG_ADMIN, "o-1", "new@x.test")

    assert done is AddressChange.CHANGED
    assert directory.users["o-1"].email == "new@x.test"


async def test_a_disabled_person_gets_no_mail(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    directory.users["kc-mine"] = person("kc-mine", f"{P}:agent:demo/demo", enabled=False)

    done = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")
    again = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")

    assert (done, again) == (AddressChange.CHANGED, AddressChange.UNCHANGED)
    assert directory.users["kc-mine"].email == "new@x.test"
    assert directory.mails == []


async def test_an_admin_does_not_change_the_address_of_someone_who_holds_more(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """Abuse case: with the address and a forgotten password an admin would be that person."""
    directory.users["kc-peer"] = person("kc-peer", f"{P}:org_admin:demo")
    lesser = _staff_manager_without_bookings()

    refused = await code_of(service(uow, directory).set_email(lesser, "kc-peer", "new@x.test"))
    done = await service(uow, directory).set_email(ORG_ADMIN, "kc-peer", "new@x.test")

    assert refused is ErrorCode.NOT_PERMITTED
    assert done is AddressChange.CHANGED
    assert [(e.actor, e.outcome.value, e.organisation, e.detail) for e in uow.state.audit] == [
        ("c-1", "denied", "demo", "directory.email_changed:kc-peer"),
        ("o-1", "success", "demo", "directory.email_changed:kc-peer"),
    ]


class _LenientDirectory(FakeStaffDirectory):
    """A provider that resolves ``./id`` and ``x/../id`` to ``id``, as a path would."""

    async def get_user(self, user_id: str) -> DirectoryUser | None:
        return await super().get_user(user_id.rsplit("/", 1)[-1])

    async def set_email(self, user_id: str, email: str) -> None:
        await super().set_email(user_id.rsplit("/", 1)[-1], email)


@pytest.mark.parametrize("spelling", ["./kc-both", "o-1/../kc-both"])
async def test_a_person_is_only_the_one_whose_id_was_asked_for(
    uow: InMemoryUnitOfWork, spelling: str
) -> None:
    """Abuse case: another spelling of an id must not pass as oneself or as a new person."""
    lenient = _LenientDirectory([person("kc-both", f"{P}:org_admin:demo", f"{P}:org_admin:andere")])

    for call in (
        service(uow, lenient).set_email(ORG_ADMIN, spelling, "new@x.test"),
        service(uow, lenient).set_enabled(ORG_ADMIN, spelling, False),
        service(uow, lenient).send_reset(ORG_ADMIN, spelling),
    ):
        assert await code_of(call) is ErrorCode.STAFF_NOT_FOUND
    assert lenient.users["kc-both"].email == "kc-both@x.test"
    assert lenient.mails == []


async def test_an_address_that_is_or_can_become_a_user_name_is_refused(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """The provider logs in by address too: the address would answer a colleague's login."""
    await _retire(uow, OLD_SUFFIX)
    # An account of before ADR 0106: its user name is an address, here no longer its own.
    directory.users["kc-old"] = DirectoryUser(
        "kc-old", "old@x.test", "now@x.test", "O", "L", True, frozenset({f"{P}:agent:demo/demo"})
    )
    agent = [Grant("agent", "demo", "demo")]

    async def refusal(address: str) -> tuple[ErrorCode, str | None]:
        with pytest.raises(DomainError) as caught:
            await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", address)
        return caught.value.code, caught.value.field

    assert await refusal("Old@x.test") == (ErrorCode.STAFF_ADDRESS_IN_USE, "email")
    for reserved in ("els@andere.openplanner.internal", f"els@demo.{OLD_SUFFIX}"):
        assert await refusal(reserved) == (ErrorCode.INVALID_CONFIGURATION, "email")
        new = NewStaffMember(reserved, "N", "N")
        invited = await code_of(service(uow, directory).invite(ORG_ADMIN, new, agent))
        assert invited is ErrorCode.INVALID_CONFIGURATION
    own = await service(uow, directory).set_email(ORG_ADMIN, "kc-old", "old@x.test")
    assert own is AddressChange.CHANGED


async def test_a_user_name_that_someone_holds_as_address_is_not_handed_out(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """The provider looks at addresses first: the name would answer that person's login."""
    # Set at the provider itself: the portal refuses such an address.
    directory.users["kc-mine"] = replace(
        directory.users["kc-mine"], email="nina.nieuw@demo.openplanner.internal"
    )
    agent = [Grant("agent", "demo", "demo")]

    await service(uow, directory).invite(
        ORG_ADMIN, NewStaffMember("nina@example.test", "Nina", "Nieuw"), agent
    )
    typed = await code_of(
        service(uow, directory).invite(
            ORG_ADMIN, NewStaffMember("n2@example.test", "N", "N"), agent, local_part="nina.nieuw"
        )
    )

    [invited] = [u for u in directory.users.values() if u.email == "nina@example.test"]
    assert invited.username == "nina.nieuw-2@demo.openplanner.internal"
    assert typed is ErrorCode.STAFF_USER_NAME_IN_USE


async def test_the_address_the_last_login_stored_is_emptied_with_the_change(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """The digest must not keep going to the old address until the next login."""
    logged_in(uow, "kc-mine")
    uow.state.staff["kc-mine"] = replace(
        uow.state.staff["kc-mine"], email="kc-mine@x.test", email_at=NOW
    )

    await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "KC-mine@x.test")
    kept = uow.state.staff["kc-mine"].email
    await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")

    member = uow.state.staff["kc-mine"]
    assert kept == "kc-mine@x.test"
    assert (member.email, member.email_at) == (None, None)


def _half_changed(uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, enabled: bool) -> None:
    """The provider holds the new address; the portal's own write failed, so the old one stays."""
    logged_in(uow, "kc-mine")
    uow.state.staff["kc-mine"] = replace(
        uow.state.staff["kc-mine"], email="old@x.test", email_at=NOW
    )
    directory.users["kc-mine"] = replace(
        directory.users["kc-mine"], email="new@x.test", email_verified=False, enabled=enabled
    )


@pytest.mark.parametrize("enabled", [True, False])
async def test_asking_again_finishes_a_change_whose_own_half_failed(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, enabled: bool
) -> None:
    """The stored address is emptied and the change audited, together; then the link goes out."""
    _half_changed(uow, directory, enabled)

    done = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")
    again = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")

    member = uow.state.staff["kc-mine"]
    assert (member.email, member.email_at) == (None, None)
    assert done is AddressChange.CHANGED
    assert again is (AddressChange.LINK_SENT if enabled else AddressChange.UNCHANGED)
    assert len(directory.mails) == (2 if enabled else 0)
    assert [row[3] for row in audit_rows(uow)] == [
        "directory.email_changed:kc-mine",
        *(["directory.email_link_sent:kc-mine"] if enabled else []),
    ]


async def test_a_change_is_finished_before_the_link_is_mailed(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """A provider that cannot mail does not keep the digest going to the old address."""
    _half_changed(uow, directory, enabled=True)
    directory.mail_fails = True

    code = await code_of(service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test"))

    assert code is ErrorCode.STAFF_MAIL_FAILED
    assert uow.state.staff["kc-mine"].email is None
    assert [row[3] for row in audit_rows(uow)] == ["directory.email_changed:kc-mine"]


async def test_an_emptied_address_always_has_its_audit_event(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One transaction: when the audit event cannot be written, the stored address stays."""
    logged_in(uow, "kc-mine")
    uow.state.staff["kc-mine"] = replace(
        uow.state.staff["kc-mine"], email="old@x.test", email_at=NOW
    )

    written = InMemoryTransaction.add_audit_event

    async def broken(self: InMemoryTransaction, event: AuditEvent) -> None:
        if event.detail.startswith("directory.email_changed"):
            raise RuntimeError("audit down")
        await written(self, event)

    monkeypatch.setattr(InMemoryTransaction, "add_audit_event", broken)
    with pytest.raises(RuntimeError):
        await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")

    assert directory.users["kc-mine"].email == "new@x.test"
    assert uow.state.staff["kc-mine"].email == "old@x.test"


async def test_a_refused_disabling_is_audited_like_a_refused_address(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    code = await code_of(service(uow, directory).set_enabled(ORG_ADMIN, "kc-both", False))

    assert code is ErrorCode.NOT_PERMITTED
    assert [(e.actor, e.outcome.value, e.organisation, e.detail) for e in uow.state.audit] == [
        ("o-1", "denied", "demo", "directory.disabled:kc-both")
    ]


async def test_asking_for_the_unconfirmed_address_again_sends_the_link_again(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    """The way out after a mail that could not be sent: the provider is not written again."""
    logged_in(uow, "kc-mine")
    directory.mail_fails = True
    await code_of(service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test"))
    directory.mail_fails = False

    done = await service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test")

    assert done is AddressChange.LINK_SENT
    assert directory.mails == [("kc-mine", CONFIRM, 7 * 86400)]
    assert [row[3] for row in audit_rows(uow)] == [
        "directory.email_changed:kc-mine",
        "directory.email_link_sent:kc-mine",
    ]


async def test_an_invitation_needs_an_address(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    new = NewStaffMember("nina.example.test", "Nina", "Nieuw")

    with pytest.raises(DomainError) as caught:
        await service(uow, directory).invite(ORG_ADMIN, new, [Grant("agent", "demo", "demo")])

    assert (caught.value.code, caught.value.field) == (ErrorCode.INVALID_CONFIGURATION, "email")
    assert len(directory.users) == 3


async def test_a_confirmation_that_cannot_be_sent_is_reported_after_the_change(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    directory.mail_fails = True

    code = await code_of(service(uow, directory).set_email(ORG_ADMIN, "kc-mine", "new@x.test"))

    assert code is ErrorCode.STAFF_MAIL_FAILED
    assert directory.users["kc-mine"].email == "new@x.test"
    assert [row[3] for row in audit_rows(uow)] == ["directory.email_changed:kc-mine"]


# ---- the operations client's first administrator (ADR 0159) ----

CLIENT = "opc_installation-operations"


@pytest.fixture
async def acme(uow: InMemoryUnitOfWork) -> str:
    """An organisation nobody has used yet."""
    uow.state.next_id = 100  # past the ids of the seeded organisations
    async with uow.locked() as tx:
        return (await tx.add_organisation(Organisation(0, "Acme", "acme", "nl"))).slug


async def test_the_first_administrator_of_an_empty_organisation_is_invited_once(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, acme: str
) -> None:
    staff = service(uow, directory)

    assert await staff.administrator_state(acme) is AdministratorState.NONE
    for _ in range(2):
        state = await staff.first_administrator(CLIENT, acme, NEW)
        assert state is AdministratorState.INVITED

    assert directory.users["kc-1"].entitlements == {f"{P}:org_admin:acme"}
    assert len(directory.mails) == 1
    [(actor, action, _, detail, _)] = audit_rows(uow)
    assert (actor, action) == (CLIENT, "organisations:manage")
    assert detail == "directory.created:org_admin:acme"
    assert "nina" not in repr(uow.state.audit).lower()


async def test_resend_mails_again_until_the_first_login(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, acme: str
) -> None:
    staff = service(uow, directory)
    await staff.first_administrator(CLIENT, acme, NEW)
    await staff.first_administrator(CLIENT, acme, NEW, resend=True)
    assert len(directory.mails) == 2

    logged_in(uow, "kc-1")

    state = await staff.first_administrator(CLIENT, acme, NEW, resend=True)
    assert state is AdministratorState.ACTIVE
    assert len(directory.mails) == 2


async def test_a_second_administrator_is_the_organisations_own_business(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, acme: str
) -> None:
    staff = service(uow, directory)
    await staff.first_administrator(CLIENT, acme, NEW)

    second = replace(NEW, email="other@example.test")
    refused = await code_of(staff.first_administrator(CLIENT, acme, second))

    assert refused is ErrorCode.ORGANISATION_IN_USE
    assert "kc-2" not in directory.users


@pytest.mark.parametrize("sign", ["team", "directory", "login"])
async def test_an_organisation_in_use_gets_no_administrator_from_outside(
    uow: InMemoryUnitOfWork, acme: str, sign: str
) -> None:
    """Each sign of use is enough by itself; the refusal is in the audit log."""
    organisation, people = acme, []
    if sign == "team":
        organisation = "demo"
    elif sign == "directory":
        people = [person("kc-there", f"{P}:org_admin:{acme}")]
    else:
        membership = frozenset({Membership("org_admin", acme, None)})
        member = StaffMember("other-idp", "A", frozenset(), frozenset(), NOW, NOW, NOW)
        uow.state.staff["other-idp"] = replace(member, memberships=membership)
    directory = FakeStaffDirectory(people)

    call = service(uow, directory).first_administrator(CLIENT, organisation, NEW)

    assert await code_of(call) is ErrorCode.ORGANISATION_IN_USE
    assert directory.mails == []
    assert [(e.actor, e.outcome, e.reason, e.organisation) for e in uow.state.audit] == [
        (CLIENT, Outcome.DENIED, "organisation_in_use", organisation)
    ]


async def test_two_calls_at_once_leave_one_administrator(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory, acme: str
) -> None:
    staff = service(uow, directory)
    listed = directory.list_users

    async def slowly() -> list[DirectoryUser]:
        found = await listed()
        await asyncio.sleep(0)
        return found

    directory.list_users = slowly  # type: ignore[method-assign]
    second = replace(NEW, email="other@example.test")

    results = await asyncio.gather(
        staff.first_administrator(CLIENT, acme, NEW),
        staff.first_administrator(CLIENT, acme, second),
        return_exceptions=True,
    )

    assert sum(isinstance(r, DomainError) for r in results) == 1
    assert [u for u in directory.users.values() if f"{P}:org_admin:acme" in u.entitlements] == [
        directory.users["kc-1"]
    ]


async def test_an_attempt_that_stopped_before_the_mail_is_finished_by_resend(
    uow: InMemoryUnitOfWork, acme: str
) -> None:
    """The account has its rights from the start, so a repeat finds it as the administrator."""
    made = replace(directory_user("kc-made", f"{P}:org_admin:acme"), email=NEW.email)
    directory = FakeStaffDirectory([made])

    state = await service(uow, directory).first_administrator(CLIENT, acme, NEW, resend=True)

    assert state is AdministratorState.INVITED
    assert list(directory.users) == ["kc-made"]
    assert len(directory.mails) == 1


@pytest.mark.parametrize("case", ["rights", "disabled", "logged_in", "unused"])
async def test_an_account_that_exists_is_never_taken_over(
    uow: InMemoryUnitOfWork, acme: str, case: str
) -> None:
    values = (f"{P}:org_admin:andere",) if case == "rights" else ()
    user = directory_user("kc-used", *values, enabled=case != "disabled")
    directory = FakeStaffDirectory([replace(user, email=NEW.email)])
    if case == "logged_in":
        logged_in(uow, "kc-used")

    refused = await code_of(service(uow, directory).first_administrator(CLIENT, acme, NEW))

    assert refused is ErrorCode.STAFF_ADDRESS_IN_USE
    assert directory.users["kc-used"].entitlements == frozenset(values)


async def test_without_a_directory_nobody_is_invited(uow: InMemoryUnitOfWork, acme: str) -> None:
    staff = service(uow, None)

    refused = await code_of(staff.first_administrator(CLIENT, acme, NEW))

    assert refused is ErrorCode.STAFF_DIRECTORY_UNAVAILABLE
    assert await staff.administrator_state(acme) is None


async def test_an_unknown_organisation_gets_no_administrator(
    uow: InMemoryUnitOfWork, directory: FakeStaffDirectory
) -> None:
    refused = await code_of(service(uow, directory).first_administrator(CLIENT, "nowhere", NEW))

    assert refused is ErrorCode.ORGANISATION_NOT_FOUND
    assert directory.mails == []
