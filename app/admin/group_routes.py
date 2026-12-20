"""Admin routes for groups and their planning (WP7b).

Every route depends on exactly one ``RequirePermission``; forms and changes are ``fresh``
(login at most ``ADMIN_REAUTH_MINUTES`` old). Changes are POST forms with the Fetch Metadata
check, answered with a redirect (post/redirect/get) and a confirmation on the next page.
The domain (``PlanningService``) authorises again, validates and audits.

    GET  /admin/groups/new                         group.create      form
    POST /admin/groups                             group.create      create
    GET  /admin/groups/{slug}                      group.view        overview and preview
    GET  /admin/groups/{slug}/settings             group.edit        form
    POST /admin/groups/{slug}/settings             group.edit        save
    GET  /admin/groups/{slug}/settings/archive     group.delete      confirmation page
    POST /admin/groups/{slug}/settings/archive     group.delete      archive (ADR 0084)

The group's weekly staffing and exceptions live in ``group_staffing_routes``; the group's
holiday tab (``/admin/groups/{slug}/holidays``) lives in ``holiday_routes``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from app.adapters.contact_centers import routing
from app.adapters.guest_checks import GuestChecks
from app.admin.authz import AdminContext, RequirePermission, can_function
from app.admin.call_client_input import (
    EmbeddedOffer,
    read_call_client,
    shown_client,
    with_call_client_fields,
)
from app.admin.check_routes import check_service, check_view
from app.admin.form_summary import form_summary
from app.admin.forms import (
    Field,
    FormData,
    Option,
    done_message,
    raise_refusal,
    read_form,
    redirect_done,
)
from app.admin.idp_mapping_routes import GroupIdpView, group_idp_view, idp_mapping_service
from app.admin.pages import (
    Locale,
    SameOrigin,
    current_home,
    group_shows,
    object_tabs,
    page,
    with_manual,
)
from app.admin.readiness_view import checklist_view, readiness_service
from app.admin.routing_inputs import (
    FORM_KIND,
    ROUTING_ATTRIBUTE_FIELDS,
    ROUTING_FIELDS,
    ROUTING_HINTS,
    ROUTING_LABELS,
    ROUTING_VALUE_FIELD,
)
from app.admin.shortfalls import group_shortfalls
from app.admin.staffing_views import (
    exception_views,
    group_staffing_path,
)
from app.admin.task_kind_input import routing_with_task_kind, with_task_kind_field
from app.admin.timezones import DEFAULT_TIMEZONE, timezone_options
from app.admin.week_card import week_card
from app.domain.authorization import LEVELS, Level, Permission
from app.domain.call_client import uses_call_page
from app.domain.call_page import OtherWayOffer
from app.domain.contact_center import ContactCenterRouting
from app.domain.errors import DomainError
from app.domain.planning import (
    GroupSettings,
    NewGroup,
    PlanningService,
    PreviewDay,
    settings_of,
)
from app.domain.scheduling import (
    MAX_BOOKINGS_PER_EMAIL,
    MAX_DIRECT_CALLS,
    MAX_PARTICIPANT_CHANGE_LEAD_MINUTES,
    MAX_PLANNER_LEAD_MINUTES,
    MAX_QUEUE_VISIBLE_FROM_MINUTES,
    MAX_RESCHEDULE_AUTO_DELAY_MINUTES,
    MAX_RESCHEDULE_AUTO_MAX_BOOKINGS,
    MAX_TRIAL_CALL_MINUTES,
    MAX_TRIAL_CALLS_PER_BOOKING,
    MIN_RESCHEDULE_AUTO_DELAY_MINUTES,
    MIN_TRIAL_CALL_MINUTES,
    DispatchFallback,
    DispatchKind,
    Group,
    GroupSummary,
    JoinClient,
    PhoneMode,
    slug_from,
)
from app.i18n import BoundGettext
from app.i18n.dates import (
    format_clock,
    format_day_short,
)
from app.web.authz_labels import PERMISSION_LABELS
from app.web.locale import RequestLocale
from app.web.navigation import object_page
from app.web.organisation_settings import follow
from app.web.security_policy import PageKind

router = APIRouter(prefix="/admin", include_in_schema=False)
log = structlog.get_logger()

DISPATCH_LABELS: dict[DispatchKind, str] = {
    DispatchKind.CONTACT_CENTER: "admin.group.dispatch_contact_center",
    DispatchKind.OPENPLANNER_QUEUE: "admin.group.dispatch_openplanner_queue",
}

PHONE_LABELS: dict[PhoneMode, str] = {
    PhoneMode.HIDDEN: "admin.group.phone_hidden",
    PhoneMode.OPTIONAL: "admin.group.phone_optional",
    PhoneMode.REQUIRED: "admin.group.phone_required",
}

NUMBER_LABELS: dict[str, tuple[str, str]] = {
    "slot_minutes": ("admin.field.slot_minutes", "admin.field.slot_minutes_hint"),
    "min_notice_minutes": ("admin.field.min_notice_minutes", "admin.field.min_notice_minutes_hint"),
    "horizon_days": ("admin.field.horizon_days", "admin.field.horizon_days_hint"),
    "max_bookings_per_email": (
        "admin.field.max_bookings_per_email",
        "admin.field.max_bookings_per_email_hint",
    ),
    "reschedule_auto_delay_minutes": (
        "admin.field.reschedule_auto_delay_minutes",
        "admin.field.reschedule_auto_delay_minutes_hint",
    ),
    "reschedule_auto_max_bookings": (
        "admin.field.reschedule_auto_max_bookings",
        "admin.field.reschedule_auto_max_bookings_hint",
    ),
    "dispatch_lead_minutes": (
        "admin.field.dispatch_lead_minutes",
        "admin.field.dispatch_lead_minutes_hint",
    ),
    "participant_change_lead_minutes": (
        "admin.field.participant_change_lead_minutes",
        "admin.field.participant_change_lead_minutes_hint",
    ),
    "trial_call_minutes": (
        "admin.field.trial_call_minutes",
        "admin.field.trial_call_minutes_hint",
    ),
    "trial_calls_per_booking": (
        "admin.field.trial_calls_per_booking",
        "admin.field.trial_calls_per_booking_hint",
    ),
    "planner_change_min_lead_minutes": (
        "admin.field.planner_change_min_lead_minutes",
        "admin.field.planner_change_min_lead_minutes_hint",
    ),
    "queue_visible_from_minutes": (
        "admin.field.queue_visible_from_minutes",
        "admin.field.queue_visible_from_minutes_hint",
    ),
    "not_picked_up_minutes": (
        "admin.field.not_picked_up_minutes",
        "admin.field.not_picked_up_minutes_hint",
    ),
    "direct_call_max_concurrent": (
        "admin.field.direct_call_max_concurrent",
        "admin.field.direct_call_max_concurrent_hint",
    ),
}
"""Label and hint key per numeric setting (literal keys, so the catalogue test sees them)."""

OPTIONAL_NUMBERS = frozenset({"direct_call_max_concurrent"})
"""Numeric settings that may be left empty (no cap, ADR 0026)."""

INTEGRATION_LABELS: dict[str, str] = {
    "video_host_email": "admin.field.video_host_email",
    **ROUTING_LABELS,
}


def _form_routing(form: FormData) -> ContactCenterRouting | None:
    """Return the routing the settings form describes, or ``None`` when its inputs are empty.

    Raises:
        DomainError: ``invalid_configuration`` naming the refused ``contact_center.<field>``.
    """
    return routing(
        FORM_KIND,
        form.optional_text(ROUTING_VALUE_FIELD),
        {name: form.optional_text(field) for field, name in ROUTING_ATTRIBUTE_FIELDS.items()},
    )


def _routing_inputs(center: ContactCenterRouting | None) -> dict[str, str | None]:
    """Return the settings form's routing inputs for the stored routing."""
    inputs = {
        field: center.attribute(name) if center else None
        for field, name in ROUTING_ATTRIBUTE_FIELDS.items()
    }
    inputs[ROUTING_VALUE_FIELD] = center.routing_value if center else None
    return inputs


