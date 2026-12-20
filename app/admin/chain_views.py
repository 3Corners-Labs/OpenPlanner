"""The page "How it fits together" of an organisation, as the viewer reads it (ADR 0121 step 4d).

``SkillService.chain`` reads skills, pools and flows together; this module turns that into rows
with the names in the viewer's language. The page states facts: what a flow needs, which pool it
draws on, where it goes and what the contact center receives. A hint names an open point in words,
never by colour alone, and never says that a set-up is wrong.
"""

from dataclasses import dataclass

from app.admin.flow_views import DISPATCH_LABELS, INTAKE_LABELS, KIND_LABELS, STATE_LABELS
from app.domain.chain import Chain, ChainFlow, ChainHint, ChainService, HintKind
from app.domain.skills import Skill
from app.web.locale import RequestLocale

HINT_TEXTS: dict[HintKind, str] = {
    HintKind.SKILL_UNMAPPED: "admin.chain.hint.skill_unmapped",
    HintKind.POOL_LACKS_SKILL: "admin.chain.hint.pool_lacks_skill",
    HintKind.NO_POOL: "admin.chain.hint.no_pool",
}
"""The i18n key of each hint."""


@dataclass(frozen=True)
class SubjectRow:
    """A subject of a flow: its code, the skills it adds and the codes sent for it."""

    code: str
    extra: tuple[str, ...]
    sent: tuple[str, ...]


@dataclass(frozen=True)
class FlowRow:
    """One flow of a service in the viewer's language.

    Attributes:
        name: The flow's name, or its code when it has no label.
        code: The flow's code.
        state: Draft or active, in words.
        reached: How a participant reaches it, in words.
        pool: The pool's name, or empty.
        requires: The labels of the skills it needs.
        dispatch: Where the work goes, in words; empty while a draft leaves it open.
        contact_center: Whether the work goes to the contact center.
        sent: The contact-center codes of its skills, as sent.
        interaction: The interaction kind, in words, when it is sent as a variable; else empty.
        subjects: The subjects it offers.
        hints: The open points, in words.
    """

    name: str
    code: str
    state: str
    reached: str
    pool: str
    requires: tuple[str, ...]
    dispatch: str
    contact_center: bool
    sent: tuple[str, ...]
    interaction: str
    subjects: tuple[SubjectRow, ...]
    hints: tuple[str, ...]


@dataclass(frozen=True)
class MappingRow:
    """A routing variable a service maps a source to, with the value sent per code."""

    source: str
    name: str
    values: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ServiceRow:
    """A service with its flows.

    Attributes:
        name: The service's name.
        slug: The service's slug, for the anchor.
        routing_value: What the contact center's flow routes on.
        sends: Whether any flow of the service dispatches to the contact center.
        flows: The flows.
        mappings: The routing variables the service maps.
    """

    name: str
    slug: str
    routing_value: str
    sends: bool
    flows: tuple[FlowRow, ...]
    mappings: tuple[MappingRow, ...]


def _skill(skill: Skill, locale: str) -> str:
    """Return the skill's label in ``locale``, else its code."""
    return skill.labels.get(locale) or skill.code


def hint_text(hint: ChainHint, locale: RequestLocale) -> str:
    """Return ``hint`` in words, naming its skill when it has one."""
    skill = _skill(hint.skill, locale.code) if hint.skill else ""
    return locale.gettext(HINT_TEXTS[hint.kind], skill=skill)


def _flow_row(flow: ChainFlow, locale: RequestLocale) -> FlowRow:
    """Return ``flow`` as the page reads it."""
    _ = locale.gettext
    code = locale.code
    sends = flow.sends
    return FlowRow(
        flow.labels.get(code) or flow.labels.get("nl") or flow.code,
        flow.code,
        _(STATE_LABELS[flow.state]),
        ", ".join(_(INTAKE_LABELS[mode]) for mode in flow.intake),
        flow.pool.name if flow.pool else "",
        tuple(_skill(skill, code) for skill in flow.requires),
        _(DISPATCH_LABELS[flow.dispatch]) if flow.dispatch else "",
        sends is not None,
        sends.skill_codes if sends else (),
        _(KIND_LABELS[sends.interaction]) if sends and sends.interaction else "",
        tuple(
            SubjectRow(s.code, tuple(_skill(k, code) for k in s.extra), s.skill_codes)
            for s in flow.subjects
        ),
        tuple(hint_text(hint, locale) for hint in flow.hints),
    )


def service_rows(chain: Chain, locale: RequestLocale) -> list[ServiceRow]:
    """Return the services of ``chain`` in the viewer's language."""

    def row(service: ChainService) -> ServiceRow:
        flows = tuple(_flow_row(flow, locale) for flow in service.flows)
        return ServiceRow(
            service.name,
            service.slug,
            service.routing_value,
            any(flow.contact_center for flow in flows),
            flows,
            tuple(MappingRow(m.source, m.name, m.values) for m in service.mappings),
        )

    return [row(service) for service in chain.services]
