"""Admin routes for a service's weekly staffing and exceptions (ADR 0027, ADR 0084 step 5).

Every route depends on exactly one ``RequirePermission(schedule.manage)`` with a recent login.
Changes are POST forms with the Fetch Metadata check, answered with a redirect and a
confirmation; ``PlanningService`` authorises again, validates the whole schedule and audits.
The flow of the changes is the one of the pool's tab (``staffing_flows``); this module is the
service's side of it.

    GET  /admin/groups/{slug}/staffing             schedule.manage   weekly staffing blocks
    POST /admin/groups/{slug}/staffing             schedule.manage   add a block
    GET  /admin/groups/{slug}/staffing/{id}        schedule.manage   change-block form
    POST /admin/groups/{slug}/staffing/{id}        schedule.manage   change a block
    GET  /admin/groups/{slug}/staffing/{id}/split  schedule.manage   split-block form
    POST /admin/groups/{slug}/staffing/{id}/split  schedule.manage   split a block in two
    POST /admin/groups/{slug}/staffing/{id}/delete schedule.manage   remove a block
    GET  /admin/groups/{slug}/hours[/{id}]         schedule.manage   301 to /staffing[/{id}]
    GET  /admin/groups/{slug}/exceptions           schedule.manage   staffing exceptions
    POST /admin/groups/{slug}/exceptions           schedule.manage   add an exception
    GET  /admin/groups/{slug}/exceptions/{id}      schedule.manage   change-exception form
    POST /admin/groups/{slug}/exceptions/{id}      schedule.manage   change an exception
    POST /admin/groups/{slug}/exceptions/{id}/delete schedule.manage remove an exception

The staffing pages lived at ``/hours`` before ADR 0027; the old GET paths redirect
permanently so bookmarks keep working. Python names still say "hours" and "rule": ADR 0027
dropped the rename of phase C on purpose.
"""

from dataclasses import dataclass
from datetime import time
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.admin import staffing_flows as flows
from app.admin.authz import AdminContext, RequirePermission
from app.admin.block_subjects import block_subject_values, read_block_subjects, subject_choices
from app.admin.forms import FormData, raise_refusal, read_form
from app.admin.group_routes import ManageGroup, group_page, planning_service
from app.admin.pages import Locale, SameOrigin
from app.admin.shortfalls import group_shortfalls
from app.admin.staffing_views import (
    WEEKDAYS,
    SubjectReader,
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
from app.domain.errors import DomainError, ErrorCode
from app.domain.planning import PlanningService
from app.domain.scheduling import ScheduleOverride, ScheduleRule
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)


def _staffing_path(slug: str) -> str:
    """Return the path of the group's staffing page (``/hours`` before ADR 0027)."""
    return f"/admin/groups/{slug}/staffing"


def _exceptions_path(slug: str) -> str:
    """Return the path of the group's exceptions page."""
    return f"/admin/groups/{slug}/exceptions"


def _subjects(form: FormData, context: AdminContext) -> SubjectReader:
    """Return the reader of the subjects ticked on a block form of the context's group."""
    return lambda: read_block_subjects(form, context.group.group)


def _rule_form_values(rule: ScheduleRule) -> dict[str, str]:
    """Return a stored rule as form values, with its subjects ticked."""
    return {**rule_values(rule), **block_subject_values(rule.window)}


def _override_form_values(override: ScheduleOverride) -> dict[str, str]:
    """Return a stored exception as form values, with its subjects ticked."""
    return {**override_values(override), **block_subject_values(override.window)}


async def _hours_response(
    request: Request, locale: RequestLocale, context: AdminContext, form: FormData, status: int
) -> HTMLResponse:
    """Render the weekly staffing blocks with the add-block form."""
    group = context.group.group
    schedule = await planning_service(request).schedule(context.principal, group.slug)
    return group_page(
        request,
        locale,
        context,
        "admin/group_hours.html",
        {
            **week_card(
                request,
                locale,
                base=_staffing_path(group.slug),
                zone=group.tz,
                rules=schedule.rules,
                overrides=schedule.overrides,
            ),
            "fields": hours_fields(form, locale),
            "subject_choices": subject_choices(form, group, locale),
            "errors": form.errors,
            "shortfalls": await group_shortfalls(request, locale, context),
        },
        status,
    )


