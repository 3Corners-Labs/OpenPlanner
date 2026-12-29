"""The *Log destinations* screen: where copies of the log go (ADR 0085 step 4).

Platform → Log destinations. Everyone with ``logging.view`` (superuser, auditor) sees the
destinations and the status each process reports; every change needs ``logging.manage``
(locked to the superuser) and a fresh login. Changes are POST forms with the Fetch Metadata
check. The credential is write-only: a stored one reads as set with a *Replace* control, a blank
field keeps it (ADR 0008, ADR 0135). The page shows reasons and status codes, never a
platform's own text and never an address with a secret in it (the domain refuses one).

*Send test line* delivers one real line and shows the verdict at once; the verdict is audited.

    GET  /admin/logging                              logging.view
    GET  /admin/logging/new                          logging.manage
    POST /admin/logging                              logging.manage
    GET  /admin/logging/{destination_id}             logging.view
    POST /admin/logging/{destination_id}             logging.manage
    POST /admin/logging/{destination_id}/enable      logging.manage
    POST /admin/logging/{destination_id}/delete      logging.manage
    POST /admin/logging/{destination_id}/test        logging.manage
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.admin.approval_gate import Words, draft_lines, wait_for_approval
from app.admin.authz import AdminContext, Proof, RequirePermission
from app.admin.channel_fields import secret_field
from app.admin.forms import (
    Field,
    FormData,
    done_message,
    options,
    raise_refusal,
    read_form,
    redirect_done,
)
from app.admin.pages import Locale, SameOrigin, admin_moment, with_manual
from app.admin.pages import page as _page
from app.domain.authorization import Permission
from app.domain.errors import DomainError
from app.domain.held_changes import HeldKind, Line
from app.domain.log_destination_service import LogDestinationService
from app.domain.log_destinations import (
    LEVELS,
    SHIPPED_CATEGORIES,
    DestinationDraft,
    DestinationKind,
    DestinationStatus,
    LogDestination,
    Reason,
    State,
    validate_draft,
)
from app.domain.log_events import LogCategory
from app.web.errors import FormError
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

View = Annotated[AdminContext, Depends(RequirePermission(Permission.LOGGING_VIEW))]
Manage = Annotated[
    AdminContext,
    Depends(
        RequirePermission(
            Permission.LOGGING_MANAGE,
            proof=Proof.EVERYONE,
        )
    ),
]

KIND_LABELS: dict[DestinationKind, str] = {
    DestinationKind.SYSLOG: "admin.logging.kind.syslog",
    DestinationKind.SPLUNK_HEC: "admin.logging.kind.splunk_hec",
    DestinationKind.ELASTIC: "admin.logging.kind.elastic",
    DestinationKind.HTTP: "admin.logging.kind.http",
}
"""Label per kind; a test checks every kind has one."""

REASON_LABELS: dict[str, str] = {
    Reason.UNREACHABLE.value: "admin.logging.reason.unreachable",
    Reason.REFUSED.value: "admin.logging.reason.refused",
    Reason.TLS.value: "admin.logging.reason.tls",
    Reason.SERVER.value: "admin.logging.reason.server",
    Reason.NOT_READY.value: "admin.logging.reason.not_ready",
}
"""Explanation per reason; a test checks every reason has one."""

_WHICH = "admin.approvals.line.destination"
"""Names the destination for who approves a change of it."""

CATEGORY_LABELS: dict[LogCategory, str] = {
    LogCategory.AUDIT: "admin.logging.category.audit",
    LogCategory.SYSTEM: "admin.logging.category.system",
    LogCategory.SECURITY: "admin.logging.category.security",
    LogCategory.AUTHZ: "admin.logging.category.authz",
}
"""Label per audit category a destination may take."""

LEVEL_LABELS: dict[str, str] = {
    "trace": "admin.logging.level.trace",
    "debug": "admin.logging.level.debug",
    "info": "admin.logging.level.info",
    "warning": "admin.logging.level.warning",
    "error": "admin.logging.level.error",
    "critical": "admin.logging.level.critical",
}
"""Label per minimum level."""

FIELD_NAMES = frozenset(
    {"name", "kind", "address", "index", "source", "min_level", "categories", "ca_pem", "secret"}
)
"""The inputs a domain refusal may point at."""

BASE = "/admin/logging"


def service(request: Request) -> LogDestinationService:
    """Return the application's log destination service."""
    found: LogDestinationService = request.app.state.log_destination_service
    return found


