"""The manual in the portal (ADR 0033): help pages, the page link and the (i) disclosures."""

import importlib.metadata
import re

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app.admin.help_routes import KIND_LABELS
from app.admin.routes import PUBLIC_ADMIN_PATHS
from app.config import Settings
from app.domain.release_notes import Kind
from app.main import create_app
from app.web.help import topic_for_path
from tests.support.admin_site import (
    AGENT,
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SUPER,
    Site,
    set_settings,
)
from tests.support.group_settings import SETTINGS
from tests.support.routes import all_routes

NOT_YET_DOCUMENTED: frozenset[str] = frozenset()
"""Admin pages without a manual topic yet. Only shrinks: document a screen, remove it here."""


def _page_routes(app: FastAPI) -> set[str]:
    """Return the admin GET routes that render a page (not the login flow, not help itself)."""
    return {
        route.path
        for route in all_routes(app.routes)
        if "GET" in route.methods
        and route.path.startswith("/admin")
        and not route.path.startswith("/admin/help")
        and route.path not in PUBLIC_ADMIN_PATHS
        and route.response_class is HTMLResponse
    }


def test_every_admin_page_has_a_topic_or_is_listed_as_not_yet_documented(
    settings: Settings,
) -> None:
    pages = _page_routes(create_app(settings))
    undocumented = {path for path in pages if topic_for_path(path) is None}

    assert undocumented - NOT_YET_DOCUMENTED == set(), "write a manual topic (ADR 0033)"
    assert NOT_YET_DOCUMENTED - undocumented == set(), "documented or gone: remove it from the list"


async def test_settings_fields_carry_their_manual_section(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(SETTINGS)).text

    assert '<details class="more" id="slot_minutes-more">' in page
    assert 'Meer uitleg<span class="visually-hidden"> bij Duur van een gesprek (minuten)' in page
    assert 'href="/admin/help/group-settings#field-slot_minutes"' in page
    # Every input of the screen has a section, so no input lacks its disclosure.
    inputs = set(re.findall(r'<(?:input|select|textarea) id="[a-z_]+" name="([a-z_]+)"', page))
    assert inputs
    assert set(re.findall(r'<details class="more" id="([a-z_]+)-more">', page)) == inputs


