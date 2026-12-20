"""Reading the flow editor's form and mapping the refusals of the flow screens (ADR 0121 step 2d).

The editor is one form with plain inputs and no script. A checkbox that stands for a skill is
named ``skill-<id>`` (the helper of ``app.admin.skill_inputs``), and "this subject is offered" is
``offer_<code>``; a subject code holds no underscore, so the names cannot be mistaken for one
another. The extra skills of a subject are not in this form: they have a page of their own
(``SubjectSkillsPage``), so the form stays the same size however many subjects there are, and
saving it keeps what the draft already has for every subject that stays offered. Every id is one
to nine ASCII digits, a malformed name is ignored like any other name, and the ids of one set are
capped before anything is looked up (``chosen_ids``).

A video flow's own choices of the call (ADR 0123 step 12) are three selects whose first choice,
"as the service", stores nothing. They are read only for a flow whose submitted channel is video
(the task kind only when its requests go to the contact center), so changing the channel drops
them. ``refuse_new_embedded`` applies the gate of the service's form (``EmbeddedOffer``) to a
flow that chooses the call page afresh; the rule that a conversation needs the call page is the
domain's (``check_flow_task_kind``), refused through ``FLOW_REFUSALS``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from app.admin.call_client_input import (
    BLOCKER_MESSAGES,
    CLIENT_FIELD,
    OPTION_FIELD,
    EmbeddedOffer,
)
from app.admin.forms import FormData
from app.admin.skill_inputs import ID_PATTERN, RefusalTable, Rule, chosen_ids
from app.domain import service_flows as flows
from app.domain.call_client import newly_embedded
from app.domain.call_page import OtherWayOffer
from app.domain.contact_center import TaskKind
from app.domain.errors import DomainError, ErrorCode
from app.domain.flow_service import LIMIT_FIELD, FlowDraftInput
from app.domain.routing import Subject
from app.domain.scheduling import JoinClient
from app.domain.service_flows import (
    CompletionPolicy,
    DispatchKind,
    FlowRevision,
    HandlingAction,
    IntakeMode,
    InteractionKind,
)
from app.web.errors import FormError

LIMIT_NOTICE = "flows-limit-notice"
"""Id of the notice that the limit of flows is reached; a refused create links to it."""

CHOICE_FIELD = "required_skills"
"""Id of the group of the flow's skill checkboxes, where an error about the choice links to."""

SUBJECTS_FIELD = "subjects"
"""Id of the table of subjects, where an error about a subject's skills links to."""

DEFAULT_FIELD = "default_appointment"
"""Id of the first default-path checkbox, where an error about the defaults links to."""

TASK_FIELD = "task_kind"
"""Name of a video flow's own task kind; the client's and the option's are the service form's
names (``CLIENT_FIELD``, ``OPTION_FIELD``), so a refusal names the same field on both screens."""

AS_THE_SERVICE = ""
"""The value of the first choice of each of the three: no value of its own, the service's holds."""


def offer_name(code: str) -> str:
    """Return the name of the checkbox that offers subject ``code`` in the flow."""
    return f"offer_{code}"


def from_revision(revision: FlowRevision, default_for: frozenset[IntakeMode]) -> FlowDraftInput:
    """Return what the editor shows of ``revision``: its stored values."""
    return FlowDraftInput(
        revision.labels,
        revision.intake_modes,
        revision.interaction_kind,
        revision.duration_minutes,
        revision.capacity_pool_id,
        revision.required_skill_ids,
        frozenset(revision.subject_skill_ids),
        revision.dispatch,
        revision.handling_action,
        revision.completion,
        revision.collects_email,
        default_for,
        revision.join_client,
        revision.embedded_call_webex_option,
        revision.task_kind,
    )