def _edit_hours_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    rule_id: int,
    form: FormData,
    status: int,
) -> HTMLResponse:
    """Render the change form of one weekly block."""
    return group_page(
        request,
        locale,
        context,
        "admin/group_hours_edit.html",
        {
            "rule_id": rule_id,
            "fields": hours_fields(form, locale),
            "subject_choices": subject_choices(form, context.group.group, locale),
            "errors": form.errors,
        },
        status,
    )


def _split_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    rule: ScheduleRule,
    form: FormData,
    status: int,
) -> HTMLResponse:
    """Render the split form of one weekly block, described in words above the inputs."""
    _ = locale.gettext
    block = block_description(rule, locale)
    return group_page(
        request,
        locale,
        context,
        "admin/group_hours_split.html",
        {
            "rule_id": rule.id,
            "lead": _("admin.hours.split_lead", block=block),
            "fields": split_fields(form, locale),
            "errors": form.errors,
        },
        status,
    )


async def _exceptions_response(
    request: Request, locale: RequestLocale, context: AdminContext, form: FormData, status: int
) -> HTMLResponse:
    """Render the exceptions with the add-exception form."""
    schedule = await planning_service(request).schedule(context.principal, context.group.group.slug)
    return group_page(
        request,
        locale,
        context,
        "admin/group_exceptions.html",
        {
            "exceptions": exception_views(schedule.overrides, locale),
            "fields": exception_fields(form, locale),
            "subject_choices": subject_choices(form, context.group.group, locale),
            "kind": form.text("kind") or "closed",
            "kind_error": form.error_for("kind"),
            "errors": form.errors,
            "shortfalls": await group_shortfalls(request, locale, context),
        },
        status,
    )


def _edit_exception_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    override_id: int,
    form: FormData,
    status: int,
) -> HTMLResponse:
    """Render the change form of one exception (ADR 0084 step 5)."""
    return group_page(
        request,
        locale,
        context,
        "admin/group_exception_edit.html",
        {
            "override_id": override_id,
            "fields": exception_fields(form, locale),
            "subject_choices": subject_choices(form, context.group.group, locale),
            "kind": form.text("kind") or "closed",
            "kind_error": form.error_for("kind"),
            "errors": form.errors,
        },
        status,
    )


# --- the service as a home of the shared staffing flow ---------------------------------------


