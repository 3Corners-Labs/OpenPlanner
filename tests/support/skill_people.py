"""Builders for the skill service tests of ADR 0121: the service itself and people in it."""

from app.domain.admin import AdminService
from app.domain.skill_service import SkillService
from app.domain.staff import Membership, StaffMember
from tests.fakes import clock as fake_clock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import NOW


def make_skill_service(uow: InMemoryUnitOfWork, limit: int = 3) -> SkillService:
    """Return a ``SkillService`` on ``uow`` with the fixed clock and a skill limit of ``limit``."""
    clock = fake_clock.FixedClock(NOW)
    return SkillService(uow, clock, AdminService(uow, clock), lambda: limit)


async def person(uow: InMemoryUnitOfWork, subject: str, *slugs: str) -> int:
    """Store a staff member who is an organisation admin of each of ``slugs``; return their id."""
    async with uow.locked() as tx:
        await tx.save_staff(
            StaffMember(
                subject,
                "Staff",
                frozenset(),
                frozenset({Membership("org_admin", slug) for slug in slugs}),
                NOW,
                NOW,
                NOW,
            )
        )
        member = await tx.get_staff(subject)
    assert member is not None
    assert member.id is not None
    return member.id
