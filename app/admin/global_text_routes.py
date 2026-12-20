"""Admin routes for the platform's own texts, in every language (ADR 0004 §7).

Every route depends on exactly one ``RequirePermission(texts.global.manage)`` (the superuser);
changes are ``fresh``. Changes are POST forms with the Fetch Metadata check, answered with a
redirect and a confirmation. ``GlobalTextService`` authorises again, validates and audits. The
screen is the *Texts* sub-tab of *Platform › Advanced settings* (ADR 0047, ADR 0101).

    GET  /admin/settings/texts                          texts.global.manage  the languages
    GET  /admin/settings/texts/{text_locale}            texts.global.manage  sections, editor
    POST /admin/settings/texts/{text_locale}            texts.global.manage  save (recent login)
    POST /admin/settings/texts/{text_locale}/export     texts.global.manage  download a .po file
    POST /admin/settings/texts/{text_locale}/import     texts.global.manage  upload a .po file

The editor shows the text in effect (the global text, else the shipped one) and, for every
language but Dutch, the Dutch text beside it. A text saved unchanged from the shipped one, or an
empty field, keeps the shipped text; only real changes are stored. An organisation's own text
(ADR 0074) still wins over a global one.
"""

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from app.admin.authz import AdminContext, RequirePermission
from app.admin.forms import Field, FormData, done_message, raise_refusal, read_form, redirect_done
from app.admin.pages import Locale, SameOrigin, app_translator, checked_text_locale, page
from app.admin.uploads import read_upload
from app.domain.authorization import Permission
from app.domain.errors import DomainError, ErrorCode
from app.domain.global_text_service import (
    SOURCE_LOCALE,
    GlobalTextService,
    LocaleSummary,
)
from app.domain.message_texts import MAX_BODY_LENGTH
from app.i18n import load_catalogues, placeholders
from app.i18n.po import parse_po, render_po
from app.web.errors import FormError
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

Open = Annotated[AdminContext, Depends(RequirePermission(Permission.TEXTS_GLOBAL_MANAGE))]
Change = Annotated[
    AdminContext, Depends(RequirePermission(Permission.TEXTS_GLOBAL_MANAGE, fresh=True))
]

HOME = "/admin/settings/texts"
MAX_KEY_SHOWN = 128
"""A key from an uploaded file is shown in an error cut to the width of the key column."""
PAGE_SIZE = 25
"""Texts per page of the editor; the catalogue has some five thousand, so the editor pages them.
A layout size (one screen of fields), not a policy."""

_SECTION, _PAGE, _QUERY = "_section", "_page", "_find"
"""Hidden fields that bring the admin back to the list they saved from; no key starts with ``_``.
The search term is ``find``, not ``q``: it searches the platform's wording, never people, and the
privacy sweep (ADR 0063 §3) keeps ``q`` for lists that could hold personal data."""


@dataclass(frozen=True)
class ListState:
    """Which list of texts the admin is on, so a save or a refusal returns there."""

    section: str = ""
    page_number: int = 1
    query: str = ""

    @classmethod
    def read(cls, section: str, number: str, query: str) -> "ListState":
        """Return the state from submitted or query values, bounded."""
        return cls(
            section[:64],
            int(number) if number.isdigit() and len(number) <= 6 else 1,
            query[:100],
        )


@dataclass(frozen=True)
class SectionView:
    """One group of keys that share their first words, for the list of sections."""

    name: str
    count: int
    own: int
    url: str


@dataclass(frozen=True)
class LanguageView:
    """One language of the overview: its completeness and its own screens."""

    locale: str
    name: str
    summary: LocaleSummary
    percent: int
    url: str


def _service(request: Request) -> GlobalTextService:
    """Return the application's global text service."""
    service: GlobalTextService = request.app.state.global_text_service
    return service


def section_of(key: str) -> str:
    """Return the section of ``key``: its first word, or its first two under ``admin``."""
    words = key.split(".")
    return ".".join(words[:2]) if words[0] == "admin" and len(words) > 2 else words[0]


def _url(text_locale: str, section: str = "", page_number: int = 1, query: str = "") -> str:
    """Return the editor of ``text_locale``, optionally on a section's page or a search."""
    params = {
        name: value
        for name, value in (
            ("section", section),
            ("find", query),
            ("page", str(page_number) if page_number > 1 else ""),
        )
        if value
    }
    base = f"{HOME}/{text_locale}"
    return f"{base}?{urlencode(params)}" if params else base


