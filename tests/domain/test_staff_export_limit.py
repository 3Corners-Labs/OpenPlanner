"""The row limit of the staff export counts people first, then grants (ADR 0046 point 6)."""

import pytest

from app.domain.admin import AdminService
from app.domain.authorization import Role
from app.domain.csv_export import ExportLimits, ExportRefused
from app.domain.staff import Membership, StaffFilter, StaffMember
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import SUPER, two_organisations
from tests.support.domain import NOW


def _person(subject: str, *memberships: Membership) -> StaffMember:
    roles = frozenset(Role(m.role) for m in memberships)
    return StaffMember(subject, subject, roles, frozenset(memberships), NOW, NOW, NOW)


def _service(*people: StaffMember) -> AdminService:
    state = two_organisations()
    state.staff = {p.subject: p for p in people}
    return AdminService(InMemoryUnitOfWork(state), FixedClock(NOW))


async def test_one_person_with_two_grants_is_two_rows_against_the_limit() -> None:
    service = _service(
        _person("a", Membership("org_admin", "demo"), Membership("auditor", "acme")),
    )

    with pytest.raises(ExportRefused):
        await service.export_staff(SUPER, StaffFilter(), ExportLimits(max_rows=1))


async def test_a_file_that_fits_is_returned_whole() -> None:
    service = _service(
        _person("a", Membership("org_admin", "demo")),
        _person("b", Membership("auditor", "demo")),
    )

    members = await service.export_staff(SUPER, StaffFilter(), ExportLimits(max_rows=2))

    assert [m.subject for m in members] == ["a", "b"]


async def test_more_people_than_rows_is_refused_before_anyone_is_loaded() -> None:
    service = _service(
        _person("a", Membership("org_admin", "demo")),
        _person("b", Membership("auditor", "demo")),
    )
    loads: list[int] = []

    async def no_load(*_: object) -> list[StaffMember]:
        loads.append(1)
        return []

    service.staff = no_load  # type: ignore[method-assign]

    with pytest.raises(ExportRefused):
        await service.export_staff(SUPER, StaffFilter(), ExportLimits(max_rows=1))

    assert loads == []
