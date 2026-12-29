"""Admin routes for an organisation's *Koppelingen*: SMTP and SMS gateway (ADR 0022, ADR 0131).

The page lives under the organisation's *Overview* (ADR 0131 point 9) and also shows the
Webex connection (``webex_routes``), the contact-center connection (``contact_center_routes``)
and the alert targets (``alert_routes``), after a list of the steps to test them in. Its old
address, ``/channels``, redirects here.

Every route depends on exactly one ``RequirePermission``. The page itself asks for
``integrations.view`` (ADR 0131 O2: the organisation admin reads the state of the connections
it set up) and shows its forms only to who also holds ``integrations.manage``; every other route
asks for ``integrations.manage`` (superuser only, HANDOVER §6). Forms and changes are ``fresh``.
Changes are POST forms with the Fetch Metadata check, answered with a redirect and a
confirmation. Secrets are write-only: the password fields are always empty, a blank field keeps
the stored secret (ADR 0008).
``ChannelSettingsService`` authorises again, validates and audits.

The test email goes through exactly the server the worker would use (the organisation's own,
else the installation's fallback); a failure is explained per code, never with the server's
own answer. It is rate-limited like a booking, since it sends mail to a typed-in address.

The sender domain check (ADR 0073) looks up SPF, DKIM and DMARC of the sender in effect and
shows one verdict per record, explained in the admin's words; the records themselves are not
shown. It is rate-limited like the test email, since it makes the server send DNS queries.

    GET  /admin/organisations/{org}/integrations                   integrations.view    forms/state
    GET  /admin/organisations/{org}/channels                       integrations.manage  308 here
    POST /admin/organisations/{org}/channels/{rest}                integrations.manage  308 there
    POST /admin/organisations/{org}/integrations/email             integrations.manage  SMTP
    POST /admin/organisations/{org}/integrations/email/test        integrations.manage  test email
    POST /admin/organisations/{org}/integrations/email/domain      integrations.manage  domain check
    POST /admin/organisations/{org}/integrations/sms               integrations.manage  SMS
    POST /admin/organisations/{org}/integrations/webex             integrations.manage  Webex
    POST /admin/organisations/{org}/integrations/{channel}/remove  integrations.manage  remove
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from app.adapters.contact_centers import DESCRIPTORS
from app.admin import forms
from app.admin.alert_routes import alert_view
from app.admin.authz import AdminContext, require_recent_login
from app.admin.channel_fields import (
    Manage,
    View,
    integrations_url,
    may_manage,
    secret_field,
    value_of,
)
from app.admin.contact_center_routes import (
    CONNECTION_ANCHOR,
    SAVED_DONE,
    connection_service,
    connection_view,
)
from app.admin.forms import Field, FormData, moment_label
from app.admin.integration_views import CONNECTION_STATE_LABELS, installation_of
from app.admin.integrations_summary_view import summary_page
from app.admin.pages import Locale, SameOrigin, organisation_header
from app.admin.pages import page as _page
from app.admin.webex_routes import WEBEX_ANCHOR, webex_service, webex_view
from app.domain.channel_service import ChannelOverview, ChannelSettingsService
from app.domain.channel_settings import (
    ChannelConfig,
    ChannelSettings,
    SmsProvider,
    SmsSettings,
    SmtpSecurity,
    SmtpSettings,
)
from app.domain.channels import ChannelKind
from app.domain.contact_center import ConnectionChange, ContactCenterKind
from app.domain.errors import DomainError, ErrorCode
from app.domain.integration_overview import Installation, channel_state
from app.domain.mail_domain import DomainReport, Record, Verdict
from app.domain.webex_connection import ConnectionState, WebexConnectionChange
from app.i18n import BoundGettext
from app.web.errors import FormError
from app.web.locale import RequestLocale
from app.web.organisation_settings import settings_for
from app.web.protection import RejectedRequest, booking_limit, limiter

router = APIRouter(prefix="/admin", include_in_schema=False)

SECURITY_LABELS: dict[SmtpSecurity, str] = {
    SmtpSecurity.STARTTLS: "admin.channels.security_starttls",
    SmtpSecurity.TLS: "admin.channels.security_tls",
    SmtpSecurity.NONE: "admin.channels.security_none",
}

SMS_PROVIDER_LABELS: dict[SmsProvider, str] = {
    SmsProvider.WEBEX_CONNECT: "admin.channels.sms_provider_webex_connect",
}
"""Label per SMS provider (ADR 0028); a test checks that every provider has one."""

TEST_FAILURES: dict[str, str] = {
    "unreachable": "admin.channels.test_failed.unreachable",
    "tls_failed": "admin.channels.test_failed.tls_failed",
    "not_supported": "admin.channels.test_failed.not_supported",
    "unauthorized": "admin.channels.test_failed.unauthorized",
    "sender_refused": "admin.channels.test_failed.sender_refused",
    "recipient_refused": "admin.channels.test_failed.recipient_refused",
    "plaintext_refused": "admin.channels.test_failed.plaintext_refused",
}
"""Explanation per failure code of a test email; ``rejected_<status>`` and others are generic."""

TEST_FIELD = "test_recipient"
DOMAIN_FIELD = "domain_check"
"""The id of the check button; a refusal of the check is linked to it."""

VERDICT_TONES: dict[Verdict, str] = {
    Verdict.OK: "success",
    Verdict.NOT_CHECKED: "",
    Verdict.WARNING: "warning",
    Verdict.UNKNOWN: "warning",
    Verdict.MISSING: "danger",
    Verdict.INVALID: "danger",
}
"""Chip tone per verdict of the sender domain check (ADR 0073); a test checks every verdict."""

VERDICT_LABELS: dict[Verdict, str] = {
    Verdict.OK: "admin.channels.domain_verdict.ok",
    Verdict.NOT_CHECKED: "admin.channels.domain_verdict.not_checked",
    Verdict.WARNING: "admin.channels.domain_verdict.warning",
    Verdict.UNKNOWN: "admin.channels.domain_verdict.unknown",
    Verdict.MISSING: "admin.channels.domain_verdict.missing",
    Verdict.INVALID: "admin.channels.domain_verdict.invalid",
}
"""Label per verdict; a test checks every verdict."""

RECORD_LABELS: dict[Record, str] = {
    Record.SPF: "admin.channels.domain_record.spf",
    Record.DKIM: "admin.channels.domain_record.dkim",
    Record.DMARC: "admin.channels.domain_record.dmarc",
}
"""Label per record; a test checks every record."""

REASON_LABELS: dict[str, str] = {
    "ok": "admin.channels.domain_reason.ok",
    "missing": "admin.channels.domain_reason.missing",
    "multiple": "admin.channels.domain_reason.multiple",
    "invalid": "admin.channels.domain_reason.invalid",
    "unknown": "admin.channels.domain_reason.unknown",
    "spf_pass_all": "admin.channels.domain_reason.spf_pass_all",  # nosec B105 (a key, not a secret)
    "spf_neutral_all": "admin.channels.domain_reason.spf_neutral_all",
    "dkim_no_selector": "admin.channels.domain_reason.dkim_no_selector",
    "dkim_revoked": "admin.channels.domain_reason.dkim_revoked",
    "dmarc_policy_none": "admin.channels.domain_reason.dmarc_policy_none",
}
"""Explanation per reason code of ``app.domain.mail_domain``; a test checks every reason."""

CHANNEL_PATHS = {"email": ChannelKind.EMAIL, "sms": ChannelKind.SMS}
"""The channels in URLs; anything else is a 404."""


def channel_service(request: Request) -> ChannelSettingsService:
    """Return the application's channel settings service."""
    service: ChannelSettingsService = request.app.state.channel_service
    return service


