"""The organisation's own contact-center connection on its *Koppelingen* (ADR 0032 points 9–10).

The card's form, its view (the webhook address and when the secret was made) and the actions
without a form: rotating the webhook secret, removing the connection and choosing the prefix of
provisioning (ADR 0132 point 2). The page *Inrichting* (ADR 0132 steps 1-4) shows what the
organisation's contact center needs and holds, its button *Apply* creates what is missing when the
installation allows it, and *Remove* deletes what OpenPlanner made once the prefix is typed, with
each flow it deleted offered as a download in the answer. Saving the form
re-renders the whole page with its errors, so that route lives with the page in
``channel_routes``. Every route depends on ``integrations.manage`` for the organisation, which
ADR 0039 keeps for the superuser; the secrets are write-only and never rendered.
"""

from base64 import b64encode
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from starlette.responses import HTMLResponse, Response

from app.adapters.contact_centers import DESCRIPTORS, INBOUND
from app.admin import forms
from app.admin.authz import AdminContext
from app.admin.channel_fields import Manage, integrations_url, secret_field, value_of
from app.admin.delivery_status import delivery_view
from app.admin.forms import Field, FormData, moment_label
from app.admin.integration_views import CONNECTION_STATE_LABELS, installation_of
from app.admin.pages import Locale, SameOrigin
from app.admin.pages import page as _page
from app.admin.source_findings import card_finding
from app.domain.contact_center import ContactCenterKind, OrganisationConnection, Registration
from app.domain.contact_center_connection import ContactCenterConnectionService
from app.domain.contact_center_provisioning import (
    ApplyOutcome,
    ApplyStop,
    FlowExport,
    ObjectKind,
    ObjectState,
    PlanLine,
    PlanProblem,
    ProvisioningPlan,
    ProvisioningResult,
    RemoveOutcome,
    RemoveStop,
    apply_stop,
    plan_digest,
    plan_kinds,
    remove_stop,
    to_create,
)
from app.domain.contact_center_provisioning_service import (
    ContactCenterProvisioningService,
    PrefixOutcome,
)
from app.domain.errors import DomainError
from app.domain.networks import NetworkList
from app.domain.source_networks import MAX_WEBHOOK_NETWORKS
from app.domain.webex_connection import ConnectionState
from app.domain.webhook_ledger import AddressKey
from app.domain.webhook_secrets import shown_previous_until
from app.domain.webhook_sources import source_list_that_applies
from app.i18n import BoundGettext
from app.web.locale import RequestLocale
from app.web.webhook_ledger import ledger_view
from app.web.webhook_sources import contact_center_networks, proxy_chain

router = APIRouter(prefix="/admin", include_in_schema=False)

CONNECTION_ANCHOR = "contact-center"
"""The id of the contact-center card, so a confirmation scrolls to it."""

SAVED_DONE = {
    Registration.REGISTERED: "contact_center_registered",
    Registration.NOT_READY: "contact_center_saved_not_ready",
    Registration.UNTOUCHED: "contact_center_saved",
    Registration.REPLACED: "contact_center_replaced",
    Registration.GONE: "contact_center_gone",
    Registration.REFUSED: "contact_center_not_registered",
    Registration.FAILED: "contact_center_not_registered",
}
"""The confirmation after saving, by what registering the address came to (CC-4d)."""
ROTATED_DONE = {
    Registration.REGISTERED: "webhook_secret_rotated",
    Registration.NOT_READY: "webhook_secret_rotated",
    Registration.REPLACED: "contact_center_replaced",
    Registration.GONE: "contact_center_gone",
    Registration.REFUSED: "contact_center_not_registered",
    Registration.FAILED: "contact_center_not_registered",
}
"""The confirmation after a new secret, by what registering it came to."""
STATE_TONES = {
    ObjectState.EXISTS: "success",
    ObjectState.MISSING: "warning",
    ObjectState.IN_THE_WAY: "danger",
    ObjectState.UNKNOWN: "",
    ObjectState.OUTDATED: "warning",
}
"""The chip of each state on the page *Inrichting*; the state's word is always beside it."""
OFFER_KEYS = {
    ApplyStop.DISABLED: "admin.provisioning.apply_disabled",
    ApplyStop.NOT_READY: "admin.provisioning.apply_not_ready",
    ApplyStop.NOTHING: "admin.provisioning.apply_nothing",
}
"""Why the page offers no *Apply* button, from the same rule the service applies
(``apply_stop``)."""


