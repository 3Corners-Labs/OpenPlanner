"""The *Proxy* sub-tab of Advanced settings: certificate source, trusted networks, timeouts.

One page for the bundled proxy (ADR 0129 point 3, ADR 0047): the certificate source of ADR 0070,
what the proxy reports it applies, the host's trusted networks with the ones the portal stopped
trusting, and the timeouts. The timeouts are rows of the topic ``proxy`` and are saved by the
generic topic form of ``settings_routes``; the certificate source by its generic setting route.
Every value stays within the floor of the host's ``proxy.env``: the proxy applies it, and its
report on this page says what it really runs with.

    GET  /admin/settings/proxy                    settings.platform.view: the sub-tab
    POST /admin/settings/proxy/networks           settings.platform.manage (recent login)
    POST /admin/settings/tls/csr                  settings.platform.manage (recent login): new key
    GET  /admin/settings/tls/csr.pem              settings.platform.manage: the pending request
    POST /admin/settings/tls/certificate          settings.platform.manage (recent login): upload
    POST /admin/settings/tls/certificate/remove   settings.platform.manage (recent login)

The private key never passes through a response; the networks form names entries of the host's
list only, so the portal can stop trusting an edge but never trust a new one.
"""

from collections.abc import Mapping

from fastapi import APIRouter, Request
from starlette.responses import HTMLResponse, PlainTextResponse, Response

from app.admin.forms import raise_refusal, read_form, redirect_done
from app.admin.pages import Locale, SameOrigin
from app.admin.proxy_view import (
    CERTIFICATE_FIELDS,
    CSR_KEY,
    NETWORKS_FIELD,
    REMOVE_KEY,
    certificate_source,
)
from app.admin.settings_routes import PROXY_URL, Change, Manage, Tab, View, render_tab
from app.admin.uploads import read_uploads
from app.domain.errors import DomainError
from app.domain.own_certificate import MAX_PEM_BYTES
from app.domain.proxy_settings import NETWORKS_KEY
from app.domain.proxy_settings_service import ProxySettingsService
from app.web.protection import RejectedRequest

router = APIRouter(prefix="/admin", include_in_schema=False)

SOURCE_ANCHOR = "tls-source-heading"
NETWORKS_ANCHOR = "proxy-networks-heading"


@router.get("/settings/proxy", response_class=HTMLResponse)
async def proxy_settings(request: Request, locale: Locale, context: View) -> HTMLResponse:
    """Show the certificate source, the proxy's report, its trusted networks and timeouts."""
    return await render_tab(request, locale, context, Tab.PROXY)


@router.post("/settings/proxy/networks", response_class=HTMLResponse)
async def keep_networks(
    request: Request, locale: Locale, _: SameOrigin, context: Change
) -> Response:
    """Trust only the ticked entries of the host's list; the proxy stops trusting the rest."""
    form = await read_form(request, locale)
    service: ProxySettingsService = request.app.state.proxy_settings
    try:
        await service.keep_networks(context.principal, ticked(form.values))
    except DomainError as error:
        raise_refusal(error)
        refusal = (NETWORKS_KEY, error)
        return await render_tab(request, locale, context, Tab.PROXY, refusal, 422)
    return redirect_done(PROXY_URL, "saved", anchor=NETWORKS_ANCHOR)


def ticked(values: Mapping[str, str]) -> set[str]:
    """Return the ticked entries: one checkbox per host entry, named ``trusted-<n>``."""
    prefix = f"{NETWORKS_FIELD}-"
    return {value for name, value in values.items() if name.startswith(prefix)}


@router.post("/settings/tls/csr", response_class=HTMLResponse)
async def request_certificate(
    request: Request, locale: Locale, _: SameOrigin, context: Change
) -> Response:
    """Make a new key on this host and its signing request (ADR 0070)."""
    try:
        await (await certificate_source(request)).generate_csr(context.principal)
    except DomainError as error:
        raise_refusal(error)
        return await render_tab(request, locale, context, Tab.PROXY, (CSR_KEY, error), 422)
    return redirect_done(PROXY_URL, "csr_generated", anchor=SOURCE_ANCHOR)


@router.get("/settings/tls/csr.pem", response_class=PlainTextResponse)
async def download_request(request: Request, context: Manage) -> Response:
    """Return the pending signing request as a file to hand to the CA (public data)."""
    status = await (await certificate_source(request)).status()
    if status.pending_csr is None:
        raise RejectedRequest(404)
    return PlainTextResponse(
        status.pending_csr,
        media_type="application/pkcs10",
        headers={"content-disposition": 'attachment; filename="openplanner.csr"'},
    )


@router.post("/settings/tls/certificate", response_class=HTMLResponse)
async def upload_certificate(
    request: Request, locale: Locale, _: SameOrigin, context: Change
) -> Response:
    """Store an uploaded chain; with a key, import an existing certificate (ADR 0070)."""
    uploads = await read_uploads(request, CERTIFICATE_FIELDS, MAX_PEM_BYTES)
    try:
        await (await certificate_source(request)).upload(
            context.principal, uploads.files["chain"], uploads.files["key"] or None
        )
    except DomainError as error:
        raise_refusal(error)
        refusal = (error.field or "chain", error)
        return await render_tab(request, locale, context, Tab.PROXY, refusal, 422)
    return redirect_done(PROXY_URL, "certificate_uploaded", anchor=SOURCE_ANCHOR)


@router.post("/settings/tls/certificate/remove", response_class=HTMLResponse)
async def remove_certificate(
    request: Request, locale: Locale, _: SameOrigin, context: Change
) -> Response:
    """Remove the own certificate; refused while the source is ``own`` (ADR 0070)."""
    try:
        removed = await (await certificate_source(request)).remove(context.principal)
    except DomainError as error:
        raise_refusal(error)
        return await render_tab(request, locale, context, Tab.PROXY, (REMOVE_KEY, error), 409)
    done = "certificate_removed" if removed else "unchanged"
    return redirect_done(PROXY_URL, done, anchor=SOURCE_ANCHOR)
