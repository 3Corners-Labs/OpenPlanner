"""Admin routes for the staffing of a counted capacity pool (ADR 0122, step 4).

The pages are sub-pages of *Skills and capacity* (organisation, Overview), next to the pool's own
page. Every route, reading included, depends on exactly one ``RequirePermission(capacity.manage)``
(organisation admin and superuser) with a recent login (decision P2: only ``capacity.manage``
changes a pool's staffing). Changes are POST forms with the Fetch Metadata check, answered with a
redirect and a confirmation; ``PoolPlanningService`` authorises again, validates the whole
schedule and audits. A pool of another organisation, an archived one and a legacy pool, and a
block or an exception the pool does not have, answer 404.

    GET  /admin/organisations/{org}/capacity/{pool}/staffing               week and shortfalls
    POST /admin/organisations/{org}/capacity/{pool}/staffing               add a block
    POST /admin/organisations/{org}/capacity/{pool}/timezone               set the time zone
    GET  /admin/organisations/{org}/capacity/{pool}/staffing/{id}          change-block form
    POST /admin/organisations/{org}/capacity/{pool}/staffing/{id}          change a block
    GET  /admin/organisations/{org}/capacity/{pool}/staffing/{id}/split    split-block form
    POST /admin/organisations/{org}/capacity/{pool}/staffing/{id}/split    split a block in two
    POST /admin/organisations/{org}/capacity/{pool}/staffing/{id}/delete   remove a block
    GET  /admin/organisations/{org}/capacity/{pool}/exceptions             exceptions, add form
    POST /admin/organisations/{org}/capacity/{pool}/exceptions             add an exception
    GET  /admin/organisations/{org}/capacity/{pool}/exceptions/{id}        change-exception form
    POST /admin/organisations/{org}/capacity/{pool}/exceptions/{id}        change an exception
    POST /admin/organisations/{org}/capacity/{pool}/exceptions/{id}/delete remove an exception

A pool has no blocks to enter until it has a time zone. No booking path reads a pool's staffing
yet; the page shows the shortfalls its own bookings would cause, of which there are none before
a flow books on the pool.
"""

from dataclasses import dataclass
from datetime import time
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from app.admin import staffing_flows as flows
from app.admin.authz import AdminContext, RequirePermission, pool_planning_service
from app.admin.forms import Field, FormData, done_message, read_form, redirect_done
from app.admin.pages import Locale, SameOrigin, org_page
from app.admin.pool_staffing_views import (
    MAX_WAITING_FIELD,
    TIMEZONE_FIELD,
    max_waiting_field,
    overlap_list,
    shortfall_list,
    timezone_field,
)
from app.admin.skill_inputs import raise_unknown, refuse
from app.admin.skills_capacity_page import POOLS_ANCHOR
from app.admin.skills_capacity_page import url as skills_capacity_url
from app.admin.staffing_views import (
    POOL_HINTS,
    WEEKDAYS,
    block_description,
    exception_fields,
    exception_views,
    hours_fields,
    override_values,
    read_override,
    read_rule,
    rule_values,
    split_fields,
)
from app.admin.week_card import week_card
from app.domain.authorization import Permission
from app.domain.capacity import CapacityPool
from app.domain.errors import DomainError, ErrorCode
from app.domain.pool_planning import PoolPlanningService, override_version, rule_version
from app.domain.pool_staffing import zone_or_none
from app.domain.scheduling import Organisation, ScheduleOverride, ScheduleRule
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

Manage = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.CAPACITY_MANAGE, organisation_param="org", fresh=True)),
]
"""The permission of every page and change of a pool's staffing."""


def _pool_path(org: str, pool_id: int) -> str:
    """Return the address of the pool's own page; the staffing pages hang under it."""
    return f"/admin/organisations/{org}/capacity/{pool_id}"


def _staffing_path(org: str, pool_id: int) -> str:
    """Return the address of the pool's staffing page."""
    return f"{_pool_path(org, pool_id)}/staffing"


def _exceptions_path(org: str, pool_id: int) -> str:
    """Return the address of the pool's exceptions page."""
    return f"{_pool_path(org, pool_id)}/exceptions"


