"""The chain from skill and pool through flow to the contact center (ADR 0121 step 4d)."""

from dataclasses import replace
from typing import Any

from app.domain.capacity import CapacityPool
from app.domain.chain import Chain, HintKind, build_chain
from app.domain.routing import GroupRouting, RouteVariable, Subject
from app.domain.scheduling import Group
from app.domain.service_flows import (
    DispatchKind,
    FlowState,
    IntakeMode,
    InteractionKind,
    ServiceFlow,
)
from app.domain.skills import Skill
from tests.support.domain import NOW, make_group, webex_routing
from tests.support.service_flows import flow, legacy, pool, revision

PASSPORT, GERMAN = 10, 11
SKILLS = {
    PASSPORT: replace(
        Skill(PASSPORT, 1, "passport", {"nl": "Paspoort", "en": "Passport"}),
        contact_center_code="pp",
    ),
    GERMAN: Skill(GERMAN, 1, "german", {"nl": "Duits", "en": "German"}),
}
POOL_ID = 1


def counted(guaranteed: frozenset[int] = frozenset()) -> CapacityPool:
    """Return the counted pool 1, with its id, guaranteeing ``guaranteed``."""
    return replace(pool(guaranteed=guaranteed), id=POOL_ID)


def active(**changes: Any) -> ServiceFlow:
    """Return an active flow of group 1 with a published revision."""
    return flow("advies", flow_id=7, current=revision(flow_id=7, published_at=NOW, **changes))


def chain_of(
    flows: list[ServiceFlow],
    *,
    group: Group | None = None,
    pools: list[CapacityPool] | None = None,
    skills: dict[int, Skill] | None = None,
) -> Chain:
    """Return the chain of one service with ``flows``."""
    return build_chain(
        [(group or make_group(), flows)],
        [counted()] if pools is None else pools,
        SKILLS if skills is None else skills,
    )


def test_a_flow_is_shown_with_its_pool_skills_and_what_it_asks_of_the_contact_center() -> None:
    chain = chain_of(
        [active(dispatch=DispatchKind.CONTACT_CENTER, required_skill_ids=frozenset({PASSPORT}))],
        pools=[counted(frozenset({PASSPORT}))],
    )

    (service,) = chain.services
    (shown,) = service.flows
    assert service.name == "Balie"
    assert shown.pool is not None
    assert shown.pool.name == "Loket"
    assert [s.code for s in shown.requires] == ["passport"]
    assert shown.hints == ()
    assert service.routing_value == "balie-2026"


def test_the_routing_value_is_the_configured_one() -> None:
    routing = webex_routing(routing_value="queue-7")

    chain = chain_of([active()], group=make_group(contact_center=routing))

    assert chain.services[0].routing_value == "queue-7"


def test_a_skill_without_a_contact_center_code_is_named_for_a_contact_center_flow_only() -> None:
    wanted = frozenset({GERMAN})
    guaranteed = [counted(wanted)]

    on_queue = chain_of([active(required_skill_ids=wanted)], pools=guaranteed)
    at_center = chain_of(
        [active(dispatch=DispatchKind.CONTACT_CENTER, required_skill_ids=wanted)], pools=guaranteed
    )

    assert on_queue.services[0].flows[0].hints == ()
    (hint,) = at_center.services[0].flows[0].hints
    assert (hint.kind, hint.skill and hint.skill.code) == (HintKind.SKILL_UNMAPPED, "german")


def test_a_skill_a_subject_adds_is_judged_too() -> None:
    chain = chain_of(
        [
            active(
                dispatch=DispatchKind.CONTACT_CENTER,
                subject_skill_ids={"renewal": frozenset({GERMAN})},
            )
        ],
        pools=[counted(frozenset({GERMAN}))],
    )

    (shown,) = chain.services[0].flows
    assert [(s.code, [k.code for k in s.extra]) for s in shown.subjects] == [
        ("renewal", ["german"])
    ]
    assert [h.kind for h in shown.hints] == [HintKind.SKILL_UNMAPPED]


def test_a_pool_that_does_not_guarantee_a_required_skill_is_named() -> None:
    chain = chain_of([active(required_skill_ids=frozenset({PASSPORT}))])

    (hint,) = chain.services[0].flows[0].hints
    assert (hint.kind, hint.skill and hint.skill.code) == (HintKind.POOL_LACKS_SKILL, "passport")


def test_a_flow_without_a_pool_says_so() -> None:
    chain = chain_of([active(capacity_pool_id=None)])

    shown = chain.services[0].flows[0]
    assert shown.pool is None
    assert [h.kind for h in shown.hints] == [HintKind.NO_POOL]


