"""Admin routes for the machine API (ADR 0023): switches and API clients, superuser only.

Every route depends on exactly one ``RequirePermission(api_clients.manage, fresh=True)``. What
gives a client a way in (create, change, rotate, enable) also needs a real login (ADR 0162
point 5): a client may export the configuration.
Changes are POST forms with the Fetch Metadata check. A new or rotated secret is shown once,
in the response to the POST itself (never in a URL, never cached); afterwards only its expiry
is visible. ``ApiAccessService`` authorises again, validates and audits.

    GET  /admin/api                            switches and clients (search ``q``, ``org``)
    POST /admin/api/settings                   API on/off, documentation on/off
    GET  /admin/api/clients/new                form for a new client
    POST /admin/api/clients                    register → secret page
    GET  /admin/api/clients/{client_id}        details, grant form and actions
    POST /admin/api/clients/{client_id}        change name and grant (revokes tokens)
    POST /admin/api/clients/{client_id}/rotate new secret → secret page (revokes tokens)
    POST /admin/api/clients/{client_id}/enable switch the client on or off
    POST /admin/api/clients/{client_id}/revoke revoke every live token
    POST /admin/api/clients/{client_id}/delete delete a client that is switched off
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from app.admin.approval_gate import EMPTY_MEANS, approval_on, wait_for_approval
from app.admin.authz import AdminContext, Proof, RequirePermission, require_proven_login
from app.admin.forms import (
    FormData,
    done_message,
    raise_refusal,
    read_form,
    redirect_done,
)
from app.admin.list_search import ORGANISATION_PARAM, QUERY_PARAM, ListFilter, narrow
from app.admin.pages import Locale, SameOrigin, admin_moment
from app.admin.pages import page as _page
from app.config import AGENT_API_PREFIX as PREFIX
from app.domain.api_access import ApiAccessService
from app.domain.api_clients import (
    ACCESS_TOKEN_LIFETIME,
    SECRET_LIFETIME_DAYS,
    ApiClient,
    ClientDraft,
    IssuedSecret,
)
from app.domain.authorization import GRANTABLE_API_SCOPES, Permission
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import HeldKind, Line
from app.domain.scheduling import GroupSummary
from app.web.authz_labels import API_SCOPE_LABELS
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

Manage = Annotated[
    AdminContext, Depends(RequirePermission(Permission.API_CLIENTS_MANAGE, fresh=True))
]
"""The permission of every page of the machine API, and of the changes that let nobody in."""
GiveAccess = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.API_CLIENTS_MANAGE, proof=Proof.EVERYONE)),
]
"""Whatever lets a client in, with the configuration as its widest reach."""

DEFAULT_SECRET_DAYS = 180
SCOPE_FIELD = "scope."
GROUP_FIELD = "group."
WHOLE_INSTALLATION = "-"
"""Filter value of the operations client, which has no organisation (ADR 0159); never a slug."""


def api_access(request: Request) -> ApiAccessService:
    """Return the application's machine API service."""
    service: ApiAccessService = request.app.state.api_access
    return service


@dataclass(frozen=True)
class Choice:
    """One checkbox of a fieldset."""

    name: str
    label: str
    checked: bool
    hint: str = ""


@dataclass(frozen=True)
class ClientView:
    """An API client as the portal shows it; never the secret or a token."""

    client: ApiClient
    organisation_name: str
    scopes: str
    groups: str
    secret_expires: str
    secret_expiring: bool
    last_token: str | None


def _view(
    request: Request, locale: RequestLocale, client: ApiClient, names: dict[str, str]
) -> ClientView:
    """Translate a client for the overview and detail pages."""
    _ = locale.gettext
    now = request.app.state.clock.now()
    return ClientView(
        client=client,
        organisation_name=names.get(client.organisation, client.organisation)
        if client.organisation
        else _("admin.api.whole_installation"),
        scopes=", ".join(_(API_SCOPE_LABELS[s]) for s in sorted(client.scopes)),
        groups=", ".join(sorted(client.groups))
        or _("admin.api.no_groups" if client.host_managed else "admin.api.all_groups"),
        secret_expires=admin_moment(request, locale, client.secret_expires_at),
        secret_expiring=client.secret_expiring(now),
        last_token=admin_moment(request, locale, client.last_token_at)
        if client.last_token_at
        else None,
    )