@dataclass(frozen=True)
class _GroupHome:
    """A service as the place whose blocks and exceptions the shared flow edits.

    A service's rows carry no version: ``expected`` is ignored and the schedule is validated as
    a whole by ``PlanningService``, which also authorises again and audits.
    """

    request: Request
    locale: RequestLocale
    context: AdminContext

    @property
    def _slug(self) -> str:
        """Return the slug of the group this request is about."""
        return self.context.group.group.slug

    @property
    def _service(self) -> PlanningService:
        """Return the use case."""
        return planning_service(self.request)

    @property
    def staffing_path(self) -> str:
        """Return the address of the group's staffing page."""
        return _staffing_path(self._slug)

    @property
    def exceptions_path(self) -> str:
        """Return the address of the group's exceptions page."""
        return _exceptions_path(self._slug)

    def new_form(self) -> FormData:
        """Return an empty form with the page's translator."""
        return FormData({}, self.locale.gettext)

    def read_rule(self, form: FormData) -> ScheduleRule | None:
        """Return the block the form describes, with the subjects ticked on it."""
        return read_rule(form, _subjects(form, self.context))

    def read_override(self, form: FormData) -> ScheduleOverride | None:
        """Return the exception the form describes, with the subjects ticked on it."""
        return read_override(form, _subjects(form, self.context))

    def refuse(self, form: FormData, error: DomainError) -> None:
        """Add the form error of a refusal; a block or exception the group lacks raises it."""
        raise_refusal(error)
        if error.code is ErrorCode.SCHEDULE_ITEM_NOT_FOUND:
            raise error
        form.refusal(error)

    def fail(self, error: DomainError) -> NoReturn:
        """Raise the response of a refusal of a request without a form."""
        raise_refusal(error)
        raise error

    def is_stale(self, error: DomainError) -> bool:
        """Return whether the row changed meanwhile; a service's rows have no version, so never."""
        return False

    async def add_rule(self, rule: ScheduleRule) -> None:
        """Add a weekly block."""
        await self._service.add_rule(self.context.principal, self._slug, rule)

    async def update_rule(self, rule_id: int, rule: ScheduleRule, expected: str) -> bool:
        """Change a block; existing bookings keep their slots."""
        return await self._service.update_rule(self.context.principal, self._slug, rule_id, rule)

    async def split_rule(
        self, rule_id: int, at: time, capacity: int, label: str | None, expected: str
    ) -> None:
        """Split a block in two touching blocks."""
        await self._service.split_rule(
            self.context.principal, self._slug, rule_id, at, capacity, label
        )

    async def remove_rule(self, rule_id: int, expected: str) -> None:
        """Remove a weekly block."""
        await self._service.remove_rule(self.context.principal, self._slug, rule_id)

    async def add_override(self, override: ScheduleOverride) -> None:
        """Add an exception."""
        await self._service.add_override(self.context.principal, self._slug, override)

    async def update_override(
        self, override_id: int, override: ScheduleOverride, expected: str
    ) -> bool:
        """Change an exception; bookings made on the old day keep their slots."""
        return await self._service.update_override(
            self.context.principal, self._slug, override_id, override
        )

    async def remove_override(self, override_id: int, expected: str) -> None:
        """Remove an exception."""
        await self._service.remove_override(self.context.principal, self._slug, override_id)

    async def staffing_page(self, form: FormData, status: int) -> HTMLResponse:
        """Render the week with the add-block form ``form``."""
        return await _hours_response(self.request, self.locale, self.context, form, status)

    async def _stored_rule(self, rule_id: int) -> ScheduleRule:
        """Return the group's block ``rule_id``; a refusal or unknown id becomes the HTTP error."""
        try:
            return await self._service.rule(self.context.principal, self._slug, rule_id)
        except DomainError as error:
            self.fail(error)

    async def block_page(
        self, rule_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the change form of a block, pre-filled with its values when the form is empty."""
        if not form.values:
            rule = await self._stored_rule(rule_id)
            form = FormData(_rule_form_values(rule), self.locale.gettext)
        return _edit_hours_response(self.request, self.locale, self.context, rule_id, form, status)

    async def split_page(
        self, rule_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the split form of a block."""
        rule = await self._stored_rule(rule_id)
        return _split_response(self.request, self.locale, self.context, rule, form, status)

    async def exceptions_page(self, form: FormData, status: int) -> HTMLResponse:
        """Render the exceptions with the add-exception form ``form``."""
        return await _exceptions_response(self.request, self.locale, self.context, form, status)

    async def exception_page(
        self, override_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the change form of an exception, pre-filled when the form is empty."""
        if not form.values:
            try:
                override = await self._service.override(
                    self.context.principal, self._slug, override_id
                )
            except DomainError as error:
                self.fail(error)
            form = FormData(_override_form_values(override), self.locale.gettext)
        return _edit_exception_response(
            self.request, self.locale, self.context, override_id, form, status
        )


def _home(request: Request, locale: RequestLocale, context: AdminContext) -> _GroupHome:
    """Return the home of the context's group for the shared flow."""
    return _GroupHome(request, locale, context)


# --- weekly blocks ---------------------------------------------------------------------------


@router.get("/groups/{slug}/staffing", response_class=HTMLResponse)
async def hours(request: Request, locale: Locale, slug: str, context: ManageGroup) -> HTMLResponse:
    """Show the weekly staffing; ``?weekday=`` preselects the day of the add form."""
    weekday = request.query_params.get("weekday", "")
    values = {"weekday": weekday} if weekday in WEEKDAYS else {}
    return await _hours_response(request, locale, context, FormData(values, locale.gettext), 200)


@router.post("/groups/{slug}/staffing", response_class=HTMLResponse)
async def add_hours(
    request: Request, locale: Locale, slug: str, _: SameOrigin, context: ManageGroup
) -> Response:
    """Add a weekly staffing block."""
    return await flows.add_block(_home(request, locale, context), await read_form(request, locale))


@router.get("/groups/{slug}/staffing/{rule_id}", response_class=HTMLResponse)
async def edit_hours(
    request: Request, locale: Locale, slug: str, rule_id: int, context: ManageGroup
) -> HTMLResponse:
    """Show the change form of a weekly block, pre-filled with its values."""
    home = _home(request, locale, context)
    return await home.block_page(rule_id, home.new_form(), 200, None)


@router.post("/groups/{slug}/staffing/{rule_id}", response_class=HTMLResponse)
async def update_hours(
    request: Request, locale: Locale, slug: str, rule_id: int, _: SameOrigin, context: ManageGroup
) -> Response:
    """Change a weekly block; existing bookings keep their slots."""
    form = await read_form(request, locale)
    return await flows.update_block(_home(request, locale, context), rule_id, form)


@router.get("/groups/{slug}/staffing/{rule_id}/split", response_class=HTMLResponse)
async def split_hours_form(
    request: Request, locale: Locale, slug: str, rule_id: int, context: ManageGroup
) -> HTMLResponse:
    """Show the form that splits a weekly block in two (ADR 0027)."""
    home = _home(request, locale, context)
    return await home.split_page(rule_id, home.new_form(), 200, None)


@router.post("/groups/{slug}/staffing/{rule_id}/split", response_class=HTMLResponse)
async def split_hours(
    request: Request, locale: Locale, slug: str, rule_id: int, _: SameOrigin, context: ManageGroup
) -> Response:
    """Split a weekly block in two touching blocks; the domain validates and audits."""
    form = await read_form(request, locale)
    return await flows.split_block(_home(request, locale, context), rule_id, form)


@router.post("/groups/{slug}/staffing/{rule_id}/delete", response_class=HTMLResponse)
async def remove_hours(
    request: Request, locale: Locale, slug: str, rule_id: int, _: SameOrigin, context: ManageGroup
) -> Response:
    """Remove a weekly block."""
    form = await read_form(request, locale)
    return await flows.remove_block(_home(request, locale, context), rule_id, form)


OldStaffingPath = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.SCHEDULE_MANAGE, group_param="slug")),
]
"""The redirects check the same permission (not ``fresh``: the target page asks for that)."""


