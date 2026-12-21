"""The one flow of weekly blocks and exceptions, shared by a service's and a pool's staffing tabs.

Both tabs do the same things with the same forms: read the form, ask the use case, answer a
refusal in the form, a stale row with the row as it is stored now, and a success with a
redirect and a confirmation (ADR 0122 step 4). What differs is who is staffed: a service
(``PlanningService``, by slug, with subjects on its blocks) or a counted pool
(``PoolPlanningService``, by organisation and pool, with a version on every row). A *home* says
that difference once; the functions here are the flow.

A route declares its own path parameters and permission and then hands the form to one of
these functions together with its home. The home never decides a right: every call goes to a
use case that authorises again.
"""

from datetime import time
from typing import NoReturn, Protocol

from starlette.responses import HTMLResponse, Response

from app.admin.forms import FormData, redirect_done
from app.domain.errors import DomainError
from app.domain.scheduling import ScheduleOverride, ScheduleRule


class StaffingHome(Protocol):
    """One place whose weekly blocks and exceptions are edited: a service or a pool."""

    @property
    def staffing_path(self) -> str:
        """Return the address of the weekly blocks."""
        ...

    @property
    def exceptions_path(self) -> str:
        """Return the address of the exceptions."""
        ...

    def new_form(self) -> FormData:
        """Return an empty form with the page's translator."""
        ...

    def read_rule(self, form: FormData) -> ScheduleRule | None:
        """Return the block the form describes; ``None`` with the errors on the form."""
        ...

    def read_override(self, form: FormData) -> ScheduleOverride | None:
        """Return the exception the form describes; ``None`` with the errors on the form."""
        ...

    def refuse(self, form: FormData, error: DomainError) -> None:
        """Put a refusal on the form, or raise the response of one that is no form error."""
        ...

    def fail(self, error: DomainError) -> NoReturn:
        """Raise the response of a refusal of a request that has no form."""
        ...

    def is_stale(self, error: DomainError) -> bool:
        """Return whether the refusal says the row changed since the form was loaded."""
        ...

    async def add_rule(self, rule: ScheduleRule) -> None:
        """Add a weekly block."""
        ...

    async def update_rule(self, rule_id: int, rule: ScheduleRule, expected: str) -> bool:
        """Change a block; return whether anything changed."""
        ...

    async def split_rule(
        self, rule_id: int, at: time, capacity: int, label: str | None, expected: str
    ) -> None:
        """Split a block in two."""
        ...

    async def remove_rule(self, rule_id: int, expected: str) -> None:
        """Remove a block."""
        ...

    async def add_override(self, override: ScheduleOverride) -> None:
        """Add an exception."""
        ...

    async def update_override(
        self, override_id: int, override: ScheduleOverride, expected: str
    ) -> bool:
        """Change an exception; return whether anything changed."""
        ...

    async def remove_override(self, override_id: int, expected: str) -> None:
        """Remove an exception."""
        ...

    async def staffing_page(self, form: FormData, status: int) -> HTMLResponse:
        """Render the week with the add-block form ``form``."""
        ...

    async def block_page(
        self, rule_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the change form of a block (after a ``conflict``: as it is stored now)."""
        ...

    async def split_page(
        self, rule_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the split form of a block."""
        ...

    async def exceptions_page(self, form: FormData, status: int) -> HTMLResponse:
        """Render the exceptions with the add-exception form ``form``."""
        ...

    async def exception_page(
        self, override_id: int, form: FormData, status: int, conflict: DomainError | None
    ) -> HTMLResponse:
        """Render the change form of an exception (after a ``conflict``: as it is stored now)."""
        ...


def _expected(form: FormData) -> str:
    """Return the version of the row the form was loaded from; empty where nothing checks it."""
    return form.text("expected")


def _notice(home: StaffingHome, error: DomainError) -> FormData:
    """Return an empty form that carries the refusal ``error`` as its error summary."""
    form = home.new_form()
    form.refusal(error)
    return form


async def add_block(home: StaffingHome, form: FormData) -> Response:
    """Add a weekly block; a refused form is shown again with its errors."""
    rule = home.read_rule(form)
    if rule is not None:
        try:
            await home.add_rule(rule)
        except DomainError as error:
            home.refuse(form, error)
        else:
            return redirect_done(home.staffing_path, "added")
    return await home.staffing_page(form, 422)


async def update_block(home: StaffingHome, rule_id: int, form: FormData) -> Response:
    """Change a weekly block; a block that changed meanwhile is shown as it is stored now."""
    rule = home.read_rule(form)
    if rule is not None:
        try:
            changed = await home.update_rule(rule_id, rule, _expected(form))
        except DomainError as error:
            if home.is_stale(error):
                return await home.block_page(rule_id, form, 409, error)
            home.refuse(form, error)
        else:
            return redirect_done(home.staffing_path, "saved" if changed else "unchanged")
    return await home.block_page(rule_id, form, 422, None)


async def split_block(home: StaffingHome, rule_id: int, form: FormData) -> Response:
    """Split a weekly block in two touching blocks; the domain validates and audits."""
    at, capacity = form.clock("split_at"), form.integer("capacity")
    label = form.optional_text("label")
    if not form.errors and at is not None and capacity is not None:
        try:
            await home.split_rule(rule_id, at, capacity, label, _expected(form))
        except DomainError as error:
            if home.is_stale(error):
                return await home.split_page(rule_id, form, 409, error)
            home.refuse(form, error)
        else:
            return redirect_done(home.staffing_path, "saved")
    return await home.split_page(rule_id, form, 422, None)


async def remove_block(home: StaffingHome, rule_id: int, form: FormData) -> Response:
    """Remove a weekly block, if it is still the one the page showed."""
    try:
        await home.remove_rule(rule_id, _expected(form))
    except DomainError as error:
        if not home.is_stale(error):
            home.fail(error)
        return await home.staffing_page(_notice(home, error), 409)
    return redirect_done(home.staffing_path, "removed")


async def add_exception(home: StaffingHome, form: FormData) -> Response:
    """Close a date or give it its own blocks."""
    override = home.read_override(form)
    if override is not None:
        try:
            await home.add_override(override)
        except DomainError as error:
            home.refuse(form, error)
        else:
            return redirect_done(home.exceptions_path, "added")
    return await home.exceptions_page(form, 422)


async def update_exception(home: StaffingHome, override_id: int, form: FormData) -> Response:
    """Change an exception; one that changed meanwhile is shown as it is stored now."""
    override = home.read_override(form)
    if override is not None:
        try:
            changed = await home.update_override(override_id, override, _expected(form))
        except DomainError as error:
            if home.is_stale(error):
                return await home.exception_page(override_id, form, 409, error)
            home.refuse(form, error)
        else:
            return redirect_done(home.exceptions_path, "saved" if changed else "unchanged")
    return await home.exception_page(override_id, form, 422, None)


async def remove_exception(home: StaffingHome, override_id: int, form: FormData) -> Response:
    """Remove an exception, if it is still the one the page showed."""
    try:
        await home.remove_override(override_id, _expected(form))
    except DomainError as error:
        if not home.is_stale(error):
            home.fail(error)
        return await home.exceptions_page(_notice(home, error), 409)
    return redirect_done(home.exceptions_path, "removed")