@dataclass(frozen=True)
class _Words[S: StrEnum, O: StrEnum]:
    """The words of one action's outcome on the page: its title, its stops, its outcomes.

    Attributes:
        title: The result card's heading.
        failed: The stop of a refusal, which the page shows as an error.
        stops: Why it did nothing or stopped early.
        outcomes: What it did with an object.
        tones: The chip of each outcome; the word is always beside it.
    """

    title: str
    failed: S
    stops: Mapping[S, str]
    outcomes: Mapping[O, str]
    tones: Mapping[O, str]


APPLIED = _Words(
    "admin.provisioning.result",
    ApplyStop.FAILED,
    {
        ApplyStop.DISABLED: "admin.provisioning.stop.disabled",
        ApplyStop.NOT_READY: "admin.provisioning.stop.not_ready",
        ApplyStop.CHANGED: "admin.provisioning.stop.changed",
        ApplyStop.PREFIX_TAKEN: "admin.provisioning.stop.prefix_taken",
        ApplyStop.NOTHING: "admin.provisioning.stop.nothing",
        ApplyStop.FAILED: "admin.provisioning.stop.failed",
    },
    {
        ApplyOutcome.CREATED: "admin.provisioning.outcome.created",
        ApplyOutcome.FAILED: "admin.provisioning.outcome.failed",
        ApplyOutcome.BLOCKED: "admin.provisioning.outcome.blocked",
    },
    {
        ApplyOutcome.CREATED: "success",
        ApplyOutcome.FAILED: "danger",
        ApplyOutcome.BLOCKED: "warning",
    },
)
"""What *Apply* did (ADR 0132 step 2)."""
REMOVED = _Words(
    "admin.provisioning.remove_result",
    RemoveStop.FAILED,
    {
        RemoveStop.DISABLED: "admin.provisioning.remove_stop.disabled",
        RemoveStop.NOTHING: "admin.provisioning.remove_stop.nothing",
        RemoveStop.NOT_CONFIRMED: "admin.provisioning.remove_stop.not_confirmed",
        RemoveStop.NOT_READY: "admin.provisioning.remove_stop.not_ready",
        RemoveStop.FAILED: "admin.provisioning.remove_stop.failed",
    },
    {
        RemoveOutcome.REMOVED: "admin.provisioning.outcome.removed",
        RemoveOutcome.GONE: "admin.provisioning.outcome.gone",
        RemoveOutcome.KEPT: "admin.provisioning.outcome.kept",
        RemoveOutcome.FAILED: "admin.provisioning.outcome.failed",
    },
    {
        RemoveOutcome.REMOVED: "success",
        RemoveOutcome.GONE: "",
        RemoveOutcome.KEPT: "warning",
        RemoveOutcome.FAILED: "danger",
    },
)
"""What *Remove* did with the recorded objects (ADR 0132 step 4)."""
REMOVE_OFFER_KEYS = {RemoveStop.DISABLED: "admin.provisioning.remove_disabled"}
"""Why the card *Verwijderen* offers no button, from the rule the service applies
(``remove_stop``); with nothing recorded the card is not shown."""
PREFIX_DONE = {
    PrefixOutcome.SAVED: "provisioning_prefix_saved",
    PrefixOutcome.INVALID: "provisioning_prefix_invalid",
    PrefixOutcome.TAKEN: "provisioning_prefix_taken",
    PrefixOutcome.FIXED: "provisioning_prefix_fixed",
}
"""The confirmation on the card after choosing a prefix."""
STATE_KEYS = {
    ObjectState.EXISTS: "admin.provisioning.state.exists",
    ObjectState.MISSING: "admin.provisioning.state.missing",
    ObjectState.IN_THE_WAY: "admin.provisioning.state.in_the_way",
    ObjectState.UNKNOWN: "admin.provisioning.state.unknown",
    ObjectState.OUTDATED: "admin.provisioning.state.outdated",
}
"""The word of each state on the page *Inrichting*."""
KIND_KEYS = {
    ObjectKind.SKILL: "admin.provisioning.kind.skill",
    ObjectKind.MULTIMEDIA_PROFILE: "admin.provisioning.kind.multimedia_profile",
    ObjectKind.SITE: "admin.provisioning.kind.site",
    ObjectKind.TEAM: "admin.provisioning.kind.team",
    ObjectKind.QUEUE: "admin.provisioning.kind.queue",
    ObjectKind.CHANNEL: "admin.provisioning.kind.channel",
    ObjectKind.ASSET: "admin.provisioning.kind.asset",
    ObjectKind.FLOW: "admin.provisioning.kind.flow",
    ObjectKind.ENTRY_POINT: "admin.provisioning.kind.entry_point",
}
"""The heading of each kind's table on the page *Inrichting*."""
PROBLEM_KEYS = {
    PlanProblem.NO_CONNECTION: "admin.provisioning.problem.no_connection",
    PlanProblem.UNSUPPORTED: "admin.provisioning.problem.unsupported",
    PlanProblem.NOT_SIGNED_IN: "admin.provisioning.problem.not_signed_in",
    PlanProblem.UNREADABLE: "admin.provisioning.problem.unreadable",
}
"""Why a plan could not be made, on the page *Inrichting*."""


