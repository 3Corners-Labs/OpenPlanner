"""The *Login* sub-tab of an organisation: its identity providers (ADR 0083 step 2).

The status is for everyone with ``identity_providers.view`` on the organisation (org admin,
auditor, superuser); every change needs ``identity_providers.manage`` (locked to the
superuser) and a fresh login. Changes are POST forms with the Fetch Metadata check. The
client secret is write-only: a stored one reads as set with a *Replace* control, a blank field
keeps it (ADR 0008, ADR 0135). A private key is never shown; the page shows the key id and the JWKS
address the IdP team registers. ``IdentityProviderService`` authorises again, validates,
checks discovery and audits.

The page opens with the steps still to do, the warnings about a set-up that never routes and
a check that says where an e-mail address would log in (``POST .../login/_check``; the address
is never stored, logged or put in a URL, and the answer names its domain only). The path
cannot clash with a provider key, which starts with a letter or digit.

The guided test login (point 9) sends the superuser to the provider and shows what came back
on the callback (``routes.callback``) without starting a session.

    GET  /admin/organisations/{org}/login                          identity_providers.view
    POST /admin/organisations/{org}/login/_check                   identity_providers.view
    GET  /admin/organisations/{org}/login/new                      identity_providers.manage
    POST /admin/organisations/{org}/login                          identity_providers.manage
    GET  /admin/organisations/{org}/login/{idp_key}                identity_providers.view
    POST /admin/organisations/{org}/login/{idp_key}                identity_providers.manage
    POST /admin/organisations/{org}/login/{idp_key}/enable         identity_providers.manage
    POST /admin/organisations/{org}/login/{idp_key}/delete         identity_providers.manage
    POST /admin/organisations/{org}/login/{idp_key}/rotate-key     identity_providers.manage
    POST /admin/organisations/{org}/login/{idp_key}/test           identity_providers.manage
    GET  /admin/jwks.json                                          public (the JWK Set)
"""

from dataclasses import dataclass, fields
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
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
from app.admin.pages import (
    Locale,
    SameOrigin,
    admin_moment,
    organisation_header,
    role_name,
    templates,
    with_manual,
)
from app.admin.pages import page as _page
from app.admin.session import save_login_start, save_login_test
from app.domain.authorization import Permission, Principal, Role
from app.domain.entitlements import Resolution
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import HeldKind, Line
from app.domain.identity_provider_service import IdentityProviderService, ProviderDetail
from app.domain.identity_providers import (
    DEFAULT_SCOPES,
    ClientAuth,
    OrganisationProvider,
    ProviderDraft,
)
from app.domain.idp_setup import (
    RouteCheck,
    RouteReason,
    SetupStep,
    SetupWarning,
    StepState,
    setup_steps,
    setup_warnings,
)
from app.domain.login_domains import DomainClaim, DomainState
from app.domain.mfa import MfaPolicy
from app.domain.ports import IdentityError, LoginTestReport
from app.web.locale import RequestLocale
from app.web.protection import limiter, read_limit
from app.web.templates import render

router = APIRouter(prefix="/admin", include_in_schema=False)

View = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.IDENTITY_PROVIDERS_VIEW, organisation_param="org")),
]
Manage = Annotated[
    AdminContext,
    Depends(
        RequirePermission(
            Permission.IDENTITY_PROVIDERS_MANAGE,
            proof=Proof.EVERYONE,
        )
    ),
]

JWKS_PATH = "/admin/jwks.json"
"""Where the public keys of every provider are published (ADR 0083 point 6)."""

MFA_LABELS: dict[MfaPolicy, str] = {
    MfaPolicy.OFF: "admin.idp.mfa.off",
    MfaPolicy.RECORD: "admin.idp.mfa.record",
    MfaPolicy.REQUIRE: "admin.idp.mfa.require",
}
"""Label per MFA policy of a provider (ADR 0100); a test checks every policy has one."""

AUTH_LABELS: dict[ClientAuth, str] = {
    ClientAuth.PRIVATE_KEY_JWT: "admin.idp.auth.private_key_jwt",
    ClientAuth.CLIENT_SECRET_BASIC: "admin.idp.auth.client_secret_basic",
}
"""Label per client authentication method; a test checks every method has one."""

