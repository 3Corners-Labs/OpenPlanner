"""What a person may pick up by skill, and why (ADR 0121 step 4c, screen 5 of the handover).

The staff page answers one question for an administrator: for each flow in effect, may this
person take its work, and if not, which skills are missing. It is the same judgement the claim
makes (``eligibility`` in ``app/domain/skills.py``) read for every flow instead of one booking:

    flow in effect ─► requirement_of(revision, subject)  (the flow's skills, plus a subject's)
    person         ─► held skills in the organisation
                   ─► missing_skills(required, held)      (what the claim's ``eligibility`` names)

Only the skill half is judged here. Whether the person may open the queue of a service at all is
the authorisation matrix's decision and is never inferred from a skill (ADR 0121 point 5). A draft
and an archived flow take no new work, so they have no line; the revision in effect is the
published one, as for a booking made now.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from app.domain.service_flows import FlowState, ServiceFlow, requirement_of
from app.domain.skills import Skill, missing_skills


@dataclass(frozen=True)
class PickUpLine:
    """One row of the table: a flow, perhaps for one subject, and whether the person may take it.

    Attributes:
        service: The name of the service the flow belongs to.
        flow_code: The flow's stable code.
        labels: The flow's label per locale.
        subject: The subject code the row is about, or ``None`` for the flow as such.
        required: The skills the work needs (the flow's, plus the subject's), by code.
        missing: The required skills the person does not hold, by code; empty when they may.
    """

    service: str
    flow_code: str
    labels: Mapping[str, str]
    subject: str | None
    required: tuple[Skill, ...]
    missing: tuple[Skill, ...]

    @property
    def eligible(self) -> bool:
        """Return whether the person holds every required skill."""
        return not self.missing


def pick_up_lines(
    flow: ServiceFlow,
    service: str,
    skills: Mapping[int, Skill],
    held: Collection[int],
) -> tuple[PickUpLine, ...]:
    """Return the rows of ``flow`` for someone holding ``held``: the flow, then each subject.

    A subject gets a row only when it adds skills to the flow's own requirement; a subject that
    adds none is the flow's row. A flow that is not active has no row.

    Args:
        flow: The flow; its published revision is the one judged.
        service: The service's name, shown in the table.
        skills: The organisation's skills by id, archived ones included, to name them.
        held: The skill ids the person holds in the organisation.
    """
    revision = flow.current
    if flow.state is not FlowState.ACTIVE or revision is None:
        return ()
    base = requirement_of(revision, None)
    rows: list[tuple[str | None, frozenset[int]]] = [(None, base)]
    for subject in sorted(revision.subject_skill_ids):
        required = requirement_of(revision, subject)
        if required != base:
            rows.append((subject, required))
    return tuple(
        PickUpLine(
            service,
            flow.code,
            revision.labels,
            subject,
            _named(required, skills),
            _named(missing_skills(required, held), skills),
        )
        for subject, required in rows
    )


def _named(ids: Collection[int], skills: Mapping[int, Skill]) -> tuple[Skill, ...]:
    """Return the skills ``ids`` by code; an id the catalogue does not know is left out."""
    return tuple(sorted((skills[i] for i in ids if i in skills), key=lambda s: s.code))