def planning_service(request: Request) -> PlanningService:
    """Return the application's planning service."""
    service: PlanningService = request.app.state.planning_service
    return service


def _page_with(request: Request, group: Group, client: JoinClient | None) -> bool:
    """Return whether ``group`` would use the call page with ``client`` as its client.

    The task kind's select and its check follow the client the form chooses, not the stored one
    (ADR 0123 step 6b); ``None`` (a refused client) counts as the stored one.
    """
    chosen = group if client is None else replace(group, join_client=client)
    return uses_call_page(chosen, platform_enabled=request.app.state.settings.embedded_call_enabled)


async def _call_client_inputs(
    request: Request, group: Group
) -> tuple[EmbeddedOffer, OtherWayOffer]:
    """Return what the settings form needs to offer ``embedded`` and its option, resolved here.

    The platform switch and the guest check that counts for the group's organisation (its own
    Service App's once its meetings go through its own connection, ADR 0131 point 4), and the
    value of the option that holds for the group's organisation (what a service without its own
    value gets).
    """
    guest_checks: GuestChecks = request.app.state.guest_checks
    offer = EmbeddedOffer(
        request.app.state.settings.embedded_call_enabled,
        await guest_checks.of(group.organisation_id),
    )
    organisation = follow(request, group.organisation_id).embedded_call_webex_option
    return offer, OtherWayOffer.of(organisation)


