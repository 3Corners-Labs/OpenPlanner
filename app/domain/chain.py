"""The chain from skill and pool through flow to the contact center (ADR 0121 step 4d).

An organisation sets up who can do the work (skills, capacity pools), what is asked of them (a
service's flows, with the skills a flow or a subject needs) and where the work goes (the own queue
or the contact center, with the routing value and the skill codes the platform's flow reads). One
screen per piece is right for editing; this module reads the pieces together so one page can show
the whole chain.

It describes and never prescribes (product owner, 2026-12-20): how an organisation, team or service
sets up its flows and mappings is its own choice. A hint is only said where the set-up is
incomplete or says nothing, never where it is merely unusual, and it names the same facts the
readiness checklist of a flow judges when the flow is activated.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.domain.capacity import CapacityPool
from app.domain.flow_readiness import missing_guarantees
from app.domain.scheduling import Group
from app.domain.service_flows import (
    DispatchKind,
    FlowRevision,
    FlowState,
    IntakeMode,
    InteractionKind,
    ServiceFlow,
)
from app.domain.skills import Skill


class HintKind(StrEnum):
    """What a flow's set-up leaves open; a stable code, never user-facing text."""

    SKILL_UNMAPPED = "skill_unmapped"
    """A flow that dispatches to the contact center needs a skill without a contact-center code."""
    POOL_LACKS_SKILL = "pool_lacks_skill"
    """The pool the flow draws on does not guarantee a skill the flow or a subject needs."""
    NO_POOL = "no_pool"
    """The flow names no pool, or one that is gone."""


@dataclass(frozen=True)
class ChainHint:
    """One open point of a flow.

    Attributes:
        kind: What is open.
        skill: The skill it is about, ``None`` for ``no_pool``.
    """

    kind: HintKind
    skill: Skill | None = None


@dataclass(frozen=True)
class ChainSubject:
    """A subject the flow offers and the skills it adds to the flow's own.

    Attributes:
        code: The subject's code.
        extra: The extra skills, by code; empty when the subject adds none.
        skill_codes: The contact-center codes sent for a booking about this subject: the flow's
            and the subject's skills together, only those that are mapped, sorted.
    """

    code: str
    extra: tuple[Skill, ...]
    skill_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChainSends:
    """What a flow that dispatches to the contact center puts in the task's flow variables.

    Attributes:
        skill_codes: ``openplannerSkills`` for a booking without a subject that adds skills: the
            mapped contact-center codes of the flow's skills, sorted. Every code is required at
            once (a booking needs all of them); empty means the variable is not sent.
        interaction: ``openplannerInteraction``, sent only for a kind other than video; ``None``
            when it is not sent.
    """

    skill_codes: tuple[str, ...]
    interaction: InteractionKind | None


@dataclass(frozen=True)
class ChainFlow:
    """One flow of a service in the chain.

    Attributes:
        code: The flow's code.
        labels: The flow's label per locale.
        state: Draft or active (an archived flow is not in the chain).
        legacy: Whether it is the wrapper of a service that existed before flows.
        intake: How a participant reaches it: appointment, on demand or both.
        interaction: Video, telephone, in person or none; ``None`` while a draft leaves it open.
        dispatch: Own queue or contact center; ``None`` while a draft leaves it open.
        pool: The pool it draws on, ``None`` when it names none.
        requires: The skills every handler needs.
        subjects: The subjects it offers.
        hints: What is open.
        sends: What it puts in the contact center's flow variables, ``None`` for the own queue.
    """

    code: str
    labels: Mapping[str, str]
    state: FlowState
    legacy: bool
    intake: tuple[IntakeMode, ...]
    interaction: InteractionKind | None
    dispatch: DispatchKind | None
    pool: CapacityPool | None
    requires: tuple[Skill, ...]
    subjects: tuple[ChainSubject, ...]
    hints: tuple[ChainHint, ...]
    sends: ChainSends | None = None


@dataclass(frozen=True)
class ChainMapping:
    """One routing variable a service maps a source to (ADR 0081 point 5).

    Attributes:
        source: ``subject`` or the key of a routing attribute.
        name: The variable the contact center's flow reads.
        values: The value sent per code of the source.
    """

    source: str
    name: str
    values: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ChainService:
    """A service with its flows.

    Attributes:
        name: The service's name.
        slug: The service's slug.
        routing_value: What the contact center's flow routes on (``openplannerGroup``): the
            configured value, or the slug.
        flows: The flows not archived, by code.
        mappings: The routing variables the service maps subjects and attributes to.
    """

    name: str
    slug: str
    routing_value: str
    flows: tuple[ChainFlow, ...]
    mappings: tuple[ChainMapping, ...] = ()


@dataclass(frozen=True)
class Chain:
    """The chain of an organisation as far as the viewer sees it.

    Attributes:
        services: The services with their flows.
        free_skills: Skills not archived that no flow in the chain needs.
        free_pools: Pools not archived that no flow in the chain draws on.
    """

    services: tuple[ChainService, ...]
    free_skills: tuple[Skill, ...]
    free_pools: tuple[CapacityPool, ...]


