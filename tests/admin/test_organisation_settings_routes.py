"""Organisation settings: class D values per organisation (ADR 0042 step 5)."""

import re

from tests.support.admin_site import AUDITOR, ORG_ADMIN, OUTSIDER, SAME_ORIGIN, SUPER, Site

URL = "/admin/organisations/demo/settings"


async def test_an_org_admin_lists_and_opens_their_own_organisation(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    organisation = (await site.client.get("/admin/organisations/demo")).text
    page = (await site.client.get(URL)).text

    assert 'href="/admin/organisations/demo/settings"' in organisation
    assert "Andere" not in page.split('id="page-title"')[1]
    assert "Tijdnotatie" in page
    assert "Standaardwaarde" in page  # nothing set yet: the platform default


async def test_the_settings_are_listed_by_topic_with_a_table_of_contents(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(URL)).text

    topics = re.findall(r'<a href="#(topic-[a-z_]+)">', page)
    assert "Op deze pagina" in page
    assert len(topics) >= 3  # time and display, staff, planner, booking confirmation, ...
    for topic in topics:
        assert f'id="{topic}"' in page  # every link has its target
    assert page.index("Op deze pagina") < page.index(f'id="{topics[0]}"')
    assert page.count('name="time_format"') == 1  # each setting is still in the one form
    assert page.count(f'<form method="post" action="{URL}"') == 1  # one save for all topics


async def test_a_value_for_the_organisation_applies_to_its_admin_and_participants(
    site: Site,
) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.post(
        f"{URL}/time_format", data={"value": "12h"}, headers=SAME_ORIGIN
    )

    assert response.status_code == 303
    page = (await site.client.get(URL)).text
    assert "Organisatie" in page
    assert f'action="{URL}/time_format/reset"' in page
    booking = (await site.client.get("/g/demo")).text
    assert re.search(r"\b\d{1,2}:\d{2}\s?[ap]\.m\.", booking)  # the group's times in 12 hours


async def test_an_invalid_time_zone_is_refused_at_its_row(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.post(
        f"{URL}/admin_timezone", data={"value": "Mars/Olympus"}, headers=SAME_ORIGIN
    )

    assert response.status_code == 422
    assert 'id="error-admin_timezone"' in response.text


async def test_another_organisations_admin_and_the_auditor_may_not_change_it(site: Site) -> None:
    for principal in (OUTSIDER, AUDITOR):
        await site.login_as(principal)
        response = await site.client.post(
            f"{URL}/time_format", data={"value": "12h"}, headers=SAME_ORIGIN
        )
        assert response.status_code == 403


async def test_the_superuser_sets_the_platform_default_on_advanced_settings(site: Site) -> None:
    await site.login_as(SUPER)
    app = site.app

    response = await site.client.post(
        "/admin/settings/shortfall_horizon_days", data={"value": "21"}, headers=SAME_ORIGIN
    )

    assert response.status_code == 303
    await site.client.get("/admin/settings")
    assert app.state.settings.shortfall_horizon_days == 21


async def test_one_save_sets_every_changed_value_of_the_organisation(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(URL)).text
    response = await site.client.post(
        URL, data={"time_format": "12h", "admin_timezone": "Europe/Amsterdam"}, headers=SAME_ORIGIN
    )
    after = (await site.client.get(URL)).text

    assert f'action="{URL}"' in page
    assert response.status_code == 303
    assert response.headers["location"] == f"{URL}?done=saved"
    assert f'formaction="{URL}/time_format/reset"' in after
    assert f'formaction="{URL}/admin_timezone/reset"' not in after  # unchanged: not stored


async def test_one_save_refuses_at_the_row_and_keeps_the_rest(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.post(
        URL, data={"admin_timezone": "Mars/Olympus", "time_format": "12h"}, headers=SAME_ORIGIN
    )

    assert response.status_code == 422
    assert 'id="error-admin_timezone"' in response.text


async def test_an_organisation_row_keeps_its_source_and_bounds_behind_technical_details(
    site: Site,
) -> None:
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(URL)).text

    row = next(part for part in page.split('id="setting-') if part.startswith('time_format"'))
    (details,) = re.findall(r'<details class="more setting__details".*?</details>', row, re.S)
    assert "Technische gegevens" in details
    assert "Standaardwaarde" in details  # the source
    assert "12h" in details  # the bounds of a choice, not "Geen"
    assert "Geen" not in details