def _scope_choices(
    locale: RequestLocale, form: FormData, current: ApiClient | None
) -> list[Choice]:
    """Return a checkbox per API scope, ticked from the form or the stored client."""
    _ = locale.gettext
    return [
        Choice(
            f"{SCOPE_FIELD}{scope}",
            _(API_SCOPE_LABELS[scope]),
            (f"{SCOPE_FIELD}{scope}" in form.values)
            if form.values
            else bool(current and scope in current.scopes),
            str(scope),
        )
        for scope in GRANTABLE_API_SCOPES
    ]


def _group_choices(
    groups: list[GroupSummary], form: FormData, current: ApiClient | None
) -> list[Choice]:
    """Return a checkbox per group, labelled with its organisation."""
    return [
        Choice(
            f"{GROUP_FIELD}{g.group.slug}",
            f"{g.organisation_name} · {g.group.name}",
            (f"{GROUP_FIELD}{g.group.slug}" in form.values)
            if form.values
            else bool(current and g.group.slug in current.groups),
            g.group.slug,
        )
        for g in groups
        if current is None or g.organisation_slug == current.organisation
    ]


def _draft(form: FormData, organisation: str) -> ClientDraft:
    """Build the draft from the submitted form (the domain validates it)."""
    return ClientDraft.create(
        name=form.text("name"),
        organisation=organisation,
        groups=[k[len(GROUP_FIELD) :] for k in form.values if k.startswith(GROUP_FIELD)],
        scopes=[k[len(SCOPE_FIELD) :] for k in form.values if k.startswith(SCOPE_FIELD)],
        networks=form.text("networks").splitlines(),
    )


_SCOPES = "admin.api.scopes"
_WHICH = "admin.approvals.line.client"
"""Names the client for who approves a change of it."""


def _grant_lines(draft: ClientDraft, current: ApiClient | None) -> list[Line]:
    """Return what a client may do from now on, for who approves it (ADR 0162)."""

    def shown(grant: ClientDraft | ApiClient | None) -> dict[str, str]:
        if grant is None:
            return {}
        return {
            "admin.api.name": grant.name,
            _SCOPES: " ".join(API_SCOPE_LABELS[s] for s in sorted(grant.scopes)),
            "admin.api.groups": ", ".join(sorted(grant.groups)),
            "admin.api.networks": ", ".join(map(str, grant.networks)),
        }

    before = shown(current)
    return [
        Line(
            label,
            after,
            before.get(label, ""),
            keys=label == _SCOPES,
            empty=EMPTY_MEANS.get(label.removeprefix("admin.api."), ""),
        )
        for label, after in shown(draft).items()
        if current is None or after != before[label]
    ]


def _days_line(form: FormData) -> Line:
    """Return the line with how long a new secret holds."""
    return Line("admin.approvals.line.days", str(_lifetime_days(form)))


def _lifetime_days(form: FormData) -> int:
    """Return the chosen secret lifetime; an unknown choice is refused by the domain."""
    raw = form.text("lifetime_days")
    return int(raw) if raw.isdigit() and len(raw) <= 4 else 0


async def _form_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    form: FormData,
    current: ApiClient | None = None,
    status: int = 200,
) -> HTMLResponse:
    """Render the new-client form, or the detail page of ``current`` with its grant form."""
    overview = await api_access(request).overview(context.principal)
    names = {o.slug: o.name for o in overview.organisations}
    response = _page(
        request,
        locale,
        "admin/api_client.html",
        context.principal,
        {
            "client": _view(request, locale, current, names) if current else None,
            "organisations": overview.organisations,
            "organisation": form.values.get("organisation", ""),
            "name": form.values.get("name", current.name if current else ""),
            "networks": form.values.get("networks", "\n".join(current.networks) if current else ""),
            "scopes": _scope_choices(locale, form, current),
            "groups": _group_choices(overview.groups, form, current),
            "archived_groups": sorted(
                set(current.groups) - {g.group.slug for g in overview.groups} if current else ()
            ),
            "lifetime_days": SECRET_LIFETIME_DAYS,
            "default_days": DEFAULT_SECRET_DAYS,
            "errors": form.errors,
            "error_for": form.error_for,
            "done": done_message(request, locale.gettext),
        },
    )
    response.status_code = status
    return response


