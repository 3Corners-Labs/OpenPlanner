"""An organisation admin reads *Koppelingen* read only (ADR 0131 O2, decided 2026-12-20).

The page is the same address as the superuser's forms. The admin of the organisation sees the
state of each connection the organisation set up and what uses it, and nothing else: no form, no
test, no secret, no address and nothing of the installation or of another organisation.
"""

import httpx
import pytest
from sqlalchemy import select, update

from app.adapters.db.models import GroupRow, OrganisationRow
from tests.support.admin_site import (
    AUDITOR,
    EVALUATION_ADMIN,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SAME_ORIGIN,
    SUPER,
    Site,
)
from tests.support.contact_center_site import FORM, PAGE

WEBEX = {
    "wx_client_id": "Webex-client-visible-to-managers",
    "wx_client_secret": "webex-secret-value",
    "wx_refresh_token": "webex-refresh-value",
    "wx_api_base_url": "",
}
SMTP = {
    "smtp_host": "smtp.demo.nl",
    "smtp_port": "587",
    "smtp_security": "starttls",
    "smtp_username": "afspraak",
    "smtp_credential": "Geheim-wachtwoord-123",  # gitleaks:allow (test value)
    "sender_address": "afspraak@demo.nl",
}
OTHER_PAGE = "/admin/organisations/andere/integrations"


async def _set_up_as_superuser(site: Site) -> None:
    """Save a Webex connection, a contact center and a mail server for ``demo``, and one Webex
    connection for ``andere``; then sign out by using another browser for the reader."""
    await site.login_as(SUPER)
    for path, data in (
        (f"{PAGE}/webex", WEBEX),
        (f"{PAGE}/contact-center", FORM),
        (f"{PAGE}/email", SMTP),
        (f"{OTHER_PAGE}/webex", WEBEX | {"wx_client_id": "Other-organisation-client"}),
    ):
        response = await site.client.post(path, data=data, headers=SAME_ORIGIN)
        assert response.status_code == 303, (path, response.text[:300])


async def _groups_with_video(site: Site) -> tuple[list[str], list[str]]:
    """Give every group a meeting host; return the slugs of ``demo`` and of the others."""
    async with site.app.state.engine.begin() as conn:
        await conn.execute(update(GroupRow).values(video_host_email="host@voorbeeld.nl"))
        rows = (
            await conn.execute(
                select(GroupRow.slug, OrganisationRow.slug)
                .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
                .where(GroupRow.archived_at.is_(None))
            )
        ).all()
    return (
        [group for group, org in rows if org == "demo"],
        [group for group, org in rows if org != "demo"],
    )


def _main_of(page: str) -> str:
    """Return the page's ``<main>`` content, without the layout around it."""
    return page.split("<main")[1].split("</main>")[0]


def _section_of(page: str, key: str) -> str:
    """Return the card of service ``key`` (its ``<section id>``)."""
    return page.split(f'<section class="card" id="{key}"')[1].split("</section>")[0]


async def _read_as(site: Site, who: object, path: str = PAGE) -> httpx.Response:
    reader = site.browser()
    async with reader.client:
        await reader.login_as(who)  # type: ignore[arg-type]
        return await reader.client.get(path)


async def test_the_organisation_admin_reads_state_and_use_and_nothing_else(site: Site) -> None:
    await _set_up_as_superuser(site)
    own, others = await _groups_with_video(site)

    response = await _read_as(site, ORG_ADMIN)

    assert response.status_code == 200
    page = response.text
    assert "Eigen verbinding" in page  # the state is a label, never only a colour
    assert "Wat deze koppeling gebruikt" in page
    assert own
    for slug in own:  # what uses it, linked to its settings
        assert f'href="/admin/groups/{slug}/settings"' in page
    for slug in others:
        assert slug not in page
    # No form, no button, no test, no step list: nothing to change or to run.
    main = _main_of(page)
    assert "<form" not in main
    assert "<button" not in main
    assert 'method="post"' not in main
    for hidden in (
        "Webex-client-visible-to-managers",  # the client id belongs to the managers
        "webex-secret-value",
        "webex-refresh-value",
        "C0ffee-client",
        "client-secret-value",
        "Geheim-wachtwoord-123",
        "smtp.demo.nl",
        "afspraak@demo.nl",
        "api.wxcc-eu1.cisco.com",
        "/webhooks/",  # no webhook address
        "Zo test u de koppelingen",  # the order of testing is for who tests
    ):
        assert hidden not in page, hidden


async def test_nothing_of_another_organisation_shows(site: Site) -> None:
    await _set_up_as_superuser(site)

    page = (await _read_as(site, ORG_ADMIN)).text

    assert "Other-organisation-client" not in page
    assert "andere" not in page.lower()
    assert "Andere" not in page


async def test_nothing_set_up_says_so_without_naming_what_the_installation_has(site: Site) -> None:
    """Without a connection of its own the page says so and never names the installation's.

    The neutral *default* label itself is read in ``test_integrations_summary`` (no Service App or
    mail server is wired into this site).
    """
    page = (await _read_as(site, ORG_ADMIN)).text

    assert "Niet gebruikt" in page
    assert "Eigen verbinding" not in page
    assert "Service App" not in page
    assert "SMTP_HOST" not in page


async def test_the_superuser_still_gets_the_forms(site: Site) -> None:
    await _set_up_as_superuser(site)

    page = (await site.client.get(PAGE)).text

    assert f'action="{PAGE}/webex"' in page
    assert "Zo test u de koppelingen" in page


@pytest.mark.parametrize("who", [ORG_ADMIN, EVALUATION_ADMIN])
async def test_reading_gives_no_right_to_change_anything(site: Site, who: object) -> None:
    reader = site.browser()
    async with reader.client:
        await reader.login_as(who)  # type: ignore[arg-type]
        for path in (
            "/email",
            "/email/test",
            "/sms",
            "/webex",
            "/webex/check",
            "/webex/delete",
            "/contact-center",
            "/alerts/targets",
            "/alerts/bot",
        ):
            response = await reader.client.post(f"{PAGE}{path}", data={}, headers=SAME_ORIGIN)
            assert response.status_code == 403, path
        provisioning = await reader.client.get(f"{PAGE}/contact-center/provisioning")
        assert provisioning.status_code == 403


@pytest.mark.parametrize("who", [GROUP_ADMIN, AUDITOR, OUTSIDER])
async def test_whoever_is_not_an_admin_of_the_organisation_gets_nothing(
    site: Site, who: object
) -> None:
    assert (await _read_as(site, who)).status_code == 403


async def test_the_tab_shows_for_the_organisation_admin_and_leads_to_the_read_only_page(
    site: Site,
) -> None:
    reader = site.browser()
    async with reader.client:
        await reader.login_as(ORG_ADMIN)
        overview = (await reader.client.get("/admin/organisations/demo")).text

    assert f'href="{PAGE}"' in overview


async def test_the_page_follows_the_same_state_after_the_superuser_removes_a_connection(
    site: Site,
) -> None:
    await _set_up_as_superuser(site)
    removed = await site.client.post(f"{PAGE}/webex/delete", data={}, headers=SAME_ORIGIN)
    assert removed.status_code == 303

    page = (await _read_as(site, ORG_ADMIN)).text

    assert "Eigen verbinding" not in _section_of(page, "webex")  # the connection is gone
    assert "Eigen verbinding" in _section_of(page, "email")  # the mail server is still own
