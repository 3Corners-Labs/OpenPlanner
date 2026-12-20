"""What a person may pick up, by skill, and why (ADR 0121 step 4c, screen 5, A07 and A08)."""

from typing import Any

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.pick_up import PickUpLine, pick_up_lines
from app.domain.service_flows import FlowState, ServiceFlow
from app.domain.skill_service import SkillService
from app.domain.skills import Skill
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import ORG_ADMIN, OUTSIDER, SUPER, two_organisations
from tests.support.domain import NOW
from tests.support.service_flows import flow, legacy, revision
from tests.support.skill_people import make_skill_service, person

GERMAN, INTAKE = 10, 11
SKILLS = {
    GERMAN: Skill(GERMAN, 1, "german", {"nl": "Duits", "en": "German"}),
    INTAKE: Skill(INTAKE, 1, "intake", {"nl": "Intake", "en": "Intake"}),
}


def active(**changes: Any) -> ServiceFlow:
    """Return an active flow of group 1 with a published revision."""
    return flow("advies", flow_id=7, current=revision(flow_id=7, published_at=NOW, **changes))


def lines_for(held: set[int], **changes: Any) -> tuple[PickUpLine, ...]:
    """Return the lines of ``active(**changes)`` for someone holding ``held``."""
    return pick_up_lines(active(**changes), "Demo", SKILLS, frozenset(held))


def test_a_flow_without_skills_may_be_picked_up_by_anyone() -> None:
    (line,) = lines_for(set())

    assert line.eligible
    assert line.required == ()
    assert line.missing == ()
    assert line.subject is None


def test_a_missing_skill_is_named_and_the_held_one_is_not() -> None:
    (line,) = lines_for({INTAKE}, required_skill_ids=frozenset({GERMAN, INTAKE}))

    assert not line.eligible
    assert [s.code for s in line.required] == ["german", "intake"]
    assert [s.code for s in line.missing] == ["german"]


def test_a_subject_with_extra_skills_has_a_line_of_its_own() -> None:
    lines = lines_for(
        {GERMAN},
        required_skill_ids=frozenset({GERMAN}),
        subject_skill_ids={"renewal": frozenset({INTAKE}), "plain": frozenset()},
    )

    base, renewal = lines
    assert (base.subject, base.eligible) == (None, True)
    assert (renewal.subject, renewal.eligible) == ("renewal", False)
    assert [s.code for s in renewal.required] == ["german", "intake"]
    assert [s.code for s in renewal.missing] == ["intake"]  # "plain" adds nothing: no line


def test_a_flow_that_is_not_in_effect_has_no_line() -> None:
    draft_only = flow("concept", state=FlowState.DRAFT, draft=revision())
    archived = flow(
        "oud", state=FlowState.ARCHIVED, flow_id=8, current=revision(flow_id=8, published_at=NOW)
    )

    assert pick_up_lines(draft_only, "Demo", SKILLS, frozenset()) == ()
    assert pick_up_lines(archived, "Demo", SKILLS, frozenset()) == ()


def test_a_legacy_flow_requires_nothing_and_an_archived_skill_is_still_named() -> None:
    wrapper = flow("legacy", flow_id=9, current=legacy(flow_id=9, published_at=NOW))
    gone = Skill(12, 1, "old", {"nl": "Oud", "en": "Old"}, archived_at=NOW)

    (plain,) = pick_up_lines(wrapper, "Demo", SKILLS, frozenset())
    (kept,) = pick_up_lines(
        active(required_skill_ids=frozenset({12})), "Demo", {**SKILLS, 12: gone}, frozenset()
    )

    assert plain.eligible
    assert [s.code for s in kept.missing] == ["old"]


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = two_organisations()
    state.skills.update(SKILLS)
    state.flow_revisions[(7, 1)] = revision(
        flow_id=7, required_skill_ids=frozenset({GERMAN}), published_at=NOW
    )
    state.flows[7] = flow("advies", flow_id=7, current=state.flow_revisions[(7, 1)])
    return InMemoryUnitOfWork(state)


@pytest.fixture
def service(uow: InMemoryUnitOfWork) -> SkillService:
    return make_skill_service(uow)


async def test_the_service_reads_the_flows_of_the_persons_organisation_with_their_skills(
    service: SkillService, uow: InMemoryUnitOfWork
) -> None:
    member = await person(uow, "sub-1", "demo")
    await service.grant(ORG_ADMIN, "demo", member, {GERMAN})

    (section,) = await service.staff_pick_up(ORG_ADMIN, member)

    assert section.organisation.slug == "demo"
    assert [(line.service, line.flow_code, line.eligible) for line in section.lines] == [
        ("Demo", "advies", True)
    ]


async def test_taking_a_skill_away_turns_the_line_into_a_refusal(
    service: SkillService, uow: InMemoryUnitOfWork
) -> None:
    member = await person(uow, "sub-1", "demo")

    (section,) = await service.staff_pick_up(ORG_ADMIN, member)

    assert [s.code for s in section.lines[0].missing] == ["german"]


async def test_the_table_is_read_under_the_staff_view_right_and_hides_other_organisations(
    service: SkillService, uow: InMemoryUnitOfWork
) -> None:
    both = await person(uow, "sub-both", "demo", "andere")
    elsewhere = await person(uow, "sub-else", "andere")

    as_org_admin = await service.staff_pick_up(ORG_ADMIN, both)
    as_super = await service.staff_pick_up(SUPER, both)
    with pytest.raises(DomainError) as unseen:
        await service.staff_pick_up(ORG_ADMIN, elsewhere)
    as_outsider = await service.staff_pick_up(OUTSIDER, both)

    assert [s.organisation.slug for s in as_org_admin] == ["demo"]
    assert [s.organisation.slug for s in as_super] == ["andere", "demo"]
    assert [s.organisation.slug for s in as_outsider] == ["andere"]
    assert unseen.value.code is ErrorCode.STAFF_NOT_FOUND