def _secret_page(
    request: Request, locale: RequestLocale, context: AdminContext, issued: IssuedSecret
) -> HTMLResponse:
    """Show a new secret once; the response is never cached (``render`` sets no-store)."""
    return _page(
        request,
        locale,
        "admin/api_secret.html",
        context.principal,
        {
            "client": issued.client,
            "secret": issued.secret,
            "expires": admin_moment(request, locale, issued.client.secret_expires_at),
            "token_url": f"{request.app.state.settings.public_base_url.rstrip('/')}"
            f"{PREFIX}/oauth/token",
        },
    )


def _url(client_id: str | None = None) -> str:
    """Return the overview, or the detail page of one client."""
    return f"/admin/api/clients/{client_id}" if client_id else "/admin/api"


def narrow_clients(
    clients: list[ApiClient], names: dict[str, str], query: str, organisation: str
) -> tuple[list[ApiClient], ListFilter]:
    """Return the clients matching ``query`` (name or client id) and ``organisation``.

    ``names`` holds the organisations' names, and under ``WHOLE_INSTALLATION`` what a client
    without one is listed as.
    """

    def organisation_of(client: ApiClient) -> tuple[str, str]:
        slug = client.organisation or WHOLE_INSTALLATION
        return slug, names.get(slug, slug)

    return narrow(
        sorted(clients, key=lambda c: (c.organisation or "", c.name)),
        query,
        organisation,
        organisation_of=organisation_of,
        fields=lambda c: (c.name, c.client_id),
    )