def _matching(
    source: dict[str, str],
    shipped: dict[str, str],
    stored: dict[str, str],
    section: str,
    query: str,
) -> list[str]:
    """Return the keys of ``section``, or those with ``query`` in the key or any of the texts."""
    needle = query.casefold()
    if needle:
        return [
            key
            for key, text in source.items()
            if needle in key.casefold()
            or needle in text.casefold()
            or needle in shipped.get(key, "").casefold()
            or needle in stored.get(key, "").casefold()
        ]
    return [key for key in source if section_of(key) == section]


def _fields(
    keys: list[str], text_locale: str, stored: dict[str, str], form: FormData, locale: RequestLocale
) -> list[Field]:
    """Return one field per key with the text in effect, its state and its placeholders."""
    shipped_all = load_catalogues()
    source, shipped = shipped_all[SOURCE_LOCALE], shipped_all.get(text_locale, {})
    t = locale.gettext
    fields = []
    for key in keys:
        own = stored.get(key)
        names = ", ".join(f"{{{name}}}" for name in sorted(placeholders(source[key])))
        parts = [t("admin.global_texts.custom") if own is not None else t("admin.messages.default")]
        if names:
            parts.append(t("admin.messages.placeholders", names=names))
        if text_locale != SOURCE_LOCALE:
            parts.append(t("admin.global_texts.dutch", source=source[key]))
        multiline = "\n" in source[key] or len(source[key]) > 80
        fields.append(
            Field(
                key,
                key,
                "textarea" if multiline else "text",
                form.values.get(key, own if own is not None else shipped.get(key, "")),
                hint=" ".join(parts),
                error=form.error_for(key),
                required=False,
                attributes={"maxlength": str(MAX_BODY_LENGTH), "spellcheck": "true"}
                | ({"rows": "4"} if multiline else {}),
            )
        )
    return fields


