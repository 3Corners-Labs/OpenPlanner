"""A video flow's own choices of the call in the flow editor (ADR 0123 step 12).

Three selects next to the dispatch: how a participant joins (``join_client``), what the call page
offers next to the call (``embedded_call_webex_option``) and the kind of contact-center task
(``task_kind``). Each starts with "as the service", which names the value that then holds, read
from the service as it is now; the labels of the values are the service form's own
(``app.admin.call_client_input``, ``app.admin.routing_inputs``), so the two screens say the same.
The selects are shown only for a flow whose saved channel is video, as the first action's select
follows the saved channel; the task kind's only while its requests go to the contact center.
``embedded`` is offered as on the service's form: while the platform switch is on, or when the
flow already holds it. Nothing here decides anything: the readers are ``app.domain.call_client``
and ``app.domain.contact_center``.
"""

from dataclasses import dataclass

from app.admin.call_client_input import (
    CLIENT_FIELD,
    CLIENT_LABELS,
    OPTION_FIELD,
    OPTION_LABELS,
    EmbeddedOffer,
)
from app.admin.flow_inputs import AS_THE_SERVICE, TASK_FIELD
from app.admin.flow_views import OptionView, SelectView
from app.admin.forms import FormData
from app.admin.routing_inputs import TASK_KIND_LABELS
from app.domain.call_client import other_way_offer
from app.domain.call_page import OtherWayOffer
from app.domain.contact_center import TaskKind
from app.domain.flow_service import FlowDraftInput
from app.domain.scheduling import Group, JoinClient
from app.domain.service_flows import DispatchKind, FlowRevision, InteractionKind
from app.web.locale import RequestLocale


@dataclass(frozen=True)
class ServiceCall:
    """What a flow's "as the service" stands for: the service's values of the call now.

    Attributes:
        client: The service's own client.
        option: What the call page offers next to the call for the service (its own value, else
            the organisation's).
        task_kind: The kind of task the service's routing makes (a form without a routing).
    """

    client: JoinClient
    option: OtherWayOffer
    task_kind: TaskKind


def service_call(group: Group, organisation_option: OtherWayOffer) -> ServiceCall:
    """Return the service's values of the call, the ones a flow without its own follows."""
    routing = group.contact_center
    return ServiceCall(
        group.join_client,
        other_way_offer(group, organisation_option.value),
        routing.task_kind if routing is not None else TaskKind.FORM,
    )


def _select(
    name: str,
    label: str,
    hint: str,
    chosen: str,
    choices: list[tuple[str, str]],
    form: FormData,
) -> SelectView:
    """Return one of the three selects: "as the service" first, then ``choices``."""
    return SelectView(
        name,
        label,
        tuple(OptionView(value, text, value == chosen) for value, text in choices),
        hint=hint,
        error=form.error_for(name),
    )


def call_selects(
    saved: FlowRevision | None,
    values: FlowDraftInput,
    form: FormData,
    offer: EmbeddedOffer,
    service: ServiceCall,
    locale: RequestLocale,
) -> tuple[SelectView, ...]:
    """Return the selects of a video flow's own choices of the call, none for any other flow.

    ``saved`` is the revision the page is about (``None`` for a new flow, whose channel is not
    saved yet), ``values`` what the form shows, ``offer`` whether ``embedded`` may be chosen
    afresh and ``service`` what "as the service" stands for.
    """
    if saved is None or saved.interaction_kind is not InteractionKind.VIDEO:
        return ()
    _ = locale.gettext

    def follow(label: str) -> tuple[str, str]:
        return AS_THE_SERVICE, _("admin.flows.as_service", value=label[:1].lower() + label[1:])

    held = JoinClient.EMBEDDED in (saved.join_client, values.join_client)
    clients = [c for c in JoinClient if c is not JoinClient.EMBEDDED or offer.enabled or held]
    selects = [
        _select(
            CLIENT_FIELD,
            _("admin.field.join_client"),
            _("admin.flows.join_client_hint"),
            values.join_client.value if values.join_client else AS_THE_SERVICE,
            [
                follow(_(CLIENT_LABELS[service.client])),
                *((c.value, _(CLIENT_LABELS[c])) for c in clients),
            ],
            form,
        ),
        _select(
            OPTION_FIELD,
            _("admin.field.embedded_call_webex_option"),
            _("admin.flows.webex_option_hint"),
            option.value if (option := values.embedded_call_webex_option) else AS_THE_SERVICE,
            [
                follow(_(OPTION_LABELS[service.option])),
                *((o.value, _(OPTION_LABELS[o])) for o in OtherWayOffer),
            ],
            form,
        ),
    ]
    if saved.dispatch is DispatchKind.CONTACT_CENTER:
        selects.append(
            _select(
                TASK_FIELD,
                _("admin.field.contact_center_task_kind"),
                _("admin.flows.task_kind_hint"),
                values.task_kind.value if values.task_kind else AS_THE_SERVICE,
                [
                    follow(_(TASK_KIND_LABELS[service.task_kind])),
                    *((k.value, _(TASK_KIND_LABELS[k])) for k in TaskKind),
                ],
                form,
            )
        )
    return tuple(selects)


def call_rows(revision: FlowRevision, locale: RequestLocale) -> list[tuple[str, str]]:
    """Return a published video revision's own choices of the call as read-only rows."""
    if revision.interaction_kind is not InteractionKind.VIDEO:
        return []
    _ = locale.gettext
    same = _("admin.flows.summary.as_service")
    client, option, task = (
        revision.join_client,
        revision.embedded_call_webex_option,
        revision.task_kind,
    )
    rows = [
        (_("admin.field.join_client"), _(CLIENT_LABELS[client]) if client else same),
        (
            _("admin.field.embedded_call_webex_option"),
            _(OPTION_LABELS[option]) if option else same,
        ),
    ]
    if revision.dispatch is DispatchKind.CONTACT_CENTER:
        rows.append(
            (_("admin.field.contact_center_task_kind"), _(TASK_KIND_LABELS[task]) if task else same)
        )
    return rows