@router.get("/api", response_class=HTMLResponse)
async def overview(request: Request, locale: Locale, context: Manage) -> HTMLResponse:
    """Show the switches and the registered clients, in the list pattern (ADR 0047 step 5)."""
    found = await api_access(request).overview(context.principal)
    names = {o.slug: o.name for o in found.organisations}
    names[WHOLE_INSTALLATION] = locale.gettext("admin.api.whole_installation")
    rows, filters = narrow_clients(
        list(found.clients),
        names,
        request.query_params.get(QUERY_PARAM, ""),
        request.query_params.get(ORGANISATION_PARAM, ""),
    )
    base = request.app.state.settings.public_base_url.rstrip("/")
    return _page(
        request,
        locale,
        "admin/api.html",
        context.principal,
        {
            "overview": found,
            "clients": [_view(request, locale, c, names) for c in rows],
            "total": len(found.clients),
            "filters": filters,
            "docs_url": f"{base}{PREFIX}/docs",
            "token_minutes": int(ACCESS_TOKEN_LIFETIME.total_seconds() // 60),
            "done": done_message(request, locale.gettext),
        },
    )


@router.post("/api/settings", response_class=HTMLResponse)
async def save_settings(
    request: Request, locale: Locale, _: SameOrigin, context: Manage
) -> Response:
    """Switch the API and its documentation on or off; on lets every enabled client in again."""
    form = await read_form(request, locale)
    enabled = form.text("enabled") == "on"
    service = api_access(request)
    asked = enabled and not (await service.settings()).enabled
    if asked:
        require_proven_login(request)
        line = Line("admin.api.state", after=True, before=False)
        await wait_for_approval(request, context, HeldKind.API_ENABLE, [line])
    unapproved = not asked and await approval_on(request)

    def before_enabling() -> None:
        """Hold for the API that somebody switched off after the reading above."""
        require_proven_login(request)
        if unapproved:
            raise DomainError(ErrorCode.APPROVAL_REQUIRED)

    try:
        changed = await service.save_settings(
            context.principal,
            enabled=enabled,
            docs_public=form.text("docs_public") == "on",
            before_enabling=before_enabling,
        )
    except DomainError as error:
        if error.code is not ErrorCode.APPROVAL_REQUIRED:
            raise
        changed = []  # it stays off; asking again makes the change that waits
    return redirect_done(_url(), "saved" if changed else "unchanged")


@router.get("/api/clients/new", response_class=HTMLResponse)
async def new_client(request: Request, locale: Locale, context: GiveAccess) -> Response:
    """Show the form for a new client."""
    return await _form_page(request, locale, context, FormData({}, locale.gettext))


@router.post("/api/clients", response_class=HTMLResponse)
async def create_client(
    request: Request, locale: Locale, _: SameOrigin, context: GiveAccess
) -> Response:
    """Register a client and show its secret once."""
    form = await read_form(request, locale)
    try:
        draft = _draft(form, form.text("organisation"))
        lines = [*_grant_lines(draft, None), _days_line(form)]
        kind = HeldKind.API_CLIENT_CREATE
        await wait_for_approval(request, context, kind, lines, draft.organisation)
        issued = await api_access(request).create_client(
            context.principal, draft, _lifetime_days(form)
        )
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _form_page(request, locale, context, form, status=422)
    return _secret_page(request, locale, context, issued)


@router.get("/api/clients/{client_id}", response_class=HTMLResponse)
async def client_detail(
    request: Request, locale: Locale, client_id: str, context: Manage
) -> Response:
    """Show one client with its grant form and actions."""
    current = await api_access(request).client(context.principal, client_id)
    return await _form_page(request, locale, context, FormData({}, locale.gettext), current)


@router.post("/api/clients/{client_id}", response_class=HTMLResponse)
async def update_client(
    request: Request, locale: Locale, client_id: str, _: SameOrigin, context: GiveAccess
) -> Response:
    """Change name and grant; a changed grant revokes the client's tokens."""
    service = api_access(request)
    current = await service.client(context.principal, client_id)
    form = await read_form(request, locale)
    try:
        if current.organisation is None:
            raise DomainError(ErrorCode.API_CLIENT_HOST_MANAGED)
        draft = _draft(form, current.organisation)
        lines = [Line(_WHICH, current.name, about=True), *_grant_lines(draft, current)]
        kind = HeldKind.API_CLIENT_UPDATE
        await wait_for_approval(request, context, kind, lines, current.organisation)
        changed = await service.update_client(context.principal, client_id, draft)
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _form_page(request, locale, context, form, current, 422)
    return redirect_done(_url(client_id), "saved" if changed else "unchanged")


@router.post("/api/clients/{client_id}/rotate", response_class=HTMLResponse)
async def rotate_secret(
    request: Request, locale: Locale, client_id: str, _: SameOrigin, context: GiveAccess
) -> Response:
    """Replace the secret and show the new one once."""
    form = await read_form(request, locale)
    service = api_access(request)
    current = await service.client(context.principal, client_id)
    lines = [Line(_WHICH, current.name, about=True), _days_line(form)]
    kind = HeldKind.API_CLIENT_ROTATE
    await wait_for_approval(request, context, kind, lines, current.organisation)
    try:
        issued = await service.rotate_secret(context.principal, client_id, _lifetime_days(form))
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _form_page(request, locale, context, form, current, 422)
    return _secret_page(request, locale, context, issued)


@router.post("/api/clients/{client_id}/enable", response_class=HTMLResponse)
async def set_enabled(
    request: Request, locale: Locale, client_id: str, _: SameOrigin, context: Manage
) -> Response:
    """Switch a client on or off; off revokes its tokens at once, and never waits for a login."""
    form = await read_form(request, locale)
    enabled = form.text("enabled") == "on"
    if enabled:
        require_proven_login(request)
        current = await api_access(request).client(context.principal, client_id)
        which, kind = [Line(_WHICH, current.name, about=True)], HeldKind.API_CLIENT_ENABLE
        await wait_for_approval(request, context, kind, which, current.organisation)
    await api_access(request).set_enabled(context.principal, client_id, enabled)
    return redirect_done(_url(client_id), "client_enabled" if enabled else "client_disabled")


@router.post("/api/clients/{client_id}/delete", response_class=HTMLResponse)
async def delete_client(
    request: Request, locale: Locale, client_id: str, _: SameOrigin, context: Manage
) -> Response:
    """Delete a client that is switched off (ADR 0084 point 7); an enabled one is refused."""
    service = api_access(request)
    current = await service.client(context.principal, client_id)
    try:
        await service.delete_client(context.principal, client_id)
    except DomainError as error:
        raise_refusal(error)
        form = FormData({}, locale.gettext)
        form.refusal(error)
        return await _form_page(request, locale, context, form, current, 409)
    return redirect_done(_url(), "client_deleted")


@router.post("/api/clients/{client_id}/revoke", response_class=HTMLResponse)
async def revoke_tokens(
    request: Request, client_id: str, _: SameOrigin, context: Manage
) -> Response:
    """Revoke every live token; the bot must request a new one."""
    await api_access(request).revoke_tokens(context.principal, client_id)
    return redirect_done(_url(client_id), "tokens_revoked")