def _back(org: str, done: str) -> Response:
    """Return to the card on the organisation's *Koppelingen* page with confirmation ``done``."""
    return forms.redirect_done(integrations_url(org), done, anchor=CONNECTION_ANCHOR)


def connection_service(request: Request) -> ContactCenterConnectionService:
    """Return the application's contact-center connection service (ADR 0032 point 9)."""
    service: ContactCenterConnectionService = request.app.state.contact_center_connection_service
    return service


def _connection_fields(
    form: FormData, stored: OrganisationConnection | None, _: BoundGettext, signed_in: bool
) -> list[Field]:
    """Return the contact-center connection inputs; the secrets are write-only.

    With ``signed_in`` the contact center signs in with the organisation's Webex connection
    (ADR 0131 point 2), and the OAuth inputs are not asked.
    """
    fields = [
        Field(
            "cc_kind",
            _("admin.channels.cc_kind"),
            "select",
            form.values.get("cc_kind", stored.kind.value if stored else ContactCenterKind.WEBEX_CC),
            error=form.error_for("cc_kind"),
            options=tuple(
                forms.Option(kind.value, _(d.label_key)) for kind, d in DESCRIPTORS.items()
            ),
        ),
        Field(
            "cc_api_base_url",
            _("admin.channels.cc_api_base_url"),
            "url",
            value_of(form, "cc_api_base_url", stored.api_base_url if stored else None),
            hint=_("admin.channels.cc_api_base_url_hint"),
            error=form.error_for("cc_api_base_url"),
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
        Field(
            "cc_allowed_networks",
            _("admin.channels.cc_allowed_networks"),
            "textarea",
            value_of(
                form,
                "cc_allowed_networks",
                "\n".join(stored.allowed_networks.networks) if stored else "",
            ),
            hint=_("admin.channels.cc_allowed_networks_hint", maximum=MAX_WEBHOOK_NETWORKS),
            error=form.error_for("cc_allowed_networks"),
            required=False,
            attributes={"rows": "4", "autocapitalize": "none", "spellcheck": "false"},
        ),
    ]
    if signed_in:
        return fields
    oauth = [
        Field(
            "cc_client_id",
            _("admin.channels.cc_client_id"),
            value=value_of(form, "cc_client_id", stored.client_id if stored else None),
            hint=_("admin.channels.cc_client_id_hint"),
            error=form.error_for("cc_client_id"),
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
        secret_field(
            "cc_client_secret",
            _("admin.channels.cc_client_secret"),
            _("admin.channels.cc_client_secret_hint"),
            form,
            is_set=bool(stored and stored.has_client_secret),
            required=True,
        ),
        secret_field(
            "cc_refresh_token",
            _("admin.channels.cc_refresh_token"),
            _("admin.channels.cc_refresh_token_hint"),
            form,
            is_set=bool(stored and stored.has_refresh_token),
            required=False,
        ),
    ]
    return [*fields[:2], *oauth[:1], *fields[2:], *oauth[1:]]


async def connection_view(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    form: FormData,
    tz: ZoneInfo,
) -> dict[str, object]:
    """Return the contact-center card (ADR 0032, ADR 0124 point 13).

    It holds the form, the webhook address, when its secret was made and until when the previous
    one still verifies (ADR 0124 point 8; in the organisation's timezone), where its webhooks may
    come from, whether the address is paused (the chip and the sentence, ADR 0124 point 9) and
    what the gate has seen at the address (``delivery``: this web process's ledger, point 10).
    """
    service = connection_service(request)
    _ = locale.gettext
    card = await service.card(context.principal, org, installation_of(request))
    stored, signed_in = card.stored, card.signed_in_by_webex
    settings = request.app.state.settings
    base = settings.webhook_base
    made = stored.webhook_secret_at if stored else None
    overlap = timedelta(minutes=settings.webhook_secret_overlap_minutes)
    now = request.app.state.clock.now()
    until = shown_previous_until(
        made, bool(stored and stored.has_previous_webhook_secret), now, overlap
    )
    messages_made = stored.message_secret_at if stored else None
    message_until = shown_previous_until(
        messages_made, bool(stored and stored.has_previous_message_secret), now, overlap
    )
    prefix = await provisioning_service(request).prefix(context.principal, org) if stored else None
    own = stored.allowed_networks if stored else NetworkList()
    sources = card_finding(
        _,
        source_list_that_applies(own, contact_center_networks(request)),
        own=own.configured,
        required=settings.webhook_source_networks_required,
        chain=proxy_chain(request),
    )
    label, tone = CONNECTION_STATE_LABELS[card.state]
    return {
        "available": service.available,
        "stored": stored is not None,
        "state": _(label),
        "tone": tone,
        "via_installation": card.state is ConnectionState.INSTALLATION,
        "fields": _connection_fields(form, stored, _, signed_in),
        "signed_in": signed_in,
        "webhook": INBOUND[stored.kind].organisation_url(base, org) if stored else "",
        "secret_made": moment_label(made, tz, locale.code) if made else "",
        "messages_webhook": (
            INBOUND[stored.kind].messages_url(base, org)
            if stored and stored.kind in INBOUND
            else ""
        ),
        "message_made": moment_label(messages_made, tz, locale.code) if messages_made else "",
        "message_previous_until": (
            moment_label(message_until, tz, locale.code) if message_until else ""
        ),
        "previous_until": moment_label(until, tz, locale.code) if until else "",
        "overlap_minutes": settings.webhook_secret_overlap_minutes,
        "registration": stored.registration.value if stored and stored.registration else "",
        "sources": sources,
        "paused": stored is not None and not stored.inbound_enabled,
        "prefix": prefix.prefix if prefix else "",
        "prefix_fixed": prefix.fixed if prefix else False,
        "delivery": delivery_view(
            _,
            ledger_view(request, AddressKey(INBOUND[stored.kind].source, org)),
            lambda at: moment_label(at, tz, locale.code),
        )
        if stored
        else None,
    }


@router.post("/organisations/{org}/integrations/contact-center/webhook-secret")
async def rotate_contact_center_secret(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Generate a new webhook secret for the organisation's connection."""
    try:
        outcome = await connection_service(request).rotate_webhook_secret(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "contact_center_refused")
    return _back(org, ROTATED_DONE[outcome])


@router.post(
    "/organisations/{org}/integrations/contact-center/message-secret", response_class=HTMLResponse
)
async def make_message_secret(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Make the secret of the address for message deliveries and show it once (ADR 0124 point 15).

    The page is never stored by the browser (``render`` sets no-store) and the value is in no
    event, log, address or job; a lost secret is made again, and the one that was valid keeps
    verifying for the overlap.
    """
    service = connection_service(request)
    try:
        secret = await service.make_message_secret(context.principal, org)
        stored = await service.view(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "contact_center_refused")
    base = request.app.state.settings.webhook_base
    address = INBOUND[stored.kind].messages_url(base, org) if stored else ""
    return _page(
        request,
        locale,
        "admin/message_secret.html",
        context.principal,
        {"secret": secret, "address": address, "back_url": integrations_url(org)},
    )


@router.post("/organisations/{org}/integrations/contact-center/inbound")
async def set_contact_center_inbound(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Pause or resume the organisation's webhook address (ADR 0124 point 9).

    The button's value says which state is wanted (``off`` or ``on``), so a stale page that
    presses *Pause* twice pauses twice and never toggles. Nothing is registered at the platform.
    """
    enabled = await forms.wanted_inbound(request, locale)
    try:
        await connection_service(request).set_inbound(context.principal, org, enabled=enabled)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "contact_center_refused")
    return _back(org, "contact_center_resumed" if enabled else "contact_center_paused")


@router.post("/organisations/{org}/integrations/contact-center/delete")
async def remove_contact_center(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Remove the organisation's connection; it falls back to the installation's."""
    try:
        await connection_service(request).remove(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        return _back(org, "contact_center_refused")
    return _back(org, "removed")


@router.get(
    "/organisations/{org}/integrations/contact-center/provisioning", response_class=HTMLResponse
)
async def provisioning(request: Request, locale: Locale, org: str, context: Manage) -> Response:
    """Show what the organisation's contact center needs (ADR 0132 step 1), without asking it.

    Opening the page writes nothing (ASVS V3.5.3): asking the tenant may refresh the Service
    App's token, so that is the page's button, a POST.
    """
    return await _provisioning_page(request, locale, org, context, compare_tenant=False)


@router.post("/organisations/{org}/integrations/contact-center/prefix")
async def set_provisioning_prefix(
    request: Request, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Choose the prefix of the organisation's contact-center objects (ADR 0132 point 2).

    Refused, with the reason on the card, when it is malformed, overlaps another organisation's
    or is fixed because *Apply* made an object with it.
    """
    form = await request.form()
    typed = form.get("prefix")
    try:
        outcome = await provisioning_service(request).set_prefix(
            context.principal, org, typed if isinstance(typed, str) else ""
        )
    except DomainError as error:
        forms.raise_refusal(error)
        raise
    return _back(org, PREFIX_DONE[outcome])


@router.post(
    "/organisations/{org}/integrations/contact-center/provisioning/apply",
    response_class=HTMLResponse,
)
async def apply_provisioning(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Create what the plan shown as missing (ADR 0132 step 2) and show what came of it.

    The form carries the digest of the plan that was shown; a tenant that changed since makes
    nothing and shows the new plan. Nothing is stored in the browser.
    """
    form = await request.form()
    shown = form.get("plan")
    try:
        result = await provisioning_service(request).apply(
            context.principal, org, shown if isinstance(shown, str) else ""
        )
    except DomainError as error:
        forms.raise_refusal(error)
        raise
    return _rendered(
        request, locale, org, context, result.plan, _result_view(result, APPLIED, locale.gettext)
    )


@router.post(
    "/organisations/{org}/integrations/contact-center/provisioning/remove",
    response_class=HTMLResponse,
)
async def remove_provisioning(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Delete what OpenPlanner made (ADR 0132 step 4) once the prefix is typed; show the outcome.

    Each flow deleted was exported first; its document comes with the answer as a download, and
    is not stored. A prefix typed wrong deletes nothing.
    """
    form = await request.form()
    typed = form.get("prefix")
    try:
        result = await provisioning_service(request).remove(
            context.principal, org, typed if isinstance(typed, str) else ""
        )
    except DomainError as error:
        forms.raise_refusal(error)
        raise
    return _rendered(
        request, locale, org, context, result.plan, _result_view(result, REMOVED, locale.gettext)
    )


@router.post(
    "/organisations/{org}/integrations/contact-center/provisioning", response_class=HTMLResponse
)
async def compare_provisioning(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Show what the organisation's contact center needs and holds (ADR 0132 step 1).

    Reads the tenant with the organisation's own Service App; nothing is written there, and the
    plan is shown in the answer, not stored. A refused or unreachable tenant is said on the
    page, never raised.
    """
    return await _provisioning_page(request, locale, org, context, compare_tenant=True)


async def _provisioning_page(
    request: Request, locale: Locale, org: str, context: Manage, *, compare_tenant: bool
) -> Response:
    """Plan the organisation's contact center and render the page *Inrichting*."""
    try:
        plan = await provisioning_service(request).plan(
            context.principal, org, compare_tenant=compare_tenant
        )
    except DomainError as error:
        forms.raise_refusal(error)
        raise
    return _rendered(request, locale, org, context, plan)


def provisioning_service(request: Request) -> ContactCenterProvisioningService:
    """Return the application's provisioning service (ADR 0132)."""
    service: ContactCenterProvisioningService = (
        request.app.state.contact_center_provisioning_service
    )
    return service


def _rendered(
    request: Request,
    locale: Locale,
    org: str,
    context: Manage,
    plan: ProvisioningPlan,
    result: dict[str, object] | None = None,
) -> Response:
    """Render the page *Inrichting* with ``plan`` and, after *Apply* or *Remove*, its outcome."""
    _ = locale.gettext
    url = f"{integrations_url(org)}/contact-center/provisioning"
    writes = provisioning_service(request).writes_allowed
    stop = apply_stop(plan, writes)
    removal = remove_stop(plan, writes)
    return _page(
        request,
        locale,
        "admin/contact_center_provisioning.html",
        context.principal,
        {
            **_plan_view(plan, _),
            "back_url": integrations_url(org),
            "compare_url": url,
            "apply_url": f"{url}/apply",
            "digest": plan_digest(plan),
            "apply_offer": _(OFFER_KEYS[stop]) if stop is not None else "",
            "to_create": len(to_create(plan)),
            "remove_url": f"{url}/remove",
            "recorded": plan.recorded,
            "remove_offer": _(REMOVE_OFFER_KEYS[removal]) if removal in REMOVE_OFFER_KEYS else "",
            "result": result,
        },
    )


def _result_view[S: StrEnum, O: StrEnum](
    result: ProvisioningResult[S, O], words: _Words[S, O], _: BoundGettext
) -> dict[str, object]:
    """Return what *Apply* or *Remove* did: why it stopped, a line per object, the exports."""
    return {
        "title": _(words.title),
        "stop": _(words.stops[result.stop]) if result.stop is not None else "",
        "failed": result.stop is not None and result.stop is words.failed,
        "lines": [
            {
                "kind": _(KIND_KEYS[line.kind]),
                "name": line.name,
                "outcome": _(words.outcomes[line.outcome]),
                "tone": words.tones[line.outcome],
                "error": line.error,
                "reason": line.reason,
            }
            for line in result.lines
        ],
        "exports": [_export_view(export) for export in result.exports],
    }


def _export_view(export: FlowExport) -> dict[str, str]:
    """Return a flow *Remove* exported as a download: its file name and its document in the link.

    The document is in the answer only (a ``data:`` address), so nothing is stored for it.
    """
    encoded = b64encode(export.document.encode()).decode()
    return {
        "name": export.name,
        "file": f"{export.name}.json",
        "href": f"data:application/json;base64,{encoded}",
    }


def _plan_view(plan: ProvisioningPlan, _: BoundGettext) -> dict[str, object]:
    """Return the plan as the page shows it: labels, words and tones only."""
    counts = {state: plan.count(state) for state in ObjectState}
    return {
        "prefix": plan.prefix,
        "groups": plan.groups,
        "compared": plan.compared,
        "can_compare": plan.problem not in (PlanProblem.NO_CONNECTION, PlanProblem.UNSUPPORTED),
        "summary": _(
            "admin.provisioning.summary_outdated"
            if counts[ObjectState.OUTDATED]
            else "admin.provisioning.summary",
            exists=counts[ObjectState.EXISTS],
            missing=counts[ObjectState.MISSING],
            in_the_way=counts[ObjectState.IN_THE_WAY],
            unknown=counts[ObjectState.UNKNOWN],
            outdated=counts[ObjectState.OUTDATED],
        )
        if plan.lines and plan.compared
        else "",
        "problem": _(PROBLEM_KEYS[plan.problem], error=plan.error or "-") if plan.problem else "",
        "kinds": [
            {
                "key": kind.value,
                "label": _(KIND_KEYS[kind]),
                "lines": [_line_view(line, _) for line in lines],
            }
            for kind, lines in plan_kinds(plan.lines)
        ],
    }


def _line_view(line: PlanLine, _: BoundGettext) -> dict[str, object]:
    """Return one plan line: its name, its state in words and as a tone, what was found."""
    return {
        "name": line.name,
        "state": _(STATE_KEYS[line.state]),
        "tone": STATE_TONES[line.state],
        "found": line.found_name,
        "groups": line.groups,
        "carries_prefix": line.carries_prefix,
        # A group's own flow is read and compared, never made (ADR 0132 point 6).
        "own": line.organisation_makes,
        "outdated": line.state is ObjectState.OUTDATED,
    }