async def test_a_page_with_a_topic_links_to_it(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    settings_page = (await site.client.get(SETTINGS)).text
    dashboard = (await site.client.get("/admin/")).text

    assert 'href="/admin/help/group-settings"' in settings_page
    assert 'class="page-help"' not in dashboard


async def test_a_refusal_in_the_portal_links_no_topic_of_the_page_it_refused(site: Site) -> None:
    """A message page (refused, not found) passes ``help_link=False``: the manual, no topic."""
    await site.login_as(OUTSIDER)

    refused = await site.client.get(SETTINGS)

    assert refused.status_code == 403
    assert 'href="/admin/help/group-settings"' not in refused.text


async def test_help_page_renders_the_manual_in_the_admin_language(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    dutch = await site.client.get("/admin/help/group-settings")
    english = await site.client.get("/admin/help/group-settings?lang=en")

    assert dutch.status_code == 200
    assert "<h1>Groepsinstellingen</h1>" in dutch.text
    assert 'id="field-slot_minutes"' in dutch.text
    assert "<h1>Group settings</h1>" in english.text
    assert "github.com" not in dutch.text


async def test_unknown_topic_is_not_found(site: Site) -> None:
    await site.login_as(SUPER)

    response = await site.client.get("/admin/help/nope")

    assert response.status_code == 404


async def test_topic_list_shows_only_screens_the_admin_can_open(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    group_admin = (await site.client.get("/admin/help")).text
    await site.login_as(ORG_ADMIN)
    org_admin = (await site.client.get("/admin/help")).text

    assert 'href="/admin/help/group-settings"' not in group_admin
    assert 'href="/admin/help/group-settings"' in org_admin
    assert 'href="/admin/help"' in org_admin  # in the navigation


async def test_the_help_says_which_version_runs_and_links_the_transparency_pages(
    site: Site,
) -> None:
    set_settings(site, app_version="0.6.0")
    await site.login_as(GROUP_ADMIN)

    page = (await site.client.get("/admin/help")).text

    assert "<dd><code>0.6.0</code></dd>" in page
    assert 'href="/admin/help/release-notes"' in page
    assert 'href="/admin/help/components"' in page


async def test_release_notes_mark_the_running_release(site: Site) -> None:
    set_settings(site, app_version="0.6.0")
    await site.login_as(GROUP_ADMIN)

    response = await site.client.get("/admin/help/release-notes")

    assert response.status_code == 200
    page = response.text
    assert '<h2 id="release-0-6-0">0.6.0 <span class="chip">Draait hier</span></h2>' in page
    assert 'href="#release-0-6-0"' in page
    assert page.count("Draait hier") == 2  # in the list of versions and at the heading
    assert 'href="/admin/help"' in page  # the help stays the active entry


async def test_release_notes_are_in_the_admins_language_by_kind(site: Site) -> None:
    """ADR 0144: the notes for readers, Dutch by default, with the older changelog below."""
    set_settings(site, app_version="0.6.0")
    await site.login_as(GROUP_ADMIN)

    dutch = (await site.client.get("/admin/help/release-notes")).text
    english = (await site.client.get("/admin/help/release-notes?lang=en")).text

    section = dutch[dutch.index('<h2 id="release-0-6-0">') :]
    section = section[: section.index("</section>")]
    assert "<h3>Nieuw</h3>" in section
    assert "<summary>Volledige changelog van deze versie (Engels)</summary>" in section
    assert '<div lang="en">' in section
    assert "<h3>New</h3>" in english
    assert "<h3>Nieuw</h3>" not in english
    assert 'href="https://openplanner.nl/release-notes/"' in dutch
    assert "Alle versies, ook nieuwere dan deze installatie, op de website" in dutch


async def test_release_notes_link_no_public_page_when_none_is_set(site: Site) -> None:
    set_settings(site, app_version="0.6.0", release_notes_url=None)
    await site.login_as(GROUP_ADMIN)

    page = (await site.client.get("/admin/help/release-notes")).text

    assert 'href="https://openplanner.nl/release-notes/' not in page
    assert "op de website" not in page


async def test_a_candidate_without_notes_of_its_own_says_so(site: Site) -> None:
    set_settings(site, app_version="0.6.1-rc.9")
    await site.login_as(GROUP_ADMIN)

    page = (await site.client.get("/admin/help/release-notes")).text

    assert "Deze releasekandidaat bracht zelf geen notities." in page
    assert "<code>0.6.1-rc.9</code>" in page


async def test_a_development_build_marks_no_release(site: Site) -> None:
    set_settings(site, app_version="")
    await site.login_as(GROUP_ADMIN)

    page = (await site.client.get("/admin/help/release-notes?lang=en")).text

    assert "development build" in page
    assert "Runs here" not in page
    assert "This release candidate brought no notes" not in page


async def test_components_list_the_installed_packages_with_version_and_licence(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    response = await site.client.get("/admin/help/components")

    assert response.status_code == 200
    version = importlib.metadata.version("fastapi")
    assert re.search(
        rf">fastapi</a></th>\s*<td><code>{re.escape(version)}</code></td>", response.text
    )
    assert "EUPL-1.2" in response.text
    assert 'data-width="wide"' in response.text  # a list (ADR 0080)


async def test_only_an_administrator_sees_the_components(site: Site) -> None:
    for role in (AGENT, AUDITOR):
        await site.login_as(role)

        listing = (await site.client.get("/admin/help")).text
        response = await site.client.get("/admin/help/components")

        assert 'href="/admin/help/release-notes"' in listing
        assert 'href="/admin/help/components"' not in listing
        assert response.status_code == 403


async def test_the_transparency_pages_need_a_portal_login(site: Site) -> None:
    for path in ("/admin/help/release-notes", "/admin/help/components"):
        response = await site.client.get(path)

        assert response.status_code in {302, 303, 401}


def test_every_kind_of_note_has_its_heading() -> None:
    assert set(KIND_LABELS) == set(Kind)