TEST_FAILURES: dict[str, str] = {
    "discovery_failed": "admin.idp.test_failed.discovery_failed",
    "token_exchange_failed": "admin.idp.test_failed.token_exchange_failed",  # noqa: S105  # nosec B105
    "invalid_token": "admin.idp.test_failed.invalid_token",  # noqa: S105  # nosec B105
    "nonce_mismatch": "admin.idp.test_failed.invalid_token",
    "no_signing_key": "admin.idp.test_failed.no_signing_key",
    "too_many_entitlements": "admin.idp.test_failed.too_many_entitlements",
}
"""Explanation per failure code of a test login; the guard's reasons are generic."""

DOMAIN_REFUSALS = frozenset(
    {
        ErrorCode.IDP_DOMAIN_INVALID,
        ErrorCode.IDP_DOMAIN_RESERVED,
        ErrorCode.IDP_DOMAIN_TAKEN,
        ErrorCode.IDP_DOMAIN_LIMIT,
    }
)
"""Refusals of a domain claim shown at the field; anything else is an error page."""


def service(request: Request) -> IdentityProviderService:
    """Return the application's identity provider service."""
    found: IdentityProviderService = request.app.state.identity_provider_service
    return found


def _url(org: str, key: str | None = None) -> str:
    """Return the sub-tab, or the page of one provider."""
    base = f"/admin/organisations/{org}/login"
    return f"{base}/{key}" if key else base


def _jwks_url(request: Request) -> str:
    """Return the public JWKS address the IdP team registers."""
    return f"{request.app.state.settings.public_base_url.rstrip('/')}{JWKS_PATH}"


def _callback_url(request: Request) -> str:
    """Return the redirect URI registered at every provider (one for all, point 14)."""
    return f"{request.app.state.settings.public_base_url.rstrip('/')}/admin/callback"


@dataclass(frozen=True)
class ProviderView:
    """A provider as the page shows it; never a secret or a private key."""

    provider: OrganisationProvider
    auth_label: str
    mfa_label: str
    checked: str | None
    updated: str


DOMAIN_STATES: dict[DomainState, tuple[str, str]] = {
    DomainState.PENDING: ("admin.idp.domains.pending", ""),
    DomainState.VERIFIED: ("admin.idp.domains.verified", " chip--success"),
    DomainState.FAILING: ("admin.idp.domains.failing", " chip--warning"),
    DomainState.LAPSED: ("admin.idp.domains.lapsed", " chip--danger"),
}
"""Label and chip per domain state (ADR 0083 point 12); colour is never the only signal."""


@dataclass(frozen=True)
class DomainView:
    """A claimed domain with the TXT record the organisation must publish."""

    id: int
    domain: str
    state: str
    chip: str
    record_name: str
    record_value: str
    checked: str | None


def _domain_views(
    request: Request, locale: RequestLocale, claims: list[DomainClaim]
) -> list[DomainView]:
    """Translate the provider's domains for the page."""
    views = []
    for claim in claims:
        label, chip = DOMAIN_STATES[claim.state]
        checked = admin_moment(request, locale, claim.checked_at) if claim.checked_at else None
        views.append(
            DomainView(
                claim.id or 0,
                claim.domain,
                locale.gettext(label),
                chip,
                claim.record_name,
                claim.record_value,
                locale.gettext("admin.idp.domains.checked", moment=checked) if checked else None,
            )
        )
    return views


def _domain_fields(locale: RequestLocale, form: FormData) -> list[Field]:
    """The one input that claims a domain."""
    return [
        Field(
            "domain",
            locale.gettext("admin.idp.domains.new"),
            value=form.text("domain"),
            hint=locale.gettext("admin.idp.domains.new.hint"),
            error=form.error_for("domain"),
            attributes={"autocomplete": "off", "spellcheck": "false", "inputmode": "url"},
        )
    ]


def _view(request: Request, locale: RequestLocale, provider: OrganisationProvider) -> ProviderView:
    """Translate a provider for the list and the detail page."""
    return ProviderView(
        provider,
        locale.gettext(AUTH_LABELS[provider.client_auth]),
        locale.gettext(MFA_LABELS[provider.mfa_policy]),
        admin_moment(request, locale, provider.checked_at) if provider.checked_at else None,
        admin_moment(request, locale, provider.updated_at),
    )


