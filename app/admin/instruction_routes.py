"""Admin routes for the instruction of the test call (ADR 0136 step 2).

Every route depends on exactly one ``RequirePermission(branding.manage)``; changes are ``fresh``
POST forms with the Fetch Metadata check, answered with a redirect and a confirmation.
``InstructionService`` authorises again, validates the bytes and audits.

    GET  /admin/organisations/{org}/instruction                         branding.manage  page
    POST /admin/organisations/{org}/instruction/{locale}/{kind}         branding.manage  upload
    POST /admin/organisations/{org}/instruction/{locale}/{kind}/remove  branding.manage  remove

The page belongs to the organisation's *Participants* tab (what participants see), next to the
branding and the texts. A language shows the video to participants only when its video, its
captions and its transcript are all there; the page says which are missing.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from app.admin.authz import AdminContext, RequirePermission
from app.admin.forms import FormData, done_message, raise_refusal, redirect_done
from app.admin.pages import Locale, SameOrigin, organisation_header
from app.admin.pages import page as _page
from app.admin.uploads import read_upload
from app.domain.authorization import Permission
from app.domain.errors import DomainError
from app.domain.instruction import (
    MAX_CAPTIONS_BYTES,
    MAX_TRANSCRIPT_BYTES,
    Instruction,
    InstructionKind,
)
from app.domain.instruction_service import InstructionService
from app.web.branding import branding_service
from app.web.errors import FormError
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

Manage = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.BRANDING_MANAGE, organisation_param="org", fresh=True)),
]
Open = Annotated[
    AdminContext,
    Depends(RequirePermission(Permission.BRANDING_MANAGE, organisation_param="org")),
]

KIND_LABELS: dict[InstructionKind, str] = {
    InstructionKind.VIDEO: "admin.instruction.kind.video",
    InstructionKind.CAPTIONS: "admin.instruction.kind.captions",
    InstructionKind.TRANSCRIPT: "admin.instruction.kind.transcript",
}
"""Label key of each file (literal for the catalogue test)."""
KIND_HINTS: dict[InstructionKind, str] = {
    InstructionKind.VIDEO: "admin.instruction.hint.video",
    InstructionKind.CAPTIONS: "admin.instruction.hint.captions",
    InstructionKind.TRANSCRIPT: "admin.instruction.hint.transcript",
}
KIND_ERRORS: dict[InstructionKind, str] = {
    InstructionKind.VIDEO: "admin.form.error.instruction_video",
    InstructionKind.CAPTIONS: "admin.form.error.instruction_captions",
    InstructionKind.TRANSCRIPT: "admin.form.error.instruction_transcript",
}
KIND_ACCEPT: dict[InstructionKind, str] = {
    InstructionKind.VIDEO: ".mp4,.webm,video/mp4,video/webm",
    InstructionKind.CAPTIONS: ".vtt,text/vtt",
    InstructionKind.TRANSCRIPT: ".txt,text/plain",
}


@dataclass(frozen=True)
class Slot:
    """One file of one language on the page: label, hint, whether it is stored and its error."""

    id: str
    kind: str
    label: str
    hint: str
    accept: str
    stored: bool
    error: str | None


@dataclass(frozen=True)
class LanguageCard:
    """One language on the page: its name, its state in words and its three file slots."""

    locale: str
    name: str
    complete: bool
    missing: str
    slots: list[Slot]


def _service(request: Request) -> InstructionService:
    """Return the application's instruction service."""
    service: InstructionService = request.app.state.instruction_service
    return service


def _url(org: str) -> str:
    """Return the instruction page of organisation ``org``."""
    return f"/admin/organisations/{org}/instruction"


def _limit(service: InstructionService, kind: InstructionKind) -> int:
    """Return the largest file of ``kind`` in bytes."""
    if kind is InstructionKind.VIDEO:
        return service.max_video_bytes
    return MAX_CAPTIONS_BYTES if kind is InstructionKind.CAPTIONS else MAX_TRANSCRIPT_BYTES