def group_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    template: str,
    extra: dict[str, object],
    status: int = 200,
    *,
    kind: PageKind = PageKind.DOCUMENT,
) -> HTMLResponse:
    """Render a group page with header, the tabs the matrix allows, and any confirmation.

    ``kind=PageKind.SCRIPTED`` allows the page's own script (the queue's live region, ADR 0072).
    """
    summary = context.group
    tabs, subtabs = object_tabs(
        locale,
        object_page("group"),
        summary.group.slug,
        group_shows(context.principal, summary),
        current_home(request),
    )
    response = page(
        request,
        locale,
        template,
        context.principal,
        {
            "summary": summary,
            "tabs": tabs,
            "subtabs": subtabs,
            "done": done_message(request, locale.gettext),
            **extra,
        },
        kind=kind,
    )
    response.status_code = status
    return response


# --- new group ------------------------------------------------------------------------------


def _timezone_field(zone: str, form: FormData, _: BoundGettext) -> Field:
    """Return the time-zone select with ``zone`` selected."""
    return Field(
        "timezone",
        _("admin.field.timezone"),
        "select",
        zone,
        hint=_("admin.field.timezone_hint"),
        error=form.error_for("timezone"),
        options=timezone_options(zone),
    )


def _new_group_fields(
    form: FormData, organisations: Sequence[Option], _: BoundGettext
) -> list[Field]:
    """Return the inputs of the new-group form."""
    return [
        Field(
            "organisation",
            _("admin.field.organisation"),
            "select",
            form.text("organisation") or (organisations[0].value if organisations else ""),
            error=form.error_for("organisation"),
            options=tuple(organisations),
        ),
        Field("name", _("admin.field.name"), value=form.text("name"), error=form.error_for("name")),
        Field(
            "slug",
            _("admin.field.slug"),
            value=form.text("slug"),
            hint=_("admin.field.slug_hint"),
            error=form.error_for("slug"),
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
        _timezone_field(form.text("timezone") or DEFAULT_TIMEZONE, form, _),
        Field(
            "slot_minutes",
            _("admin.field.slot_minutes"),
            "number",
            form.text("slot_minutes") or "30",
            hint=_("admin.field.slot_minutes_hint"),
            error=form.error_for("slot_minutes"),
            attributes={"min": "5", "max": "480", "step": "5", "inputmode": "numeric"},
        ),
    ]


async def _new_group_response(
    request: Request, locale: RequestLocale, context: AdminContext, form: FormData, status: int
) -> HTMLResponse:
    """Render the new-group form."""
    organisations = await planning_service(request).organisations_for_new_group(context.principal)
    options = [Option(o.slug, o.name) for o in organisations]
    response = page(
        request,
        locale,
        "admin/group_new.html",
        context.principal,
        {"fields": _new_group_fields(form, options, locale.gettext), "errors": form.errors},
    )
    response.status_code = status
    return response


@router.get("/groups/new", response_class=HTMLResponse)
async def new_group(
    request: Request,
    locale: Locale,
    context: Annotated[
        AdminContext, Depends(RequirePermission(Permission.GROUP_CREATE, fresh=True))
    ],
) -> HTMLResponse:
    """Show the form for a new group."""
    return await _new_group_response(request, locale, context, FormData({}, locale.gettext), 200)


@router.post("/groups", response_class=HTMLResponse)
async def create_group(
    request: Request,
    locale: Locale,
    _: SameOrigin,
    context: Annotated[
        AdminContext, Depends(RequirePermission(Permission.GROUP_CREATE, fresh=True))
    ],
) -> Response:
    """Create a group, then continue with its staffing."""
    form = await read_form(request, locale)
    form.values["slug"] = slug_from(form.text("slug") or form.text("name"))
    minutes = form.integer("slot_minutes")
    if not form.errors and minutes is not None:
        new = NewGroup(
            form.text("organisation"),
            form.text("name"),
            form.text("slug"),
            form.text("timezone"),
            minutes,
        )
        try:
            group = await planning_service(request).create_group(context.principal, new)
        except DomainError as error:
            raise_refusal(error)
            form.refusal(error)
        else:
            return redirect_done(f"/admin/groups/{group.slug}", "created")
    return await _new_group_response(request, locale, context, form, 422)


# --- overview -------------------------------------------------------------------------------


@dataclass(frozen=True)
class PreviewView:
    """One day of the preview of participants' slots."""

    day: str
    summary: str


def _preview(
    days: list[PreviewDay], summary: GroupSummary, locale: RequestLocale
) -> list[PreviewView]:
    """Summarise the offered slots per day."""
    _ = locale.gettext
    tz = summary.group.tz
    return [
        PreviewView(
            format_day_short(d.day, locale.code),
            _(
                "admin.preview.day",
                count=len(d.slots),
                first=format_clock(d.slots[0].start, tz, locale.code),
                last=format_clock(d.slots[-1].start, tz, locale.code),
                capacity=max(s.capacity for s in d.slots),
            ),
        )
        for d in days
    ]


@router.get("/groups/{slug}", response_class=HTMLResponse)
async def group(
    request: Request,
    locale: Locale,
    slug: str,
    context: Annotated[
        AdminContext, Depends(RequirePermission(Permission.GROUP_VIEW, group_param="slug"))
    ],
) -> HTMLResponse:
    """Show one group: settings, week, exceptions, a preview and the admin's rights."""
    _ = locale.gettext
    service = planning_service(request)
    schedule = await service.schedule(context.principal, slug)
    preview = await service.preview(context.principal, slug)
    summary = context.group
    can = can_function(context.principal)
    group_rights = [
        _(PERMISSION_LABELS[p]) for p in Permission if LEVELS[p] is Level.GROUP and can(p, summary)
    ]
    return group_page(
        request,
        locale,
        context,
        "admin/group.html",
        {
            "readiness": checklist_view(
                await readiness_service(request).group(context.principal, slug),
                locale,
                group_shows(context.principal, summary),
                {"slug": summary.group.slug, "org": summary.organisation_slug},
            ),
            "phone_label": _(PHONE_LABELS[summary.group.phone_mode]),
            "group_rights": group_rights,
            **week_card(
                request,
                locale,
                base=group_staffing_path(slug),
                zone=summary.group.tz,
                rules=schedule.rules,
                overrides=schedule.overrides,
            ),
            "exceptions": exception_views(schedule.overrides, locale),
            "preview": _preview(preview, summary, locale),
            "shortfalls": await group_shortfalls(request, locale, context),
            # ADR 0072: direct calls are offered per block, not per group.
            "direct_blocks": sum(1 for r in schedule.rules if r.window.offers_direct),
        },
    )


# --- settings -------------------------------------------------------------------------------


def _settings_fields(
    form: FormData, current: GroupSettings, _: BoundGettext
) -> tuple[list[Field], list[Field]]:
    """Return the planning and the integration inputs, pre-filled with the current values."""

    def value(name: str, fallback: object) -> str:
        return form.values.get(name, "" if fallback is None else str(fallback))

    def number(name: str, fallback: int | None, attributes: dict[str, str]) -> Field:
        label_key, hint_key = NUMBER_LABELS[name]
        return Field(
            name,
            _(label_key),
            "number",
            value(name, fallback),
            hint=_(hint_key),
            error=form.error_for(name),
            required=name not in OPTIONAL_NUMBERS,
            attributes={"inputmode": "numeric", **attributes},
        )

    def text(name: str, fallback: str | None, hint_key: str | None = None) -> Field:
        return Field(
            name,
            _(INTEGRATION_LABELS[name]),
            value=value(name, fallback),
            hint=_(hint_key) if hint_key else None,
            error=form.error_for(name),
            required=False,
            attributes={"spellcheck": "false", "autocapitalize": "none"},
        )

    phone_options = tuple(Option(mode.value, _(PHONE_LABELS[mode])) for mode in PhoneMode)
    yes_no = (Option("yes", _("admin.yes")), Option("no", _("admin.no")))
    dispatch_options = tuple(Option(kind.value, _(DISPATCH_LABELS[kind])) for kind in DispatchKind)
    planning = [
        Field(
            "name",
            _("admin.field.name"),
            value=value("name", current.name),
            error=form.error_for("name"),
        ),
        _timezone_field(value("timezone", current.timezone), form, _),
        number("slot_minutes", current.slot_minutes, {"min": "5", "max": "480", "step": "5"}),
        number("min_notice_minutes", current.min_notice_minutes, {"min": "0", "step": "5"}),
        number("horizon_days", current.horizon_days, {"min": "1", "max": "366"}),
        number(
            "max_bookings_per_email",
            current.max_bookings_per_email,
            {"min": "1", "max": str(MAX_BOOKINGS_PER_EMAIL)},
        ),
        # ADR 0057 point 6: next to the other thing that changes bookings on its own.
        Field(
            "reschedule_auto_send",
            _("admin.field.reschedule_auto_send"),
            "select",
            value("reschedule_auto_send", "yes" if current.reschedule_auto_send else "no"),
            hint=_("admin.field.reschedule_auto_send_hint"),
            error=form.error_for("reschedule_auto_send"),
            options=yes_no,
        ),
        number(
            "reschedule_auto_delay_minutes",
            current.reschedule_auto_delay_minutes,
            {
                "min": str(MIN_RESCHEDULE_AUTO_DELAY_MINUTES),
                "max": str(MAX_RESCHEDULE_AUTO_DELAY_MINUTES),
            },
        ),
        number(
            "reschedule_auto_max_bookings",
            current.reschedule_auto_max_bookings,
            {"min": "1", "max": str(MAX_RESCHEDULE_AUTO_MAX_BOOKINGS)},
        ),
        Field(
            "dispatch_kind",
            _("admin.field.dispatch_kind"),
            "select",
            value("dispatch_kind", current.dispatch_kind.value),
            hint=_("admin.field.dispatch_kind_hint"),
            error=form.error_for("dispatch_kind"),
            options=dispatch_options,
        ),
        # ADR 0082 point 11: the fallback sits next to the dispatch kind it falls back from.
        Field(
            "dispatch_fallback",
            _("admin.field.dispatch_fallback"),
            "select",
            value("dispatch_fallback", current.dispatch_fallback.value),
            hint=_("admin.field.dispatch_fallback_hint"),
            error=form.error_for("dispatch_fallback"),
            options=tuple(Option(f.value, _(FALLBACK_LABELS[f])) for f in DispatchFallback),
        ),
        Field(
            "fallback_space_room_id",
            _("admin.field.fallback_space_room_id"),
            value=value("fallback_space_room_id", current.fallback_space_room_id),
            hint=_("admin.field.fallback_space_room_id_hint"),
            error=form.error_for("fallback_space_room_id"),
            required=False,
            attributes={"spellcheck": "false", "autocomplete": "off", "maxlength": "200"},
        ),
        number("dispatch_lead_minutes", current.dispatch_lead_minutes, {"min": "0", "max": "60"}),
        number(
            "participant_change_lead_minutes",
            current.participant_change_lead_minutes,
            {"min": "0", "max": str(MAX_PARTICIPANT_CHANGE_LEAD_MINUTES), "step": "5"},
        ),
        number(
            "planner_change_min_lead_minutes",
            current.planner_change_min_lead_minutes,
            {"min": "0", "max": str(MAX_PLANNER_LEAD_MINUTES), "step": "5"},
        ),
        number(
            "queue_visible_from_minutes",
            current.queue_visible_from_minutes,
            {"min": "0", "max": str(MAX_QUEUE_VISIBLE_FROM_MINUTES)},
        ),
        Field(
            "calendar_invite_address",
            _("admin.field.calendar_invite_address"),
            "email",
            value("calendar_invite_address", current.calendar_invite_address),
            hint=_("admin.field.calendar_invite_address_hint"),
            error=form.error_for("calendar_invite_address"),
            required=False,
            attributes={"spellcheck": "false", "autocapitalize": "none", "autocomplete": "off"},
        ),
        Field(
            "queue_free_pick_allowed",
            _("admin.field.queue_free_pick_allowed"),
            "select",
            value("queue_free_pick_allowed", "yes" if current.queue_free_pick_allowed else "no"),
            hint=_("admin.field.queue_free_pick_allowed_hint"),
            error=form.error_for("queue_free_pick_allowed"),
            options=yes_no,
        ),
        Field(
            "phone_mode",
            _("admin.field.phone_mode"),
            "select",
            value("phone_mode", current.phone_mode.value),
            error=form.error_for("phone_mode"),
            options=phone_options,
        ),
    ]
    routing_inputs = _routing_inputs(current.contact_center)
    integrations = [
        text("video_host_email", current.video_host_email, "admin.field.video_host_email_hint"),
        *(text(name, routing_inputs[name], ROUTING_HINTS[name]) for name in ROUTING_FIELDS),
        Field(
            "trial_call_enabled",
            _("admin.field.trial_call_enabled"),
            "select",
            value("trial_call_enabled", "yes" if current.trial_call_enabled else "no"),
            hint=_("admin.field.trial_call_enabled_hint"),
            error=form.error_for("trial_call_enabled"),
            options=yes_no,
        ),
        number(
            "trial_call_minutes",
            current.trial_call_minutes,
            {"min": str(MIN_TRIAL_CALL_MINUTES), "max": str(MAX_TRIAL_CALL_MINUTES)},
        ),
        number(
            "trial_calls_per_booking",
            current.trial_calls_per_booking,
            {"min": "1", "max": str(MAX_TRIAL_CALLS_PER_BOOKING)},
        ),
        number("not_picked_up_minutes", current.not_picked_up_minutes, {"min": "1", "max": "120"}),
        number(
            "direct_call_max_concurrent",
            current.direct_call_max_concurrent,
            {"min": "1", "max": str(MAX_DIRECT_CALLS)},
        ),
        Field(
            "embedding_enabled",
            _("admin.field.embedding_enabled"),
            "select",
            value("embedding_enabled", "yes" if current.embedding_enabled else "no"),
            hint=_("admin.field.embedding_enabled_hint"),
            error=form.error_for("embedding_enabled"),
            options=yes_no,
        ),
    ]
    return planning, integrations


async def _settings_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    form: FormData,
    status: int,
    idp_form: FormData | None = None,
) -> HTMLResponse:
    """Render the settings form with the latest "Koppeling controleren" result.

    ``idp_form`` is the refused IdP value form (ADR 0049 point 4), when that one was sent.
    """
    current = settings_of(context.group.group)
    planning, integrations = _settings_fields(form, current, locale.gettext)
    offer, organisation_option = await _call_client_inputs(request, context.group.group)
    integrations = with_call_client_fields(
        integrations, form, current, offer, organisation_option, locale.gettext
    )
    integrations = with_task_kind_field(
        integrations,
        form,
        current.contact_center,
        # The select follows the client the form shows (the posted one on a refused form).
        uses_call_page=_page_with(request, context.group.group, shown_client(form, current, offer)),
        _=locale.gettext,
    )
    return group_page(
        request,
        locale,
        context,
        "admin/group_settings.html",
        {
            "fields": with_manual(request, locale, planning),
            "integration_fields": with_manual(request, locale, integrations),
            "errors": form.errors + (idp_form.errors if idp_form else []),
            "check": await check_view(request, locale, context),
            "form_summary": await form_summary(request, locale, context),
            "idp": _with_manual_field(
                request, locale, await group_idp_view(request, locale, context, idp_form)
            ),
        },
        status,
    )


