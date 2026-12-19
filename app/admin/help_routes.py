"""The manual in the portal (ADR 0033): the list of topics and one topic per screen.

The text is the Markdown in ``docs/manual`` (``app.web.help``), the same files GitHub shows.
Every admin may read every topic, because the manual is public; the list only offers the
screens the admin can open, from the matrix.

The help also says what runs, for transparency: the release notes of every release up to the
running one (``app.web.release_notes``) and the open-source components with their versions and
licences (``app.adapters.installed_software``). Every admin may read the release notes, which
are public with the code; the components only an administrator (``software.view``, PO
2026-12-19), because an exact version list of an installation helps an attacker who has a
session.

    GET /admin/help                 dashboard.view   topics, the running version, the links
    GET /admin/help/release-notes   dashboard.view   the release notes, the running one marked
    GET /admin/help/components      software.view    the components with version and licence
    GET /admin/help/{topic}         dashboard.view   one topic in the admin's language
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse

from app.adapters.installed_software import installed_components
from app.adapters.releases import running_version
from app.admin.authz import AdminContext, RequirePermission, can_function
from app.admin.pages import Locale, message, page
from app.domain.authorization import Permission
from app.domain.changelog import section_of
from app.i18n.dates import format_day_compact
from app.web.help import HELP_PATH, TOPICS, shipped_manual
from app.web.help import topic as find_topic
from app.web.release_notes import ReleaseNotes, shipped_release_notes

router = APIRouter(prefix="/admin", include_in_schema=False)

Reader = Annotated[AdminContext, Depends(RequirePermission(Permission.DASHBOARD_VIEW))]
SoftwareReader = Annotated[AdminContext, Depends(RequirePermission(Permission.SOFTWARE_VIEW))]


@dataclass(frozen=True)
class TopicLink:
    """One entry of the topic list."""

    title: str
    href: str


@dataclass(frozen=True)
class ReleaseView:
    """One release on the release notes page.

    Attributes:
        notes: The release's section and its rendered notes.
        released: The release date in the admin's language; empty when not given.
        running: Whether this section describes the version that runs.
    """

    notes: ReleaseNotes
    released: str
    running: bool


@router.get("/help", response_class=HTMLResponse)
async def topics(request: Request, locale: Locale, context: Reader) -> HTMLResponse:
    """List the manual topics of the screens the admin can open, and what runs."""
    can = can_function(context.principal)
    manual = shipped_manual()
    links = [
        TopicLink(found.title, f"{HELP_PATH}/{t.slug}")
        for t in TOPICS
        if can(t.permission) and (found := manual.page(t.slug, locale.code)) is not None
    ]
    return page(
        request,
        locale,
        "admin/help_list.html",
        context.principal,
        {"topics": links, "running_version": running_version(request.app.state.settings)},
    )


@router.get("/help/release-notes", response_class=HTMLResponse)
async def release_notes(request: Request, locale: Locale, context: Reader) -> HTMLResponse:
    """Show the release notes shipped in this installation's CHANGELOG.md, newest first."""
    version = running_version(request.app.state.settings)
    releases = shipped_release_notes()
    running = section_of(tuple(r.section for r in releases), version)
    views = [
        ReleaseView(
            notes,
            format_day_compact(released, locale.code)
            if (released := notes.section.released)
            else "",
            notes.section is running,
        )
        for notes in releases
    ]
    return page(
        request,
        locale,
        "admin/help_release_notes.html",
        context.principal,
        {
            "releases": views,
            "running_version": version,
            "candidate_without_notes": version is not None and version.is_candidate and not running,
        },
    )


@router.get("/help/components", response_class=HTMLResponse)
async def components(request: Request, locale: Locale, context: SoftwareReader) -> HTMLResponse:
    """Show the open-source components of the running application."""
    return page(
        request,
        locale,
        "admin/help_components.html",
        context.principal,
        {
            "running_version": running_version(request.app.state.settings),
            "software": installed_components(),
        },
    )


@router.get("/help/{topic}", response_class=HTMLResponse)
async def topic_page(request: Request, locale: Locale, topic: str, context: Reader) -> HTMLResponse:
    """Show one topic; a topic that does not exist is not found."""
    found = shipped_manual().page(topic, locale.code) if find_topic(topic) else None
    if found is None:
        return message(request, locale, 404, "error.not_found.title", "error.not_found.text")
    return page(request, locale, "admin/help_page.html", context.principal, {"manual": found})