def test_an_archived_flow_is_left_out_and_a_draft_is_shown_as_such() -> None:
    drafting = flow("concept", state=FlowState.DRAFT, draft=revision(flow_id=None))
    archived = flow("oud", state=FlowState.ARCHIVED)

    chain = chain_of([active(), drafting, archived])

    shown = chain.services[0].flows
    assert [(f.code, f.state) for f in shown] == [
        ("advies", FlowState.ACTIVE),
        ("concept", FlowState.DRAFT),
    ]


def test_on_demand_intake_and_the_wrapper_of_an_existing_service_are_visible() -> None:
    wrapper = flow(
        "balie",
        flow_id=3,
        current=legacy(
            intake_modes=frozenset({IntakeMode.APPOINTMENT, IntakeMode.ON_DEMAND}),
            flow_id=3,
            published_at=NOW,
        ),
    )

    (shown,) = chain_of([wrapper]).services[0].flows

    assert shown.legacy
    assert shown.intake == (IntakeMode.APPOINTMENT, IntakeMode.ON_DEMAND)


def test_what_nothing_uses_is_listed_apart() -> None:
    other_pool = replace(pool(name="Reserve", code="reserve"), id=2)
    chain = chain_of(
        [active(required_skill_ids=frozenset({PASSPORT}))],
        pools=[counted(frozenset({PASSPORT})), other_pool],
    )

    assert [s.code for s in chain.free_skills] == ["german"]
    assert [p.name for p in chain.free_pools] == ["Reserve"]


def test_an_archived_skill_never_counts_as_free() -> None:
    archived = replace(SKILLS[GERMAN], archived_at=NOW)

    chain = chain_of([active()], skills={PASSPORT: SKILLS[PASSPORT], GERMAN: archived})

    assert [s.code for s in chain.free_skills] == ["passport"]


def test_a_contact_center_flow_shows_the_skill_codes_it_sends_and_a_subject_adds_its_own() -> None:
    chain = chain_of(
        [
            active(
                dispatch=DispatchKind.CONTACT_CENTER,
                required_skill_ids=frozenset({PASSPORT}),
                subject_skill_ids={"renewal": frozenset({GERMAN})},
            )
        ],
        pools=[counted(frozenset({PASSPORT, GERMAN}))],
        skills={
            PASSPORT: SKILLS[PASSPORT],
            GERMAN: replace(SKILLS[GERMAN], contact_center_code="de"),
        },
    )

    (shown,) = chain.services[0].flows
    assert shown.sends is not None
    assert shown.sends.skill_codes == ("pp",)
    assert shown.subjects[0].skill_codes == ("de", "pp")


def test_the_interaction_is_sent_for_every_kind_but_video() -> None:
    def sent(kind: InteractionKind) -> InteractionKind | None:
        chain = chain_of([active(dispatch=DispatchKind.CONTACT_CENTER, interaction_kind=kind)])
        sends = chain.services[0].flows[0].sends
        assert sends is not None
        return sends.interaction

    assert sent(InteractionKind.VIDEO) is None
    assert sent(InteractionKind.TELEPHONE) is InteractionKind.TELEPHONE


def test_the_own_queue_sends_nothing_to_a_contact_center() -> None:
    assert chain_of([active()]).services[0].flows[0].sends is None


def test_the_routing_variables_a_service_maps_are_listed_with_their_values() -> None:
    routing = GroupRouting(
        subjects=(Subject("renewal", (("nl", "Verlengen"), ("en", "Renew"))),),
        mapping=(("subject", RouteVariable("topic", (("renewal", "ren"),))),),
    )

    chain = chain_of([active()], group=make_group(routing=routing))

    (mapping,) = chain.services[0].mappings
    assert (mapping.source, mapping.name, mapping.values) == (
        "subject",
        "topic",
        (("renewal", "ren"),),
    )


def test_a_flow_without_a_pool_still_names_its_unmapped_skills() -> None:
    chain = chain_of(
        [
            active(
                capacity_pool_id=None,
                dispatch=DispatchKind.CONTACT_CENTER,
                required_skill_ids=frozenset({GERMAN}),
            )
        ]
    )

    kinds = [h.kind for h in chain.services[0].flows[0].hints]
    assert kinds == [HintKind.NO_POOL, HintKind.SKILL_UNMAPPED]


def test_a_skill_the_flow_and_its_subject_both_need_is_sent_once() -> None:
    chain = chain_of(
        [
            active(
                dispatch=DispatchKind.CONTACT_CENTER,
                required_skill_ids=frozenset({PASSPORT}),
                subject_skill_ids={"renewal": frozenset({PASSPORT})},
            )
        ],
        pools=[counted(frozenset({PASSPORT}))],
    )

    assert chain.services[0].flows[0].subjects[0].skill_codes == ("pp",)
