"""The row limit of the staff export counts people first, then grants (ADR 0046 point 6)."""

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Outcome
from app.domain.authorization import Role, Scope
from app.domain.csv_export import ExportLimits, ExportRefused
from app.domain.staff import EXPORTED_EVENT, Membership, StaffFilter, StaffMember
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryTransaction, InMemoryUnitOfWork, State
from tests.support.admin import SUPER, two_organisations
from tests.support.domain import NOW


def _person(subject: str, *memberships: Membership) -> StaffMember:
    roles = frozenset(Role(m.role) for m in memberships)
    return StaffMember(subject, subject, roles, frozenset(memberships), NOW, NOW, NOW)


def _state(*people: StaffMember) -> State:
    state = two_organisations()
    state.staff = {p.subject: p for p in people}
    return state


def _service(*people: StaffMember) -> AdminService:
    return AdminService(InMemoryUnitOfWork(_state(*people)), FixedClock(NOW))


async def test_one_person_with_two_grants_is_two_rows_against_the_limit() -> None:
    service = _service(
        _person("a", Membership("org_admin", "demo"), Membership("auditor", "acme")),
    )

    with pytest.raises(ExportRefused):
        await service.export_staff(SUPER, StaffFilter(), ExportLimits(max_rows=1))


async def test_a_file_that_fits_is_returned_whole_from_one_snapshot() -> None:
    uow = InMemoryUnitOfWork(
        _state(
            _person("a", Membership("org_admin", "demo")),
            _person("b", Membership("auditor", "demo")),
        )
    )

    members = await AdminService(uow, FixedClock(NOW)).export_staff(
        SUPER, StaffFilter(), ExportLimits(max_rows=2)
    )

    assert [m.subject for m in members] == ["a", "b"]
    assert uow.reads == 1  # the count and the people come from the same read


async def test_more_people_than_rows_is_refused_before_anyone_is_loaded_and_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow = InMemoryUnitOfWork(
        _state(
            _person("a", Membership("org_admin", "demo")),
            _person("b", Membership("auditor", "demo")),
        )
    )
    loads: list[int] = []
    original = InMemoryTransaction.list_staff

    async def counting(
        self: InMemoryTransaction, scope: Scope, narrow: StaffFilter
    ) -> list[StaffMember]:
        loads.append(1)
        return await original(self, scope, narrow)

    monkeypatch.setattr(InMemoryTransaction, "list_staff", counting)

    with pytest.raises(ExportRefused):
        await AdminService(uow, FixedClock(NOW)).export_staff(
            SUPER, StaffFilter(), ExportLimits(max_rows=1)
        )

    assert loads == []
    assert [(e.action, e.outcome, e.reason) for e in uow.state.audit] == [
        (EXPORTED_EVENT, Outcome.FAILURE, "too_many_rows")
    ]