def _fields(
    request: Request,
    locale: RequestLocale,
    form: FormData,
    current: OrganisationProvider | None,
    defaults: tuple[str, str],
) -> list[Field]:
    """Return the inputs of the registration form, from the submission or the stored provider."""
    _ = locale.gettext
    claim, prefix = defaults

    def value(name: str, stored: str) -> str:
        return form.values.get(name, stored) if form.values else stored

    fields = [
        Field(
            "key",
            _("admin.idp.key"),
            value=value("key", current.key if current else ""),
            hint=_("admin.idp.key_hint"),
            readonly=current is not None,
            attributes={"maxlength": "63", "pattern": "[a-z0-9][a-z0-9-]{0,62}"},
        ),
        Field(
            "name",
            _("admin.idp.name"),
            value=value("name", current.name if current else ""),
            hint=_("admin.idp.name_hint"),
            attributes={"maxlength": "80"},
        ),
        Field(
            "discovery_url",
            _("admin.idp.discovery_url"),
            kind="url",
            value=value("discovery_url", current.discovery_url if current else ""),
            hint=_("admin.idp.discovery_url_hint"),
            attributes={"maxlength": "500", "autocomplete": "off"},
        ),
        Field(
            "client_id",
            _("admin.idp.client_id"),
            value=value("client_id", current.client_id if current else ""),
            hint=_("admin.idp.client_id_hint"),
            attributes={"maxlength": "255", "autocomplete": "off"},
        ),
        Field(
            "client_auth",
            _("admin.idp.client_auth"),
            kind="select",
            value=value(
                "client_auth",
                current.client_auth.value if current else ClientAuth.PRIVATE_KEY_JWT.value,
            ),
            hint=_("admin.idp.client_auth_hint"),
            options=options((m.value, _(AUTH_LABELS[m])) for m in ClientAuth),
        ),
        secret_field(
            "client_secret",
            _("admin.idp.client_secret"),
            _("admin.idp.client_secret_hint"),
            form,
            is_set=bool(current and current.secret_set),
            required=False,
        ),
        Field(
            "scopes",
            _("admin.idp.scopes"),
            value=value("scopes", current.scopes if current else DEFAULT_SCOPES),
            hint=_("admin.idp.scopes_hint"),
            attributes={"maxlength": "200"},
        ),
        Field(
            "entitlement_claim",
            _("admin.idp.entitlement_claim"),
            value=value("entitlement_claim", current.entitlement_claim if current else claim),
            hint=_("admin.idp.entitlement_claim_hint"),
            attributes={"maxlength": "64"},
        ),
        Field(
            "entitlement_prefix",
            _("admin.idp.entitlement_prefix"),
            value=value("entitlement_prefix", current.entitlement_prefix if current else prefix),
            hint=_("admin.idp.entitlement_prefix_hint"),
            attributes={"maxlength": "32"},
        ),
        Field(
            "mfa_policy",
            _("admin.idp.mfa_policy"),
            kind="select",
            value=value("mfa_policy", current.mfa_policy.value if current else "record"),
            hint=_("admin.idp.mfa_policy_hint"),
            options=options((m.value, _(MFA_LABELS[m])) for m in MfaPolicy),
        ),
        Field(
            "mfa_amr_values",
            _("admin.idp.mfa_amr_values"),
            value=value("mfa_amr_values", current.mfa_amr_values if current else ""),
            hint=_("admin.idp.mfa_values_hint"),
            required=False,
            attributes={"maxlength": "1100", "autocomplete": "off"},
        ),
        Field(
            "mfa_acr_values",
            _("admin.idp.mfa_acr_values"),
            value=value("mfa_acr_values", current.mfa_acr_values if current else ""),
            hint=_("admin.idp.mfa_values_hint"),
            required=False,
            attributes={"maxlength": "1100", "autocomplete": "off"},
        ),
    ]
    filled = [
        Field(**{**f.__dict__, "error": form.error_for(f.name)}) if form.errors else f
        for f in fields
    ]
    return with_manual(request, locale, filled)