def _with_manual_field(request: Request, locale: RequestLocale, view: GroupIdpView) -> GroupIdpView:
    """Attach the manual section to the IdP value input, like the other settings fields."""
    if view.field is None:
        return view
    return replace(view, field=with_manual(request, locale, [view.field])[0])


@router.post("/groups/{slug}/settings/idp-key", response_class=HTMLResponse)
async def save_idp_key(
    request: Request,
    locale: Locale,
    slug: str,
    _: SameOrigin,
    context: Annotated[
        AdminContext,
        Depends(RequirePermission(Permission.IDP_MAPPING_MANAGE, group_param="slug", fresh=True)),
    ],
) -> Response:
    """Set the value the identity provider names the group by (ADR 0049 point 4)."""
    form = await read_form(request, locale)
    try:
        changed = await idp_mapping_service(request).change_group_idp_key(
            context.principal, slug, form.text("idp_key")
        )
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _settings_response(
            request, locale, context, FormData({}, locale.gettext), 422, form
        )
    return redirect_done(f"/admin/groups/{slug}/settings", "saved" if changed else "unchanged")


@router.get("/groups/{slug}/settings", response_class=HTMLResponse)
async def settings(
    request: Request,
    locale: Locale,
    slug: str,
    context: Annotated[
        AdminContext,
        Depends(RequirePermission(Permission.GROUP_EDIT, group_param="slug", fresh=True)),
    ],
) -> HTMLResponse:
    """Show the group's settings form."""
    return await _settings_response(request, locale, context, FormData({}, locale.gettext), 200)