def _shipping_on(request: Request) -> bool:
    """Return whether the host's kill switch ``LOG_SHIPPING_ENABLED`` leaves shipping on."""
    return bool(request.app.state.settings.log_shipping_enabled)


def _url(destination_id: int | None = None) -> str:
    """Return the list, or the page of one destination."""
    return f"{BASE}/{destination_id}" if destination_id is not None else BASE


@dataclass(frozen=True)
class StatusView:
    """What one process reports, translated for the page."""

    service: str
    state: State
    sent: int
    dropped: int
    failed: int
    queued: int
    last_ok: str | None
    last_error: str | None
    reason: str | None
    updated: str | None


@dataclass(frozen=True)
class DestinationView:
    """A destination as the page shows it; never a credential."""

    destination: LogDestination
    kind_label: str
    categories: list[str]
    level_label: str
    tested: str | None
    updated: str
    health: State
    """The worst state any process reports: failing, else ok, else idle."""
    status: list[StatusView]


def _status(request: Request, locale: RequestLocale, reported: DestinationStatus) -> StatusView:
    """Translate one process's status."""
    _ = locale.gettext
    return StatusView(
        reported.service,
        reported.state,
        reported.sent,
        reported.dropped,
        reported.failed,
        reported.queued,
        admin_moment(request, locale, reported.last_ok_at) if reported.last_ok_at else None,
        admin_moment(request, locale, reported.last_error_at) if reported.last_error_at else None,
        _(REASON_LABELS[reported.last_error]) if reported.last_error in REASON_LABELS else None,
        admin_moment(request, locale, reported.updated_at) if reported.updated_at else None,
    )


def _health(reported: list[DestinationStatus]) -> State:
    """Return failing if any process fails, else ok if any works, else idle."""
    states = {s.state for s in reported}
    if State.FAILING in states:
        return State.FAILING
    return State.OK if State.OK in states else State.IDLE


def _view(
    request: Request,
    locale: RequestLocale,
    destination: LogDestination,
    reported: list[DestinationStatus],
) -> DestinationView:
    """Translate a destination and its status for the list and the detail page."""
    _ = locale.gettext
    return DestinationView(
        destination,
        _(KIND_LABELS[destination.kind]),
        [_(CATEGORY_LABELS[c]) for c in SHIPPED_CATEGORIES if c in destination.categories],
        _(LEVEL_LABELS.get(destination.min_level, LEVEL_LABELS["info"])),
        admin_moment(request, locale, destination.tested_at) if destination.tested_at else None,
        admin_moment(request, locale, destination.updated_at),
        _health(reported),
        [_status(request, locale, s) for s in reported],
    )


