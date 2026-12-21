"""Which flow a new booking is made under (ADR 0121 decision 3, step 3a).

Pure functions over the flows of one service. A service has one *default* flow per entry path
and may offer more; a participant can name one by its code. ``resolve_default`` finds the
default of an entry path, ``resolve_explicit`` the flow a request named. An explicit code that
does not resolve is refused and never falls back to the default: the participant asked for
something specific, and silently giving them something else would hide a mistake.

Both functions only see the flows of the service they are given; a flow of another service or
organisation is therefore unknown here and refused like any other unknown code. The caller reads
the flows through the scoped port (``app.domain.flow_resolver``).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.domain import service_flows
from app.domain.errors import DomainError, ErrorCode
from app.domain.service_flows import (
    FlowRevision,
    FlowState,
    IntakeMode,
    InteractionKind,
    ServiceFlow,
)


@dataclass(frozen=True)
class FlowRef:
    """The identity a booking is recorded under: a flow and the revision in effect."""

    flow_id: int
    revision: int


@dataclass(frozen=True)
class ResolvedFlow:
    """The flow a request resolved to, with what a booking needs of its revision now.

    Attributes:
        flow_id: The flow's id.
        code: The flow's code.
        revision: The number of the revision in effect (the flow's current revision).
        interaction_kind: What participant and staff do together; ``None`` only for a revision
            that never chose one (a published revision always has one).
        legacy: Whether the revision is the wrapper of a pre-flow service.
        capacity_pool_id: The pool the revision draws on (ADR 0122); a booking of a revision
            that is not legacy is placed on it.
        duration_minutes: The length of one appointment of the revision.
    """

    flow_id: int
    code: str
    revision: int
    interaction_kind: InteractionKind | None
    legacy: bool = False
    capacity_pool_id: int | None = None
    duration_minutes: int | None = None

    @property
    def ref(self) -> FlowRef:
        """Return the identity a booking stores."""
        return FlowRef(self.flow_id, self.revision)

    @property
    def is_video(self) -> bool:
        """Whether a booking under this flow is a video call (ADR 0121 row 36).

        The rule of ``service_flows.has_video`` for a flow a request resolved to: a legacy flow
        is video, as it always was, and a new one exactly when its interaction is video.
        """
        return self.legacy or self.interaction_kind is service_flows.InteractionKind.VIDEO


def _live(flow: ServiceFlow) -> tuple[int, FlowRevision] | None:
    """Return the id and revision in effect of an active stored flow, else ``None``.

    A draft, an archived flow and one that was never stored (no id) have none.
    """
    if flow.state is not FlowState.ACTIVE or flow.current is None or flow.id is None:
        return None
    return flow.id, flow.current


def _resolved(flow: ServiceFlow, live: tuple[int, FlowRevision]) -> ResolvedFlow:
    """Return ``flow`` at its revision in effect (``live``, from ``_live``) as a resolved flow."""
    flow_id, revision = live
    return ResolvedFlow(
        flow_id,
        flow.code,
        revision.revision,
        revision.interaction_kind,
        revision.legacy,
        revision.capacity_pool_id,
        revision.duration_minutes,
    )


def pool_flows_bookable(mode: IntakeMode) -> bool:
    """Return whether any flow on a counted pool may take a new booking on the path ``mode`` now.

    The one reader of the rollback gate ``ROLLBACK_SAFE`` on the booking paths (ADR 0122 step 5),
    read when called: appointments and, since ADR 0121 step 7, immediate intake, only while the
    gate is open. ``False`` lets a caller skip reading flows at all. Moving a booking that
    already sits on a pool does not ask: it stays on its pool (``pool_booking.Placements``).
    """
    return mode in IntakeMode and bool(service_flows.ROLLBACK_SAFE)


def gate_allows(flow: ServiceFlow, mode: IntakeMode) -> bool:
    """Return whether a new booking on the entry path ``mode`` may be made under ``flow`` now.

    A legacy flow (and one without a current revision, which no rule resolves) always may; a
    flow that is not legacy draws on a counted pool and may when ``pool_flows_bookable``. A flow
    the gate holds back is, for the participant, exactly a flow that is not active: unknown when
    named, never the default.
    """
    if flow.current is None or flow.current.legacy:
        return True
    return pool_flows_bookable(mode)


@dataclass(frozen=True)
class OfferedFlow:
    """A flow a participant may choose on an entry path (ADR 0121 step 5c).

    Attributes:
        code: The flow's code, the value of the page's ``flow`` parameter.
        labels: The flow's display label per locale.
        duration_minutes: The length of one appointment, ``None`` for a revision without one.
        default: Whether the flow is the default of the entry path, so the one the page books
            under without a choice.
    """

    code: str
    labels: Mapping[str, str]
    duration_minutes: int | None
    default: bool

    def label(self, locale: str) -> str:
        """Return the label in ``locale``, else Dutch, else the code (never empty)."""
        return self.labels.get(locale) or self.labels.get("nl") or self.code


def offered_flows(flows: Iterable[ServiceFlow], mode: IntakeMode) -> list[OfferedFlow]:
    """Return the flows a participant may choose between on the entry path ``mode``.

    The flows ``resolve_explicit`` would accept: active, offering ``mode`` and not held back by
    the rollback gate (``gate_allows``). The default comes first, the others by code, so the
    order never depends on how they are stored. A page offers a choice only when this has two
    or more entries; with one, nothing changes for the participant.
    """
    found = [
        OfferedFlow(
            flow.code,
            live[1].labels,
            live[1].duration_minutes,
            mode in flow.default_for,
        )
        for flow in flows
        if gate_allows(flow, mode)
        and (live := _live(flow)) is not None
        and mode in live[1].intake_modes
    ]
    return sorted(found, key=lambda offered: (not offered.default, offered.code))


def resolve_default(flows: Iterable[ServiceFlow], mode: IntakeMode) -> ResolvedFlow | None:
    """Return the active flow that is the default of the entry path ``mode``, else ``None``.

    ``None`` means no active flow is the default (none exists, or an administrator archived
    it): the caller records the booking without a flow.

    Raises:
        DomainError: ``flow_default_ambiguous`` when more than one is the default (the schema's
            unique index makes that impossible; the check is the second line).
    """
    found = [
        (flow, live)
        for flow in flows
        if (live := _live(flow)) is not None
        and mode in flow.default_for
        and mode in live[1].intake_modes
    ]
    if not found:
        return None
    if len(found) > 1:
        raise DomainError(ErrorCode.FLOW_DEFAULT_AMBIGUOUS, mode.value)
    return _resolved(*found[0])


def resolve_explicit(flows: Iterable[ServiceFlow], code: str, mode: IntakeMode) -> ResolvedFlow:
    """Return the active flow with ``code`` that offers the entry path ``mode``.

    An unknown code, a flow of another service (it is not among ``flows``), a draft or archived
    flow, and a flow that does not offer ``mode`` are all refused the same way, so the answer
    tells nothing about which of them it was. There is no fallback to the default.

    Raises:
        DomainError: ``flow_not_available`` (field ``flow``).
    """
    for flow in flows:
        live = _live(flow)
        if live is not None and flow.code == code and mode in live[1].intake_modes:
            return _resolved(flow, live)
    raise DomainError(ErrorCode.FLOW_NOT_AVAILABLE, "flow")