def _page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    organisation: Organisation,
    pool: CapacityPool,
    template: str,
    extra: dict[str, object],
    status: int,
) -> HTMLResponse:
    """Render a staffing page: the organisation's header, the pool's name and links, ``extra``.

    The organisation and the pool come from the use case that read the page's own data, so a page
    view is one authorisation and one read.
    """
    org, pool_id = organisation.slug, pool.id or 0
    return org_page(
        request,
        locale,
        context.principal,
        organisation,
        template,
        {
            "row": pool,
            "list_path": f"{skills_capacity_url(org)}#{POOLS_ANCHOR}",
            "pool_path": _pool_path(org, pool_id),
            "staffing_path": _staffing_path(org, pool_id),
            "exceptions_path": _exceptions_path(org, pool_id),
            "subject_choices": [],
            "done": done_message(request, locale.gettext),
            **extra,
        },
        status=status,
    )


# --- the pool as a home of the shared staffing flow ------------------------------------------


@dataclass(frozen=True)
class _PoolHome:
    """A counted pool as the place whose blocks and exceptions the shared flow edits.

    Every change goes to ``PoolPlanningService``, which authorises again and checks the version
    the form was loaded from; a row that changed since answers 409 with the row as it is now.
    """

    request: Request
    locale: RequestLocale
    context: AdminContext
    org: str
    pool_id: int

    @property
    def staffing_path(self) -> str:
        """Return the address of the pool's staffing page."""
        return _staffing_path(self.org, self.pool_id)

    @property
    def exceptions_path(self) -> str:
        """Return the address of the pool's exceptions page."""
        return _exceptions_path(self.org, self.pool_id)

    def new_form(self) -> FormData:
        """Return an empty form with the page's translator."""
        return FormData({}, self.locale.gettext)

    def read_rule(self, form: FormData) -> ScheduleRule | None:
        """Return the block the form describes (a pool's block has no subjects)."""
        return read_rule(form)

    def read_override(self, form: FormData) -> ScheduleOverride | None:
        """Return the exception the form describes."""
        return read_override(form)

    def refuse(self, form: FormData, error: DomainError) -> None:
        """Add the form error of a refusal; a missing pool, block or exception raises the 404."""
        refuse(form, error, self.locale, "")

    def fail(self, error: DomainError) -> NoReturn:
        """Raise the response of a refusal of a request without a form."""
        raise_unknown(error)

    def is_stale(self, error: DomainError) -> bool:
        """Return whether the refusal says the row changed since the form was loaded."""
        return error.code is ErrorCode.POOL_STAFFING_CHANGED

    @property
    def _service(self) -> PoolPlanningService:
        """Return the use case, as the principal of this request."""
        return pool_planning_service(self.request)

    async def add_rule(self, rule: ScheduleRule) -> None:
        """Add a weekly block."""
        await self._service.add_rule(self.context.principal, self.org, self.pool_id, rule)

    async def update_rule(self, rule_id: int, rule: ScheduleRule, expected: str) -> bool:
        """Change a block that the form loaded as ``expected``."""
        return await self._service.update_rule(
            self.context.principal, self.org, self.pool_id, rule_id, rule, expected
        )

    async def split_rule(
        self, rule_id: int, at: time, capacity: int, label: str | None, expected: str
    ) -> None:
        """Split a block in two."""
        await self._service.split_rule(
            self.context.principal, self.org, self.pool_id, rule_id, at, capacity, label, expected
        )

    async def remove_rule(self, rule_id: int, expected: str) -> None:
        """Remove a block that the form loaded as ``expected``."""
        await self._service.remove_rule(
            self.context.principal, self.org, self.pool_id, rule_id, expected
        )

    async def add_override(self, override: ScheduleOverride) -> None:
        """Add an exception."""
        await self._service.add_override(self.context.principal, self.org, self.pool_id, override)

    async def update_override(
        self, override_id: int, override: ScheduleOverride, expected: str
    ) -> bool:
        """Change an exception that the form loaded as ``expected``."""
        return await self._service.update_override(
            self.context.principal, self.org, self.pool_id, override_id, override, expected
        )

    async def remove_override(self, override_id: int, expected: str) -> None:
        """Remove an exception that the form loaded as ``expected``."""
        await self._service.remove_override(
            self.context.principal, self.org, self.pool_id, override_id, expected
        )

    async def staffing_page(self, form: FormData, status: int) -> HTMLResponse:
        """Render the week with the add-block form ``form``."""
        return await _staffing_response(
            self.request,
            self.locale,
            self.context,
            self.org,
            self.pool_id,
            block=form,
            status=status,
        )

    async def block_page(
        self, rule_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the change form of a block."""
        return await _block_page(
            self.request,
            self.locale,
            self.context,
            self.org,
            self.pool_id,
            rule_id,
            form,
            status,
            conflict,
        )

    async def split_page(
        self, rule_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the split form of a block."""
        return await _split_page(
            self.request,
            self.locale,
            self.context,
            self.org,
            self.pool_id,
            rule_id,
            form,
            status,
            conflict,
        )

    async def exceptions_page(self, form: FormData, status: int) -> HTMLResponse:
        """Render the exceptions with the add-exception form ``form``."""
        return await _exceptions_response(
            self.request, self.locale, self.context, self.org, self.pool_id, form, status
        )

    async def exception_page(
        self, override_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the change form of an exception."""
        return await _exception_page(
            self.request,
            self.locale,
            self.context,
            self.org,
            self.pool_id,
            override_id,
            form,
            status,
            conflict,
        )


# --- time zone and weekly blocks -------------------------------------------------------------


async def _staffing_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    pool_id: int,
    *,
    block: FormData | None = None,
    zone: FormData | None = None,
    status: int = 200,
) -> HTMLResponse:
    """Render the time zone, the shortfalls, the week and the add-block form of a pool."""
    _ = locale.gettext
    zone = zone or FormData({}, _)
    if block is None:
        weekday = request.query_params.get("weekday", "")
        block = FormData({"weekday": weekday} if weekday in WEEKDAYS else {}, _)
    try:
        found = await pool_planning_service(request).staffing(context.principal, org, pool_id)
    except DomainError as error:
        raise_unknown(error)
    return _page(
        request,
        locale,
        context,
        found.organisation,
        found.pool,
        "admin/organisation_pool_staffing.html",
        {
            "timezone": found.timezone,
            "timezone_field": timezone_field(zone, locale, found.timezone),
            "max_waiting_field": max_waiting_field(zone, locale, found.max_waiting),
            **week_card(
                request,
                locale,
                base=_staffing_path(org, pool_id),
                zone=zone_or_none(found.timezone),
                rules=found.rules,
                overrides=found.overrides,
                version=rule_version,
            ),
            "fields": hours_fields(block, locale, POOL_HINTS),
            "shortfalls": shortfall_list(
                found.shortfalls,
                found.shortfall_total,
                found.timezone,
                locale,
                found.shares,
                found.services,
            )
            if found.timezone
            else None,
            "overlaps": overlap_list(found.overlaps, found.services, locale),
            "horizon_days": found.horizon_days,
            "errors": [*zone.errors, *block.errors],
        },
        status,
    )


@router.get("/organisations/{org}/capacity/{pool_id}/staffing", response_class=HTMLResponse)
async def staffing(
    request: Request, locale: Locale, org: str, pool_id: int, context: Manage
) -> HTMLResponse:
    """Show a pool's time zone, weekly blocks and shortfalls; ``?weekday=`` picks the add day."""
    return await _staffing_response(request, locale, context, org, pool_id)


@router.post("/organisations/{org}/capacity/{pool_id}/timezone", response_class=HTMLResponse)
async def set_timezone(
    request: Request, locale: Locale, org: str, pool_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Set the time zone the pool's blocks are read in."""
    form = await read_form(request, locale)
    try:
        changed = await pool_planning_service(request).set_timezone(
            context.principal, org, pool_id, form.text(TIMEZONE_FIELD)
        )
    except DomainError as error:
        refuse(form, error, locale, "")
        return await _staffing_response(
            request, locale, context, org, pool_id, zone=form, status=422
        )
    return redirect_done(_staffing_path(org, pool_id), "zone_changed" if changed else "unchanged")


@router.post("/organisations/{org}/capacity/{pool_id}/waiting", response_class=HTMLResponse)
async def set_max_waiting(
    request: Request, locale: Locale, org: str, pool_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Set how many people without an appointment may wait for the pool (ADR 0121 step 7)."""
    form = await read_form(request, locale)
    limit = form.optional_integer(MAX_WAITING_FIELD)
    if not form.errors:
        try:
            changed = await pool_planning_service(request).set_max_waiting(
                context.principal, org, pool_id, limit
            )
        except DomainError as error:
            refuse(form, error, locale, "")
        else:
            return redirect_done(_staffing_path(org, pool_id), "saved" if changed else "unchanged")
    return await _staffing_response(request, locale, context, org, pool_id, zone=form, status=422)


@router.post("/organisations/{org}/capacity/{pool_id}/staffing", response_class=HTMLResponse)
async def add_block(
    request: Request, locale: Locale, org: str, pool_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Add a weekly block of the pool."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.add_block(home, await read_form(request, locale))


def _form_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    organisation: Organisation,
    pool: CapacityPool,
    *,
    template: str,
    heading: str,
    lead: str,
    action: str,
    button: str,
    cancel: str,
    fields: list[Field],
    form: FormData,
    expected: str,
    status: int = 200,
) -> HTMLResponse:
    """Render the one-form page of a change: a block, a split or an exception.

    ``expected`` is the version of the stored row the form was loaded from; the form sends it
    back and the use case refuses the change if the row is no longer that version.
    """
    return _page(
        request,
        locale,
        context,
        organisation,
        pool,
        template,
        {
            "heading": heading,
            "lead": lead,
            "action": action,
            "button": button,
            "cancel": cancel,
            "fields": fields,
            "expected": expected,
            "kind": form.text("kind") or "closed",
            "kind_error": form.error_for("kind"),
            "errors": form.errors,
        },
        status,
    )


BLOCK_FORM = "admin/organisation_pool_block_form.html"
EXCEPTION_FORM = "admin/organisation_pool_exception_form.html"


async def _block_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    pool_id: int,
    rule_id: int,
    form: FormData,
    status: int = 200,
    conflict: DomainError | None = None,
) -> HTMLResponse:
    """Render the change form of one weekly block.

    After a ``conflict`` it shows the block as it is stored now, with the new version and the
    reason, so the admin looks at it and saves again.
    """
    _ = locale.gettext
    try:
        item = await pool_planning_service(request).rule(context.principal, org, pool_id, rule_id)
    except DomainError as error:
        raise_unknown(error)
    expected = form.text("expected") or item.version
    if not form.values and not form.errors:
        form = FormData(rule_values(item.rule), _)
    if conflict is not None:
        form, expected, status = FormData(rule_values(item.rule), _), item.version, 409
        form.refusal(conflict)
    return _form_page(
        request,
        locale,
        context,
        item.organisation,
        item.pool,
        template=BLOCK_FORM,
        heading=_("admin.hours.edit"),
        lead=_("admin.hours.edit_lead"),
        action=f"{_staffing_path(org, pool_id)}/{rule_id}",
        button=_("admin.save"),
        cancel=_staffing_path(org, pool_id),
        fields=hours_fields(form, locale, POOL_HINTS),
        form=form,
        expected=expected,
        status=status,
    )


@router.get(
    "/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}", response_class=HTMLResponse
)
async def edit_block(
    request: Request, locale: Locale, org: str, pool_id: int, rule_id: int, context: Manage
) -> HTMLResponse:
    """Show the change form of a weekly block, pre-filled with its values."""
    form = FormData({}, locale.gettext)
    return await _block_page(request, locale, context, org, pool_id, rule_id, form)


@router.post(
    "/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}", response_class=HTMLResponse
)
async def update_block(
    request: Request,
    locale: Locale,
    org: str,
    pool_id: int,
    rule_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Change a weekly block; existing appointments stay (decision P3)."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.update_block(home, rule_id, await read_form(request, locale))


async def _split_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    pool_id: int,
    rule_id: int,
    form: FormData,
    status: int = 200,
    conflict: DomainError | None = None,
) -> HTMLResponse:
    """Render the split form of one weekly block, described in words above the inputs."""
    _ = locale.gettext
    try:
        item = await pool_planning_service(request).rule(context.principal, org, pool_id, rule_id)
    except DomainError as error:
        raise_unknown(error)
    expected = form.text("expected") or item.version
    if conflict is not None:
        form, expected, status = FormData({}, _), item.version, 409
        form.refusal(conflict)
    return _form_page(
        request,
        locale,
        context,
        item.organisation,
        item.pool,
        template=BLOCK_FORM,
        heading=_("admin.hours.split_title"),
        lead=_("admin.hours.split_lead", block=block_description(item.rule, locale)),
        action=f"{_staffing_path(org, pool_id)}/{rule_id}/split",
        button=_("admin.hours.split_button"),
        cancel=_staffing_path(org, pool_id),
        fields=split_fields(form, locale, POOL_HINTS),
        form=form,
        expected=expected,
        status=status,
    )


@router.get(
    "/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}/split",
    response_class=HTMLResponse,
)
async def split_block_form(
    request: Request, locale: Locale, org: str, pool_id: int, rule_id: int, context: Manage
) -> HTMLResponse:
    """Show the form that splits a weekly block in two (ADR 0027)."""
    form = FormData({}, locale.gettext)
    return await _split_page(request, locale, context, org, pool_id, rule_id, form)


@router.post(
    "/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}/split",
    response_class=HTMLResponse,
)
async def split_block(
    request: Request,
    locale: Locale,
    org: str,
    pool_id: int,
    rule_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Split a weekly block in two touching blocks; the domain validates and audits."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.split_block(home, rule_id, await read_form(request, locale))


@router.post(
    "/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}/delete",
    response_class=HTMLResponse,
)
async def remove_block(
    request: Request,
    locale: Locale,
    org: str,
    pool_id: int,
    rule_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Remove a weekly block, if it is still the one the page showed."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.remove_block(home, rule_id, await read_form(request, locale))


# --- exceptions ------------------------------------------------------------------------------


async def _exceptions_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    pool_id: int,
    form: FormData,
    status: int = 200,
) -> HTMLResponse:
    """Render the coming exceptions with the add-exception form."""
    try:
        found = await pool_planning_service(request).staffing(context.principal, org, pool_id)
    except DomainError as error:
        raise_unknown(error)
    return _page(
        request,
        locale,
        context,
        found.organisation,
        found.pool,
        "admin/organisation_pool_exceptions.html",
        {
            "timezone": found.timezone,
            "exceptions": exception_views(found.overrides, locale, override_version),
            "exceptions_base": _exceptions_path(org, pool_id),
            "fields": exception_fields(form, locale, POOL_HINTS),
            "kind": form.text("kind") or "closed",
            "kind_error": form.error_for("kind"),
            "errors": form.errors,
        },
        status,
    )


@router.get("/organisations/{org}/capacity/{pool_id}/exceptions", response_class=HTMLResponse)
async def exceptions(
    request: Request, locale: Locale, org: str, pool_id: int, context: Manage
) -> HTMLResponse:
    """Show the coming exceptions of a pool."""
    form = FormData({}, locale.gettext)
    return await _exceptions_response(request, locale, context, org, pool_id, form)


@router.post("/organisations/{org}/capacity/{pool_id}/exceptions", response_class=HTMLResponse)
async def add_exception(
    request: Request, locale: Locale, org: str, pool_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Close a date or give it its own blocks."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.add_exception(home, await read_form(request, locale))


async def _exception_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    pool_id: int,
    override_id: int,
    form: FormData,
    status: int = 200,
    conflict: DomainError | None = None,
) -> HTMLResponse:
    """Render the change form of one exception (after a ``conflict``: as it is stored now)."""
    _ = locale.gettext
    try:
        item = await pool_planning_service(request).override(
            context.principal, org, pool_id, override_id
        )
    except DomainError as error:
        raise_unknown(error)
    expected = form.text("expected") or item.version
    if not form.values and not form.errors:
        form = FormData(override_values(item.override), _)
    if conflict is not None:
        form, expected, status = FormData(override_values(item.override), _), item.version, 409
        form.refusal(conflict)
    return _form_page(
        request,
        locale,
        context,
        item.organisation,
        item.pool,
        template=EXCEPTION_FORM,
        heading=_("admin.exceptions.edit"),
        lead=_("admin.exceptions.edit_lead"),
        action=f"{_exceptions_path(org, pool_id)}/{override_id}",
        button=_("admin.save"),
        cancel=_exceptions_path(org, pool_id),
        fields=exception_fields(form, locale, POOL_HINTS),
        form=form,
        expected=expected,
        status=status,
    )


@router.get(
    "/organisations/{org}/capacity/{pool_id}/exceptions/{override_id}",
    response_class=HTMLResponse,
)
async def edit_exception(
    request: Request, locale: Locale, org: str, pool_id: int, override_id: int, context: Manage
) -> HTMLResponse:
    """Show the change form of an exception, pre-filled with its values."""
    form = FormData({}, locale.gettext)
    return await _exception_page(request, locale, context, org, pool_id, override_id, form)


@router.post(
    "/organisations/{org}/capacity/{pool_id}/exceptions/{override_id}",
    response_class=HTMLResponse,
)
async def update_exception(
    request: Request,
    locale: Locale,
    org: str,
    pool_id: int,
    override_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Change an exception; existing appointments stay (decision P3)."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.update_exception(home, override_id, await read_form(request, locale))


@router.post(
    "/organisations/{org}/capacity/{pool_id}/exceptions/{override_id}/delete",
    response_class=HTMLResponse,
)
async def remove_exception(
    request: Request,
    locale: Locale,
    org: str,
    pool_id: int,
    override_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Remove an exception, if it is still the one the page showed."""
    home = _PoolHome(request, locale, context, org, pool_id)
    return await flows.remove_exception(home, override_id, await read_form(request, locale))