def empty_draft() -> FlowDraftInput:
    """Return the values of a new flow's form: appointment intake, own queue, operator completes."""
    return FlowDraftInput(
        {"nl": "", "en": ""},
        frozenset({IntakeMode.APPOINTMENT}),
        None,
        None,
        None,
        frozenset(),
        frozenset(),
        DispatchKind.OWN_QUEUE,
        None,
        CompletionPolicy.OPERATOR,
        True,
        frozenset(),
    )


def _member[E: StrEnum](form: FormData, name: str, kind: type[E]) -> E | None:
    """Return the member of ``kind`` submitted as ``name``; none (an error) for an unknown value."""
    raw = form.text(name)
    if not raw:
        return None
    for member in kind:
        if member.value == raw:
            return member
    form.errors.append(FormError(name, form._("admin.form.error.choice")))
    return None


def _pool(form: FormData) -> int | None:
    """Return the chosen pool's id, none (an error) for a malformed one."""
    raw = form.text("capacity_pool_id")
    if not raw:
        return None
    if ID_PATTERN.fullmatch(raw):
        return int(raw)
    form.errors.append(FormError("capacity_pool_id", form._("admin.form.error.flow_choice")))
    return None


def _offered_subjects(form: FormData, subjects: Sequence[Subject]) -> frozenset[str]:
    """Return the codes of the subjects the form offers; only the service's own subjects count.

    The extra skills of a subject are chosen on the subject's page and kept by the use case under
    the lock; a subject the service no longer has is not in the form and so drops out of the
    draft when it is saved.
    """
    return frozenset(s.code for s in subjects if form.checked(offer_name(s.code)))


@dataclass(frozen=True)
class ParsedDraft:
    """What the editor's form says.

    Attributes:
        values: The draft it describes; what is malformed is a blank value and an error of the form.
        adjusted: Whether a contact channel was chosen and the posted first action did not fit it,
            so it was replaced by the channel's default: the page says so.
    """

    values: FlowDraftInput
    adjusted: bool


def parse_draft(
    form: FormData,
    subjects: Sequence[Subject],
    max_skills: int,
    *,
    fixed: bool = False,
) -> ParsedDraft:
    """Read the editor's form; what is malformed becomes an error of ``form`` and a blank value.

    ``subjects`` are the service's subjects, ``max_skills`` the organisation's limit of skills
    (the cap of a set of ticked ids), ``fixed`` whether the flow's default entry paths are fixed
    already (it has a published revision), in which case the form does not send them.
    """
    kind = _member(form, "interaction_kind", InteractionKind)
    action = _member(form, "handling_action", HandlingAction)
    fitting = action if action in flows.choosable_actions(kind) else flows.default_action(kind)
    try:
        required = chosen_ids(form, max_skills)
    except DomainError:
        form.errors.append(FormError(CHOICE_FIELD, form._("admin.flows.error.choice")))
        required = frozenset()
    modes = frozenset(
        mode
        for mode, name in (
            (IntakeMode.APPOINTMENT, "intake_appointment"),
            (IntakeMode.ON_DEMAND, "intake_on_demand"),
        )
        if form.checked(name)
    )
    defaults = frozenset(
        mode
        for mode, name in (
            (IntakeMode.APPOINTMENT, DEFAULT_FIELD),
            (IntakeMode.ON_DEMAND, "default_on_demand"),
        )
        if form.checked(name)
    )
    dispatch = _member(form, "dispatch", DispatchKind)
    client, option, task = _call_choices(form, kind, dispatch)
    values = FlowDraftInput(
        {"nl": form.text("label_nl"), "en": form.text("label_en")},
        modes,
        kind,
        form.optional_integer("duration_minutes"),
        _pool(form),
        required,
        _offered_subjects(form, subjects),
        dispatch,
        fitting,
        _member(form, "completion", CompletionPolicy),
        form.checked("collects_email"),
        frozenset() if fixed else defaults,
        client,
        option,
        task,
    )
    return ParsedDraft(values, kind is not None and action is not None and fitting != action)