@router.get("/groups/{slug}/hours")
async def old_hours(request: Request, slug: str, context: OldStaffingPath) -> Response:
    """Redirect permanently to the staffing page, keeping only a valid ``?weekday=``."""
    weekday = request.query_params.get("weekday", "")
    query = f"?weekday={weekday}" if weekday in WEEKDAYS else ""
    return RedirectResponse(_staffing_path(slug) + query, status_code=301)


@router.get("/groups/{slug}/hours/{rule_id}")
async def old_edit_hours(slug: str, rule_id: int, context: OldStaffingPath) -> Response:
    """Redirect permanently to the change form of the block at its staffing path."""
    return RedirectResponse(f"{_staffing_path(slug)}/{rule_id}", status_code=301)


# --- exceptions ------------------------------------------------------------------------------


@router.get("/groups/{slug}/exceptions", response_class=HTMLResponse)
async def exceptions(
    request: Request, locale: Locale, slug: str, context: ManageGroup
) -> HTMLResponse:
    """Show the upcoming exceptions."""
    return await _exceptions_response(request, locale, context, FormData({}, locale.gettext), 200)


@router.post("/groups/{slug}/exceptions", response_class=HTMLResponse)
async def add_exception(
    request: Request, locale: Locale, slug: str, _: SameOrigin, context: ManageGroup
) -> Response:
    """Close a date or give it its own hours."""
    form = await read_form(request, locale)
    return await flows.add_exception(_home(request, locale, context), form)


@router.get("/groups/{slug}/exceptions/{override_id}", response_class=HTMLResponse)
async def edit_exception(
    request: Request, locale: Locale, slug: str, override_id: int, context: ManageGroup
) -> HTMLResponse:
    """Show the change form of an exception, pre-filled with its values."""
    home = _home(request, locale, context)
    return await home.exception_page(override_id, home.new_form(), 200, None)


@router.post("/groups/{slug}/exceptions/{override_id}", response_class=HTMLResponse)
async def update_exception(
    request: Request,
    locale: Locale,
    slug: str,
    override_id: int,
    _: SameOrigin,
    context: ManageGroup,
) -> Response:
    """Change an exception; bookings made on the old day keep their slots."""
    form = await read_form(request, locale)
    return await flows.update_exception(_home(request, locale, context), override_id, form)


@router.post("/groups/{slug}/exceptions/{override_id}/delete", response_class=HTMLResponse)
async def remove_exception(
    request: Request,
    locale: Locale,
    slug: str,
    override_id: int,
    _: SameOrigin,
    context: ManageGroup,
) -> Response:
    """Remove an exception."""
    form = await read_form(request, locale)
    return await flows.remove_exception(_home(request, locale, context), override_id, form)