async def _editor(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    text_locale: str,
    form: FormData,
    *,
    state: ListState = ListState(),  # noqa: B008 - a frozen value
    import_error: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    """Render the editor of one locale: the sections, or the page of texts chosen."""
    section, query = state.section, state.query
    service = _service(request)
    stored = await service.overrides(context.principal, text_locale)
    shipped_all = load_catalogues()
    source, shipped = shipped_all[SOURCE_LOCALE], shipped_all.get(text_locale, {})
    summary = next(s for s in await service.summaries(context.principal) if s.locale == text_locale)
    translator = app_translator(request)
    sections: dict[str, list[str]] = {}
    for key in source:
        sections.setdefault(section_of(key), []).append(key)
    section_views = [
        SectionView(
            name,
            len(keys),
            sum(1 for key in keys if key in stored),
            _url(text_locale, name),
        )
        for name, keys in sections.items()
    ]
    keys = _matching(source, shipped, stored, section, query) if (section or query) else []
    last = max(1, -(-len(keys) // PAGE_SIZE))
    page_number = min(max(state.page_number, 1), last)
    shown = keys[(page_number - 1) * PAGE_SIZE : page_number * PAGE_SIZE]
    response = page(
        request,
        locale,
        "admin/global_texts_editor.html",
        context.principal,
        {
            "text_locale": text_locale,
            "language": translator.gettext(text_locale, "language.autonym"),
            "summary": summary,
            "percent": _percent(summary),
            "sections": section_views,
            "section": section,
            "query": query,
            "fields": _fields(shown, text_locale, stored, form, locale),
            "total": len(keys),
            "page_number": page_number,
            "previous_url": _url(text_locale, section, page_number - 1, query)
            if page_number > 1
            else None,
            "next_url": _url(text_locale, section, page_number + 1, query)
            if page_number < last
            else None,
            "list_url": _url(text_locale),
            "errors": form.errors,
            "import_error": import_error,
            "import_max_mb": _import_max_mb(request),
            "done": done_message(request, locale.gettext),
            "refused": None,
            "unknown_error": None,
        },
    )
    response.status_code = status
    return response


def _import_max_mb(request: Request) -> int:
    """Return the largest ``.po`` upload in MB (``text_import_max_mb``, ADR 0004)."""
    return int(request.app.state.settings.text_import_max_mb)


def _percent(summary: LocaleSummary) -> int:
    """Return how much of the catalogue ``summary`` has a text, in whole percent."""
    return summary.translated * 100 // summary.total if summary.total else 100


@router.get("/settings/texts", response_class=HTMLResponse)
async def languages(request: Request, locale: Locale, context: Open) -> HTMLResponse:
    """Show the languages with how complete each is."""
    translator = app_translator(request)
    views = [
        LanguageView(
            s.locale,
            translator.gettext(s.locale, "language.autonym"),
            s,
            _percent(s),
            _url(s.locale),
        )
        for s in await _service(request).summaries(context.principal)
    ]
    return page(
        request,
        locale,
        "admin/global_texts.html",
        context.principal,
        {
            "language_rows": views,
            "done": done_message(request, locale.gettext),
            "refused": None,
            "unknown_error": None,
        },
    )


@router.get("/settings/texts/{text_locale}", response_class=HTMLResponse)
async def texts_in(
    request: Request, locale: Locale, text_locale: str, context: Open
) -> HTMLResponse:
    """Show the sections of one language, a search, or one page of texts."""
    code = checked_text_locale(request, text_locale)
    params = request.query_params
    state = ListState.read(
        params.get("section", ""), params.get("page", "1"), params.get("find", "")
    )
    return await _editor(request, locale, context, code, FormData({}, locale.gettext), state=state)


@router.post("/settings/texts/{text_locale}", response_class=HTMLResponse)
async def save_texts(
    request: Request, locale: Locale, text_locale: str, _: SameOrigin, context: Change
) -> Response:
    """Save the texts on the page; an empty or unchanged shipped text keeps the shipped one."""
    code = checked_text_locale(request, text_locale)
    form = await read_form(request, locale)
    source = load_catalogues()[SOURCE_LOCALE]
    submitted: dict[str, str | None] = {
        key: form.values[key] for key in source if key in form.values
    }
    state = ListState.read(form.text(_SECTION), form.text(_PAGE), form.text(_QUERY))
    try:
        await _service(request).save(context.principal, code, submitted)
    except DomainError as error:
        raise_refusal(error)
        if error.code is not ErrorCode.INVALID_CONFIGURATION or error.field not in source:
            raise
        names = ", ".join(f"{{{name}}}" for name in sorted(placeholders(source[error.field])))
        message = locale.gettext(
            "admin.global_texts.error.text", max=MAX_BODY_LENGTH, names=names or "–"
        )
        form.errors.append(FormError(error.field, message))
        return await _editor(request, locale, context, code, form, state=state, status=422)
    return redirect_done(_url(code, state.section, state.page_number, state.query), "texts_saved")


@router.post("/settings/texts/{text_locale}/export")
async def export_texts(
    request: Request, text_locale: str, _: SameOrigin, context: Open
) -> Response:
    """Download the language as a ``.po`` file for a translator."""
    code = checked_text_locale(request, text_locale)
    exported = await _service(request).export(context.principal, code)
    data = render_po(code, exported.source, exported.current, SOURCE_LOCALE)
    return Response(
        data,
        media_type="text/x-gettext-translation; charset=utf-8",
        headers={
            "content-disposition": f'attachment; filename="texts-{code}.po"',
            "cache-control": "no-store",
        },
    )


@router.post("/settings/texts/{text_locale}/import", response_class=HTMLResponse)
async def import_texts(
    request: Request, locale: Locale, text_locale: str, _: SameOrigin, context: Change
) -> Response:
    """Store the entries of an uploaded ``.po`` file; one invalid entry refuses the whole file."""
    code = checked_text_locale(request, text_locale)
    limit = _import_max_mb(request) * 1024 * 1024
    upload = await read_upload(request, "file", limit)
    entries = _entries_of(upload.data, limit)
    problem: str | None = None
    if entries is None:
        problem = locale.gettext("admin.global_texts.import.error_file", max_mb=limit >> 20)
    else:
        try:
            result = await _service(request).import_texts(context.principal, code, entries)
        except DomainError as error:
            raise_refusal(error)
            if error.code is not ErrorCode.INVALID_CONFIGURATION:
                raise
            problem = locale.gettext(
                "admin.global_texts.import.error_entry", entry=(error.field or "")[:MAX_KEY_SHOWN]
            )
    if problem is not None:
        form = FormData({}, locale.gettext)
        return await _editor(request, locale, context, code, form, import_error=problem, status=422)
    return redirect_done(_url(code), "texts_imported", result.changed + result.removed)


def _entries_of(data: bytes, limit: int) -> dict[str, str] | None:
    """Return the translated entries of an uploaded ``.po`` file, or ``None`` if it is no valid one.

    A file that is empty, larger than ``limit``, not UTF-8 gettext or with a plural entry is
    refused whole.
    """
    if not data or len(data) > limit:
        return None
    try:
        return parse_po(data)
    except ValueError:
        return None