@router.post("/groups/{slug}/settings", response_class=HTMLResponse)
async def save_settings(
    request: Request,
    locale: Locale,
    slug: str,
    _: SameOrigin,
    context: Annotated[
        AdminContext,
        Depends(RequirePermission(Permission.GROUP_EDIT, group_param="slug", fresh=True)),
    ],
) -> Response:
    """Save the group's settings."""
    form = await read_form(request, locale)
    numbers = {name: form.integer(name) for name in NUMBER_LABELS if name not in OPTIONAL_NUMBERS}
    cap = form.optional_integer("direct_call_max_concurrent")
    phone = form.choice("phone_mode", {mode.value for mode in PhoneMode})
    dispatch = form.choice("dispatch_kind", {kind.value for kind in DispatchKind})
    embedding = form.choice("embedding_enabled", {"yes", "no"})
    trial = form.choice("trial_call_enabled", {"yes", "no"})
    offer, _option = await _call_client_inputs(request, context.group.group)
    client, webex_option = read_call_client(form, settings_of(context.group.group), offer)
    free_pick = form.choice("queue_free_pick_allowed", {"yes", "no"})
    auto_send = form.choice("reschedule_auto_send", {"yes", "no"})
    fallback = form.choice("dispatch_fallback", {f.value for f in DispatchFallback})
    chosen = (phone, dispatch, embedding, free_pick, trial, client, fallback, auto_send)
    # The conversation is for a service that uses the call page (ADR 0123 step 6b): the client the
    # form chooses now counts, so one post may choose both; a refused client counts as the stored.
    try:
        center = routing_with_task_kind(
            _form_routing(form),
            form,
            context.group.group.contact_center,
            uses_call_page=_page_with(request, context.group.group, client),
        )
    except DomainError as error:
        form.refusal(error)
    if not form.errors and None not in chosen:
        new = GroupSettings(
            name=form.text("name"),
            timezone=form.text("timezone"),
            phone_mode=PhoneMode(str(phone)),
            dispatch_kind=DispatchKind(str(dispatch)),
            queue_free_pick_allowed=free_pick == "yes",
            reschedule_auto_send=auto_send == "yes",
            calendar_invite_address=form.optional_text("calendar_invite_address"),
            dispatch_fallback=DispatchFallback(str(fallback)),
            fallback_space_room_id=form.optional_text("fallback_space_room_id"),
            video_host_email=form.optional_text("video_host_email"),
            contact_center=center,
            direct_call_max_concurrent=cap,
            embedding_enabled=embedding == "yes",
            trial_call_enabled=trial == "yes",
            join_client=JoinClient(str(client)),
            embedded_call_webex_option=webex_option,
            **{name: value for name, value in numbers.items() if value is not None},
        )
        try:
            changed = await planning_service(request).update_settings(context.principal, slug, new)
        except DomainError as error:
            raise_refusal(error)
            form.refusal(error)
        else:
            if "video_host_email" in changed and new.video_host_email:
                await _check_host(request, slug)
            return redirect_done(
                f"/admin/groups/{slug}/settings", "saved" if changed else "unchanged"
            )
    return await _settings_response(request, locale, context, form, 422)