def _draft(request: Request, form: FormData, key: str | None = None) -> ProviderDraft:
    """Build the draft from the form; the domain validates it.

    Outside production a lab provider may have an ``http`` discovery address.
    """
    return ProviderDraft.create(
        allow_http=request.app.state.settings.lab,
        key=key if key is not None else form.text("key"),
        name=form.text("name"),
        discovery_url=form.text("discovery_url"),
        client_id=form.text("client_id"),
        client_auth=form.text("client_auth"),
        scopes=form.text("scopes"),
        entitlement_claim=form.text("entitlement_claim"),
        entitlement_prefix=form.text("entitlement_prefix"),
        mfa_policy=form.text("mfa_policy") or MfaPolicy.RECORD.value,
        mfa_amr_values=form.text("mfa_amr_values"),
        mfa_acr_values=form.text("mfa_acr_values"),
    )


_WHICH = "admin.approvals.line.provider"
_DOMAIN = "admin.approvals.line.domain"
"""What names a provider and a domain for who approves a change of them (ADR 0162)."""


def _lines(
    draft: ProviderDraft, form: FormData, current: OrganisationProvider | None
) -> list[Line]:
    """Return what saving the draft changes, for who approves it."""
    lines = [] if current is None else [Line(_WHICH, current.name, about=True)]
    words: Words = {"client_auth": AUTH_LABELS, "mfa_policy": MFA_LABELS}
    names = [f.name for f in fields(ProviderDraft)]
    lines += draft_lines("admin.idp.", names, draft, current, words)
    return lines + ([Line("admin.idp.client_secret", secret=True)] if _secret(form) else [])


async def _which(request: Request, context: AdminContext, org: str, idp_key: str) -> list[Line]:
    """Return the line that names the provider."""
    detail = await service(request).provider(context.principal, org, idp_key)
    return [Line(_WHICH, detail.provider.name, about=True)]


def _secret(form: FormData) -> str | None:
    """Return the submitted secret, or ``None`` when the field was left blank."""
    return form.secret("client_secret")


def _defaults(request: Request) -> tuple[str, str]:
    """Return the platform's entitlement claim and prefix as the form's defaults (point 5)."""
    settings = request.app.state.settings
    claim: str = settings.oidc_entitlement_claim
    prefix: str = settings.oidc_entitlement_prefix
    return claim, prefix


async def _form_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    form: FormData,
    detail: ProviderDetail | None = None,
    status: int = 200,
    domain_form: FormData | None = None,
) -> HTMLResponse:
    """Render the registration form, alone (new) or under the provider's status (detail)."""
    domain_form = domain_form or FormData({}, locale.gettext)
    organisation = (
        detail.organisation
        if detail
        else (await service(request).overview(context.principal, org)).organisation
    )
    current = detail.provider if detail else None
    response = _page(
        request,
        locale,
        "admin/organisation_login_form.html",
        context.principal,
        {
            "organisation": organisation,
            "org_header": organisation_header(
                request, locale, context.principal, organisation.name, organisation.slug
            ),
            "detail": detail,
            "view": _view(request, locale, current) if current else None,
            "current_key": detail.current_key if detail else None,
            "retired_keys": [k for k in detail.keys if k.retired_at] if detail else [],
            "fields": _fields(request, locale, form, current, _defaults(request)),
            "errors": form.errors + domain_form.errors,
            "domains": _domain_views(request, locale, detail.domains) if detail else [],
            "domain_fields": _domain_fields(locale, domain_form),
            "jwks_url": _jwks_url(request),
            "callback_url": _callback_url(request),
            "done": done_message(request, locale.gettext),
            "routing_off": routing_off(request),
            "test_failed": _test_failure(request, locale),
        },
    )
    response.status_code = status
    return response


def _test_failure(request: Request, locale: RequestLocale) -> str | None:
    """Return the explanation of a failed test login named in the query, if any."""
    code = request.query_params.get("test_failed", "")
    if not code:
        return None
    return locale.gettext(TEST_FAILURES.get(code, "admin.idp.test_failed.generic"))


STEP_LABELS: dict[StepState, tuple[str, str]] = {
    StepState.DONE: ("admin.idp.steps.state.done", " chip--success"),
    StepState.TODO: ("admin.idp.steps.state.todo", " chip--warning"),
    StepState.BLOCKED: ("admin.idp.steps.state.blocked", ""),
}
"""Label and chip per step state; the state is also written out, never colour alone."""