def _call_choices(
    form: FormData, kind: InteractionKind | None, dispatch: DispatchKind | None
) -> tuple[JoinClient | None, OtherWayOffer | None, TaskKind | None]:
    """Return a video flow's own client, option and task kind; nothing for any other flow.

    The three are a video flow's alone (``FlowRevision``), so a post that chose another channel
    keeps none of them, and the task kind is kept only for requests that go to the contact
    center. An unknown value is an error of its select.
    """
    if kind is not InteractionKind.VIDEO:
        return None, None, None
    client = _member(form, CLIENT_FIELD, JoinClient)
    option = _member(form, OPTION_FIELD, OtherWayOffer)
    task = _member(form, TASK_FIELD, TaskKind) if dispatch is DispatchKind.CONTACT_CENTER else None
    return client, option, task


def refuse_new_embedded(
    form: FormData, values: FlowDraftInput, base: FlowRevision | None, offer: EmbeddedOffer
) -> None:
    """Refuse a flow that chooses the call page afresh where its service could not either.

    The gate of the service's settings form (ADR 0123 points 17 and 18): the platform switch on
    and a guest minted by the Service App check that counts for the organisation. ``base`` is
    the revision the draft replaces (``None`` for a new flow); a draft that keeps its base's
    ``embedded`` is no new choice.
    """
    blocker = offer.blocker
    held = base.join_client if base is not None else None
    if newly_embedded(values.join_client, held) and blocker is not None:
        form.reject(CLIENT_FIELD, BLOCKER_MESSAGES[blocker])


FLOW_REFUSALS = RefusalTable(
    (
        Rule("flow_code", "admin.flows.error.code_taken", "flow_code", ErrorCode.SLUG_TAKEN),
        Rule("flow_code_reserved", "admin.flows.error.code_reserved", "flow_code"),
        Rule(LIMIT_FIELD, "admin.flows.error.limit", None),
        Rule("draft", "admin.flows.error.no_draft", None),
        Rule("state", "admin.flows.error.state", None),
        Rule(
            "flow_id",
            "admin.flows.error.delete_in_use",
            None,
            ErrorCode.CONFIGURATION_OBJECT_IN_USE,
        ),
        Rule("revision", "admin.flows.error.state", None),
        Rule("readiness", "admin.flows.error.not_ready_publish", None),
        Rule("capacity_pool_id", "admin.form.error.flow_choice", "capacity_pool_id"),
        Rule("required_skill_ids", "admin.form.error.flow_choice", CHOICE_FIELD),
        Rule("subject_skill_ids", "admin.form.error.flow_choice", SUBJECTS_FIELD),
        Rule(TASK_FIELD, "admin.flows.error.conversation_without_call_page", TASK_FIELD),
        Rule(CLIENT_FIELD, "admin.form.error.choice", CLIENT_FIELD),
        Rule(OPTION_FIELD, "admin.form.error.choice", OPTION_FIELD),
        Rule(
            None,
            "admin.flows.error.default_taken",
            DEFAULT_FIELD,
            ErrorCode.CONFIGURATION_OBJECT_EXISTS,
        ),
    ),
    lambda error: (
        error.code is ErrorCode.GROUP_NOT_FOUND
        or (
            error.code is ErrorCode.CONFIGURATION_OBJECT_MISSING
            and error.field in ("flow_code", "subject")
        )
    ),
)
"""The refusals of the flow screens. A pool or skill that cannot be used (missing, of another
organisation, a legacy pool, archived) is an error of its input in the same words for each, so an
id tells nothing; an unknown flow, service or subject and a legacy flow answer 404."""


SUBJECT_REFUSALS = RefusalTable(
    tuple(
        replace(rule, target=CHOICE_FIELD) if rule.field == "subject_skill_ids" else rule
        for rule in FLOW_REFUSALS.rules
    ),
    FLOW_REFUSALS.unknown,
)
"""The refusals of the page of one subject's extra skills: an error about the subject's skills
links to the group of checkboxes of that page, not to the table of the editor."""