# --- archive (ADR 0084) ---------------------------------------------------------------------


ARCHIVE_FIELD = "confirmation"
"""The input on the confirmation page: the group's name, typed back (ADR 0084 point 5)."""


async def _archive_response(
    request: Request, locale: RequestLocale, context: AdminContext, form: FormData, status: int
) -> HTMLResponse:
    """Render the confirmation page with the count of bookings that still lie ahead."""
    ahead = await planning_service(request).future_bookings(
        context.principal, context.group.group.slug
    )
    confirmation = Field(
        ARCHIVE_FIELD,
        locale.gettext("admin.group.archive.confirmation"),
        hint=locale.gettext("admin.group.archive.confirmation_hint", name=context.group.group.name),
        error=form.error_for(ARCHIVE_FIELD),
        attributes={"maxlength": "200", "autocomplete": "off"},
    )
    return group_page(
        request,
        locale,
        context,
        "admin/group_archive.html",
        {"confirmation": confirmation, "errors": form.errors, "bookings_ahead": ahead},
        status,
    )


@router.get("/groups/{slug}/settings/archive", response_class=HTMLResponse)
async def archive_form(
    request: Request,
    locale: Locale,
    slug: str,
    context: Annotated[
        AdminContext,
        Depends(RequirePermission(Permission.GROUP_DELETE, group_param="slug", fresh=True)),
    ],
) -> HTMLResponse:
    """Show what archiving removes and keeps, and ask for the group's name."""
    return await _archive_response(request, locale, context, FormData({}, locale.gettext), 200)