STEP_TEXTS: dict[str, tuple[str, str]] = {
    "host_switch": ("admin.idp.steps.host_switch", "admin.idp.steps.host_switch.hint"),
    "register": ("admin.idp.steps.register", "admin.idp.steps.register.hint"),
    "enable": ("admin.idp.steps.enable", "admin.idp.steps.enable.hint"),
    "domain": ("admin.idp.steps.domain", "admin.idp.steps.domain.hint"),
    "verify": ("admin.idp.steps.verify", "admin.idp.steps.verify.hint"),
}
"""Title and hint per step key; a test checks every step has both."""

WARNING_TEXTS: dict[str, str] = {
    "enabled_without_domain": "admin.idp.warning.enabled_without_domain",
    "domain_provider_off": "admin.idp.warning.domain_provider_off",
    "domain_pending": "admin.idp.warning.domain_pending",
    "domain_failing": "admin.idp.warning.domain_failing",
    "domain_lapsed": "admin.idp.warning.domain_lapsed",
}
"""Sentence per warning code."""

CHECK_TEXTS: dict[RouteReason, str] = {
    RouteReason.PROVIDER: "admin.idp.check.provider",
    RouteReason.NO_DOMAIN: "admin.idp.check.no_domain",
    RouteReason.RESERVED_SUFFIX: "admin.idp.check.reserved_suffix",
    RouteReason.NO_DOMAIN_MATCH: "admin.idp.check.no_domain_match",
    RouteReason.DOMAIN_NOT_VERIFIED: "admin.idp.check.domain_not_verified",
    RouteReason.PROVIDER_OFF: "admin.idp.check.provider_off",
    RouteReason.HOST_SWITCH_OFF: "admin.idp.check.host_switch_off",
}
"""Sentence per route reason; a test checks every reason has one."""

FOREIGN_CHECK_TEXT = "admin.idp.check.foreign"
"""The sentence without a provider name, for a domain that goes to another organisation (B11)."""

CHECK_ADDRESS_MAX = 320
"""The longest e-mail address (RFC 5321); a longer entry is refused, as at the login page."""


@dataclass(frozen=True)
class StepView:
    """A set-up step as the page shows it."""

    number: int
    title: str
    hint: str
    state: str
    chip: str
    done: bool


@dataclass(frozen=True)
class CheckView:
    """The answer of the route check: a sentence and the domain, never the address."""

    domain: str
    platform: bool
    message: str
    error: bool = False


def _steps(locale: RequestLocale, steps: list[SetupStep]) -> list[StepView]:
    """Translate the steps; the hints name where each one is done."""
    views = []
    for number, step in enumerate(steps, start=1):
        label, chip = STEP_LABELS[step.state]
        views.append(
            StepView(
                number,
                locale.gettext(STEP_TEXTS[step.key][0]),
                locale.gettext(STEP_TEXTS[step.key][1]),
                locale.gettext(label),
                chip,
                step.state is StepState.DONE,
            )
        )
    return views


def _warnings(
    locale: RequestLocale, warnings: list[SetupWarning], names: dict[str, str]
) -> list[str]:
    """Translate the warnings, each naming its provider and, where it applies, its domain."""
    return [
        locale.gettext(
            WARNING_TEXTS[w.code],
            provider=names.get(w.provider, w.provider),
            domain=w.domain,
        )
        for w in warnings
    ]


def _check_view(locale: RequestLocale, found: RouteCheck, names: dict[str, str]) -> CheckView:
    """Say in one sentence where the address goes and why; a foreign provider stays unnamed."""
    provider = "" if found.foreign else names.get(found.provider, "")
    key = FOREIGN_CHECK_TEXT if found.foreign else CHECK_TEXTS[found.reason]
    text = locale.gettext(key, domain=found.domain, provider=provider)
    return CheckView(found.domain, found.target == "", text)


def _check_fields(locale: RequestLocale, typed: str = "") -> list[Field]:
    """The one input of the route check; autocomplete is off, the value is not kept."""
    return [
        Field(
            "address",
            locale.gettext("admin.idp.check.label"),
            value=typed,
            hint=locale.gettext("admin.idp.check.hint"),
            attributes={"autocomplete": "off", "spellcheck": "false", "inputmode": "email"},
        )
    ]