def _size(limit: int) -> str:
    """Return a size for a hint: whole kilobytes, or megabytes from one megabyte."""
    return f"{limit // 1_000_000} MB" if limit >= 1_000_000 else f"{limit // 1000} kB"


def _card(
    request: Request,
    locale: RequestLocale,
    language: Instruction,
    form: FormData,
    service: InstructionService,
) -> LanguageCard:
    """Return the card of one language with its slots, errors and the words for what is missing."""
    _ = locale.gettext
    translator = request.app.state.translator
    slots = []
    for kind in InstructionKind:
        slot_id = f"file-{language.locale}-{kind}"
        slots.append(
            Slot(
                slot_id,
                str(kind),
                _(KIND_LABELS[kind]),
                _(KIND_HINTS[kind], size=_size(_limit(service, kind))),
                KIND_ACCEPT[kind],
                language.ref(kind) is not None,
                form.error_for(slot_id),
            )
        )
    missing = ", ".join(_(KIND_LABELS[kind]).lower() for kind in language.missing)
    return LanguageCard(
        language.locale,
        translator.gettext(language.locale, "language.autonym"),
        language.complete,
        missing,
        slots,
    )


async def _page_response(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    org: str,
    form: FormData,
    status: int = 200,
) -> HTMLResponse:
    """Render the instruction page with what is stored now."""
    service = _service(request)
    organisation = await branding_service(request).public(org)
    cards = [
        _card(request, locale, language, form, service) for language in await service.languages(org)
    ]
    response = _page(
        request,
        locale,
        "admin/instruction.html",
        context.principal,
        {
            "organisation": organisation,
            "org_header": organisation_header(
                request, locale, context.principal, organisation.name, organisation.slug
            ),
            "cards": cards,
            "errors": form.errors,
            "done": done_message(request, locale.gettext),
        },
    )
    response.status_code = status
    return response


@router.get("/organisations/{org}/instruction", response_class=HTMLResponse)
async def instruction_page(
    request: Request, locale: Locale, org: str, context: Open
) -> HTMLResponse:
    """Show the instruction of the organisation's test call, a card per language."""
    return await _page_response(request, locale, context, org, FormData({}, locale.gettext))


@router.post("/organisations/{org}/instruction/{locale_code}/{kind}", response_class=HTMLResponse)
async def upload_file(
    request: Request,
    locale: Locale,
    org: str,
    locale_code: str,
    kind: InstructionKind,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Store an uploaded file of the instruction; the domain checks the bytes and the size."""
    service = _service(request)
    data = (await read_upload(request, "file", _limit(service, kind))).data
    try:
        await service.set_file(context.principal, org, locale_code, kind, data)
    except DomainError as error:
        raise_refusal(error)
        message = locale.gettext(KIND_ERRORS[kind], size=_size(_limit(service, kind)))
        form = FormData({}, locale.gettext)
        form.errors.append(FormError(f"file-{locale_code}-{kind}", message))
        return await _page_response(request, locale, context, org, form, 422)
    return redirect_done(_url(org), "instruction_saved", anchor=f"card-{locale_code}")


@router.post(
    "/organisations/{org}/instruction/{locale_code}/{kind}/remove", response_class=HTMLResponse
)
async def remove_file(
    request: Request,
    locale: Locale,
    org: str,
    locale_code: str,
    kind: InstructionKind,
    _: SameOrigin,
    context: Manage,
) -> Response:
    """Remove a file of the instruction; the language then shows the text instruction only."""
    try:
        await _service(request).remove_file(context.principal, org, locale_code, kind)
    except DomainError as error:
        raise_refusal(error)
        form = FormData({}, locale.gettext)
        form.errors.append(FormError(None, locale.gettext("error.invalid_request")))
        return await _page_response(request, locale, context, org, form, 422)
    return redirect_done(_url(org), "instruction_removed", anchor=f"card-{locale_code}")