@router.post("/groups/{slug}/settings/archive", response_class=HTMLResponse)
async def archive_group(
    request: Request,
    locale: Locale,
    slug: str,
    _: SameOrigin,
    context: Annotated[
        AdminContext,
        Depends(RequirePermission(Permission.GROUP_DELETE, group_param="slug", fresh=True)),
    ],
) -> Response:
    """Archive the group when the name matches and nothing lies ahead; then to the list."""
    form = await read_form(request, locale)
    try:
        await planning_service(request).archive_group(
            context.principal, slug, form.text(ARCHIVE_FIELD)
        )
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _archive_response(request, locale, context, form, 422)
    return redirect_done("/admin/groups", "archived")


async def _check_host(request: Request, slug: str) -> None:
    """Check the group right after its Webex host changed (ADR 0065 step 2).

    The settings are saved by now; a check that fails for its own reasons is logged and never
    blocks the save. The result is on the settings page the admin lands on.
    """
    try:
        await check_service(request).check_as_system(slug)
    except Exception as exc:  # the platforms or the database answered wrongly
        log.warning("integration.check_failed", group=slug, error=type(exc).__name__)


# --- fallback choices ----------------------------------------------------------------------


FALLBACK_LABELS: dict[DispatchFallback, str] = {
    DispatchFallback.NONE: "admin.fallback.none",
    DispatchFallback.OWN_QUEUE: "admin.fallback.own_queue",
}
"""The fallback choices of a contact-center group (ADR 0082 point 11)."""


ManageGroup = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.SCHEDULE_MANAGE, group_param="slug", fresh=True)),
]
"""The permission of every page and change of a service's staffing and exceptions."""