async def _login_page(
    request: Request,
    locale: RequestLocale,
    org: str,
    context: AdminContext,
    check: RouteCheck | None = None,
    *,
    refused: bool = False,
) -> HTMLResponse:
    """Render the organisation's authentication page with its steps, warnings and check."""
    overview = await service(request).overview(context.principal, org)
    organisation = overview.organisation
    routing = overview.routing
    names = {p.key: p.name for p in overview.providers}
    steps = setup_steps(routing=routing, providers=overview.providers, claims=overview.claims)
    return _page(
        request,
        locale,
        "admin/organisation_login.html",
        context.principal,
        {
            "organisation": organisation,
            "org_header": organisation_header(
                request, locale, context.principal, organisation.name, organisation.slug
            ),
            "providers": [_view(request, locale, p) for p in overview.providers],
            "limit": overview.limit,
            "room": len(overview.providers) < overview.limit,
            "done": done_message(request, locale.gettext),
            "routing_off": not routing,
            "steps": _steps(locale, steps),
            "all_done": all(step.state is StepState.DONE for step in steps),
            "warnings": _warnings(
                locale, setup_warnings(overview.providers, overview.claims), names
            ),
            "check_fields": _check_fields(locale),
            "check": (
                CheckView("", True, locale.gettext("admin.idp.check.refused"), error=True)
                if refused
                else _check_view(locale, check, names)
                if check
                else None
            ),
        },
    )


@router.get("/organisations/{org}/login", response_class=HTMLResponse)
async def organisation_login(
    request: Request, locale: Locale, org: str, context: View
) -> HTMLResponse:
    """Show the steps, warnings, check and providers of the organisation's authentication."""
    return await _login_page(request, locale, org, context)


@router.post("/organisations/{org}/login/_check", response_class=HTMLResponse)
async def check_login_route(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: View
) -> HTMLResponse:
    """Say where an e-mail address would log in; nothing of the address is kept."""
    form = await read_form(request, locale)
    address = form.text("address").strip()
    if not address or len(address) > CHECK_ADDRESS_MAX:
        return await _login_page(request, locale, org, context, refused=True)
    found = await service(request).check_route(context.principal, org, address)
    return await _login_page(request, locale, org, context, found)


def routing_off(request: Request) -> bool:
    """Whether the host has organisation providers switched off (``ORGANISATION_IDPS_ENABLED``).

    The pages stay, so the superuser can prepare registrations and domains; they say that no
    login goes to these providers yet (decided 2026-11-02, amending ADR 0083's settings).
    """
    return not request.app.state.settings.organisation_idps_enabled


@router.get("/organisations/{org}/login/new", response_class=HTMLResponse)
async def new_provider(request: Request, locale: Locale, org: str, context: Manage) -> Response:
    """Show the form for a new provider."""
    return await _form_page(request, locale, context, org, FormData({}, locale.gettext))