def _smtp_fields(form: FormData, stored: ChannelSettings | None, _: BoundGettext) -> list[Field]:
    """Return the SMTP inputs, pre-filled with the stored settings."""
    config = stored.config if stored and isinstance(stored.config, SmtpSettings) else None
    security = config.security.value if config else SmtpSecurity.STARTTLS.value
    return [
        Field(
            "smtp_host",
            _("admin.channels.smtp_host"),
            value=value_of(form, "smtp_host", config.host if config else None),
            hint=_("admin.channels.smtp_host_hint"),
            error=form.error_for("smtp_host"),
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
        Field(
            "smtp_port",
            _("admin.channels.smtp_port"),
            "number",
            value_of(form, "smtp_port", config.port if config else 587),
            hint=_("admin.channels.smtp_port_hint"),
            error=form.error_for("smtp_port"),
            attributes={"min": "1", "max": "65535", "inputmode": "numeric"},
        ),
        Field(
            "smtp_security",
            _("admin.channels.smtp_security"),
            "select",
            form.values.get("smtp_security", security),
            error=form.error_for("smtp_security"),
            options=tuple(forms.Option(s.value, _(label)) for s, label in SECURITY_LABELS.items()),
        ),
        Field(
            "smtp_username",
            _("admin.channels.smtp_username"),
            value=value_of(form, "smtp_username", config.username if config else None),
            hint=_("admin.channels.smtp_username_hint"),
            error=form.error_for("smtp_username"),
            required=False,
            attributes={"autocomplete": "off", "autocapitalize": "none", "spellcheck": "false"},
        ),
        secret_field(
            "smtp_credential",
            _("admin.channels.smtp_password"),
            _("admin.channels.smtp_password_hint"),
            form,
            is_set=bool(stored and stored.secret_set),
            required=False,
        ),
        Field(
            "sender_address",
            _("admin.channels.sender_address"),
            "email",
            value_of(form, "sender_address", config.sender_address if config else None),
            hint=_("admin.channels.sender_address_hint"),
            error=form.error_for("sender_address"),
            attributes={"autocomplete": "off", "spellcheck": "false"},
        ),
        Field(
            "sender_name",
            _("admin.channels.sender_name"),
            value=value_of(form, "sender_name", config.sender_name if config else None),
            hint=_("admin.channels.sender_name_hint"),
            error=form.error_for("sender_name"),
            required=False,
        ),
        Field(
            "reply_to_address",
            _("admin.channels.reply_to_address"),
            "email",
            value_of(form, "reply_to_address", config.reply_to_address if config else None),
            hint=_("admin.channels.reply_to_address_hint"),
            error=form.error_for("reply_to_address"),
            required=False,
            attributes={"autocomplete": "off", "spellcheck": "false"},
        ),
        Field(
            "dkim_selector",
            _("admin.channels.dkim_selector"),
            value=value_of(form, "dkim_selector", config.dkim_selector if config else None),
            hint=_("admin.channels.dkim_selector_hint"),
            error=form.error_for("dkim_selector"),
            required=False,
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
    ]


def _sms_fields(form: FormData, stored: ChannelSettings | None, _: BoundGettext) -> list[Field]:
    """Return the SMS gateway inputs, pre-filled with the stored settings."""
    config = stored.config if stored and isinstance(stored.config, SmsSettings) else None
    provider = config.provider.value if config else SmsProvider.WEBEX_CONNECT.value
    return [
        Field(
            "sms_provider",
            _("admin.channels.sms_provider"),
            "select",
            form.values.get("sms_provider", provider),
            hint=_("admin.channels.sms_provider_hint"),
            error=form.error_for("sms_provider"),
            options=tuple(
                forms.Option(p.value, _(label)) for p, label in SMS_PROVIDER_LABELS.items()
            ),
        ),
        Field(
            "sms_api_base_url",
            _("admin.channels.sms_api_base_url"),
            "url",
            value_of(form, "sms_api_base_url", config.api_base_url if config else None),
            hint=_("admin.channels.sms_api_base_url_hint"),
            error=form.error_for("sms_api_base_url"),
            attributes={"autocapitalize": "none", "spellcheck": "false"},
        ),
        secret_field(
            "sms_api_key",
            _("admin.channels.sms_api_key"),
            _("admin.channels.sms_api_key_hint"),
            form,
            is_set=bool(stored and stored.secret_set),
            required=True,
        ),
        Field(
            "sms_sender_id",
            _("admin.channels.sms_sender_id"),
            value=value_of(form, "sms_sender_id", config.sender_id if config else None),
            hint=_("admin.channels.sms_sender_id_hint"),
            error=form.error_for("sms_sender_id"),
            attributes={"spellcheck": "false"},
        ),
        Field(
            "sms_country_code",
            _("admin.channels.sms_country_code"),
            value=value_of(form, "sms_country_code", config.country_code if config else "31"),
            hint=_("admin.channels.sms_country_code_hint"),
            error=form.error_for("sms_country_code"),
            attributes={"inputmode": "numeric", "maxlength": "3"},
        ),
    ]


def _test_fields(form: FormData, _: BoundGettext) -> list[Field]:
    """Return the input of the test email form: where to send it."""
    return [
        Field(
            TEST_FIELD,
            _("admin.channels.test_recipient"),
            "email",
            form.text(TEST_FIELD),
            hint=_("admin.channels.test_recipient_hint"),
            error=form.error_for(TEST_FIELD),
            attributes={"autocomplete": "email", "spellcheck": "false"},
        )
    ]


def _test_failure(failure: str, _: BoundGettext) -> str:
    """Return the explanation of a failed test email."""
    if failure in TEST_FAILURES:
        return _(TEST_FAILURES[failure])
    status = failure.removeprefix("rejected_")
    if status != failure and status.isdigit():
        return _("admin.channels.test_failed.rejected", status=status)
    return _("admin.channels.test_failed.other")


def _status(
    stored: ChannelSettings | None,
    kind: ChannelKind,
    installation: Installation,
    locale: RequestLocale,
    tz: ZoneInfo,
) -> dict[str, object]:
    """Return the status chip of a channel: label, tone and when it last changed.

    The state is ``channel_state``, in the words of every card and of the platform's overview
    (ADR 0131 point 10); ``fallback``: the card says the installation's server sends for it.
    """
    state = channel_state(stored, kind, installation)
    label, tone = CONNECTION_STATE_LABELS[state]
    at: datetime | None = stored.updated_at if stored else None
    changed = moment_label(at, tz, locale.code) if at else ""
    return {
        "label": locale.gettext(label),
        "tone": tone,
        "changed": changed,
        "fallback": state is ConnectionState.FALLBACK,
    }


async def _form_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    submitted: dict[ChannelKind, FormData],
    status: int = 200,
    test: FormData | None = None,
    domain: FormData | None = None,
    report: DomainReport | None = None,
    connection: FormData | None = None,
    webex: FormData | None = None,
) -> HTMLResponse:
    """Render both channel forms, the test email form and the domain check (with its report)."""
    overview: ChannelOverview = await channel_service(request).overview(context.principal, org)
    _ = locale.gettext
    tz = ZoneInfo(settings_for(request).admin_timezone)
    email = submitted.get(ChannelKind.EMAIL) or FormData({}, _)
    sms = submitted.get(ChannelKind.SMS) or FormData({}, _)
    test = test or FormData({}, _)
    domain = domain or FormData({}, _)
    connection = connection or FormData({}, _)
    webex = webex or FormData({}, _)
    installation = installation_of(request)
    stored_email = overview.channels[ChannelKind.EMAIL]
    stored_sms = overview.channels[ChannelKind.SMS]
    response = _page(
        request,
        locale,
        "admin/organisation_integrations.html",
        context.principal,
        {
            "organisation": overview.organisation,
            "base": integrations_url(org),
            "org_header": organisation_header(
                request,
                locale,
                context.principal,
                overview.organisation.name,
                overview.organisation.slug,
            ),
            "email_fields": _smtp_fields(email, stored_email, _),
            "sms_fields": _sms_fields(sms, stored_sms, _),
            "email_status": _status(stored_email, ChannelKind.EMAIL, installation, locale, tz),
            "sms_status": _status(stored_sms, ChannelKind.SMS, installation, locale, tz),
            "email_stored": stored_email is not None,
            "sms_stored": stored_sms is not None,
            "test_fields": _test_fields(test, _),
            "domain_error": domain.error_for(DOMAIN_FIELD),
            "domain_report": _domain_view(report, _) if report else None,
            "errors": (
                email.errors
                + sms.errors
                + test.errors
                + domain.errors
                + webex.errors
                + connection.errors
            ),
            "done": forms.done_message(request, _),
            "alerts": await alert_view(request, locale, context.principal, org),
            "webex": await webex_view(request, locale, context, org, webex, tz),
            "contact_center": await connection_view(request, locale, context, org, connection, tz),
        },
    )
    response.status_code = status
    return response


def _domain_view(report: DomainReport, _: BoundGettext) -> dict[str, object]:
    """Return the domain report as the template shows it: labels and tones, no record texts."""
    rows = [
        {
            "record": _(RECORD_LABELS[check.record]),
            "verdict": _(VERDICT_LABELS[check.verdict]),
            "tone": VERDICT_TONES[check.verdict],
            "explanation": _(REASON_LABELS[check.reason], record=_(RECORD_LABELS[check.record])),
        }
        for check in report.checks
    ]
    return {
        "domain": report.domain,
        "finding": _(VERDICT_LABELS[report.finding]),
        "tone": VERDICT_TONES[report.finding],
        "rows": rows,
    }


@router.get("/organisations/{org}/integrations", response_class=HTMLResponse)
async def integrations(request: Request, locale: Locale, org: str, context: View) -> Response:
    """Show the organisation's *Koppelingen*: the steps, mail, SMS, contact center and alerts.

    Who holds ``integrations.manage`` gets the forms (after a recent login, as every form of the
    page asks). Who holds only ``integrations.view`` (ADR 0131 O2) gets the read-only page: the
    state of each connection and what uses it, and nothing else.
    """
    if not may_manage(context.principal, org):
        return await summary_page(request, locale, context, org)
    require_recent_login(request)
    return await _form_page(request, locale, context, org, {})


@router.get("/organisations/{org}/channels")
async def old_channels(org: str, _: Manage) -> RedirectResponse:
    """Send the old address of *Kanalen* to *Koppelingen* (ADR 0131 point 9)."""
    return RedirectResponse(integrations_url(org), status_code=308)


OLD_FORM_PATH = re.compile(r"[a-z0-9-]+(/[a-z0-9-]+)*")
"""What may follow ``/channels/`` in a form posted from a page opened before the move: plain
segments only (``email/test``, ``alerts/targets/7/remove``), never ``.`` or ``..``."""


@router.post("/organisations/{org}/channels/{rest:path}")
async def old_channel_forms(
    org: str, rest: str, _: SameOrigin, context: Manage
) -> RedirectResponse:
    """Send a form posted from a *Kanalen* page opened before the move to *Koppelingen*.

    A ``308`` keeps the method and the body, so the browser posts the same form again to the
    new address, where that route's own checks run (ADR 0131 point 9). It changes nothing
    itself; a path that is not plain segments answers ``404``.
    """
    if not OLD_FORM_PATH.fullmatch(rest):
        raise HTTPException(status_code=404)
    return RedirectResponse(f"{integrations_url(org)}/{rest}", status_code=308)


async def _save(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    channel: ChannelKind,
    form: FormData,
    config: ChannelConfig | None,
    secret: str | None,
) -> Response:
    """Save ``config`` or show the form again with the refusal linked to its field."""
    if config is not None and not form.errors:
        try:
            changed = await channel_service(request).save(context.principal, org, config, secret)
        except DomainError as error:
            forms.raise_refusal(error)
            form.refusal(error)
        else:
            return forms.redirect_done(integrations_url(org), "saved" if changed else "unchanged")
    return await _form_page(request, locale, context, org, {channel: form}, 422)


@router.post("/organisations/{org}/integrations/email", response_class=HTMLResponse)
async def save_email(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Save the organisation's SMTP server; a blank password keeps the stored one."""
    form = await forms.read_form(request, locale)
    port = form.integer("smtp_port")
    security = form.choice("smtp_security", {s.value for s in SmtpSecurity})
    config: SmtpSettings | None = None
    if port is not None and security is not None:
        try:
            config = SmtpSettings(
                host=form.text("smtp_host"),
                port=port,
                security=SmtpSecurity(security),
                username=form.optional_text("smtp_username"),
                sender_address=form.text("sender_address"),
                sender_name=form.optional_text("sender_name"),
                reply_to_address=form.optional_text("reply_to_address"),
                dkim_selector=form.optional_text("dkim_selector"),
            )
        except DomainError as error:
            form.refusal(error)
    secret = form.secret("smtp_credential")
    return await _save(request, locale, context, org, ChannelKind.EMAIL, form, config, secret)


@router.post("/organisations/{org}/integrations/email/domain", response_class=HTMLResponse)
@limiter.limit(booking_limit)
async def check_sender_domain(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Look up SPF, DKIM and DMARC of the sender domain in effect and show the verdicts."""
    gettext = locale.gettext
    form = FormData({}, gettext)
    try:
        report = await channel_service(request).check_sender_domain(context.principal, org)
    except DomainError as error:
        forms.raise_refusal(error)
        if error.code is ErrorCode.CHANNEL_NOT_CONFIGURED:
            form.errors.append(
                FormError(DOMAIN_FIELD, gettext("admin.channels.domain_failed.no_server"))
            )
        else:
            form.refusal(error)
        return await _form_page(request, locale, context, org, {}, 422, domain=form)
    return await _form_page(request, locale, context, org, {}, report=report)


@router.post("/organisations/{org}/integrations/email/test", response_class=HTMLResponse)
@limiter.limit(booking_limit)
async def send_test_email(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Send a test email through the server the worker would use, and say how it went."""
    gettext = locale.gettext
    form = await forms.read_form(request, locale)
    try:
        failure = await channel_service(request).send_test_email(
            context.principal,
            org,
            form.text(TEST_FIELD).strip(),
            gettext("admin.channels.test_subject"),
            gettext("admin.channels.test_text"),
        )
    except DomainError as error:
        forms.raise_refusal(error)
        if error.code is ErrorCode.CHANNEL_NOT_CONFIGURED:
            form.errors.append(
                FormError(TEST_FIELD, gettext("admin.channels.test_failed.no_server"))
            )
        else:
            form.refusal(error)
    else:
        if failure is None:
            return forms.redirect_done(integrations_url(org), "test_sent")
        form.errors.append(FormError(TEST_FIELD, _test_failure(failure, gettext)))
    return await _form_page(request, locale, context, org, {}, 422, form)


@router.post("/organisations/{org}/integrations/sms", response_class=HTMLResponse)
async def save_sms(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Save the organisation's SMS gateway; a blank API key keeps the stored one."""
    form = await forms.read_form(request, locale)
    provider = form.choice("sms_provider", {p.value for p in SmsProvider})
    config: SmsSettings | None = None
    if provider is not None:
        try:
            config = SmsSettings(
                provider=SmsProvider(provider),
                api_base_url=form.text("sms_api_base_url"),
                sender_id=form.text("sms_sender_id"),
                country_code=form.text("sms_country_code").lstrip("+"),
            )
        except DomainError as error:
            form.refusal(error)
    secret = form.secret("sms_api_key")
    return await _save(request, locale, context, org, ChannelKind.SMS, form, config, secret)


@router.post("/organisations/{org}/integrations/contact-center", response_class=HTMLResponse)
async def save_contact_center(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Save the organisation's own contact-center connection; blank secrets keep the stored ones."""
    form = await forms.read_form(request, locale)
    kind = form.choice("cc_kind", {k.value for k in DESCRIPTORS})
    if kind is not None:
        try:
            change = ConnectionChange(
                ContactCenterKind(kind),
                form.text("cc_api_base_url"),
                form.text("cc_client_id") or None,
                client_secret=form.secret("cc_client_secret"),
                refresh_token=form.secret("cc_refresh_token"),
                allowed_networks_text=form.values.get("cc_allowed_networks"),
            )
            outcome = await connection_service(request).save(context.principal, org, change)
        except DomainError as error:
            forms.raise_refusal(error)
            form.refusal(error)
        else:
            return forms.redirect_done(
                integrations_url(org), SAVED_DONE[outcome], anchor=CONNECTION_ANCHOR
            )
    return await _form_page(request, locale, context, org, {}, 422, connection=form)


@router.post("/organisations/{org}/integrations/webex", response_class=HTMLResponse)
async def save_webex(
    request: Request, locale: Locale, org: str, _: SameOrigin, context: Manage
) -> Response:
    """Save the organisation's own Webex connection; blank secrets keep the stored ones."""
    form = await forms.read_form(request, locale)
    try:
        change = WebexConnectionChange(
            form.text("wx_client_id"),
            form.text("wx_api_base_url") or None,
            client_secret=form.secret("wx_client_secret"),
            refresh_token=form.secret("wx_refresh_token"),
        )
        await webex_service(request).save(context.principal, org, change)
    except DomainError as error:
        forms.raise_refusal(error)
        form.refusal(error)
    else:
        return forms.redirect_done(integrations_url(org), "saved", anchor=WEBEX_ANCHOR)
    return await _form_page(request, locale, context, org, {}, 422, webex=form)


@router.post("/organisations/{org}/integrations/{channel}/remove", response_class=HTMLResponse)
async def remove_channel(
    request: Request, org: str, channel: str, _: SameOrigin, context: Manage
) -> Response:
    """Remove a channel's settings and secret."""
    kind = CHANNEL_PATHS.get(channel)
    if kind is None:
        raise RejectedRequest(404)
    try:
        await channel_service(request).remove(context.principal, org, kind)
    except DomainError as error:
        forms.raise_refusal(error)
        raise
    return forms.redirect_done(integrations_url(org), "removed")