def _by_code(skills: Iterable[Skill]) -> tuple[Skill, ...]:
    """Return ``skills`` ordered by code."""
    return tuple(sorted(skills, key=lambda skill: skill.code))


def _named(ids: Iterable[int], skills: Mapping[int, Skill]) -> tuple[Skill, ...]:
    """Return the skills among ``ids`` that the catalogue knows, by code."""
    return _by_code(skills[i] for i in ids if i in skills)


def _mapped(skills: Iterable[Skill]) -> tuple[str, ...]:
    """Return the contact-center codes of the mapped skills among ``skills``, sorted, once each."""
    return tuple(sorted({s.contact_center_code for s in skills if s.contact_center_code}))


def _sends(revision: FlowRevision, base: tuple[Skill, ...]) -> ChainSends | None:
    """Return what ``revision`` sends the contact center, ``None`` for any other dispatch."""
    if revision.dispatch is not DispatchKind.CONTACT_CENTER:
        return None
    kind = revision.interaction_kind
    return ChainSends(_mapped(base), None if kind in (None, InteractionKind.VIDEO) else kind)


def _subject(
    code: str, extra: Iterable[int], base: tuple[Skill, ...], skills: Mapping[int, Skill]
) -> ChainSubject:
    """Return the subject ``code`` with the skills it adds to ``base`` and the codes sent for it."""
    added = _named(extra, skills)
    return ChainSubject(code, added, _mapped((*base, *added)))


def _hints(
    revision: FlowRevision, pool: CapacityPool | None, skills: Mapping[int, Skill]
) -> tuple[ChainHint, ...]:
    """Return what ``revision`` leaves open, by kind and skill code.

    A missing pool and a missing contact-center code are independent open points, so a flow
    without a pool still names its unmapped skills.
    """
    found = (
        [ChainHint(HintKind.NO_POOL)]
        if pool is None
        else [
            ChainHint(HintKind.POOL_LACKS_SKILL, skill)
            for skill in _named(missing_guarantees(revision, pool), skills)
        ]
    )
    if revision.dispatch is DispatchKind.CONTACT_CENTER:
        found += [
            ChainHint(HintKind.SKILL_UNMAPPED, skill)
            for skill in _named(revision.all_skill_ids, skills)
            if skill.contact_center_code is None
        ]
    return tuple(found)


def _chain_flow(
    flow: ServiceFlow, pools: Mapping[int | None, CapacityPool], skills: Mapping[int, Skill]
) -> ChainFlow:
    """Return ``flow`` as the chain shows it: its published revision, else its draft."""
    revision = flow.listed
    pool = pools.get(revision.capacity_pool_id)
    base = _named(revision.required_skill_ids, skills)
    return ChainFlow(
        flow.code,
        revision.labels,
        flow.state,
        flow.legacy,
        tuple(sorted(revision.intake_modes)),
        revision.interaction_kind,
        revision.dispatch,
        pool,
        base,
        tuple(
            _subject(code, extra, base, skills)
            for code, extra in sorted(revision.subject_skill_ids.items())
        ),
        _hints(revision, pool, skills),
        _sends(revision, base),
    )


def build_chain(
    services: Sequence[tuple[Group, Sequence[ServiceFlow]]],
    pools: Iterable[CapacityPool],
    skills: Mapping[int, Skill],
) -> Chain:
    """Return the chain of ``services`` (each with its flows), the organisation's pools and skills.

    Args:
        services: The services the viewer may see, in the order to show them, each with its flows.
        pools: The organisation's pools; an archived one can still be named by a flow.
        skills: The organisation's skills by id, archived ones too.
    """
    by_id: Mapping[int | None, CapacityPool] = {pool.id: pool for pool in pools}
    shown = tuple(
        ChainService(
            group.name,
            group.slug,
            group.routing_value,
            tuple(
                _chain_flow(flow, by_id, skills)
                for flow in sorted(flows, key=lambda f: f.code)
                if flow.state is not FlowState.ARCHIVED
            ),
            tuple(
                ChainMapping(source, variable.name, variable.values)
                for source, variable in group.routing.mapping
            ),
        )
        for group, flows in services
    )
    flows = [flow for service in shown for flow in service.flows]
    needed = {
        skill.id
        for flow in flows
        for skill in (
            *flow.requires,
            *(extra for subject in flow.subjects for extra in subject.extra),
        )
    }
    drawn = {flow.pool.id for flow in flows if flow.pool is not None}
    return Chain(
        shown,
        _by_code(s for s in skills.values() if not s.archived and s.id not in needed),
        tuple(
            sorted(
                (p for p in by_id.values() if p.archived_at is None and p.id not in drawn),
                key=lambda p: p.name,
            )
        ),
    )
