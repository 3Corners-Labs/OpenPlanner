"""The staff page's table "what this person may pick up, and why" (ADR 0121 step 4c).

``SkillService.staff_pick_up`` judges every flow in effect against the person's skills; this
module turns its rows into what the page prints: the flow's name in the viewer's language, the
required skills and, for a row the person may not take, the missing ones named. A refusal is said
in words, never by colour alone (accessibility rule, handover screen 6 point 3).
"""

from dataclasses import dataclass

from fastapi import Request

from app.admin.authz import skill_service
from app.admin.skill_inputs import raise_unknown
from app.domain.authorization import Principal
from app.domain.errors import DomainError
from app.domain.pick_up import PickUpLine
from app.domain.skills import Skill
from app.web.locale import RequestLocale


@dataclass(frozen=True)
class PickUpRow:
    """One row of the table, in the viewer's language.

    Attributes:
        service: The service's name.
        flow: The flow's name, or its code when it has no label in either language.
        subject: The subject code the row is about, or ``None`` for the flow as such.
        required: The labels of the required skills; empty when the work needs none.
        missing: The labels of the required skills the person lacks; empty when they may.
    """

    service: str
    flow: str
    subject: str | None
    required: tuple[str, ...]
    missing: tuple[str, ...]

    @property
    def eligible(self) -> bool:
        """Return whether the person may take this work by skill."""
        return not self.missing


@dataclass(frozen=True)
class PickUpSection:
    """The table of one organisation a person belongs to.

    Attributes:
        slug: The organisation's slug; the section's heading is named by it.
        name: The organisation's name.
        rows: The rows, by service, flow and subject; empty when it has no flow in effect.
    """

    slug: str
    name: str
    rows: tuple[PickUpRow, ...]


def _skill(skill: Skill, locale: str) -> str:
    """Return the skill's label in ``locale``, else its code."""
    return skill.labels.get(locale) or skill.code


def _row(line: PickUpLine, locale: str) -> PickUpRow:
    """Return ``line`` as the viewer reads it: flow name and skill labels in ``locale``."""
    name = line.labels.get(locale) or line.labels.get("nl") or line.flow_code
    return PickUpRow(
        line.service,
        name,
        line.subject,
        tuple(_skill(s, locale) for s in line.required),
        tuple(_skill(s, locale) for s in line.missing),
    )


async def pick_up_sections(
    request: Request, locale: RequestLocale, principal: Principal, member_id: int
) -> list[PickUpSection]:
    """Return the person's table per organisation, in the viewer's language.

    Raises:
        RejectedRequest: 404 for a person the viewer may not see.
    """
    try:
        found = await skill_service(request).staff_pick_up(principal, member_id)
    except DomainError as error:
        raise_unknown(error)
    return [
        PickUpSection(
            person.organisation.slug,
            person.organisation.name,
            tuple(_row(line, locale.code) for line in person.lines),
        )
        for person in found
    ]