def _fields(
    request: Request,
    locale: RequestLocale,
    form: FormData,
    current: LogDestination | None,
) -> list[Field]:
    """Return the inputs of the form, from the submission or the stored destination."""
    _ = locale.gettext

    def value(name: str, stored: str) -> str:
        return form.values.get(name, stored) if form.values else stored

    fields = [
        Field(
            "name",
            _("admin.logging.name"),
            value=value("name", current.name if current else ""),
            hint=_("admin.logging.name_hint"),
            attributes={"maxlength": "80"},
        ),
        Field(
            "kind",
            _("admin.logging.kind"),
            kind="select",
            value=value("kind", current.kind.value if current else DestinationKind.SYSLOG.value),
            hint=_("admin.logging.kind_hint"),
            options=options((k.value, _(KIND_LABELS[k])) for k in DestinationKind),
        ),
        Field(
            "address",
            _("admin.logging.address"),
            kind="url",
            value=value("address", current.address if current else ""),
            hint=_("admin.logging.address_hint"),
            attributes={"maxlength": "500", "autocomplete": "off"},
        ),
        secret_field(
            "secret",
            _("admin.logging.secret"),
            _("admin.logging.secret_hint"),
            form,
            is_set=bool(current and current.secret_set),
            required=False,
        ),
        Field(
            "index",
            _("admin.logging.index"),
            value=value("index", current.index if current else ""),
            hint=_("admin.logging.index_hint"),
            required=False,
            attributes={"maxlength": "120"},
        ),
        Field(
            "source",
            _("admin.logging.source"),
            value=value("source", current.source if current else ""),
            hint=_("admin.logging.source_hint"),
            required=False,
            attributes={"maxlength": "120"},
        ),
        Field(
            "min_level",
            _("admin.logging.min_level"),
            kind="select",
            value=value("min_level", current.min_level if current else "info"),
            hint=_("admin.logging.min_level_hint"),
            options=options((level, _(LEVEL_LABELS[level])) for level in LEVELS),
        ),
        Field(
            "ca_pem",
            _("admin.logging.ca_pem"),
            kind="textarea",
            value=value("ca_pem", current.ca_pem if current else ""),
            hint=_("admin.logging.ca_pem_hint"),
            required=False,
            attributes={"rows": "5", "spellcheck": "false", "autocomplete": "off"},
        ),
    ]
    filled = [
        Field(**{**f.__dict__, "error": form.error_for(f.name)}) if form.errors else f
        for f in fields
    ]
    return with_manual(request, locale, filled)


def _boxes() -> dict[str, str]:
    """Return the label of every checkbox by its name: the categories, then the two opt-ins."""
    return {f"category_{c.value}": CATEGORY_LABELS[c] for c in SHIPPED_CATEGORIES} | {
        "include_trace": "admin.logging.include_trace",
        "include_diagnostic": "admin.logging.include_diagnostic",
    }


def _ticked(of: LogDestination | DestinationDraft) -> dict[str, bool]:
    """Return which checkboxes are ticked for a destination, by name."""
    return {f"category_{c.value}": c in of.categories for c in SHIPPED_CATEGORIES} | {
        "include_trace": of.include_trace,
        "include_diagnostic": of.include_diagnostic,
    }


def _choices(
    locale: RequestLocale, form: FormData, current: LogDestination | None
) -> dict[str, object]:
    """Return the checkboxes: the audit categories and the two opt-ins."""
    if form.values:
        ticked = {name: form.text(name) == "on" for name in _boxes()}
    else:
        ticked = _ticked(current or DestinationDraft("", DestinationKind.HTTP, ""))
    return ticked | {
        "categories": [
            {"name": name, "label": locale.gettext(label), "checked": ticked[name]}
            for name, label in _boxes().items()
            if name.startswith("category_")
        ],
    }


def _draft(form: FormData) -> DestinationDraft:
    """Build the draft from the form; the domain validates it.

    An unknown kind or level is passed on as an invalid value and refused there.
    """
    try:
        kind = DestinationKind(form.text("kind"))
    except ValueError:
        kind = DestinationKind.HTTP
        form.values["address"] = ""  # a draft of a kind that does not exist has no address
    return DestinationDraft(
        name=form.text("name"),
        kind=kind,
        address=form.text("address"),
        index=form.text("index"),
        source=form.text("source"),
        min_level=form.text("min_level"),
        categories=frozenset(
            c for c in SHIPPED_CATEGORIES if form.text(f"category_{c.value}") == "on"
        ),
        include_diagnostic=form.text("include_diagnostic") == "on",
        include_trace=form.text("include_trace") == "on",
        ca_pem=form.text("ca_pem"),
    )