@router.post("/organisations/{org}/login", response_class=HTMLResponse)
async def create_provider(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Register a provider, switched off, after the discovery check."""
    form = await read_form(request, locale)
    try:
        draft = _draft(request, form)
        lines = _lines(draft, form, None)
        await wait_for_approval(request, context, HeldKind.PROVIDER_CREATE, lines, org)
        provider = await service(request).create(context.principal, org, draft, _secret(form))
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _form_page(request, locale, context, org, form, status=422)
    return redirect_done(_url(org, provider.key), "idp_created")


@router.get("/organisations/{org}/login/{idp_key}", response_class=HTMLResponse)
async def provider_page(
    request: Request, locale: Locale, org: str, idp_key: str, context: View
) -> Response:
    """Show one provider: status, keys, actions and the registration form."""
    detail = await service(request).provider(context.principal, org, idp_key)
    return await _form_page(request, locale, context, org, FormData({}, locale.gettext), detail)


@router.post("/organisations/{org}/login/{idp_key}", response_class=HTMLResponse)
async def update_provider(
    request: Request, locale: Locale, org: str, idp_key: str, _: SameOrigin, context: Manage
) -> Response:
    """Change a provider's registration."""
    detail = await service(request).provider(context.principal, org, idp_key)
    form = await read_form(request, locale)
    try:
        draft = _draft(request, form, idp_key)
        lines = _lines(draft, form, detail.provider)
        await wait_for_approval(request, context, HeldKind.PROVIDER_UPDATE, lines, org)
        changed = await service(request).update(
            context.principal, org, idp_key, draft, _secret(form)
        )
    except DomainError as error:
        raise_refusal(error)
        form.refusal(error)
        return await _form_page(request, locale, context, org, form, detail, 422)
    return redirect_done(_url(org, idp_key), "saved" if changed else "unchanged")


@router.post("/organisations/{org}/login/{idp_key}/enable", response_class=HTMLResponse)
async def enable_provider(
    request: Request, locale: Locale, org: str, idp_key: str, _: SameOrigin, context: Manage
) -> Response:
    """Switch the provider on (``enabled=on``) or off."""
    form = await read_form(request, locale)
    enabled = form.text("enabled") == "on"
    if enabled:
        which = await _which(request, context, org, idp_key)
        await wait_for_approval(request, context, HeldKind.PROVIDER_ENABLE, which, org)
    try:
        changed = await service(request).set_enabled(context.principal, org, idp_key, enabled)
    except DomainError as error:
        raise_refusal(error)
        raise
    if not changed:
        return redirect_done(_url(org, idp_key), "unchanged")
    return redirect_done(_url(org, idp_key), "idp_enabled" if enabled else "idp_disabled")


@router.post("/organisations/{org}/login/{idp_key}/delete", response_class=HTMLResponse)
async def delete_provider(
    request: Request, locale: Locale, org: str, idp_key: str, _: SameOrigin, context: Manage
) -> Response:
    """Remove the provider with its secret and keys."""
    which = await _which(request, context, org, idp_key)
    await wait_for_approval(request, context, HeldKind.PROVIDER_DELETE, which, org)
    try:
        await service(request).delete(context.principal, org, idp_key)
    except DomainError as error:
        raise_refusal(error)
        raise
    return redirect_done(_url(org), "removed")


@router.post("/organisations/{org}/login/{idp_key}/rotate-key", response_class=HTMLResponse)
async def rotate_key(
    request: Request, locale: Locale, org: str, idp_key: str, _: SameOrigin, context: Manage
) -> Response:
    """Generate a new signing key; the old one stays published for a day."""
    try:
        await service(request).rotate_key(context.principal, org, idp_key)
    except DomainError as error:
        raise_refusal(error)
        if error.code is ErrorCode.INVALID_CONFIGURATION:
            return redirect_done(_url(org, idp_key), "unchanged")
        raise
    return redirect_done(_url(org, idp_key), "idp_key_rotated")


@router.post("/organisations/{org}/login/{idp_key}/domains", response_class=HTMLResponse)
async def claim_domain(
    request: Request, locale: Locale, org: str, idp_key: str, _: SameOrigin, context: Manage
) -> Response:
    """Claim an e-mail domain for the provider; it routes once its TXT record is found."""
    form = await read_form(request, locale)
    which = await _which(request, context, org, idp_key)
    which.append(Line(_DOMAIN, form.text("domain"), about=True))
    await wait_for_approval(request, context, HeldKind.LOGIN_DOMAIN_CLAIM, which, org)
    try:
        await service(request).claim_domain(context.principal, org, idp_key, form.text("domain"))
    except DomainError as error:
        raise_refusal(error)
        if error.code not in DOMAIN_REFUSALS:
            raise
        form.refusal(error)
        detail = await service(request).provider(context.principal, org, idp_key)
        empty = FormData({}, locale.gettext)
        return await _form_page(request, locale, context, org, empty, detail, 422, form)
    return redirect_done(_url(org, idp_key), "idp_domain_claimed")


@router.post(
    "/organisations/{org}/login/{idp_key}/domains/{claim_id}/verify",
    response_class=HTMLResponse,
)
async def verify_domain(
    request: Request,
    org: str,
    idp_key: str,
    claim_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Look up the domain's TXT record now."""
    try:
        after = await service(request).verify_domain(context.principal, org, idp_key, claim_id)
    except DomainError as error:
        raise_refusal(error)
        raise
    done = "idp_domain_verified" if after.state.routes else "idp_domain_not_found_yet"
    return redirect_done(_url(org, idp_key), done)


@router.post(
    "/organisations/{org}/login/{idp_key}/domains/{claim_id}/remove",
    response_class=HTMLResponse,
)
async def remove_domain(
    request: Request,
    org: str,
    idp_key: str,
    claim_id: int,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Release the domain; its logins go to the platform provider again."""
    detail = await service(request).provider(context.principal, org, idp_key)
    which = [Line(_WHICH, detail.provider.name, about=True)]
    which += [
        Line(_DOMAIN, claim.domain, about=True) for claim in detail.domains if claim.id == claim_id
    ]
    await wait_for_approval(request, context, HeldKind.LOGIN_DOMAIN_REMOVE, which, org)
    try:
        await service(request).remove_domain(context.principal, org, idp_key, claim_id)
    except DomainError as error:
        raise_refusal(error)
        raise
    return redirect_done(_url(org, idp_key), "removed")


@router.post("/organisations/{org}/login/{idp_key}/test", response_class=HTMLResponse)
async def start_test_login(
    request: Request, locale: Locale, org: str, idp_key: str, _: SameOrigin, context: Manage
) -> Response:
    """Send the superuser to the provider for a guided test login (point 9).

    The pending login is bound to the provider and the test to this admin; the callback
    shows the report and starts no session. A page that navigates on keeps CSP
    ``form-action 'self'`` strict, as the logout does.
    """
    detail = await service(request).provider(context.principal, org, idp_key)
    adapter = await request.app.state.organisation_providers.provider(detail.provider.key)
    if adapter is None:
        return redirect_done(_url(org, idp_key), "unchanged")
    try:
        start = await adapter.start_login(_callback_url(request), fresh=True)
    except IdentityError as error:
        await service(request).record_test_login(context.principal, org, idp_key, reason=error.code)
        return RedirectResponse(f"{_url(org, idp_key)}?test_failed={error.code}", status_code=303)
    now = request.app.state.clock.now()
    save_login_start(request, start, _url(org, idp_key), provider=idp_key)
    save_login_test(request, context.principal.subject, org, idp_key, now)
    return render(
        templates,
        request,
        "admin/idp_test_redirect.html",
        locale,
        {"login_url": start.url, "name": detail.provider.name},
    )


@dataclass(frozen=True, order=True)
class GrantView:
    """One grant the test login's entitlements resolve to, in the admin's words."""

    role: str
    target: str


def test_result_page(
    request: Request,
    locale: RequestLocale,
    context_principal: Principal,
    org: str,
    key: str,
    report: LoginTestReport,
    resolution: Resolution,
) -> HTMLResponse:
    """Render what a test login showed (called by the callback route).

    Names and verdicts only: the claim names, whether the address was verified, its domain,
    the grants the entitlement values resolve to and the values that were refused.
    """
    principal = resolution.principal
    custom = {f"custom.{r.id}": r.name(locale.code) for r in principal.custom_roles}
    grants = sorted(
        GrantView(_role_label(g.role, locale, custom), _target(g.organisation, g.group))
        for g in principal.grants
    )
    return _page(
        request,
        locale,
        "admin/idp_test_result.html",
        context_principal,
        {
            "org": org,
            "key": key,
            "report": report,
            "grants": grants,
            "refused": [(r.value, r.reason.value) for r in resolution.refused],
            "back_url": _url(org, key),
        },
    )


def _role_label(role: str, locale: RequestLocale, custom: dict[str, str]) -> str:
    """Return a grant's role name: translated when built in, its own name when custom."""
    try:
        return role_name(Role(role), locale)
    except ValueError:
        return custom.get(role, role)


def _target(organisation: str | None, group: str | None) -> str:
    """Return the target of a grant as ``org`` or ``org/group``; empty for the platform."""
    if organisation is None:
        return ""
    return f"{organisation}/{group}" if group else organisation


@router.get(JWKS_PATH.removeprefix("/admin"), include_in_schema=False)
@limiter.limit(read_limit)
async def jwks(request: Request) -> JSONResponse:
    """Publish the public keys of every provider (one JWK Set, ``kid`` per key).

    Public and rate-limited like the other reads without a login (CLAUDE.md security
    baseline); the document holds public keys only.
    """
    document = await service(request).published_keys()
    return JSONResponse(document, headers={"cache-control": "public, max-age=300"})