def _checked(request: Request, form: FormData) -> DestinationDraft:
    """Return the draft, refused before it waits for somebody's approval (ADR 0162)."""
    draft = _draft(form)
    validate_draft(draft, production=request.app.state.settings.environment == "prod")
    return draft


_TEXTS = ("name", "kind", "address", "index", "source", "min_level", "ca_pem")
"""The fields of a destination that are not a checkbox or the credential."""


def _lines(draft: DestinationDraft, form: FormData, current: LogDestination | None) -> list[Line]:
    """Return what saving the draft changes, for who approves it."""
    lines = [] if current is None else [Line(_WHICH, current.name, about=True)]
    words: Words = {"kind": KIND_LABELS, "min_level": LEVEL_LABELS}
    lines += draft_lines("admin.logging.", _TEXTS, draft, current, words)
    if _secret(form):
        lines.append(Line("admin.logging.secret", secret=True))
    after, before = _ticked(draft), _ticked(current) if current else None
    return lines + [
        Line(label, after[name], "" if before is None else before[name])
        for name, label in _boxes().items()
        if before is None or after[name] != before[name]
    ]


async def _which(request: Request, context: AdminContext, destination_id: int) -> list[Line]:
    """Return the line that names the destination."""
    found, _status_of = await service(request).destination(context.principal, destination_id)
    return [Line(_WHICH, found.name, about=True)]


def _secret(form: FormData) -> str | None:
    """Return the submitted credential, or ``None`` when the field was left blank."""
    return form.secret("secret")


def _refuse(form: FormData, error: DomainError) -> None:
    """Add the refusal to the form, linked to the input it is about."""
    form.refusal(error)
    last = form.errors.pop()
    if error.field in FIELD_NAMES:
        form.errors.append(FormError(error.field, last.message))
    else:
        form.errors.append(last)


def _test_outcome(request: Request, locale: RequestLocale) -> tuple[str | None, str | None]:
    """Return the success line or the failure explanation named in the query, if any.

    Only a reason from the closed list and a three-digit code are ever shown; whatever else
    the query holds is ignored, so the query can never put text on the page.
    """
    _ = locale.gettext
    if request.query_params.get("tested") == "ok":
        return _("admin.logging.test_ok"), None
    reason = request.query_params.get("test_failed", "")
    if reason not in REASON_LABELS:
        return None, None
    raw = request.query_params.get("code", "")
    code = _("admin.logging.test_code", code=raw) if raw.isdigit() and len(raw) == 3 else ""
    return None, f"{_('admin.logging.test_failed')} {_(REASON_LABELS[reason])} {code}".strip()


async def _form_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    form: FormData,
    detail: tuple[LogDestination, list[DestinationStatus]] | None = None,
    status: int = 200,
) -> HTMLResponse:
    """Render the form, alone (new) or under the destination's status (detail)."""
    current = detail[0] if detail else None
    tested, test_failed = _test_outcome(request, locale)
    response = _page(
        request,
        locale,
        "admin/logging_destination.html",
        context.principal,
        {
            "view": _view(request, locale, detail[0], detail[1]) if detail else None,
            "fields": _fields(request, locale, form, current),
            "choices": _choices(locale, form, current),
            "errors": form.errors,
            "done": done_message(request, locale.gettext),
            "tested": tested,
            "test_failed": test_failed,
            "shipping_off": not _shipping_on(request),
        },
    )
    response.status_code = status
    return response


@router.get("/logging", response_class=HTMLResponse)
async def destinations(request: Request, locale: Locale, context: View) -> HTMLResponse:
    """Show every destination with its health."""
    overview = await service(request).overview(context.principal)
    return _page(
        request,
        locale,
        "admin/logging.html",
        context.principal,
        {
            "destinations": [
                _view(request, locale, d, overview.status.get(d.id or 0, []))
                for d in overview.destinations
            ],
            "done": done_message(request, locale.gettext),
            "shipping_off": not _shipping_on(request),
        },
    )


@router.get("/logging/new", response_class=HTMLResponse)
async def new_destination(request: Request, locale: Locale, context: Manage) -> Response:
    """Show the form for a new destination."""
    return await _form_page(request, locale, context, FormData({}, locale.gettext))


@router.post("/logging", response_class=HTMLResponse)
async def create_destination(
    request: Request, locale: Locale, _: SameOrigin, context: Manage
) -> Response:
    """Add a destination, switched off and untested."""
    form = await read_form(request, locale)
    try:
        draft = _checked(request, form)
        lines = _lines(draft, form, None)
        await wait_for_approval(request, context, HeldKind.LOG_DESTINATION_CREATE, lines)
        created = await service(request).create(context.principal, draft, _secret(form))
    except DomainError as error:
        raise_refusal(error)
        _refuse(form, error)
        return await _form_page(request, locale, context, form, status=422)
    return redirect_done(_url(created.id), "logging_created")


@router.get("/logging/{destination_id}", response_class=HTMLResponse)
async def destination_page(
    request: Request, locale: Locale, destination_id: int, context: View
) -> Response:
    """Show one destination: status, actions and the form."""
    detail = await service(request).destination(context.principal, destination_id)
    return await _form_page(request, locale, context, FormData({}, locale.gettext), detail)


@router.post("/logging/{destination_id}", response_class=HTMLResponse)
async def update_destination(
    request: Request, locale: Locale, destination_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Change a destination."""
    detail = await service(request).destination(context.principal, destination_id)
    form = await read_form(request, locale)
    try:
        draft = _checked(request, form)
        lines = _lines(draft, form, detail[0])
        await wait_for_approval(request, context, HeldKind.LOG_DESTINATION_UPDATE, lines)
        changed = await service(request).update(
            context.principal, destination_id, draft, _secret(form)
        )
    except DomainError as error:
        raise_refusal(error)
        _refuse(form, error)
        return await _form_page(request, locale, context, form, detail, 422)
    return redirect_done(_url(destination_id), "saved" if changed else "unchanged")


@router.post("/logging/{destination_id}/enable", response_class=HTMLResponse)
async def enable_destination(
    request: Request, locale: Locale, destination_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Switch the destination on (``enabled=on``) or off."""
    form = await read_form(request, locale)
    enabled = form.text("enabled") == "on"
    kind = HeldKind.LOG_DESTINATION_ENABLE if enabled else HeldKind.LOG_DESTINATION_DISABLE
    await wait_for_approval(request, context, kind, await _which(request, context, destination_id))
    try:
        changed = await service(request).set_enabled(context.principal, destination_id, enabled)
    except DomainError as error:
        raise_refusal(error)
        raise
    if not changed:
        return redirect_done(_url(destination_id), "unchanged")
    return redirect_done(_url(destination_id), "logging_enabled" if enabled else "logging_disabled")


@router.post("/logging/{destination_id}/delete", response_class=HTMLResponse)
async def delete_destination(
    request: Request, locale: Locale, destination_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Remove the destination with its credential and status."""
    which = await _which(request, context, destination_id)
    await wait_for_approval(request, context, HeldKind.LOG_DESTINATION_DELETE, which)
    try:
        await service(request).delete(context.principal, destination_id)
    except DomainError as error:
        raise_refusal(error)
        raise
    return redirect_done(_url(), "removed")


@router.post("/logging/{destination_id}/test", response_class=HTMLResponse)
async def send_test_line(
    request: Request, locale: Locale, destination_id: int, _: SameOrigin, context: Manage
) -> Response:
    """Send one test line and show the verdict."""
    try:
        result = await service(request).send_test(context.principal, destination_id)
    except DomainError as error:
        raise_refusal(error)
        raise
    if result.ok:
        return RedirectResponse(f"{_url(destination_id)}?tested=ok", status_code=303)
    code = f"&code={result.code}" if result.code is not None else ""
    return RedirectResponse(
        f"{_url(destination_id)}?test_failed={result.reason}{code}", status_code=303
    )
